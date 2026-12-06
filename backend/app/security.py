import hashlib, hmac, os, secrets, uuid
from datetime import datetime, timezone, timedelta
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from .db import get_db
from .models import User, AuthSession

SESSION_SECRET = os.getenv("SESSION_SECRET", "")
COOKIE = "careerpilot_session"
def _serializer():
    if len(SESSION_SECRET) < 32:
        raise RuntimeError("SESSION_SECRET must be at least 32 characters in production.")
    return URLSafeTimedSerializer(SESSION_SECRET, salt="careerpilot-session-v1")
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"
def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, salt, expected = encoded.split("$")
        if scheme != "scrypt": return False
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError): return False
def set_session(response: Response, user: User, db: Session):
    token_id=uuid.uuid4().hex
    db.add(AuthSession(token_id=token_id,user_id=user.id,expires_at=datetime.now(timezone.utc)+timedelta(days=7)));db.commit()
    response.set_cookie(COOKIE, _serializer().dumps({"uid": user.id,"sid":token_id}), httponly=True, secure=os.getenv("COOKIE_SECURE", "true").lower()=="true", samesite="lax", max_age=60*60*24*7, path="/")
def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    raw = request.cookies.get(COOKIE)
    if not raw: raise HTTPException(401, "Authentication required.")
    try:
        payload=_serializer().loads(raw, max_age=60*60*24*7); uid=payload["uid"]; sid=payload["sid"]
    except (BadSignature, SignatureExpired, KeyError): raise HTTPException(401, "Session expired. Sign in again.")
    session=db.get(AuthSession,sid)
    if not session or session.user_id != uid: raise HTTPException(401,"Session expired. Sign in again.")
    expires_at=session.expires_at
    if expires_at.tzinfo is None: expires_at=expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc): raise HTTPException(401,"Session expired. Sign in again.")
    user = db.get(User, uid)
    if not user or not user.is_active: raise HTTPException(401, "Authentication required.")
    return user

def revoke_session(raw_cookie: str | None, user: User, db: Session):
    if not raw_cookie: return
    payload=_serializer().loads(raw_cookie,max_age=60*60*24*7)
    sid=payload.get("sid")
    if sid:
        session=db.query(AuthSession).filter_by(token_id=sid,user_id=user.id).first()
        if session: db.delete(session);db.commit()
