"""Preference-backed public job discovery and in-app reminders."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
import os

from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy import Column, DateTime, MetaData, String, Table, select, text
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .connectors.public_boards import CONNECTORS
from .resume import score_job

try:
    from .db import SessionLocal
    from .models import Job, JobApplication, Notification, Preference, Profile, Reminder, User
except Exception as exc:
    if __name__ == "__main__":
        raise SystemExit(f"Worker initialization failed ({type(exc).__name__}).") from None
    raise

logger = logging.getLogger(__name__)
# Stable application-specific key shared by both execution modes.
DISCOVERY_LOCK_KEY = 0x4361726565725069
DISCOVERY_TASK = "job_discovery"
scheduler_state = Table(
    "scheduler_state",
    MetaData(),
    Column("task", String(40), primary_key=True),
    Column("last_started_at", DateTime(timezone=True), nullable=False),
)


def profile_dict(profile):
    if not profile:
        return {}
    return {
        name: json.loads(getattr(profile, name) or "[]")
        for name in ("skills", "experience", "education", "projects")
    }


def as_utc(timestamp):
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


def acquire_cycle_lock(db):
    if db.get_bind().dialect.name == "postgresql":
        return db.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": DISCOVERY_LOCK_KEY}
        )
    # SQLite is supported for local development. Serialize writers before reading
    # cadence or deduplication state, including across separate local processes.
    db.execute(text("BEGIN IMMEDIATE"))
    return True


def save_job(db, item, now):
    insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    fields = {
        "company": item.company,
        "role": item.role,
        "location": item.location,
        "url": item.url,
        "description": item.description,
        "remote": item.remote,
        "updated_at": now,
    }
    statement = insert(Job).values(source=item.source, source_id=item.source_id, **fields)
    # The API can also add jobs while a worker is active.
    return db.scalar(
        statement.on_conflict_do_update(
            index_elements=[Job.source, Job.source_id], set_=fields
        ).returning(Job.id)
    )


def discover_jobs(db, user_id, search, notify, now):
    boards = search.get("boards", [])
    if not isinstance(boards, list):
        return
    try:
        minimum_score = max(0, min(100, int(search.get("min_match_score", 0))))
    except (TypeError, ValueError, OverflowError):
        minimum_score = 0
    profile = profile_dict(db.query(Profile).filter_by(user_id=user_id).first()) if notify else {}

    for board in boards:
        if not isinstance(board, dict):
            continue
        source, name = board.get("source"), board.get("board")
        if not isinstance(source, str) or source not in CONNECTORS:
            continue
        if not isinstance(name, str) or not name:
            continue
        try:
            listings = CONNECTORS[source].fetch(name)
        except Exception as exc:
            logger.warning("Provider failure source=%s type=%s", source, type(exc).__name__)
            continue
        for item in listings:
            job_id = save_job(db, item, now)
            if not notify:
                continue
            key = f"new-job:{user_id}:{job_id}"
            if db.query(Notification.id).filter_by(dedupe_key=key).first():
                continue
            score = score_job(profile, item.description).get("score", 0) if profile else 0
            if score >= minimum_score:
                db.add(Notification(
                    user_id=user_id, kind="job_match", title=f"New job: {item.role}"[:255],
                    body=f"{item.company} · {item.location} · profile overlap {score}/100",
                    job_id=job_id, dedupe_key=key,
                ))
                db.flush()


def send_reminders(db, user_id, now):
    rows = db.query(JobApplication).filter(
        JobApplication.user_id == user_id,
        JobApplication.status.in_(["Applied", "Assessment", "Interview"]),
    ).all()
    for row in rows:
        reminder = db.query(Reminder).filter_by(application_id=row.id, user_id=user_id).first()
        baseline = reminder.last_sent_at if reminder and reminder.last_sent_at else row.created_at
        if now - as_utc(baseline) < timedelta(days=7):
            continue
        key = f"application-reminder:{user_id}:{row.id}:{now.date().isoformat()}"
        if not db.query(Notification.id).filter_by(dedupe_key=key).first():
            db.add(Notification(
                user_id=user_id, kind="reminder", title=f"Follow up: {row.role}"[:255],
                body=f"Review your application with {row.company} and update its status.",
                application_id=row.id, dedupe_key=key,
            ))
        if not reminder:
            reminder = Reminder(user_id=user_id, application_id=row.id)
            db.add(reminder)
        reminder.last_sent_at = now


def run_scheduled_work(interval_minutes=None):
    with SessionLocal() as db, db.begin():
        if not acquire_cycle_lock(db):
            logger.info("Skipped scheduled work because another worker is running")
            return
        now = datetime.now(timezone.utc)
        if interval_minutes is not None:
            last_started = db.scalar(select(scheduler_state.c.last_started_at).where(
                scheduler_state.c.task == DISCOVERY_TASK
            ))
            if last_started and now - as_utc(last_started) < timedelta(minutes=interval_minutes):
                logger.info("Skipped scheduled work because the discovery interval has not elapsed")
                return

        logger.info("Started scheduled work")
        for user in db.query(User).filter_by(is_active=True).all():
            preference = db.get(Preference, user.id)
            config = json.loads(preference.config) if preference else {}
            search = config.get("job_search")
            notifications = config.get("notifications")
            notify = not isinstance(notifications, dict) or notifications.get("in_app") is not False
            if isinstance(search, dict) and search.get("enabled") is True:
                discover_jobs(db, user.id, search, notify, now)
            if notify and config.get("reminders", True) is True:
                send_reminders(db, user.id, now)

        if interval_minutes is not None:
            if last_started is None:
                db.execute(scheduler_state.insert().values(task=DISCOVERY_TASK, last_started_at=now))
            else:
                db.execute(scheduler_state.update().where(
                    scheduler_state.c.task == DISCOVERY_TASK
                ).values(last_started_at=now))
    logger.info("Finished scheduled work")


def run_worker_cycle(interval_minutes):
    try:
        run_scheduled_work(interval_minutes)
    except Exception as exc:
        logger.error("Scheduled work failed (%s)", type(exc).__name__)
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Check for due work and exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        interval = max(30, int(os.getenv("DISCOVERY_INTERVAL_MINUTES", "360")))
    except ValueError:
        logger.error("DISCOVERY_INTERVAL_MINUTES must be an integer")
        return 1

    if args.once:
        return run_worker_cycle(interval)

    scheduler = BlockingScheduler(timezone=os.getenv("SCHEDULER_TIMEZONE", "UTC"))
    scheduler.add_job(
        run_worker_cycle, "interval", args=[interval], minutes=interval,
        max_instances=1, coalesce=True,
    )
    run_worker_cycle(interval)
    scheduler.start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
