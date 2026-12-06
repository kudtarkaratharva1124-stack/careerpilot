"""Authenticated resume workspace and private artifact generation."""

import hashlib
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..db import get_db
from ..models import Artifact, User
from ..resume_data import canonical, clean, safe_link
from ..resume_pdf import render_pdf
from ..schemas import MatchRequest
from ..security import current_user
from .automation import get_record, load, records, save
from .resumes import (ORDER, ProjectInput, ResumeDraft, ResumePreferences, analyze_evidence, assemble,
                      compose, conflicts, discover_skills, preferences, supported)

router = APIRouter(prefix="/api/resume-workspace")


class SkillDecision(BaseModel):
    label: str = Field(min_length=1, max_length=65)
    decision: Literal["approved", "rejected"]
    manual: bool = False
    rename_to: str = Field("", max_length=65)


class Resolution(BaseModel):
    key: str = Field(max_length=128)
    value: str = Field(max_length=2000)


class ProfileLinks(BaseModel):
    linkedin: str = Field("", max_length=2048)
    github: str = Field("", max_length=2048)
    portfolio: str = Field("", max_length=2048)


def lock(db, user):
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()


def candidate(db, user_id):
    profile, documents, projects, sources = assemble(db, user_id)
    links = load(get_record(db, user_id, "resume_links", "latest"))
    for field, value in links.items():
        setattr(profile, field, safe_link(value))
    return profile, documents, projects, sources


def refresh_skill_evidence(db, user_id):
    profile, documents, projects, _ = candidate(db, user_id)
    result = discover_skills(db, user_id, profile, documents, projects)
    save(db, user_id, "resume_evidence", "latest", {
        "skills": [skill.model_dump() for skill in result],
    })
    return result


def create_resume_artifact(db, user_id, draft, prefs, source_id=None, *, commit=False):
    from .storage import storage

    filename = f"CareerPilot_{uuid4().hex[:10]}.pdf"
    payload = render_pdf(draft, prefs)
    key = f"users/{user_id}/generated/{filename}"
    try:
        storage.put(key, payload)
        artifact = Artifact(user_id=user_id, kind="resume", source_resume_id=source_id, filename=filename,
                            storage_key=key, content_hash=hashlib.sha256(payload).hexdigest())
        db.add(artifact)
        db.flush()
        if commit:
            db.commit()
    except Exception:
        db.rollback()
        try:
            storage.delete(key)
        except Exception:
            pass
        raise
    return artifact


def artifact_view(artifact):
    route = f"/api/artifacts/{artifact.id}/download"
    return {"id": artifact.id, "filename": artifact.filename, "download_url": route, "preview_url": route + "?inline=true"}


def compose_for_user(db, user_id, role, description, *, allow_ai=True):
    profile, documents, projects, _ = candidate(db, user_id)
    prefs = preferences(db, user_id)
    use_ai = allow_ai
    if use_ai and description:
        analyze_evidence(db, user_id, profile, projects, prefs)
    skills = discover_skills(db, user_id, profile, documents, projects)
    return compose(db if use_ai else None, user_id, profile, skills, role, description, prefs), prefs


@router.get("")
def workspace(db=Depends(get_db), user=Depends(current_user)):
    profile, documents, projects, sources = candidate(db, user.id)
    return {"profile": profile, "preferences": preferences(db, user.id),
            "skills": discover_skills(db, user.id, profile, documents, projects),
            "conflicts": conflicts(profile), "projects": [{"key": key, **item.model_dump()} for key, item in projects.items()],
            "sources": [{"id": f"resume:{source.id}", "name": source.filename} for source in sources],
            "drafts": [{"key": item.key, "role": load(item).get("role", "Resume")}
                       for item in records(db, user.id, "resume_draft", 50)]}


@router.put("/preferences")
def update_preferences(data: ResumePreferences, db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    save(db, user.id, "resume_prefs", "latest", data.model_dump())
    db.commit()
    return data


@router.put("/links")
def update_links(data: ProfileLinks, db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    value = {key: safe_link(text.strip()) for key, text in data.model_dump().items()}
    if any(getattr(data, key).strip() and not link for key, link in value.items()):
        raise HTTPException(422, "Use valid HTTPS profile links")
    save(db, user.id, "resume_links", "latest", value)
    db.commit()
    return value


@router.post("/projects")
@router.put("/projects/{key}")
def update_project(data: ProjectInput, key: str | None = None, db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    if key is not None and not get_record(db, user.id, "resume_project", key):
        raise HTTPException(404, "Project evidence not found")
    if not clean(data.title):
        raise HTTPException(422, "A title is required")
    if data.repository and not safe_link(data.repository):
        raise HTTPException(422, "Enter an HTTPS repository URL")
    if any(len(item) > 100 for item in data.technologies) or any(len(item) > 900 for item in data.responsibilities):
        raise HTTPException(422, "A technology or responsibility is too long")
    key = key or uuid4().hex
    save(db, user.id, "resume_project", key, data.model_dump())
    refresh_skill_evidence(db, user.id)
    db.commit()
    return {"key": key}


@router.delete("/projects/{key}")
def remove_project(key: str, db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    row = get_record(db, user.id, "resume_project", key)
    if not row:
        raise HTTPException(404, "Project evidence not found")
    db.delete(row)
    db.flush()
    refresh_skill_evidence(db, user.id)
    db.commit()
    return {"removed": True}


@router.post("/skills/analyze")
def analyze(db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    profile, documents, projects, _ = candidate(db, user.id)
    analyze_evidence(db, user.id, profile, projects, preferences(db, user.id))
    skills = refresh_skill_evidence(db, user.id)
    db.commit()
    return skills


@router.put("/skills")
def decide_skill(data: SkillDecision, db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    label = clean(data.label)
    key = canonical(label)
    if not key:
        raise HTTPException(422, "Provide a skill name")
    if not data.manual:
        profile, documents, projects, _ = candidate(db, user.id)
        if key not in {canonical(skill.source_label or skill.label) for skill in discover_skills(db, user.id, profile, documents, projects)}:
            raise HTTPException(404, "Skill evidence not found")
    edited = clean(data.rename_to)
    if edited and (data.decision != "approved" or not canonical(edited)):
        raise HTTPException(422, "Confirm the edited skill name")
    save(db, user.id, "resume_skill", key, data.model_dump() | {"label": label, "rename_to": edited})
    refresh_skill_evidence(db, user.id)
    db.commit()
    return {"saved": True}


@router.put("/conflicts")
def resolve(data: Resolution, db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    profile, _, _, _ = candidate(db, user.id)
    if not any(item["key"] == data.key and data.value in item["options"] for item in conflicts(profile)):
        raise HTTPException(422, "Select a value from the documented alternatives")
    save(db, user.id, "resume_resolution", data.key, {"value": data.value})
    db.commit()
    return {"saved": True}


def load_draft(db, user, key):
    row = get_record(db, user.id, "resume_draft", key)
    if not row:
        raise HTTPException(404, "Draft not found")
    return load(row)


@router.post("/drafts")
def create_draft(data: MatchRequest, db=Depends(get_db), user=Depends(current_user)):
    if not clean(data.job_description):
        raise HTTPException(422, "Enter the target job description")
    lock(db, user)
    draft, _ = compose_for_user(db, user.id, data.role, data.job_description)
    key = uuid4().hex
    value = {"role": data.role, "description": data.job_description, "draft": draft.model_dump()}
    save(db, user.id, "resume_draft", key, value)
    db.commit()
    return value | {"key": key}


@router.get("/drafts/{key}")
def get_draft(key: str, db=Depends(get_db), user=Depends(current_user)):
    return load_draft(db, user, key) | {"key": key}


@router.put("/drafts/{key}")
def edit_draft(key: str, draft: ResumeDraft, db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    value = load_draft(db, user, key)
    if len(draft.order) != len(ORDER) or set(draft.order) != set(ORDER):
        raise HTTPException(422, "Include every section once in the section order")
    candidate_data, documents, projects, _ = candidate(db, user.id)
    verified = {canonical(skill.label): skill.label for skill in supported(
        discover_skills(db, user.id, candidate_data, documents, projects), preferences(db, user.id)
    )}
    groups = {}
    seen = set()
    for group, items in draft.profile.skill_groups.items():
        validated = []
        for item in items:
            key_name = canonical(item)
            if not key_name or key_name in seen:
                continue
            if key_name not in verified:
                raise HTTPException(422, "Confirm additional skills in the Skills workspace before adding them to a draft")
            seen.add(key_name)
            validated.append(verified[key_name])
        if validated and clean(group):
            groups[clean(group)[:120]] = validated
    prior = ResumeDraft.model_validate(value["draft"])
    draft.profile.skill_groups = groups
    draft.profile.skills = [label for group in groups.values() for label in group]
    edited = draft.model_copy(update={"match": prior.match, "ai_composed": prior.ai_composed})
    save(db, user.id, "resume_draft", key, value | {"draft": edited.model_dump()})
    db.commit()
    return {"key": key, "draft": edited}


@router.post("/drafts/{key}/regenerate/{section}")
def regenerate(key: str, section: Literal["headline", "summary", "skills", "experience", "projects", "education", "certifications"],
               db=Depends(get_db), user=Depends(current_user)):
    lock(db, user)
    value = load_draft(db, user, key)
    old = ResumeDraft.model_validate(value["draft"])
    new, _ = compose_for_user(db, user.id, value["role"], value["description"])
    setattr(old.profile, section, getattr(new.profile, section))
    if section == "skills":
        old.profile.skill_groups = new.profile.skill_groups
    save(db, user.id, "resume_draft", key, value | {"draft": old.model_dump()})
    db.commit()
    return {"key": key, "draft": old}


@router.post("/drafts/{key}/pdf")
def generate_pdf(key: str, db=Depends(get_db), user=Depends(current_user)):
    value = load_draft(db, user, key)
    draft = ResumeDraft.model_validate(value["draft"])
    artifact = create_resume_artifact(db, user.id, draft, preferences(db, user.id), commit=True)
    return artifact_view(artifact)
