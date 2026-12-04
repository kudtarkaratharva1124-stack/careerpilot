import json, uuid
from pathlib import Path
from fastapi import FastAPI, Depends, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from .db import Base, engine, get_db
from .models import ResumeSource, Profile, JobApplication
from .schemas import ProfileUpdate, MatchRequest, ApplicationCreate, ApplicationUpdate
from .resume import UPLOAD_DIR, extract_text, extract_profile, score_job, build_resume_pdf

Base.metadata.create_all(bind=engine)
app = FastAPI(title="CareerPilot API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])

def profile_dict(p):
    return {"full_name":p.full_name,"email":p.email,"phone":p.phone,"location":p.location,
            "headline":p.headline,"summary":p.summary,"skills":json.loads(p.skills or "[]"),
            "experience":json.loads(p.experience or "[]"),"education":json.loads(p.education or "[]"),
            "projects":json.loads(p.projects or "[]"),"certifications":json.loads(p.certifications or "[]")}

def get_or_create_profile(db):
    p = db.query(Profile).first()
    if not p:
        p = Profile()
        db.add(p); db.commit(); db.refresh(p)
    return p

@app.get("/api/health")
def health():
    return {"status":"ok","app":"CareerPilot"}

@app.get("/api/profile")
def read_profile(db: Session = Depends(get_db)):
    return profile_dict(get_or_create_profile(db))

@app.put("/api/profile")
def update_profile(data: ProfileUpdate, db: Session = Depends(get_db)):
    p = get_or_create_profile(db)
    for field, value in data.model_dump().items():
        setattr(p, field, json.dumps(value, ensure_ascii=False) if isinstance(value, (list,dict)) else value)
    db.commit(); db.refresh(p)
    return profile_dict(p)

@app.get("/api/resumes")
def list_resumes(db: Session = Depends(get_db)):
    rows = db.query(ResumeSource).order_by(ResumeSource.uploaded_at.desc()).all()
    return [{"id":r.id,"filename":r.filename,"uploaded_at":r.uploaded_at.isoformat()} for r in rows]

@app.post("/api/resumes/upload")
async def upload_resumes(files: list[UploadFile] = File(...), db: Session = Depends(get_db)):
    if not files: raise HTTPException(400, "Select at least one file.")
    texts, uploaded = [], []
    for file in files:
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in (".pdf",".docx"): raise HTTPException(400, f"{file.filename}: only PDF and DOCX are supported.")
        content = await file.read()
        if len(content) > 12 * 1024 * 1024: raise HTTPException(413, f"{file.filename}: maximum file size is 12 MB.")
        safe_name = f"{uuid.uuid4().hex}{suffix}"
        path = UPLOAD_DIR / safe_name
        path.write_bytes(content)
        try:
            extracted = extract_text(path)
        except Exception as exc:
            path.unlink(missing_ok=True)
            raise HTTPException(400, f"Could not read {file.filename}: {exc}")
        row = ResumeSource(filename=file.filename or safe_name, stored_path=str(path), extracted_text=extracted)
        db.add(row); texts.append(extracted); uploaded.append(file.filename)
    db.commit()
    # Merge with already-uploaded sources so the profile is cumulative.
    all_texts = [r.extracted_text for r in db.query(ResumeSource).all()]
    draft = extract_profile(all_texts)
    p = get_or_create_profile(db)
    current = profile_dict(p)
    for key, value in draft.items():
        if key in ("skills","experience","education","projects","certifications"):
            merged = current.get(key, []) + [x for x in value if x not in current.get(key, [])]
            current[key] = merged
        elif value and not current.get(key):
            current[key] = value
    for field, value in current.items():
        setattr(p, field, json.dumps(value, ensure_ascii=False) if isinstance(value,list) else value)
    db.commit()
    return {"uploaded":uploaded,"profile":profile_dict(p),"message":"Files processed. Review the extracted profile before using it."}

@app.post("/api/match")
def match_job(data: MatchRequest, db: Session = Depends(get_db)):
    if not data.job_description.strip(): raise HTTPException(400,"Paste a job description.")
    p = profile_dict(get_or_create_profile(db))
    return score_job(p, data.job_description)

@app.post("/api/resumes/generate")
def generate_resume(data: MatchRequest, db: Session = Depends(get_db)):
    if not data.job_description.strip(): raise HTTPException(400,"A job description is required.")
    p = profile_dict(get_or_create_profile(db))
    match = score_job(p, data.job_description)
    # No unsupported claims are generated; selected profile is user-verified content.
    filename = f"CareerPilot_{uuid.uuid4().hex[:10]}.pdf"
    path = build_resume_pdf(p, data.role or "Target Role", data.company or "Company", filename, data.job_description)
    return {"filename":filename,"download_url":f"/api/resumes/download/{filename}","match":match}

@app.get("/api/resumes/download/{filename}")
def download_resume(filename: str):
    path = Path(__file__).resolve().parent.parent / "generated" / Path(filename).name
    if not path.exists(): raise HTTPException(404,"Resume not found.")
    return FileResponse(path, media_type="application/pdf", filename=path.name)

@app.post("/api/applications")
def create_application(data: ApplicationCreate, db: Session = Depends(get_db)):
    row = JobApplication(**data.model_dump())
    db.add(row); db.commit(); db.refresh(row)
    return {"id":row.id,"company":row.company,"role":row.role,"status":row.status,"resume_filename":row.resume_filename}

@app.get("/api/applications")
def list_applications(db: Session = Depends(get_db)):
    rows = db.query(JobApplication).order_by(JobApplication.created_at.desc()).all()
    return [{"id":r.id,"company":r.company,"role":r.role,"location":r.location,"status":r.status,
             "match_score":r.match_score,"resume_filename":r.resume_filename,"created_at":r.created_at.isoformat()} for r in rows]

@app.patch("/api/applications/{application_id}")
def update_application(application_id: int, data: ApplicationUpdate, db: Session = Depends(get_db)):
    row = db.query(JobApplication).filter(JobApplication.id==application_id).first()
    if not row: raise HTTPException(404,"Application not found.")
    row.status = data.status; db.commit()
    return {"id":row.id,"status":row.status}
