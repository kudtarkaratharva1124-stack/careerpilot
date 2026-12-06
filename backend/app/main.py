import hashlib, hmac, json, os, uuid, tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from fastapi import FastAPI, Depends, UploadFile, File, HTTPException, Response, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import Response as RawResponse
from sqlalchemy.orm import Session
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from .db import Base, engine, get_db
from .models import User, ResumeSource, Profile, JobApplication, Job, Artifact, Approval, Submission, Preference, AuditLog, Notification, AuthSession, AuthThrottle
from .schemas import ProfileUpdate, MatchRequest, ApplicationCreate, ApplicationUpdate, Register, Login, PrepareRequest, ApprovalRequest, SubmissionRequest, DiscoverRequest, CoverLetterUpdate, ApplicationDraftUpdate
from .resume import extract_text, extract_profile, score_job
from .security import hash_password, verify_password, set_session, current_user, revoke_session
from .services.storage import storage
from .services.oauth import router as integration_router
from .services.workspace import router as automation_router
from .services.automation import (candidate_profile, choose_resume, describe_match, normalize_url,
                                  profile_fingerprint, save, settings_for)
from .services.applications import app_row, prepare_application
from .services.resume_workspace import (artifact_view, candidate as resume_candidate, compose_for_user,
                                        create_resume_artifact, refresh_skill_evidence, router as resume_router)
from .services.resumes import discover_skills, match_resume, preferences as resume_preferences
from .connectors.public_boards import CONNECTORS
from .connectors.base import JobListing

# Kept for developer convenience only. Production schema is managed with Alembic.
if os.getenv("AUTO_CREATE_SCHEMA", "true" if engine.dialect.name == "sqlite" else "false").lower()=="true": Base.metadata.create_all(bind=engine)
app = FastAPI(title="CareerPilot API", version="1.0.0")
DUMMY_PASSWORD_HASH=hash_password("CareerPilot nonexistent account password timing hash")
origins=[x.strip() for x in os.getenv("CORS_ORIGINS","http://localhost:3000").split(",") if x.strip()]
if engine.dialect.name == "postgresql":
    if len(os.getenv("SESSION_SECRET", "")) < 32: raise RuntimeError("SESSION_SECRET must be configured with at least 32 characters.")
    if os.getenv("COOKIE_SECURE", "true").lower() != "true": raise RuntimeError("COOKIE_SECURE must be true for PostgreSQL production deployments.")
    if not origins or any(not origin.startswith("https://") for origin in origins): raise RuntimeError("Set CORS_ORIGINS to deployed HTTPS frontend origin(s).")
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["GET","POST","PUT","PATCH","DELETE","OPTIONS"], allow_headers=["Content-Type","Idempotency-Key"])
class OriginGuard(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.method in {"POST","PUT","PATCH","DELETE"} and request.url.path.startswith("/api/"):
            origin=request.headers.get("origin")
            if not origin or origin not in origins:
                return RawResponse("Origin not allowed",status_code=403,headers={"Cache-Control":"private, no-store"})
        response=await call_next(request)
        if request.url.path.startswith("/api/"): response.headers["Cache-Control"]="private, no-store"
        return response
app.add_middleware(OriginGuard)
app.include_router(integration_router)
app.include_router(automation_router)
app.include_router(resume_router)

def profile_dict(p):
    return {"full_name":p.full_name,"email":p.email,"phone":p.phone,"location":p.location,"headline":p.headline,"summary":p.summary,"skills":json.loads(p.skills or "[]"),"experience":json.loads(p.experience or "[]"),"education":json.loads(p.education or "[]"),"projects":json.loads(p.projects or "[]"),"certifications":json.loads(p.certifications or "[]")}
def profile_for(db,user):
    p=db.query(Profile).filter_by(user_id=user.id).first()
    if not p:
        insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
        db.execute(insert(Profile).values(user_id=user.id).on_conflict_do_nothing(index_elements=[Profile.user_id]))
        db.commit()
        p = db.query(Profile).filter_by(user_id=user.id).one()
    return p
def audit(db,user,action,typ,obj="",details=None):
    db.add(AuditLog(user_id=user.id,action=action,object_type=typ,object_id=str(obj),details=json.dumps(details or {})))
def snapshot_for(row): return {"job_id":row.job_id,"job_url":row.job_url,"company":row.company,"role":row.role,"job_description":row.job_description,"resume_filename":row.resume_filename,"resume_hash":row.resume_hash,"answers":json.loads(row.answers or "{}"),"cover_letter":row.cover_letter}
def invalidate_approval(db,row,user):
    for a in db.query(Approval).filter(Approval.user_id==user.id,Approval.application_id==row.id,Approval.state.in_(["pending","approved"])).all(): a.state="invalidated"
def verified_artifact_bytes(artifact):
    try: content=storage.get(artifact.storage_key)
    except Exception as exc: raise HTTPException(503,"The private resume artifact is temporarily unavailable.") from exc
    actual=hashlib.sha256(content).hexdigest()
    if not hmac.compare_digest(actual,artifact.content_hash): raise HTTPException(409,"The stored resume no longer matches its verified fingerprint.")
    return content

@app.get("/api/health")
def health(): return {"status":"ok","app":"CareerPilot"}
@app.post("/api/auth/register")
def register(data:Register,response:Response,db:Session=Depends(get_db)):
    email=data.email.lower()
    if db.query(User).filter_by(email=email).first(): raise HTTPException(409,"An account with this email already exists.")
    user=User(email=email,password_hash=hash_password(data.password));db.add(user)
    try: db.flush();db.add(Profile(user_id=user.id,email=email));db.commit()
    except IntegrityError: db.rollback();raise HTTPException(409,"An account with this email already exists.")
    db.refresh(user);set_session(response,user,db);return {"id":user.id,"email":user.email}
@app.post("/api/auth/login")
def login(data:Login,response:Response,db:Session=Depends(get_db)):
    email=data.email.lower();email_hash=hashlib.sha256(email.encode()).hexdigest();now=datetime.now(timezone.utc)
    throttle=db.query(AuthThrottle).filter_by(email_hash=email_hash).with_for_update().first()
    if throttle:
        blocked=throttle.blocked_until
        if blocked and blocked.tzinfo is None: blocked=blocked.replace(tzinfo=timezone.utc)
        if blocked and blocked>now: raise HTTPException(429,"Too many sign-in attempts. Try again in 15 minutes.")
        started=throttle.window_started_at
        if started and started.tzinfo is None: started=started.replace(tzinfo=timezone.utc)
        if not started or now-started>=timedelta(minutes=15):
            throttle.failed_attempts=0;throttle.window_started_at=now;throttle.blocked_until=None
    user=db.query(User).filter_by(email=email).first()
    valid=verify_password(data.password,user.password_hash if user else DUMMY_PASSWORD_HASH)
    if not user or not valid:
        if not throttle: throttle=AuthThrottle(email_hash=email_hash,failed_attempts=0,window_started_at=now);db.add(throttle)
        throttle.failed_attempts+=1
        if throttle.failed_attempts>=8:
            throttle.blocked_until=now+timedelta(minutes=15);db.commit()
            raise HTTPException(429,"Too many sign-in attempts. Try again in 15 minutes.")
        try: db.commit()
        except IntegrityError:
            db.rollback()
            throttle=db.query(AuthThrottle).filter_by(email_hash=email_hash).with_for_update().first()
            if throttle:
                throttle.failed_attempts+=1
                if throttle.failed_attempts>=8: throttle.blocked_until=now+timedelta(minutes=15)
                db.commit()
        raise HTTPException(401,"Invalid email or password.")
    if throttle: db.delete(throttle);db.commit()
    set_session(response,user,db);return {"id":user.id,"email":user.email}
@app.post("/api/auth/logout")
def logout(request:Request,response:Response,db:Session=Depends(get_db),user:User=Depends(current_user)):
    revoke_session(request.cookies.get("careerpilot_session"),user,db)
    response.delete_cookie("careerpilot_session",path="/"); return {"ok":True}
@app.get("/api/auth/me")
def me(user:User=Depends(current_user)): return {"id":user.id,"email":user.email}
@app.get("/api/profile")
def read_profile(db:Session=Depends(get_db),user:User=Depends(current_user)): return profile_dict(profile_for(db,user))
@app.put("/api/profile")
def update_profile(data:ProfileUpdate,db:Session=Depends(get_db),user:User=Depends(current_user)):
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    p=profile_for(db,user)
    for field,value in data.model_dump().items(): setattr(p,field,json.dumps(value,ensure_ascii=False) if isinstance(value,(list,dict)) else value)
    save(db, user.id, "profile_review", "latest", {"fingerprint": profile_fingerprint(candidate_profile(p))})
    invalidate_for_profile_change(db,user); refresh_skill_evidence(db, user.id); db.commit(); return profile_dict(p)
def invalidate_for_profile_change(db,user):
    for row in db.query(JobApplication).filter_by(user_id=user.id).all(): invalidate_approval(db,row,user)
@app.get("/api/resumes")
def list_resumes(db:Session=Depends(get_db),user:User=Depends(current_user)):
    return [{"id":r.id,"filename":r.filename,"uploaded_at":r.uploaded_at.isoformat()} for r in db.query(ResumeSource).filter_by(user_id=user.id).order_by(ResumeSource.uploaded_at.desc()).all()]
MAX_RESUME_BYTES=12*1024*1024
MAX_UPLOAD_BATCH_BYTES=40*1024*1024
MAX_UPLOAD_FILES=5

@app.post("/api/resumes/upload")
async def upload_resumes(files:list[UploadFile]=File(...),db:Session=Depends(get_db),user:User=Depends(current_user)):
    if not files: raise HTTPException(400,"Select at least one file.")
    if len(files)>MAX_UPLOAD_FILES: raise HTTPException(413,f"Upload at most {MAX_UPLOAD_FILES} files at once.")
    staged=[]; total_bytes=0
    for file in files:
        suffix=Path(file.filename or "").suffix.lower()
        if suffix not in (".pdf",".docx"): raise HTTPException(400,"Only PDF and DOCX are supported.")
        content=await file.read(MAX_RESUME_BYTES+1)
        if len(content)>MAX_RESUME_BYTES: raise HTTPException(413,"Maximum file size is 12 MB per file.")
        total_bytes+=len(content)
        if total_bytes>MAX_UPLOAD_BATCH_BYTES: raise HTTPException(413,"Maximum combined upload size is 40 MB.")
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(prefix="careerpilot-",suffix=suffix,dir=os.getenv("TMPDIR") or None,delete=False) as staged_file:
                tmp=Path(staged_file.name);staged_file.write(content)
            extracted=extract_text(tmp)
        except Exception as exc: raise HTTPException(400,f"Could not process {Path(file.filename or 'resume').name}.") from exc
        finally:
            if tmp: tmp.unlink(missing_ok=True)
        staged.append((file,content,suffix,extracted))
    uploaded=[]; stored_keys=[]
    try:
        db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
        for file,content,suffix,extracted in staged:
            key=f"users/{user.id}/sources/{uuid.uuid4().hex}{suffix}"
            storage.put(key,content);stored_keys.append(key)
            db.add(ResumeSource(user_id=user.id,filename=Path(file.filename or "resume").name[:255],stored_path=key,extracted_text=extracted));uploaded.append(file.filename)
        db.flush()
        texts=[x.extracted_text for x in db.query(ResumeSource).filter_by(user_id=user.id).all()]
        draft=extract_profile(texts);p=profile_for(db,user);current=profile_dict(p)
        for key,value in draft.items():
            if key == "skills":
                current[key] = list(dict.fromkeys([*current[key], *value]))
            elif value and not current.get(key):
                current[key] = value
        for field,value in current.items(): setattr(p,field,json.dumps(value,ensure_ascii=False) if isinstance(value,list) else value)
        db.flush()
        refresh_skill_evidence(db, user.id)
        audit(db,user,"resume.upload","resume",details={"count":len(uploaded)});db.commit()
    except Exception:
        db.rollback()
        for key in stored_keys:
            try: storage.delete(key)
            except Exception: pass
        raise HTTPException(503,"Resume storage or database operation failed; no upload was recorded.")
    return {"uploaded":uploaded,"profile":profile_dict(p),"message":"Files processed. Review extracted details before using them."}
@app.post("/api/match")
def match_job(data:MatchRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    if not data.job_description.strip(): raise HTTPException(400,"Paste a job description.")
    candidate, documents, projects, _ = resume_candidate(db, user.id)
    skills = discover_skills(db, user.id, candidate, documents, projects)
    result = match_resume(candidate, skills, data.job_description, resume_preferences(db, user.id))
    if data.resume_id:
        resume=db.query(ResumeSource).filter_by(id=data.resume_id,user_id=user.id).first()
        if not resume: raise HTTPException(404,"Resume not found.")
    chosen = choose_resume(db, user.id, data.job_description, data.role) if not data.resume_id and settings_for(db, user.id).select_resume else None
    result.update({"eligibility":{"status":"needs_review","note":"Review location, work authorization, seniority and required qualifications manually."},"selected_resume_id":data.resume_id or (chosen.id if chosen else None),"resume_selection":"Selected by user" if data.resume_id else "Selected by profile relevance" if chosen else "No source resume selected"})
    return result
@app.post("/api/resumes/generate")
def generate_resume(data:MatchRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    if not data.job_description.strip(): raise HTTPException(400,"A job description is required.")
    settings = settings_for(db, user.id)
    source = db.query(ResumeSource).filter_by(id=data.resume_id,user_id=user.id).first() if data.resume_id else None
    if data.resume_id and not source:
        raise HTTPException(404, "Resume not found.")
    if not source and settings.select_resume:
        source = choose_resume(db, user.id, data.job_description, data.role)
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    draft, prefs = compose_for_user(db, user.id, data.role if settings.tailor_resume else "",
                                    data.job_description if settings.tailor_resume else "",
                                    allow_ai=settings.tailor_resume)
    if not settings.tailor_resume:
        candidate, documents, projects, _ = resume_candidate(db, user.id)
        draft.match = match_resume(candidate, discover_skills(db, user.id, candidate, documents, projects),
                                   data.job_description, prefs)
    artifact = create_resume_artifact(db, user.id, draft, prefs, source.id if source else None, commit=True)
    return artifact_view(artifact) | {"match": draft.match}
@app.get("/api/artifacts")
def list_artifacts(kind:str="",db:Session=Depends(get_db),user:User=Depends(current_user)):
    query=db.query(Artifact).filter_by(user_id=user.id)
    if kind: query=query.filter_by(kind=kind)
    return [{"id":a.id,"kind":a.kind,"filename":a.filename,"source_resume_id":a.source_resume_id,"created_at":a.created_at.isoformat(),"download_url":f"/api/artifacts/{a.id}/download" if a.kind=="resume" else None} for a in query.order_by(Artifact.created_at.desc()).limit(100).all()]
@app.get("/api/artifacts/{artifact_id}/download")
def download_artifact(artifact_id:int,inline:bool=False,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.query(Artifact).filter_by(id=artifact_id,user_id=user.id).first()
    if not row or row.kind!="resume" or not row.storage_key: raise HTTPException(404,"Artifact not found.")
    content=verified_artifact_bytes(row)
    return RawResponse(content,media_type="application/pdf",headers={"Content-Disposition":f'{"inline" if inline else "attachment"}; filename="{row.filename}"','Cache-Control':'private, no-store'})
@app.get("/api/jobs")
def list_jobs(q:str="",db:Session=Depends(get_db),user:User=Depends(current_user)):
    query=db.query(Job)
    if q: query=query.filter((Job.role.ilike(f"%{q}%"))|(Job.company.ilike(f"%{q}%"))|(Job.location.ilike(f"%{q}%")))
    return [{"id":j.id,"source":j.source,"company":j.company,"role":j.role,"location":j.location,"url":j.url,"description":j.description,"remote":j.remote} for j in query.order_by(Job.updated_at.desc()).limit(100).all()]
@app.get("/api/jobs/{job_id}")
def job_detail(job_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    job=db.query(Job).filter_by(id=job_id).first()
    if not job: raise HTTPException(404,"Job not found.")
    match=describe_match(db,user.id,profile_dict(profile_for(db,user)),job,settings_for(db,user.id))
    return {"id":job.id,"source":job.source,"company":job.company,"role":job.role,"location":job.location,"url":job.url,"description":job.description,"remote":job.remote,"match":match}
@app.post("/api/jobs/discover")
def discover(data:DiscoverRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    if len(data.boards)>25: raise HTTPException(422,"Discover at most 25 boards per request.")
    since=datetime.now(timezone.utc)-timedelta(hours=1)
    calls=db.query(AuditLog).filter(AuditLog.user_id==user.id,AuditLog.action=="jobs.discover",AuditLog.created_at>=since).count()
    if calls>=10: raise HTTPException(429,"Job discovery is limited to 10 requests per hour.")
    audit(db,user,"jobs.discover","job_source",details={"board_count":len(data.boards)})
    imported=0; errors=[]
    for item in data.boards:
        source=item.get("source","").lower(); board=item.get("board","").strip()
        if source not in CONNECTORS or not board: errors.append({"source":source,"error":"Unsupported connector or missing board identifier."}); continue
        try: listings=CONNECTORS[source].fetch(board)
        except Exception as exc:
            errors.append({"source":source,"error":"Provider request failed or was rate limited."}); continue
        for x in listings:
            row=db.query(Job).filter_by(source=x.source,source_id=x.source_id).first()
            if row: row.company=x.company;row.role=x.role;row.location=x.location;row.url=x.url;row.description=x.description;row.remote=x.remote;row.updated_at=datetime.now(timezone.utc)
            else:
                db.add(Job(source=x.source,source_id=x.source_id,company=x.company,role=x.role,location=x.location,url=x.url,description=x.description,remote=x.remote)); db.flush(); imported+=1
    db.commit(); return {"new_jobs":imported,"errors":errors,"note":"Public board feeds only. LinkedIn requires an approved API integration and is not scraped."}
@app.post("/api/applications")
def create_application(data:ApplicationCreate,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=JobApplication(user_id=user.id,**data.model_dump(exclude={"answers"}),answers=json.dumps(data.answers));db.add(row);db.commit();db.refresh(row);return app_row(row)
@app.post("/api/applications/prepare")
def prepare(data:PrepareRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    settings = settings_for(db, user.id)
    if settings.prevent_duplicate_applications and (data.job_url or data.job_id):
        urls = {data.job_url.rstrip("/"), data.job_url.rstrip("/") + "/"} if data.job_url else set()
        try:
            urls.add(normalize_url(data.job_url))
        except ValueError:
            pass
        prior = db.scalar(select(JobApplication.id).where(
            JobApplication.user_id == user.id,
            or_(JobApplication.job_url.in_(urls), JobApplication.job_id == data.job_id if data.job_id else False),
        ).limit(1))
        if prior:
            raise HTTPException(409, "An application for this job is already tracked.")
    if settings.select_resume and not data.resume_id:
        selected = choose_resume(db, user.id, data.job_description, data.role)
        if selected:
            data = data.model_copy(update={"resume_id": selected.id})
    return prepare_application(data, db, user, tailored=settings.tailor_resume, cover_enabled=settings.cover_letter)


@app.get("/api/applications")
def list_applications(db:Session=Depends(get_db),user:User=Depends(current_user)):
    return [app_row(r) for r in db.query(JobApplication).filter_by(user_id=user.id).order_by(JobApplication.created_at.desc()).all()]
@app.get("/api/applications/{application_id}")
def application_detail(application_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.query(JobApplication).filter_by(id=application_id,user_id=user.id).first()
    if not row: raise HTTPException(404,"Application not found.")
    artifact=db.query(Artifact).filter_by(user_id=user.id,kind="resume",filename=row.resume_filename).first()
    return {**app_row(row),"job_description":row.job_description,"resume":{"id":artifact.id,"download_url":f"/api/artifacts/{artifact.id}/download"} if artifact else None}
@app.put("/api/applications/{application_id}/draft")
def update_application_draft(application_id:int,data:ApplicationDraftUpdate,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.query(JobApplication).filter_by(id=application_id,user_id=user.id).first()
    if not row: raise HTTPException(404,"Application not found.")
    for field in ("company","role","location","job_url","job_description","cover_letter"): setattr(row,field,getattr(data,field))
    row.answers=json.dumps(data.answers);invalidate_approval(db,row,user);audit(db,user,"application.draft_edit","application",row.id);db.commit();return {"id":row.id,"approval":"invalidated"}
@app.patch("/api/applications/{application_id}")
def update_application(application_id:int,data:ApplicationUpdate,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.query(JobApplication).filter_by(id=application_id,user_id=user.id).first()
    if not row: raise HTTPException(404,"Application not found.")
    row.status=data.status;invalidate_approval(db,row,user);audit(db,user,"application.status_confirmed","application",row.id,{"status":row.status});db.commit();return {"id":row.id,"status":row.status}
@app.put("/api/applications/{application_id}/content")
def edit_application(application_id:int,data:PrepareRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.query(JobApplication).filter_by(id=application_id,user_id=user.id).first()
    if not row: raise HTTPException(404,"Application not found.")
    for field in ("company","role","location","job_url","job_description"): setattr(row,field,getattr(data,field))
    row.answers=json.dumps(data.answers);invalidate_approval(db,row,user);db.commit();return {"id":row.id,"approval":"invalidated"}
@app.put("/api/applications/{application_id}/cover-letter")
def update_cover_letter(application_id:int,data:CoverLetterUpdate,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.query(JobApplication).filter_by(id=application_id,user_id=user.id).first()
    if not row: raise HTTPException(404,"Application not found.")
    row.cover_letter=data.cover_letter;invalidate_approval(db,row,user);audit(db,user,"application.cover_letter_edit","application",row.id);db.commit();return {"id":row.id,"approval":"invalidated"}

@app.post("/api/applications/{application_id}/approve")
def approve(application_id:int,data:ApprovalRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.query(JobApplication).filter_by(id=application_id,user_id=user.id).first()
    if not row: raise HTTPException(404,"Application not found.")
    if not data.confirm: raise HTTPException(400,"Explicit approval is required.")
    if not row.job_url.strip() or not row.job_description.strip(): raise HTTPException(409,"A specific job URL and description are required before approval.")
    if not row.resume_filename or not row.resume_hash: raise HTTPException(409,"Generate and attach a specific resume before approval.")
    artifact=db.query(Artifact).filter_by(user_id=user.id,kind="resume",filename=row.resume_filename,content_hash=row.resume_hash).first()
    if not artifact: raise HTTPException(409,"The attached resume artifact could not be verified.")
    verified_artifact_bytes(artifact)
    snap=snapshot_for(row); serialized=json.dumps(snap,sort_keys=True); digest=hashlib.sha256(serialized.encode()).hexdigest()
    approval=Approval(user_id=user.id,application_id=row.id,snapshot_hash=digest,snapshot=serialized,state="approved",approved_at=datetime.now(timezone.utc));db.add(approval);audit(db,user,"application.approve","application",row.id,{"hash":digest});db.commit();db.refresh(approval);return {"approval_id":approval.id,"state":approval.state,"snapshot_hash":digest}
@app.get("/api/approvals")
def approvals(db:Session=Depends(get_db),user:User=Depends(current_user)):
    rows=db.query(Approval).filter_by(user_id=user.id).order_by(Approval.created_at.desc()).all();return [{"id":x.id,"application_id":x.application_id,"state":x.state,"created_at":x.created_at.isoformat()} for x in rows]
@app.post("/api/applications/{application_id}/submit")
def submit(application_id:int,data:SubmissionRequest,db:Session=Depends(get_db),user:User=Depends(current_user)):
    existing=db.query(Submission).filter_by(idempotency_key=data.idempotency_key).first()
    if existing:
        if existing.user_id!=user.id or existing.application_id!=application_id: raise HTTPException(409,"Idempotency key already used.")
        return {"id":existing.id,"state":existing.state,"mechanism":existing.mechanism}
    row=db.query(JobApplication).filter_by(id=application_id,user_id=user.id).first()
    if not row: raise HTTPException(404,"Application not found.")
    prior=db.query(Submission).filter_by(application_id=row.id,user_id=user.id).first()
    if prior: return {"id":prior.id,"state":prior.state,"mechanism":prior.mechanism,"message":"This application already has a submission handoff recorded."}
    snap=json.dumps(snapshot_for(row),sort_keys=True);digest=hashlib.sha256(snap.encode()).hexdigest()
    approval=db.query(Approval).filter_by(application_id=row.id,user_id=user.id,state="approved",snapshot_hash=digest).order_by(Approval.created_at.desc()).first()
    if not approval: raise HTTPException(409,"Current application content has no valid explicit approval.")
    artifact=db.query(Artifact).filter_by(user_id=user.id,kind="resume",filename=row.resume_filename,content_hash=row.resume_hash).first()
    if not artifact: raise HTTPException(409,"The approved resume artifact could not be verified.")
    verified_artifact_bytes(artifact)
    if data.mechanism!="manual": raise HTTPException(400,"No supported direct submission integration is configured. Use the official application link manually.")
    submission=Submission(user_id=user.id,application_id=row.id,approval_id=approval.id,idempotency_key=data.idempotency_key,mechanism="manual",state="ready_for_manual_submission");db.add(submission);row.status="Ready to apply";audit(db,user,"application.manual_handoff","application",row.id)
    try: db.commit();db.refresh(submission)
    except IntegrityError:
        db.rollback()
        replay=db.query(Submission).filter(Submission.application_id==application_id,Submission.user_id==user.id).first()
        if replay: return {"id":replay.id,"state":replay.state,"mechanism":replay.mechanism,"message":"This application already has a submission handoff recorded."}
        raise HTTPException(409,"Submission idempotency key was already used.")
    return {"id":submission.id,"state":submission.state,"application_url":row.job_url,"message":"Review the exact approved materials, then submit on the employer's official site."}
DEFAULT_PREFERENCES = {
    "notifications": {"email": False, "in_app": True},
    "reminders": True,
    "job_search": {"enabled": False, "boards": []},
}


def merge_preferences(current, patch):
    merged = dict(current)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_preferences(merged[key], value)
        else:
            merged[key] = value
    return merged


@app.get("/api/preferences")
def get_preferences(db: Session = Depends(get_db), user: User = Depends(current_user)):
    row = db.get(Preference, user.id)
    return merge_preferences(DEFAULT_PREFERENCES, json.loads(row.config)) if row else DEFAULT_PREFERENCES


@app.put("/api/preferences")
def update_preferences(config: dict, db: Session = Depends(get_db), user: User = Depends(current_user)):
    insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(Preference).values(user_id=user.id, config=json.dumps(DEFAULT_PREFERENCES))
    # The upsert acquires the row lock (PostgreSQL) or writer lock (SQLite)
    # before reading the current document. Hold it through the merged write.
    prior = db.scalar(statement.on_conflict_do_update(
        index_elements=[Preference.user_id], set_={"config": Preference.config},
    ).returning(Preference.config))
    merged = merge_preferences(merge_preferences(DEFAULT_PREFERENCES, json.loads(prior)), config)
    db.execute(update(Preference).where(Preference.user_id == user.id).values(
        config=json.dumps(merged), updated_at=datetime.now(timezone.utc),
    ))
    db.commit()
    return merged


@app.get("/api/notifications")
def notifications(db:Session=Depends(get_db),user:User=Depends(current_user)):
    rows=db.query(Notification).filter_by(user_id=user.id).order_by(Notification.created_at.desc()).limit(100).all();return [{"id":r.id,"kind":r.kind,"title":r.title,"body":r.body,"application_id":r.application_id,"job_id":r.job_id,"read":r.read_at is not None,"created_at":r.created_at.isoformat()} for r in rows]
@app.post("/api/notifications/{notification_id}/read")
def mark_notification_read(notification_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    row=db.query(Notification).filter_by(id=notification_id,user_id=user.id).first()
    if not row: raise HTTPException(404,"Notification not found.")
    row.read_at=datetime.now(timezone.utc);db.commit();return {"id":row.id,"read":True}
@app.get("/api/audit")
def audit_events(db:Session=Depends(get_db),user:User=Depends(current_user)):
    rows=db.query(AuditLog).filter_by(user_id=user.id).order_by(AuditLog.created_at.desc()).limit(100).all();return [{"id":r.id,"action":r.action,"object_type":r.object_type,"object_id":r.object_id,"created_at":r.created_at.isoformat()} for r in rows]
