"""Shared preparation for authenticated requests and credential-isolated workers."""

import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from ..models import Artifact, AuditLog, Job, JobApplication, Profile, ResumeSource
from ..resume import build_resume_pdf, score_job
from .automation import candidate_profile, prioritize_verified_profile


def app_row(row):
    return {
        "id": row.id, "job_id": row.job_id, "company": row.company, "role": row.role,
        "location": row.location, "job_url": row.job_url, "status": row.status,
        "match_score": row.match_score, "resume_filename": row.resume_filename,
        "answers": json.loads(row.answers or "{}"), "cover_letter": row.cover_letter,
        "created_at": row.created_at.isoformat(),
    }


def prepare_application(data, db, user, *, tailored=True, cover_enabled=True, commit=True):
    # Load storage only for the task that actually writes the private PDF.
    from .storage import storage

    profile = candidate_profile(db.scalar(select(Profile).filter_by(user_id=user.id)))
    result = score_job(profile, data.job_description)
    source = db.scalar(select(ResumeSource).filter_by(id=data.resume_id, user_id=user.id)) if data.resume_id else None
    if data.resume_id and not source:
        raise HTTPException(404, "Resume not found.")
    if data.job_id and not db.get(Job, data.job_id):
        raise HTTPException(404, "Job not found.")
    filename = f"CareerPilot_{uuid4().hex[:10]}.pdf"
    verified = prioritize_verified_profile(profile, source)
    path = build_resume_pdf(verified, data.role or "Target Role", data.company or "Company",
                            filename, data.job_description if tailored else "")
    try:
        raw = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)

    key = f"users/{user.id}/generated/{filename}"
    try:
        storage.put(key, raw)
        artifact = Artifact(user_id=user.id, kind="resume", source_resume_id=data.resume_id,
                            filename=filename, storage_key=key, content_hash=hashlib.sha256(raw).hexdigest())
        db.add(artifact)
        db.flush()
        cover = ""
        if cover_enabled:
            company = data.company or "your organization"
            role = data.role or "the role"
            skills = result["matched_skills"]
            skills_line = f"My reviewed profile includes {', '.join(skills)}. " if skills else ""
            cover = (f"Dear Hiring Team,\n\nI am applying for {role} at {company}. "
                     f"{skills_line}I would welcome the opportunity to discuss my experience with your team.\n\n"
                     f"Sincerely,\n{profile.get('full_name') or 'Your Name'}")
            db.add(Artifact(user_id=user.id, kind="cover_letter", filename="Cover letter.txt", storage_key="",
                            content_hash=hashlib.sha256(cover.encode()).hexdigest(), content=cover))
        row = JobApplication(
            user_id=user.id, job_id=data.job_id, company=data.company[:255], role=data.role[:255],
            location=data.location[:255], job_url=data.job_url, job_description=data.job_description,
            match_score=result["score"], status="Draft", resume_filename=filename, resume_hash=artifact.content_hash,
            answers=json.dumps(data.answers), cover_letter=cover,
        )
        db.add(row)
        db.flush()
        db.add(AuditLog(user_id=user.id, action="application.prepare", object_type="application", object_id=str(row.id)))
        if commit:
            db.commit()
        return {"application": app_row(row), "resume": {"id": artifact.id, "filename": filename,
                 "download_url": f"/api/artifacts/{artifact.id}/download"}, "cover_letter": cover,
                "match": result, "answers": data.answers}
    except Exception:
        db.rollback()
        try:
            storage.delete(key)
        except Exception:
            pass
        raise
