"""Durable independent task execution for the one-shot and APScheduler workers."""

from contextlib import contextmanager
from datetime import datetime, timedelta
import logging
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

from sqlalchemy import create_engine, or_, select, text
from sqlalchemy.pool import NullPool

from ..models import Job, JobApplication, Profile, User
from ..schemas import PrepareRequest
from .automation import (candidate_profile, claim_notice, day_key, describe_match, digest, get_record,
                         globally_paused, load, profile_fingerprint, records, save, settings_for, time_now)
from .mail import send_summary, sync_mail
from .oauth import ProviderError
from .social import publish_due, schedule_default

logger = logging.getLogger(__name__)
TASK_LOCK = 0x4361726565725070


@contextmanager
def scheduler_sessions(factory):
    bind = factory.kw["bind"]
    if bind.dialect.name == "postgresql":
        if "-pooler." in (bind.url.host or ""):
            raise RuntimeError("A direct PostgreSQL connection is required for the worker")
        engine = create_engine(bind.url, poolclass=NullPool, hide_parameters=True)
        try:
            with engine.connect() as conn:
                acquired = conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": TASK_LOCK})
                conn.commit()
                yield (lambda: factory(bind=conn)) if acquired else None
        finally:
            engine.dispose()
        return

    # SQLite is for local development. The OS releases this lock on process exit.
    import fcntl
    path = bind.url.database
    if not path or path == ":memory:":
        yield factory
        return
    with Path(path + ".automation.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
        else:
            yield factory


def prepare_due(db, user, settings):
    if globally_paused(db) or not settings.auto_prepare or not settings.daily_preparations:
        return
    from .applications import prepare_application
    from .resume_workspace import candidate
    from .resumes import conflicts, discover_skills, match_resume, preferences as resume_preferences

    today = day_key(settings)
    used = load(get_record(db, user.id, "prep_budget", today)).get("count", 0)
    if used >= settings.daily_preparations:
        return
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    profile = candidate_profile(db.scalar(select(Profile).filter_by(user_id=user.id)))
    review = load(get_record(db, user.id, "profile_review", "latest"))
    if not profile or review.get("fingerprint") != profile_fingerprint(profile):
        claim_notice(db, user.id, settings, "profile_review", "application-preparation",
                     "Review your profile before automated drafts",
                     "Save your reviewed profile after uploading resumes so new drafts use confirmed facts.")
        return
    resume, documents, projects, _ = candidate(db, user.id)
    prefs = resume_preferences(db, user.id)
    if not prefs.auto_tailor:
        return
    if conflicts(resume):
        claim_notice(db, user.id, settings, "resume_conflict", "application-preparation",
                     "Review competing resume facts", "Resolve the source conflicts in Tailored Resumes before scheduling drafts.")
        return
    skills = discover_skills(db, user.id, resume, documents, projects)
    candidates = []
    for row in records(db, user.id, "private_job", 25):
        data = load(row)
        candidates.append((row.key, SimpleNamespace(id=data.get("public_job_id"), remote=False, **data)))
    for row in records(db, user.id, "job_candidate", 25):
        job = db.get(Job, int(row.key))
        if job:
            candidates.append((row.key, job))
    preferred = {company.casefold() for company in settings.preferred_companies}
    candidates.sort(key=lambda candidate: candidate[1].company.casefold() not in preferred)
    for key, job in candidates:
        if not job.company or not job.role or not job.description or not job.url:
            continue
        fingerprint = digest(job.url.rstrip("/"))
        if get_record(db, user.id, "prepared_job", fingerprint):
            continue
        if settings.prevent_duplicate_applications and db.scalar(select(JobApplication.id).where(
            JobApplication.user_id == user.id,
            or_(JobApplication.job_url.in_({job.url, job.url.rstrip("/"), job.url.rstrip("/") + "/"}),
                JobApplication.job_id == job.id if job.id else False),
        ).limit(1)):
            continue
        scored = match_resume(resume, skills, job.description, prefs)
        match = describe_match(db, user.id, profile, job, settings, scored=scored)
        if not match["eligible_for_preparation"]:
            continue
        answers = {}
        if match["matched_skills"]:
            answers["Relevant technical skills"] = ", ".join(match["matched_skills"])
        if match["relevant_projects"]:
            answers["Relevant project experience"] = "\n".join(match["relevant_projects"])
        result = prepare_application(PrepareRequest(
            job_id=job.id, role=job.role[:255], company=job.company[:255],
            location=job.location[:255], job_url=job.url[:1000], job_description=job.description[:100000],
            resume_id=match["selected_resume_id"], answers=answers,
        ), db, user, tailored=settings.tailor_resume, cover_enabled=settings.cover_letter, commit=False,
                                      allow_ai=isinstance(job, Job))
        application_id = result["application"]["id"]
        db.get(JobApplication, application_id).match_score = match["score"]
        save(db, user.id, "prepared_job", fingerprint, {"application_id": application_id})
        save(db, user.id, "prep_budget", today, {"count": used + 1})
        claim_notice(db, user.id, settings, "application_ready", key, "Application draft ready",
                     f"Review the application for {job.role} at {job.company}.", application_id=application_id)
        # Bound uploads to one per account per tick.
        return


def networking_due(db, user, settings):
    now = time_now()
    for row in records(db, user.id, "contact"):
        contact = load(row)
        due = contact.get("remind_at")
        if due and datetime.fromisoformat(due) <= now:
            claim_notice(db, user.id, settings, "networking", f"{row.key}:{due}", "Networking reminder",
                         f"Review your follow-up with {contact['name']}.")


def linkedin_drafts(db, user, settings):
    profile = candidate_profile(db.scalar(select(Profile).filter_by(user_id=user.id)))
    schedule_default(db, user.id, settings, profile)


TASKS = (
    ("gmail", lambda db, user, cfg: sync_mail(db, user.id, cfg)),
    ("applications", prepare_due),
    ("linkedin_drafts", linkedin_drafts),
    ("linkedin_publish", lambda db, user, cfg: publish_due(db, user.id, cfg)),
    ("gmail_summary", send_summary),
    ("networking", networking_due),
)


def applicable(user_settings, name, db, user_id):
    from ..models import Integration
    from .oauth import configured
    if name in {"gmail", "gmail_summary"}:
        enabled = user_settings.gmail_monitoring if name == "gmail" else user_settings.email_summary
        return enabled and configured("google") and db.get(Integration, (user_id, "google")) is not None
    if name == "linkedin_publish":
        return user_settings.linkedin_enabled and configured("linkedin") and db.get(Integration, (user_id, "linkedin")) is not None
    if name == "linkedin_drafts":
        return user_settings.linkedin_enabled
    if name == "applications":
        return user_settings.auto_prepare
    return bool(records(db, user_id, "contact", 1))


def process_tasks(factory, budget_seconds=900):
    if globally_paused():
        return
    deadline = monotonic() + budget_seconds
    with scheduler_sessions(factory) as sessions:
        if sessions is None:
            return
        # Start with accounts least recently checked to avoid starving accounts
        # when a run reaches its time budget.
        from ..models import AutomationRecord
        with sessions() as db:
            if globally_paused(db):
                return
            touched = select(AutomationRecord).filter_by(kind="task_tick", key="latest").subquery()
            user_ids = db.scalars(select(User.id).outerjoin(touched, User.id == touched.c.user_id)
                                  .where(User.is_active.is_(True))
                                  .order_by(touched.c.updated_at.asc().nulls_first(), User.id)).all()
        for user_id in user_ids:
            if monotonic() >= deadline:
                return
            for name, task in TASKS:
                if monotonic() >= deadline:
                    return
                with sessions() as db:
                    if globally_paused(db):
                        return
                    user = db.get(User, user_id)
                    if not user or not user.is_active:
                        break
                    settings = settings_for(db, user_id)
                    if not settings.enabled:
                        break
                    if not applicable(settings, name, db, user_id):
                        continue
                    now = time_now()
                    last = load(get_record(db, user_id, "task_state", name))
                    if last.get("next_run") and datetime.fromisoformat(last["next_run"]) > now:
                        continue
                    try:
                        db.execute(select(User.id).where(User.id == user_id).with_for_update()).scalar_one()
                        task(db, user, settings)
                        status = "success"
                    except Exception as exc:
                        db.rollback()
                        status = "failed"
                        logger.warning("Automation task failed task=%s type=%s", name, type(exc).__name__)
                        reason = str(exc) if isinstance(exc, ProviderError) else "Review integration configuration and worker logs."
                        claim_notice(db, user_id, settings, "integration_error",
                                     f"{name}:{day_key(settings)}", f"{name.replace('_', ' ').title()} needs attention", reason)
                    value = {"task": name, "status": status, "last_run": now.isoformat(),
                             "last_success": now.isoformat() if status == "success" else last.get("last_success"),
                             "next_run": (now + timedelta(minutes=29)).isoformat()}
                    save(db, user_id, "task_state", name, value)
                    save(db, user_id, "task_history", digest(f"{name}:{now.isoformat()}"), value)
                    stale = records(db, user_id, "task_history", 101)
                    if len(stale) > 100:
                        db.delete(stale[-1])
                    db.commit()
            with sessions() as db:
                save(db, user_id, "task_tick", "latest", {"at": time_now().isoformat()})
                db.commit()
