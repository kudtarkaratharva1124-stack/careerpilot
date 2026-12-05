"""Explicitly import the former shared SQLite MVP data into one named account.

Set LEGACY_OWNER_EMAIL and, when importing into a different target database,
LEGACY_DATABASE_URL. Source files are copied only from the old backend/uploads
and backend/generated directories visible to this process.
"""
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from .db import SessionLocal
from .models import User, Profile, ResumeSource, JobApplication, Artifact, LegacyImport, AuditLog
from .schemas import validate_job_url
from .services.storage import storage
from .main import profile_dict

LEGACY_TABLES = {
    "profile": ("legacy_profile_unassigned", "profile"),
    "resumes": ("legacy_resume_sources_unassigned", "resume_sources"),
    "applications": ("legacy_applications_unassigned", "applications"),
}

def parse_datetime(value):
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))

def was_imported(db, user_id, kind, source_id):
    return db.query(LegacyImport).filter_by(user_id=user_id, source_type=kind, source_id=source_id).first() is not None

def _legacy_source(target_db):
    legacy_url = os.getenv("LEGACY_DATABASE_URL")
    if not legacy_url:
        tables = set(inspect(target_db.bind).get_table_names())
        selected = {kind: new for kind, (new, _old) in LEGACY_TABLES.items() if new in tables}
        if not selected:
            raise RuntimeError("No legacy tables found. Set LEGACY_DATABASE_URL to the original MVP SQLite database.")
        return target_db, None, selected
    if legacy_url.startswith("postgres://"):
        legacy_url = legacy_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif legacy_url.startswith("postgresql://"):
        legacy_url = legacy_url.replace("postgresql://", "postgresql+psycopg://", 1)
    source_engine = create_engine(legacy_url, pool_pre_ping=True)
    source_db = sessionmaker(bind=source_engine, autoflush=False, autocommit=False)()
    tables = set(inspect(source_engine).get_table_names())
    selected = {}
    for kind, (upgraded, original) in LEGACY_TABLES.items():
        if upgraded in tables: selected[kind] = upgraded
        elif original in tables: selected[kind] = original
    if not selected:
        source_db.close(); source_engine.dispose()
        raise RuntimeError("The configured legacy database has no expected profile, resume or application tables.")
    return source_db, source_engine, selected

def import_for_email(email: str):
    db = SessionLocal()
    source_db = source_engine = None
    stored_keys = []
    try:
        user = db.query(User).filter_by(email=email.strip().lower()).first()
        if not user:
            raise RuntimeError("Destination account does not exist. Create it first.")
        source_db, source_engine, tables = _legacy_source(db)
        profile = db.query(Profile).filter_by(user_id=user.id).first()
        if not profile:
            profile = Profile(user_id=user.id, email=user.email); db.add(profile); db.flush()
        counts = {"profile_rows": 0, "resume_rows": 0, "application_rows": 0}
        table = tables.get("profile")
        if table:
            legacy = source_db.execute(text(f"SELECT * FROM {table} ORDER BY id LIMIT 1")).mappings().first()
            if legacy and not was_imported(db, user.id, "profile", int(legacy["id"])):
                current = profile_dict(profile)
                for key in ("full_name", "email", "phone", "location", "headline", "summary"):
                    if not current.get(key) and legacy.get(key): setattr(profile, key, legacy[key])
                for key in ("skills", "experience", "education", "projects", "certifications"):
                    existing = json.loads(getattr(profile, key) or "[]")
                    old = json.loads(legacy.get(key) or "[]")
                    setattr(profile, key, json.dumps(existing + [item for item in old if item not in existing], ensure_ascii=False))
                db.add(LegacyImport(user_id=user.id, source_type="profile", source_id=int(legacy["id"])))
                counts["profile_rows"] = 1
        table = tables.get("resumes")
        if table:
            for legacy in source_db.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings():
                source_id = int(legacy["id"])
                if was_imported(db, user.id, "resume", source_id): continue
                old_path = Path(legacy["stored_path"] or "")
                upload_root = (Path(__file__).resolve().parent.parent / "uploads").resolve()
                if not old_path.is_absolute(): old_path = Path(__file__).resolve().parent.parent / old_path
                old_path = old_path.resolve()
                key = ""
                if upload_root in old_path.parents and old_path.is_file():
                    key = f"users/{user.id}/sources/legacy-{source_id}-{old_path.name}"
                    storage.put(key, old_path.read_bytes()); stored_keys.append(key)
                filename = str(legacy["filename"] or old_path.name or "Legacy resume")[:255]
                db.add(ResumeSource(user_id=user.id, filename=filename, stored_path=key,
                                    extracted_text=legacy["extracted_text"] or "", uploaded_at=parse_datetime(legacy["uploaded_at"])))
                db.add(LegacyImport(user_id=user.id, source_type="resume", source_id=source_id))
                counts["resume_rows"] += 1
        table = tables.get("applications")
        if table:
            for legacy in source_db.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings():
                source_id = int(legacy["id"])
                if was_imported(db, user.id, "application", source_id): continue
                resume_name = legacy.get("resume_filename") or ""; resume_hash = ""
                old_url = legacy.get("job_url") or ""
                try: old_url = validate_job_url(old_url)
                except ValueError: old_url = ""
                generated = (Path(__file__).resolve().parent.parent / "generated" / Path(resume_name).name) if resume_name else None
                if generated and generated.is_file():
                    payload = generated.read_bytes(); resume_hash = hashlib.sha256(payload).hexdigest()
                    key = f"users/{user.id}/generated/legacy-{source_id}-{generated.name}"
                    storage.put(key, payload); stored_keys.append(key)
                    db.add(Artifact(user_id=user.id, kind="resume", filename=generated.name, storage_key=key, content_hash=resume_hash))
                db.add(JobApplication(user_id=user.id, company=legacy.get("company") or "", role=legacy.get("role") or "",
                                      location=legacy.get("location") or "", job_url=old_url,
                                      job_description=legacy.get("job_description") or "", match_score=legacy.get("match_score") or 0,
                                      status=legacy.get("status") or "Saved", resume_filename=resume_name, resume_hash=resume_hash,
                                      created_at=parse_datetime(legacy.get("created_at"))))
                db.add(LegacyImport(user_id=user.id, source_type="application", source_id=source_id))
                counts["application_rows"] += 1
        db.add(AuditLog(user_id=user.id, action="legacy.import", object_type="legacy_data", details=json.dumps(counts)))
        db.commit()
        return counts
    except Exception:
        db.rollback()
        for key in stored_keys:
            try: storage.delete(key)
            except Exception: pass
        raise
    finally:
        if source_engine:
            source_db.close(); source_engine.dispose()
        db.close()

if __name__ == "__main__":
    target = os.getenv("LEGACY_OWNER_EMAIL")
    if not target:
        raise SystemExit("Set LEGACY_OWNER_EMAIL to the account that owns the prior MVP data.")
    print(json.dumps(import_for_email(target), indent=2))
