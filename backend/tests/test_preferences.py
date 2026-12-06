from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db import Base, get_db
from app.main import app

ORIGIN = "http://localhost:3000"


@pytest.fixture(params=["sqlite", "postgresql"])
def preferences_app(request, monkeypatch, tmp_path):
    schema = None
    if request.param == "postgresql":
        database_url = os.getenv("TEST_PREFERENCES_POSTGRES_URL")
        if not database_url:
            pytest.skip("Set TEST_PREFERENCES_POSTGRES_URL for disposable loopback PostgreSQL")
        url = make_url(database_url)
        assert url.drivername == "postgresql+psycopg" and url.host in {"127.0.0.1", "::1"} and not url.query
        engine = create_engine(url)
        schema = f"preferences_test_{uuid4().hex}"
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        binding = engine.execution_options(schema_translate_map={None: schema})
    else:
        engine = create_engine(f"sqlite:///{tmp_path / 'preferences.sqlite'}")
        binding = engine
    try:
        Base.metadata.create_all(binding)
        sessions = sessionmaker(bind=binding, autoflush=False)
        def dependency():
            with sessions() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_db, dependency)
        monkeypatch.setenv("COOKIE_SECURE", "false")
        yield engine
    finally:
        if schema:
            with engine.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()


def test_concurrent_first_preferences_save_preserves_both_patches(preferences_app):
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as owner:
        registration = owner.post("/api/auth/register", json={
            "email":"prefs-owner@example.com", "password":"synthetic-password-123",
        })
        assert registration.status_code == 200
        gate = Barrier(2)
        def rendezvous(conn, cursor, statement, parameters, context, executemany):
            if statement.startswith("INSERT INTO") and "preferences " in statement:
                gate.wait(timeout=10)
        event.listen(preferences_app, "before_cursor_execute", rendezvous)
        def save(patch):
            with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}, cookies=owner.cookies) as client:
                return client.put("/api/preferences", json=patch)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                a = pool.submit(save, {"job_search": {"boards": [{"source":"lever","board":"example"}]}})
                b = pool.submit(save, {"job_search": {"enabled": True}, "notifications": {"email": True}})
                assert a.result(timeout=15).status_code == b.result(timeout=15).status_code == 200
        finally:
            event.remove(preferences_app, "before_cursor_execute", rendezvous)

        for _ in range(3):
            assert owner.put("/api/preferences", json={"notifications":{"in_app":False}}).status_code == 200
        assert owner.get("/api/preferences").json() == {
            "job_search":{"boards":[{"source":"lever","board":"example"}],"enabled":True},
            "notifications":{"email":True,"in_app":False}, "reminders":True,
        }
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
            assert other.post("/api/auth/register", json={
                "email":"prefs-other@example.com", "password":"synthetic-password-123",
            }).status_code == 200
            assert other.get("/api/preferences").json()["job_search"] == {"boards": [], "enabled": False}
