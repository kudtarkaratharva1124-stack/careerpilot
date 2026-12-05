from pydantic import BaseModel, Field, EmailStr
from typing import Any
from urllib.parse import urlsplit
from pydantic import field_validator
class Register(BaseModel): email: EmailStr; password: str = Field(min_length=12, max_length=200)
class Login(BaseModel): email: EmailStr; password: str
class ProfileUpdate(BaseModel):
    full_name:str=""; email:str=""; phone:str=""; location:str=""; headline:str=""; summary:str=""
    skills:list[str]=Field(default_factory=list); experience:list[dict[str,Any]]=Field(default_factory=list); education:list[dict[str,Any]]=Field(default_factory=list); projects:list[dict[str,Any]]=Field(default_factory=list); certifications:list[str]=Field(default_factory=list)
class MatchRequest(BaseModel): job_description:str=Field(max_length=100000); role:str=Field(default="",max_length=500); company:str=Field(default="",max_length=255); resume_id:int|None=None
def validate_job_url(value:str)->str:
    if not value: return value
    parts=urlsplit(value)
    if parts.scheme not in {"http","https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("Job URLs must use HTTP(S) and include a valid host.")
    return value

class ApplicationCreate(BaseModel):
    company:str=Field(default="",max_length=255); role:str=Field(default="",max_length=500); location:str=Field(default="",max_length=500); job_url:str=Field(default="",max_length=1000); job_description:str=Field(default="",max_length=100000); match_score:int=Field(default=0,ge=0,le=100); status:str=Field(default="Saved",max_length=80); resume_filename:str=Field(default="",max_length=500); answers:dict[str,str]=Field(default_factory=dict)
    @field_validator("job_url")
    @classmethod
    def valid_url(cls,value): return validate_job_url(value)
class ApplicationUpdate(BaseModel): status:str
class PrepareRequest(BaseModel):
    job_description:str=Field(max_length=100000); role:str=Field(default="",max_length=500); company:str=Field(default="",max_length=255); job_url:str=Field(default="",max_length=1000); location:str=Field(default="",max_length=500); resume_id:int|None=None; job_id:int|None=None; answers:dict[str,str]=Field(default_factory=dict)
    @field_validator("job_url")
    @classmethod
    def valid_url(cls,value): return validate_job_url(value)
class ApprovalRequest(BaseModel):
    confirm:bool
class SubmissionRequest(BaseModel): idempotency_key:str=Field(min_length=8,max_length=128); mechanism:str="manual"
class DiscoverRequest(BaseModel): boards:list[dict[str,str]]=Field(default_factory=list,max_length=25)

class CoverLetterUpdate(BaseModel): cover_letter:str=Field(max_length=20000)

class ApplicationDraftUpdate(BaseModel):
    company:str=Field(default="",max_length=255); role:str=Field(default="",max_length=500); location:str=Field(default="",max_length=500); job_url:str=Field(default="",max_length=1000); job_description:str=Field(default="",max_length=100000)
    answers:dict[str,str]=Field(default_factory=dict); cover_letter:str=Field(default="",max_length=20000)
    @field_validator("job_url")
    @classmethod
    def valid_url(cls,value): return validate_job_url(value)
