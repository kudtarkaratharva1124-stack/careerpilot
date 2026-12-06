"""Authenticated API for the automation workspace."""

from dataclasses import asdict
from datetime import datetime, timedelta
import json
import os
import re
from types import SimpleNamespace
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text

from ..db import get_db
from ..models import (Approval, Artifact, AuditLog, AuthSession, AutomationControl, AutomationRecord, Integration, Job,
                      JobApplication, LegacyImport, Notification, OAuthTransaction, Preference, Profile,
                      Reminder, ResumeSource, Submission, User)
from ..resume import extract_profile
from ..security import current_user, verify_password
from .ai import augment_match, configuration as ai_configuration
from .automation import (Settings, candidate_profile, describe_match, digest, get_record, globally_paused,
                         load, normalize_url, records, save, settings_for, time_now)
from .mail import import_alert
from .oauth import ProviderError, configured
from .social import create_draft, generate_draft, publish

router = APIRouter(prefix="/api/automation")


class PrivateJob(BaseModel):
    url: str = Field(max_length=2000)
    title: str = Field("", max_length=500)
    company: str = Field("", max_length=255)
    location: str = Field("", max_length=500)
    description: str = Field("", max_length=30000)


class Draft(BaseModel):
    text: str = Field("", max_length=3000)
    topic: str = Field("software development", max_length=100)
    regenerate: bool = False


class PostAction(BaseModel):
    action: str = Field(pattern="^(approve|reject|schedule|publish_now|unschedule)$")
    due_at: datetime | None = None


class Contact(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    profile_url: str = Field("", max_length=2000)
    role: str = Field("", max_length=150)
    company: str = Field("", max_length=150)
    notes: str = Field("", max_length=2000)
    remind_at: datetime | None = None


class Outreach(BaseModel):
    kind: str = Field(pattern="^(connection|recruiter|follow_up)$")
    message: str = Field("", max_length=2000)
    mark_sent: bool = False


class EventConfirmation(BaseModel):
    application_id: int


class Category(BaseModel):
    category: str = Field(max_length=120)


class PauseControl(BaseModel):
    paused: bool


class DeleteAccount(BaseModel):
    password: str = Field(max_length=200)


def lock_account(db, user):
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()


def profile_for(db, user_id):
    return candidate_profile(db.scalar(select(Profile).filter_by(user_id=user_id)))


def owned(db, user_id, kind, key):
    row = get_record(db, user_id, kind, key)
    if not row:
        raise HTTPException(404, "Item not found")
    return row


def serialize(row):
    return load(row) | {"key": row.key}


def audit(db, user_id, action, kind, key=""):
    db.add(AuditLog(user_id=user_id, action=action, object_type=kind, object_id=str(key)))


@router.get("/settings")
def get_settings(db=Depends(get_db), user=Depends(current_user)):
    return settings_for(db, user.id)


@router.put("/settings")
def update_settings(data: Settings, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    if data.linkedin_auto_publish and not data.linkedin_policy_skills:
        raise HTTPException(422, "Enable the technical-topic-only publishing policy before automatic publishing")
    save(db, user.id, "settings", "preferences", data.model_dump())
    audit(db, user.id, "automation.settings", "settings")
    db.commit()
    return data


def can_control(user):
    return os.getenv("AUTOMATION_OPERATOR_USER_ID", "") == str(user.id)


@router.put("/global-pause")
def set_global_pause(data: PauseControl, db=Depends(get_db), user=Depends(current_user)):
    if not can_control(user):
        raise HTTPException(403, "This control requires the configured operator account")
    lock_account(db, user)
    row = db.get(AutomationControl, "global")
    if row:
        row.paused = data.paused
    else:
        db.add(AutomationControl(key="global", paused=data.paused))
    audit(db, user.id, "automation.paused" if data.paused else "automation.resumed", "global")
    db.commit()
    return {"paused": globally_paused(db)}


@router.get("/health")
def health(db=Depends(get_db), user=Depends(current_user)):
    db.scalar(text("SELECT 1"))
    return {
        "database": "reachable", "r2_configured": all(os.getenv(name) for name in (
            "S3_BUCKET", "S3_ENDPOINT_URL", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")),
        "linkedin_configured": configured("linkedin"), "gmail_configured": configured("google"),
        "ai_configured": ai_configuration() is not None, "global_pause": globally_paused(db),
        "can_control": can_control(user), "operator_pause": bool(db.get(AutomationControl, "global") and db.get(AutomationControl, "global").paused),
        "tasks": [serialize(row) for row in records(db, user.id, "task_state")],
        "history": [serialize(row) for row in records(db, user.id, "task_history", 30)],
    }


@router.get("/capabilities")
def capabilities(user=Depends(current_user)):
    from ..connectors.public_boards import CONNECTORS
    from ..connectors.base import ConnectorCapabilities
    return {key: asdict(connector.capabilities) for key, connector in CONNECTORS.items()} | {
        "linkedin_alert": asdict(ConnectorCapabilities()),
        "manual": asdict(ConnectorCapabilities(discovery=False)),
    }


@router.get("/dashboard")
def dashboard(db=Depends(get_db), user=Depends(current_user)):
    statuses = db.scalars(select(JobApplication.status).filter_by(user_id=user.id)).all()
    return {
        "discovered": len(records(db, user.id, "job_candidate")) + len(records(db, user.id, "private_job")),
        "high_match": sum(bool(load(row).get("high_match")) for row in records(db, user.id, "job_candidate")),
        "prepared": statuses.count("Draft"),
        "confirmed": sum(status in {"Applied", "Submitted", "Shortlisted", "Assessment", "Interview", "Offer", "Rejected"}
                         for status in statuses),
        "interviews": statuses.count("Interview"),
        "offers": statuses.count("Offer"),
        "unread": db.scalar(select(func.count()).select_from(Notification)
                            .filter_by(user_id=user.id, read_at=None)),
        "tasks": [serialize(row) for row in records(db, user.id, "task_state", 10)],
    }


@router.get("/jobs")
def private_jobs(db=Depends(get_db), user=Depends(current_user)):
    return [serialize(row) for row in records(db, user.id, "private_job")]


@router.post("/jobs")
def create_private_job(data: PrivateJob, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    try:
        job = import_alert(db, user.id, **data.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    db.commit()
    return serialize(job)


@router.post("/jobs/{key}/match")
def match_private_job(key: str, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    job = db.get(Job, int(key)) if key.isdecimal() and len(key) < 19 else None
    private = not job
    if private:
        job = SimpleNamespace(remote=False, **load(owned(db, user.id, "private_job", key)))
    settings = settings_for(db, user.id)
    result = describe_match(db, user.id, profile_for(db, user.id), job, settings)
    if not private and not globally_paused(db) and settings.enabled:
        result = augment_match(db, user.id, settings, result, job.description)
    db.commit()
    return result


@router.get("/resumes")
def resumes(db=Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(select(ResumeSource).filter_by(user_id=user.id)
                      .order_by(ResumeSource.uploaded_at.desc()).limit(100)).all()
    versions = db.scalars(select(Artifact).filter_by(user_id=user.id, kind="resume")
                          .order_by(Artifact.created_at.desc()).limit(100)).all()
    return {"sources": [{
        "id": row.id, "filename": row.filename, "uploaded_at": row.uploaded_at,
        "category": load(get_record(db, user.id, "resume_category", str(row.id))).get("category", ""),
        "extracted": {key: value for key, value in extract_profile([row.extracted_text]).items()
                      if key in {"skills", "education", "experience", "projects", "certifications"}},
    } for row in rows], "versions": [{
        "id": row.id, "filename": row.filename, "source_resume_id": row.source_resume_id,
        "created_at": row.created_at, "download_url": f"/api/artifacts/{row.id}/download",
    } for row in versions]}


@router.put("/resumes/{source_id}")
def categorize(source_id: int, data: Category, db=Depends(get_db), user=Depends(current_user)):
    if not db.scalar(select(ResumeSource.id).filter_by(id=source_id, user_id=user.id)):
        raise HTTPException(404, "Resume not found")
    lock_account(db, user)
    save(db, user.id, "resume_category", str(source_id), data.model_dump())
    db.commit()
    return data


@router.get("/posts")
def posts(db=Depends(get_db), user=Depends(current_user)):
    return [serialize(row) for row in records(db, user.id, "linkedin_post")]


@router.post("/posts")
def new_post(data: Draft, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    settings = settings_for(db, user.id)
    if globally_paused(db) or not settings.enabled:
        settings.external_ai = False
    body = data.text.strip()
    if not body:
        try:
            body = generate_draft(db, user.id, settings, profile_for(db, user.id), data.topic)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    row = create_draft(db, user.id, body, not bool(data.text.strip()))
    db.commit()
    return serialize(row)


@router.put("/posts/{key}")
def edit_post(key: str, data: Draft, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    row = owned(db, user.id, "linkedin_post", key)
    current = load(row)
    if current["state"] not in {"draft", "approved", "scheduled", "rejected"}:
        raise HTTPException(409, "This publishing attempt is immutable")
    body = data.text.strip()
    if data.regenerate:
        settings = settings_for(db, user.id)
        if globally_paused(db) or not settings.enabled:
            settings.external_ai = False
        try:
            body = generate_draft(db, user.id, settings, profile_for(db, user.id), data.topic, current.get("revision", 0) + 1)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    if not body:
        raise HTTPException(422, "Enter a draft")
    save(db, user.id, "linkedin_post", key, {"text": body, "state": "draft",
         "revision": current.get("revision", 0) + 1, "created_at": current["created_at"]})
    db.commit()
    return serialize(row)


@router.post("/posts/{key}/action")
def post_action(key: str, data: PostAction, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    row = owned(db, user.id, "linkedin_post", key)
    current = load(row)
    if current["state"] not in {"draft", "approved", "scheduled", "rejected"}:
        raise HTTPException(409, "This publishing attempt is immutable")
    if data.action == "approve":
        current |= {"state": "approved", "approved_hash": digest(current["text"])}
    elif data.action in {"reject", "unschedule"}:
        current["state"] = "rejected" if data.action == "reject" else "draft"
        current.pop("due_at", None)
        current.pop("approved_hash", None)
    else:
        if current["state"] not in {"approved", "scheduled"}:
            raise HTTPException(409, "Approve the exact post text first")
        settings = settings_for(db, user.id)
        if globally_paused(db) or not (settings.enabled and settings.linkedin_enabled):
            raise HTTPException(409, "LinkedIn publishing is paused")
        link = db.get(Integration, (user.id, "linkedin"))
        if not configured("linkedin") or not link or "w_member_social" not in link.scopes.split():
            raise HTTPException(409, "Reconnect LinkedIn with publishing permission")
        due = time_now() if data.action == "publish_now" else data.due_at
        if not due or due.tzinfo is None:
            raise HTTPException(422, "Supply a date and timezone")
        current |= {"state": "scheduled", "due_at": due.isoformat()}
    save(db, user.id, "linkedin_post", key, current)
    audit(db, user.id, "linkedin." + data.action, "linkedin_post", key)
    if data.action == "publish_now":
        try:
            publish(db, user.id, settings, row)
        except ProviderError as exc:
            db.rollback()
            raise HTTPException(409, str(exc)) from None
    db.commit()
    return serialize(row)


@router.get("/events")
def events(db=Depends(get_db), user=Depends(current_user)):
    result = []
    for row in records(db, user.id, "email_event"):
        event = serialize(row)
        application_id = event.get("application_id")
        if application_id:
            app = db.scalar(select(JobApplication).filter_by(id=application_id, user_id=user.id))
            if app:
                artifact = db.scalar(select(Artifact).filter_by(
                    user_id=user.id, filename=app.resume_filename, kind="resume",
                ))
                event |= {"company": app.company, "role": app.role, "application_status": app.status,
                          "job_url": app.job_url, "resume_filename": app.resume_filename,
                          "resume_url": f"/api/artifacts/{artifact.id}/download" if artifact else None}
        result.append(event)
    return result


@router.post("/events/{key}/confirm")
def confirm_event(key: str, data: EventConfirmation, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    if not settings_for(db, user.id).track_status:
        raise HTTPException(409, "Enable application status tracking first")
    event = load(owned(db, user.id, "email_event", key))
    app = db.scalar(select(JobApplication).filter_by(id=data.application_id, user_id=user.id))
    if not app:
        raise HTTPException(404, "Application not found")
    if not event.get("requires_review") or event.get("suggested_status") in {None, "Documents", "Follow-up"}:
        raise HTTPException(409, "This message does not have a pending application status")
    app.status = event["suggested_status"]
    save(db, user.id, "email_event", key, event | {"application_id": app.id, "requires_review": False})
    audit(db, user.id, "email.status_confirmed", "application", app.id)
    db.commit()
    return {"status": app.status}


@router.get("/applications/{application_id}/interview")
def interview(application_id: int, db=Depends(get_db), user=Depends(current_user)):
    app = db.scalar(select(JobApplication).filter_by(id=application_id, user_id=user.id))
    if not app:
        raise HTTPException(404, "Application not found")
    role = app.role or "the role"
    match = describe_match(db, user.id, profile_for(db, user.id),
                           SimpleNamespace(role=role, description=app.job_description, company=app.company,
                                           location=app.location, remote=False), settings_for(db, user.id))
    artifact = db.scalar(select(Artifact).filter_by(user_id=user.id, filename=app.resume_filename, kind="resume"))
    return {"questions": [f"Which project best demonstrates your fit for {role}?",
                           *[f"How did you use {skill}, and what trade-offs did you make?" for skill in match["matched_skills"][:5]]],
            "relevant_projects": match["relevant_projects"], "job_url": app.job_url,
            "resume_url": f"/api/artifacts/{artifact.id}/download" if artifact else None}


@router.get("/contacts")
def contacts(db=Depends(get_db), user=Depends(current_user)):
    settings = settings_for(db, user.id)
    preferred = {item.casefold() for item in settings.preferred_companies}
    role_terms = {term for role in settings.roles for term in re.findall(r"[a-z]{3,}", role.casefold())}
    result = []
    for row in records(db, user.id, "contact"):
        value = serialize(row)
        words = set(re.findall(r"[a-z]{3,}", value.get("role", "").casefold()))
        reasons = []
        if value.get("company", "").casefold() in preferred:
            reasons.append("Preferred company")
        if words & role_terms:
            reasons.append("Role overlaps your target categories")
        result.append(value | {"recommendation": " · ".join(reasons)})
    return sorted(result, key=lambda item: not bool(item["recommendation"]))


def contact_data(data):
    value = data.model_dump(mode="json")
    if data.remind_at and data.remind_at.tzinfo is None:
        raise HTTPException(422, "Reminders require a date and timezone")
    if data.profile_url:
        try:
            url = normalize_url(data.profile_url)
            if not re.fullmatch(r"https://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+", url):
                raise ValueError
        except ValueError:
            raise HTTPException(422, "Enter a LinkedIn member profile URL") from None
        value["profile_url"] = url
    return value


@router.post("/contacts")
def add_contact(data: Contact, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    value = contact_data(data)
    key = digest(value["profile_url"]) if value["profile_url"] else uuid4().hex
    if get_record(db, user.id, "contact", key):
        raise HTTPException(409, "That contact is already saved")
    row = save(db, user.id, "contact", key, value)
    db.commit()
    return serialize(row)


@router.put("/contacts/{key}")
def edit_contact(key: str, data: Contact, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    owned(db, user.id, "contact", key)
    row = save(db, user.id, "contact", key, contact_data(data))
    db.commit()
    return serialize(row)


@router.delete("/contacts/{key}")
def remove_contact(key: str, db=Depends(get_db), user=Depends(current_user)):
    db.delete(owned(db, user.id, "contact", key))
    db.commit()
    return {"removed": True}


@router.get("/outreach")
def outreach_history(db=Depends(get_db), user=Depends(current_user)):
    return [serialize(row) for row in records(db, user.id, "outreach")]


@router.post("/contacts/{key}/outreach")
def outreach(key: str, data: Outreach, db=Depends(get_db), user=Depends(current_user)):
    lock_account(db, user)
    contact = load(owned(db, user.id, "contact", key))
    message = data.message.strip()
    if not message:
        skills = profile_for(db, user.id).get("skills", [])
        focus = f"My background includes {', '.join(skills[:2])}. " if skills else ""
        endings = {
            "connection": "I'd like to connect and learn about your work.",
            "recruiter": "Would you be open to sharing what skills your team looks for in candidates?",
            "follow_up": "I'm following up on my earlier message. I'd appreciate any guidance when convenient.",
        }
        company = f" at {contact['company']}" if contact.get("company") else ""
        message = f"Hi {contact['name']}, {focus}{endings[data.kind]}"
        if company and data.kind == "recruiter":
            message += f" I'm interested in opportunities{company}."
    prior = [row for row in records(db, user.id, "outreach", 100) if load(row).get("contact") == key]
    newest = load(prior[0]) if prior else {}
    if data.mark_sent and any(load(row).get("sent_at") and datetime.fromisoformat(load(row)["sent_at"]) > time_now() - timedelta(days=2)
                              for row in prior):
        raise HTTPException(429, "A recent message to this contact is already recorded")
    record_key = prior[0].key if newest.get("message") == message and not newest.get("sent_at") else uuid4().hex
    row = save(db, user.id, "outreach", record_key, {"contact": key, "contact_name": contact["name"],
               "kind": data.kind, "message": message, "sent_at": time_now().isoformat() if data.mark_sent else None})
    db.commit()
    return serialize(row)


@router.get("/export")
def export_account(db=Depends(get_db), user=Depends(current_user)):
    kinds = ("settings", "private_job", "email_event", "contact", "outreach", "resume_category", "linkedin_post",
             "resume_project", "resume_prefs", "resume_links", "resume_evidence", "resume_skill", "resume_ai_skill", "resume_resolution", "resume_draft")
    apps = db.scalars(select(JobApplication).filter_by(user_id=user.id)).all()
    resume_rows = db.scalars(select(ResumeSource).filter_by(user_id=user.id)).all()
    return {"email": user.email, "profile": profile_for(db, user.id),
            "preferences": json.loads(db.get(Preference, user.id).config) if db.get(Preference, user.id) else {},
            "automation": {kind: [serialize(row) for row in db.scalars(select(AutomationRecord).filter_by(user_id=user.id, kind=kind))]
                           for kind in kinds},
            "resumes": [{"filename": row.filename, "extracted_text": row.extracted_text} for row in resume_rows],
            "applications": [{column: getattr(row, column) for column in ("id", "status", "company", "role", "location",
                              "job_url", "job_description", "resume_filename", "cover_letter", "answers")} for row in apps]}


@router.delete("/account")
def delete_account(data: DeleteAccount, db=Depends(get_db), user=Depends(current_user)):
    from .storage import storage
    from .oauth import ProviderError, provider_request, read_tokens

    lock_account(db, user)
    if not verify_password(data.password, user.password_hash):
        raise HTTPException(403, "Incorrect password")
    sources = db.scalars(select(ResumeSource).filter_by(user_id=user.id)).all()
    artifacts = db.scalars(select(Artifact).filter_by(user_id=user.id)).all()
    link = db.get(Integration, (user.id, "google"))
    token = None
    if link:
        try:
            tokens = read_tokens(link)
            token = tokens.get("refresh_token") or tokens["access_token"]
        except ProviderError:
            pass
    try:
        for key in [row.stored_path for row in sources] + [row.storage_key for row in artifacts]:
            if key:
                storage.delete(key)
    except Exception:
        raise HTTPException(503, "File deletion is incomplete. Retry account deletion.") from None
    for model in (Submission, Approval, Reminder, Notification, Artifact, LegacyImport, JobApplication,
                  ResumeSource, AuditLog, AuthSession, Integration, OAuthTransaction, AutomationRecord,
                  Preference, Profile):
        db.execute(delete(model).where(model.user_id == user.id))
    db.delete(user)
    db.commit()
    revoked = False
    if token:
        try:
            revoked = provider_request("POST", "https://oauth2.googleapis.com/revoke", data={"token": token}).is_success
        except ProviderError:
            pass
    from fastapi.responses import JSONResponse
    response = JSONResponse({"deleted": True, "google_revoked": revoked}, headers={"Cache-Control": "no-store"})
    response.delete_cookie("careerpilot_session", path="/")
    return response
