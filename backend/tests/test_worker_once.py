from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import worker
from app.connectors.base import JobListing
from app.db import Base
from app.models import Job, JobApplication, Notification, Preference, Profile, User


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'worker.sqlite'}")
    Base.metadata.create_all(engine)
    worker.scheduler_state.create(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setenv("DISCOVERY_INTERVAL_MINUTES", "30")
    yield factory
    engine.dispose()


def test_once_continues_after_connector_failure_and_respects_preferences(
    sessions, monkeypatch, caplog
):
    calls = []

    class FailedBoard:
        def fetch(self, board):
            raise RuntimeError("private-board-slug and credentials")

    class WorkingBoard:
        def fetch(self, board):
            calls.append(board)
            listing = JobListing(
                "lever", "1", "Example", "Engineer", "Remote",
                "https://jobs.example/1", "Python engineer",
            )
            return [listing, listing]

    monkeypatch.setitem(worker.CONNECTORS, "greenhouse", FailedBoard())
    monkeypatch.setitem(worker.CONNECTORS, "lever", WorkingBoard())
    search = {
        "enabled": True,
        "boards": [
            {"source": "greenhouse", "board": "private-board-slug"},
            {"source": "lever", "board": "example"},
        ],
        "min_match_score": 1,
    }
    with sessions.begin() as db:
        for user_id in range(1, 6):
            db.add(User(
                id=user_id, email=f"user{user_id}@example.com",
                password_hash="unused", is_active=user_id != 5,
            ))
            db.add(Profile(user_id=user_id, skills='["Python"]' if user_id != 2 else "[]"))
            db.add(Preference(user_id=user_id, config=json.dumps({
                "job_search": {**search, "enabled": user_id != 4},
                "notifications": {"in_app": user_id != 3},
                "reminders": user_id != 4,
            })))
            db.add(JobApplication(
                user_id=user_id, status="Applied",
                created_at=datetime.now(timezone.utc) - timedelta(days=9),
            ))

    assert worker.main(["--once"]) == 0
    assert worker.main(["--once"]) == 0
    assert calls == ["example"] * 3

    with sessions.begin() as db:
        db.execute(worker.scheduler_state.update().values(
            last_started_at=datetime.now(timezone.utc) - timedelta(minutes=31)
        ))
    assert worker.main(["--once"]) == 0
    assert calls == ["example"] * 6

    with sessions() as db:
        assert len(db.scalars(select(Job)).all()) == 1
        assert set(db.execute(select(Notification.user_id, Notification.kind))) == {
            (1, "job_match"), (1, "reminder"), (2, "reminder"),
        }
        assert len(db.scalars(select(Notification)).all()) == 3
    assert "Provider failure source=greenhouse type=RuntimeError" in caplog.text
    assert "private-board-slug" not in caplog.text
    assert "user1@example.com" not in caplog.text


def test_once_rolls_back_on_database_failure_and_can_retry(sessions, monkeypatch, caplog):
    with sessions.begin() as db:
        db.add(User(id=1, email="private@example.com", password_hash="unused"))

    original = worker.send_reminders

    def fail_after_write(db, user_id, now):
        db.add(Notification(
            user_id=user_id, kind="reminder", title="private message",
            dedupe_key="test-rollback",
        ))
        db.flush()
        raise RuntimeError("private database detail")

    monkeypatch.setattr(worker, "send_reminders", fail_after_write)
    assert worker.main(["--once"]) == 1
    with sessions() as db:
        assert db.scalar(select(Notification)) is None
        assert db.scalar(select(worker.scheduler_state.c.task)) is None
    assert "Scheduled work failed (RuntimeError)" in caplog.text
    assert "private" not in caplog.text

    monkeypatch.setattr(worker, "send_reminders", original)
    assert worker.main(["--once"]) == 0
    with sessions() as db:
        assert db.scalar(select(worker.scheduler_state.c.task)) == worker.DISCOVERY_TASK


def test_once_when_cycle_lock_is_unavailable(sessions, monkeypatch, caplog):
    monkeypatch.setattr(worker, "acquire_cycle_lock", lambda db: False)
    with caplog.at_level("INFO"):
        assert worker.main(["--once"]) == 0
    assert "another worker is running" in caplog.text
    with sessions() as db:
        assert db.scalar(select(worker.scheduler_state.c.task)) is None


def test_overlapping_invocations_only_run_one_cycle(sessions, monkeypatch, caplog):
    first_has_lock = Event()
    second_requested_lock = Event()
    original = worker.acquire_cycle_lock

    def observe_lock(db):
        if first_has_lock.is_set():
            second_requested_lock.set()
            return original(db)
        acquired = original(db)
        first_has_lock.set()
        assert second_requested_lock.wait(timeout=5)
        return acquired

    monkeypatch.setattr(worker, "acquire_cycle_lock", observe_lock)
    with caplog.at_level("INFO"), ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(worker.main, ["--once"])
        assert first_has_lock.wait(timeout=5)
        second = pool.submit(worker.main, ["--once"])
        assert first.result(timeout=10) == second.result(timeout=10) == 0
    assert caplog.messages.count("Started scheduled work") == 1
    with sessions() as db:
        assert db.scalars(select(worker.scheduler_state.c.task)).all() == [worker.DISCOVERY_TASK]


def test_daemon_keeps_apscheduler_mode(monkeypatch):
    calls = []

    class Scheduler:
        def __init__(self, timezone):
            calls.append(("timezone", timezone))

        def add_job(self, job, trigger, **kwargs):
            assert job is worker.run_worker_cycle
            calls.append((trigger, kwargs))

        def start(self):
            calls.append("started")

    monkeypatch.setattr(worker, "BlockingScheduler", Scheduler)
    monkeypatch.setattr(worker, "run_worker_cycle", lambda interval: calls.append(interval))
    monkeypatch.setenv("DISCOVERY_INTERVAL_MINUTES", "60")
    monkeypatch.setenv("SCHEDULER_TIMEZONE", "UTC")
    assert worker.main([]) == 0
    assert calls == [
        ("timezone", "UTC"),
        ("interval", {"args": [60], "minutes": 30, "max_instances": 1, "coalesce": True}),
        60,
        "started",
    ]


def test_module_once_against_a_migrated_database(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{tmp_path / 'one-shot.sqlite'}",
        "DISCOVERY_INTERVAL_MINUTES": "360",
    }

    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", *args], cwd=backend, env=env,
            capture_output=True, text=True, timeout=30, check=True,
        )

    run("alembic", "upgrade", "head")
    assert "Finished scheduled work" in run("app.worker", "--once").stderr
    assert "discovery interval has not elapsed" in run("app.worker", "--once").stderr
