from pydantic import BaseModel, Field
from typing import Any

class ProfileUpdate(BaseModel):
    full_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    headline: str = ""
    summary: str = ""
    skills: list[str] = Field(default_factory=list)
    experience: list[dict[str, Any]] = Field(default_factory=list)
    education: list[dict[str, Any]] = Field(default_factory=list)
    projects: list[dict[str, Any]] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)

class MatchRequest(BaseModel):
    job_description: str
    role: str = ""
    company: str = ""

class ApplicationCreate(BaseModel):
    company: str = ""
    role: str = ""
    location: str = ""
    job_url: str = ""
    job_description: str = ""
    match_score: int = 0
    status: str = "Saved"
    resume_filename: str = ""

class ApplicationUpdate(BaseModel):
    status: str
