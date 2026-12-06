"""Account-level automation configuration and reusable matching and scheduling state."""

from datetime import datetime, timezone
import hashlib
import json
import os
import re
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from ..models import AutomationControl, AutomationRecord, Job, Notification, ResumeSource
from ..resume import extract_profile, score_job, tokenize

ROLE_TERMS = {
    "AI / ML Engineer": ("machine learning", "ml engineer", "ai engineer", "computer vision", "data scientist"),
    "Agentic AI Developer": ("agentic", "llm", "ai agent"),
    "Industrial Automation": ("automation", "plc", "controls", "scada"),
    "Robotics Engineer": ("robotics", "robot", "mechatronics"),
    "Software Developer": ("software", "developer", "frontend", "backend", "full stack"),
    "Data Entry / Part-time": ("data entry", "part-time", "part time"),
}

CATEGORIES = [
    "AI / ML Engineer", "Agentic AI Developer", "Industrial Automation",
    "Robotics Engineer", "Software Developer", "Data Entry / Part-time",
]


class Settings(BaseModel):
    enabled: bool = True
    discovery_minutes: int = Field(30, ge=30, le=1440)
    minimum_score: int = Field(75, ge=0, le=100)
    timezone: str = "Asia/Kolkata"
    roles: list[str] = Field(default_factory=lambda: CATEGORIES.copy(), max_length=20)
    locations: list[str] = Field(default_factory=list, max_length=30)
    work_modes: list[str] = Field(default_factory=list, max_length=3)
    employment_types: list[str] = Field(default_factory=list, max_length=3)
    experience: str = Field("", max_length=100)
    salary: str = Field("", max_length=100)
    preferred_companies: list[str] = Field(default_factory=list, max_length=30)
    excluded_companies: list[str] = Field(default_factory=list, max_length=30)
    daily_preparations: int = Field(5, ge=0, le=20)
    auto_prepare: bool = False
    select_resume: bool = True
    tailor_resume: bool = True
    cover_letter: bool = True
    prevent_duplicate_applications: bool = True
    gmail_monitoring: bool = True
    gmail_lookback: int = Field(14, ge=1, le=90)
    gmail_limit: int = Field(15, ge=1, le=25)
    track_status: bool = True
    interview_notifications: bool = True
    notifications: bool = True
    daily_notifications: int = Field(25, ge=0, le=100)
    email_summary: bool = False
    linkedin_frequency_days: int = Field(7, ge=7, le=90)
    linkedin_day: int = Field(0, ge=0, le=6)
    linkedin_hour: int = Field(9, ge=0, le=23)
    linkedin_enabled: bool = False
    linkedin_auto_publish: bool = False
    linkedin_policy_skills: bool = False
    external_ai: bool = False
    daily_ai_requests: int = Field(5, ge=0, le=20)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Use an IANA timezone such as Asia/Kolkata") from None
        return value

    @field_validator("roles", "locations", "preferred_companies", "excluded_companies",
                     "work_modes", "employment_types")
    @classmethod
    def bounded_strings(cls, value):
        if any(len(item) > 120 for item in value):
            raise ValueError("List entries must be at most 120 characters")
        return list(dict.fromkeys(item.strip() for item in value if item.strip()))


def get_record(db, user_id, kind, key):
    return db.get(AutomationRecord, (user_id, kind, key))


def records(db, user_id, kind, limit=100):
    return db.scalars(select(AutomationRecord).filter_by(user_id=user_id, kind=kind)
                      .order_by(AutomationRecord.updated_at.desc()).limit(limit)).all()


def load(row):
    return json.loads(row.data) if row else {}


def save(db, user_id, kind, key, value):
    row = get_record(db, user_id, kind, key)
    if not row:
        row = AutomationRecord(user_id=user_id, kind=kind, key=key)
        db.add(row)
    row.data = json.dumps(value, ensure_ascii=False)
    db.flush()
    return row


def settings_for(db, user_id):
    return Settings.model_validate(load(get_record(db, user_id, "settings", "preferences")))


def globally_paused(db=None):
    if os.getenv("AUTOMATION_PAUSED", "").lower() == "true":
        return True
    if db is None:
        return False
    control = db.get(AutomationControl, "global")
    return bool(control and control.paused)


def utc(timestamp):
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


def time_now():
    return datetime.now(timezone.utc)


def day_key(settings, now=None):
    return (now or time_now()).astimezone(ZoneInfo(settings.timezone)).date().isoformat()


def normalize_url(url):
    if len(url) > 2000 or "\\" in url or any(ord(char) < 33 for char in url):
        raise ValueError("Enter a valid HTTPS URL")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("Enter a valid HTTPS URL")
    host = parts.hostname.casefold()
    if host in {"linkedin.com", "www.linkedin.com"}:
        match = re.search(r"/jobs/view/(?:[^/]+-)?(\d+)(?:/|$)", parts.path)
        if match:
            return f"https://www.linkedin.com/jobs/view/{match[1]}/"
    return urlunsplit(("https", host, parts.path.rstrip("/") or "/", "", ""))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def claim_notice(db, user_id, settings, kind, key, title, body, **fields):
    if not settings.notifications or settings.daily_notifications == 0:
        return
    dedupe = f"automation:{user_id}:{kind}:{digest(key)}"
    if db.scalar(select(Notification.id).filter_by(dedupe_key=dedupe)):
        return
    today = day_key(settings)
    usage = load(get_record(db, user_id, "notice_budget", today)).get("count", 0)
    if usage >= settings.daily_notifications:
        return
    save(db, user_id, "notice_budget", today, {"count": usage + 1})
    db.add(Notification(user_id=user_id, kind=kind, dedupe_key=dedupe, title=title[:255], body=body, **fields))
    db.flush()


def candidate_profile(profile):
    if not profile:
        return {}
    return {
        name: json.loads(getattr(profile, name) or "[]")
        for name in ("skills", "experience", "education", "projects", "certifications")
    } | {name: getattr(profile, name) for name in ("full_name", "email", "phone", "location", "headline", "summary")}


def profile_fingerprint(profile):
    return digest(json.dumps(profile, ensure_ascii=False, sort_keys=True))


def choose_resume(db, user_id, description, role):
    choices = db.scalars(select(ResumeSource).filter_by(user_id=user_id)
                         .order_by(ResumeSource.uploaded_at.desc(), ResumeSource.id.desc()).limit(50)).all()
    def relevance(source):
        category = load(get_record(db, user_id, "resume_category", str(source.id))).get("category", "")
        return (score_job(extract_profile([source.extracted_text]), description)["score"],
                len(tokenize(source.extracted_text) & tokenize(description)), len(tokenize(category) & tokenize(role)))
    return max(choices, key=relevance, default=None)


def prioritize_verified_profile(profile, source):
    """Use source ordering as provenance while keeping reviewed master-profile facts."""
    if not source:
        return profile
    extracted = extract_profile([source.extracted_text])
    result = dict(profile)
    for field in ("skills", "experience", "education", "projects", "certifications"):
        def item_text(item):
            return str(item.get("text", "") if isinstance(item, dict) else item).strip().casefold()

        evidence = {item_text(item) for item in extracted[field]}
        result[field] = sorted(profile.get(field, []), key=lambda item: item_text(item) not in evidence)
    return result


def describe_match(db, user_id, profile, job, settings, resume_id=None, scored=None):
    description = job.description.strip()
    result = scored if scored is not None else (score_job(profile, description) if description else score_job({}, ""))
    concerns = []
    if job.company.casefold() in {item.casefold() for item in settings.excluded_companies}:
        concerns.append("Excluded company")
    if settings.locations and not job.remote and not any(item.casefold() in job.location.casefold() for item in settings.locations):
        concerns.append("Location preference needs review")
    text = f"{job.role} {description}".casefold()
    role_text = job.role.casefold()
    if settings.roles and not any(term in role_text for role in settings.roles
                                  for term in ROLE_TERMS.get(role, (role.casefold(),))):
        concerns.append("Role differs from your target roles")
    if settings.experience and settings.experience.casefold() not in text:
        concerns.append("Confirm your experience preference")
    if settings.salary and settings.salary.casefold() not in text:
        concerns.append("Confirm your salary preference")
    if settings.work_modes:
        inferred = {"remote"} if job.remote else set()
        inferred.update(mode for mode in ("hybrid", "on-site") if mode in text)
        if inferred and inferred.isdisjoint(mode.casefold() for mode in settings.work_modes):
            concerns.append("Listed work mode differs from your preferences")
    if settings.employment_types:
        types = {kind for kind in ("internship", "full-time", "part-time") if kind in text}
        if types and types.isdisjoint(kind.casefold() for kind in settings.employment_types):
            concerns.append("Listed employment type differs from your preferences")
    if re.search(r"\b(?:citizenship|security clearance|work authorization|visa sponsorship|mandatory licen[cs]e)\b", text):
        concerns.append("Review mandatory eligibility requirements")
    resume = choose_resume(db, user_id, description, job.role) if settings.select_resume and not resume_id and description else None
    projects = [item["text"] for item in profile.get("projects", []) if isinstance(item, dict)
                and item.get("text") and tokenize(item["text"]) & tokenize(description)][:5]
    return result | {
        "selected_resume_id": resume_id or (resume.id if resume else None),
        "eligible_for_preparation": bool(description and not concerns and result["score"] >= settings.minimum_score),
        "eligibility": {"status": "incomplete" if not description else "needs_review",
                        "note": "; ".join(concerns) or ("Add the job description." if not description else "Review mandatory eligibility before applying.")},
        "relevant_projects": projects,
        "recommended_action": "Review before applying" if description else "Supply the original job description",
    }


def matching_job(db, url, company, role, location="", description=""):
    variants = {url, url.rstrip("/"), url.rstrip("/") + "/"}
    existing = db.scalar(select(Job).where(Job.url.in_(variants)).limit(1))
    if existing or not company or not role:
        return existing
    from sqlalchemy import func
    matches = db.scalars(select(Job).where(
        func.lower(Job.company) == company.casefold(), func.lower(Job.role) == role.casefold(),
    ).limit(2)).all()
    if len(matches) != 1:
        return None
    match = matches[0]
    # Cross-provider matches require corroborating location and substantive text.
    if (location and location.casefold() == match.location.casefold()
            and len(description) >= 100
            and " ".join(description.casefold().split()) == " ".join(match.description.casefold().split())):
        return match
    return None
