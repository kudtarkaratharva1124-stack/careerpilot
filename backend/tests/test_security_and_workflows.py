import os, sys, tempfile, hashlib, json
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["SESSION_SECRET"]="test-secret-with-at-least-thirty-two-bytes-long"
os.environ["COOKIE_SECURE"]="false"
os.environ["CORS_ORIGINS"]="http://localhost:3000"
os.environ["DATABASE_URL"]="sqlite:///:memory:"
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.db import Base, get_db
from app.main import app
from app.models import JobApplication, Approval, Job, Artifact, User
from app.connectors.public_boards import CONNECTORS
from app.connectors.base import JobListing
from app.connectors.public_boards import GreenhouseConnector, LeverConnector, AshbyConnector
from app.resume import score_job, build_resume_pdf

engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
TestingSession=sessionmaker(bind=engine,autoflush=False,autocommit=False)
Base.metadata.create_all(engine)
def override_db():
    db=TestingSession()
    try: yield db
    finally: db.close()
app.dependency_overrides[get_db]=override_db
client=TestClient(app,headers={"Origin":"http://localhost:3000"})
def account(email):
    r=client.post("/api/auth/register",json={"email":email,"password":"long-test-password-123"}); assert r.status_code==200

def test_authentication_and_user_isolation():
    assert client.get("/api/profile").status_code==401
    assert client.post("/api/auth/register",json={"email":"csrf@example.com","password":"long-test-password-123"},headers={"Origin":""}).status_code==403
    account("a@example.com"); client.put("/api/profile",json={"full_name":"A","skills":["Python"]})
    old_cookie=client.cookies.get("careerpilot_session")
    client.post("/api/auth/logout"); client.cookies.set("careerpilot_session",old_cookie)
    assert client.get("/api/auth/me").status_code==401
    client.cookies.delete("careerpilot_session"); account("b@example.com")
    assert client.get("/api/profile").json()["full_name"]==""
    assert client.get("/api/applications").json()==[]

def test_connector_shapes_and_matching():
    for cls in (GreenhouseConnector,LeverConnector,AshbyConnector):
        connector=cls(); connector.request=lambda url: ({"jobs":[{"id":"1","title":"Engineer","location":{"name":"Remote"},"absolute_url":"https://jobs.example/1","content":"Python"}]} if cls is GreenhouseConnector else ([{"id":"1","text":"Engineer","categories":{"location":"Remote"},"hostedUrl":"https://jobs.example/1","descriptionPlain":"Python"}] if cls is LeverConnector else {"jobs":[{"id":"1","title":"Engineer","location":"Remote","jobUrl":"https://jobs.example/1","descriptionPlain":"Python"}] }))
        assert connector.fetch("example")[0].role=="Engineer"
        try: connector.validate_job_url("javascript:alert(1)")
        except ValueError: pass
        else: raise AssertionError("unsafe provider URL was accepted")
    result=score_job({"skills":["Python"],"experience":[],"education":[],"projects":[]},"Python SQL engineer")
    assert "Python" in result["matched_skills"] and "SQL" in result["missing_skills"]
    assert sum(result["score_breakdown"].values())<=100


def test_discovery_deduplicates_source_identifiers(monkeypatch):
    class FakeConnector:
        def fetch(self, board):
            return [JobListing("greenhouse","same-id","Example","Engineer","Remote","https://jobs.example/1","Python"),JobListing("greenhouse","same-id","Example","Engineer","Remote","https://jobs.example/1","Python")]
    monkeypatch.setitem(CONNECTORS,"greenhouse",FakeConnector())
    account("jobs@example.com")
    result=client.post("/api/jobs/discover",json={"boards":[{"source":"greenhouse","board":"example"}]})
    assert result.status_code==200 and result.json()["new_jobs"]==1
    assert client.get("/api/jobs").json()[0]["role"]=="Engineer"

def test_approval_invalidated_and_duplicate_submission_prevented(monkeypatch):
    account("workflow@example.com")
    draft=client.post("/api/applications",json={"company":"C","role":"R","job_url":"https://example.com","job_description":"Python","answers":{"why":"because"}}).json()
    assert client.post(f"/api/applications/{draft['id']}/approve",json={"confirm":True}).status_code==409
    import app.main as main
    resume_bytes=b"exact reviewed resume bytes"
    resume_hash=hashlib.sha256(resume_bytes).hexdigest()
    monkeypatch.setattr(main.storage,"get",lambda _key:resume_bytes)
    db=TestingSession(); row=db.query(JobApplication).filter_by(id=draft["id"]).first(); row.resume_filename="reviewed.pdf"; row.resume_hash=resume_hash; db.add(Artifact(user_id=row.user_id,kind="resume",filename="reviewed.pdf",storage_key="test",content_hash=resume_hash)); db.commit(); db.close()
    approved=client.post(f"/api/applications/{draft['id']}/approve",json={"confirm":True}); assert approved.status_code==200
    client.put(f"/api/applications/{draft['id']}/content",json={"company":"C","role":"R","job_url":"https://example.com","job_description":"Updated Python role","answers":{"why":"updated"}})
    invalidated=client.post(f"/api/applications/{draft['id']}/submit",json={"idempotency_key":"unique-key-123","mechanism":"manual"}); assert invalidated.status_code==409
    assert client.post(f"/api/applications/{draft['id']}/approve",json={"confirm":True}).status_code==200
    handoff=client.post(f"/api/applications/{draft['id']}/submit",json={"idempotency_key":"unique-key-456","mechanism":"manual"}); assert handoff.status_code==200
    again=client.post(f"/api/applications/{draft['id']}/submit",json={"idempotency_key":"unique-key-789","mechanism":"manual"}); assert again.json()["id"]==handoff.json()["id"]

def test_resume_pdf_uses_profile_content(tmp_path,monkeypatch):
    import app.resume as resume
    monkeypatch.setattr(resume,"GENERATED_DIR",tmp_path)
    path=build_resume_pdf({"full_name":"A User","skills":["Python"],"experience":[{"text":"Built Python tools"}]},"Engineer","Example","out.pdf","Python")
    assert path.exists() and path.stat().st_size>100

def test_generated_resume_is_owner_scoped(monkeypatch):
    import app.main as main
    stored={}
    monkeypatch.setattr(main.storage,"put",lambda key,data:stored.__setitem__(key,data))
    monkeypatch.setattr(main.storage,"get",lambda key:stored[key])
    account("resume-owner@example.com")
    result=client.post("/api/resumes/generate",json={"job_description":"Python engineer","role":"Engineer","company":"Example"})
    assert result.status_code==200
    artifact=result.json()
    download=client.get(artifact["download_url"])
    assert download.status_code==200 and download.headers["cache-control"]=="private, no-store"
    key=next(iter(stored));stored[key]=b"tampered resume bytes"
    assert client.get(artifact["download_url"]).status_code==409
    client.post("/api/auth/logout"); account("resume-other@example.com")
    assert client.get(artifact["download_url"]).status_code==404

def test_scheduled_application_reminder_is_deduplicated(monkeypatch):
    from datetime import datetime, timezone, timedelta
    import app.worker as worker
    monkeypatch.setattr(worker,"SessionLocal",TestingSession)
    account("reminder@example.com")
    db=TestingSession()
    user=db.query(User).filter_by(email="reminder@example.com").one()
    db.add(JobApplication(user_id=user.id,company="Example",role="Engineer",status="Applied",created_at=datetime.now(timezone.utc)-timedelta(days=9)))
    db.commit();db.close()
    worker.run_scheduled_work();worker.run_scheduled_work()
    notices=client.get("/api/notifications")
    assert notices.status_code==200
    assert len([n for n in notices.json() if n["kind"]=="reminder"])==1


def test_job_urls_reject_script_schemes():
    response=client.post("/api/applications",json={"company":"Bad","role":"Unsafe","job_url":"javascript:alert(1)","job_description":"test"})
    assert response.status_code==422

def test_bad_resume_upload_does_not_store_or_leave_temporary_file(tmp_path,monkeypatch):
    import app.main as main
    stored=[]
    monkeypatch.setattr(main.storage,"put",lambda *args:stored.append(args))
    monkeypatch.setenv("TMPDIR",str(tmp_path))
    account("upload@example.com")
    response=client.post("/api/resumes/upload",files=[("files",("broken.pdf",b"not a PDF","application/pdf"))])
    assert response.status_code==400
    assert stored==[] and list(tmp_path.iterdir())==[]

def test_explicit_legacy_sqlite_import_is_scoped_and_idempotent(tmp_path,monkeypatch):
    import sqlite3
    import app.import_legacy as importer
    monkeypatch.setattr(importer,"SessionLocal",TestingSession)
    legacy_path=tmp_path/"legacy.db"
    source=sqlite3.connect(legacy_path)
    source.executescript("""
      CREATE TABLE profile (id INTEGER PRIMARY KEY, full_name TEXT, email TEXT, phone TEXT, location TEXT, headline TEXT, summary TEXT, skills TEXT, experience TEXT, education TEXT, projects TEXT, certifications TEXT, updated_at DATETIME);
      INSERT INTO profile VALUES (1,'Legacy Person','legacy@example.com','','','','','[\"Python\"]','[]','[]','[]','[]',CURRENT_TIMESTAMP);
      CREATE TABLE resume_sources (id INTEGER PRIMARY KEY, filename TEXT, stored_path TEXT, extracted_text TEXT, uploaded_at DATETIME);
      INSERT INTO resume_sources VALUES (1,'legacy.pdf','/not/available/legacy.pdf','preserved extraction',CURRENT_TIMESTAMP);
      CREATE TABLE applications (id INTEGER PRIMARY KEY, company TEXT, role TEXT, location TEXT, job_url TEXT, job_description TEXT, match_score INTEGER, status TEXT, resume_filename TEXT, created_at DATETIME);
      INSERT INTO applications VALUES (1,'Old Co','Engineer','','javascript:alert(1)','Python role',50,'Applied','',CURRENT_TIMESTAMP);
    """)
    source.commit();source.close()
    monkeypatch.setenv("LEGACY_DATABASE_URL",f"sqlite:///{legacy_path}")
    account("legacy-owner@example.com")
    assert importer.import_for_email("legacy-owner@example.com")=={"profile_rows":1,"resume_rows":1,"application_rows":1}
    assert importer.import_for_email("legacy-owner@example.com")=={"profile_rows":0,"resume_rows":0,"application_rows":0}
    detail=client.get("/api/profile").json()
    assert detail["full_name"]=="Legacy Person" and "Python" in detail["skills"]
    apps=client.get("/api/applications").json()
    assert len(apps)==1 and apps[0]["job_url"]==""

def test_login_failures_are_throttled_per_email():
    account("throttle@example.com")
    for attempt in range(7):
        response=client.post("/api/auth/login",json={"email":"throttle@example.com","password":"incorrect-password"})
        assert response.status_code==401, attempt
    eighth=client.post("/api/auth/login",json={"email":"throttle@example.com","password":"incorrect-password"})
    assert eighth.status_code==429
    blocked=client.post("/api/auth/login",json={"email":"throttle@example.com","password":"long-test-password-123"})
    assert blocked.status_code==429
    account("other-login@example.com")
    assert client.post("/api/auth/login",json={"email":"other-login@example.com","password":"long-test-password-123"}).status_code==200

def test_worker_notifies_each_account_for_shared_public_job(monkeypatch):
    import app.worker as worker
    monkeypatch.setattr(worker,"SessionLocal",TestingSession)
    class Connector:
        def fetch(self, board):
            return [JobListing("greenhouse","shared-job","Example","Engineer","Remote","https://jobs.example/shared","Python engineer")]
    monkeypatch.setitem(worker.CONNECTORS,"greenhouse",Connector())
    account("first-subscriber@example.com")
    first_cookie=client.cookies.get("careerpilot_session")
    config={"reminders":False,"job_search":{"enabled":True,"boards":[{"source":"greenhouse","board":"example"}]}}
    client.put("/api/preferences",json=config)
    account("second-subscriber@example.com")
    client.put("/api/preferences",json=config)
    worker.run_scheduled_work()
    assert len([n for n in client.get("/api/notifications").json() if n["kind"]=="job_match"])==1
    client.cookies.set("careerpilot_session",first_cookie)
    first_notices=client.get("/api/notifications").json()
    assert len([n for n in first_notices if n["kind"]=="job_match"])==1
