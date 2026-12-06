"""Account linking through official authorization-code and OpenID Connect endpoints."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import secrets
from typing import Literal
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from ..db import get_db
from ..models import AuditLog, AutomationRecord, Integration, OAuthTransaction, User
from ..security import current_user

Provider = Literal["linkedin", "google"]
GMAIL_READ = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND = "https://www.googleapis.com/auth/gmail.send"
LINKEDIN_WRITE = "w_member_social"
ENDPOINTS = {
    "linkedin": (
        "https://www.linkedin.com/oauth/v2/authorization",
        "https://www.linkedin.com/oauth/v2/accessToken",
        "https://www.linkedin.com/oauth/openid/jwks",
        "https://www.linkedin.com",
    ),
    "google": (
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "https://www.googleapis.com/oauth2/v3/certs",
        "https://accounts.google.com",
    ),
}
router = APIRouter(prefix="/api/integrations")


class ProviderError(Exception):
    """Safe provider error without request bodies, headers or response content."""


class ConnectOptions(BaseModel):
    publishing: bool = False
    outgoing_email: bool = False


def utc(now):
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def cipher():
    try:
        return Fernet(os.environ["INTEGRATION_ENCRYPTION_KEY"].encode())
    except (KeyError, ValueError, TypeError):
        raise ProviderError("Configure a valid integration encryption key") from None


def configuration(provider):
    prefix = provider.upper()
    values = tuple(os.getenv(f"{prefix}_{key}", "") for key in ("CLIENT_ID", "CLIENT_SECRET", "REDIRECT_URI"))
    url = urlsplit(values[2])
    valid_scheme = url.scheme == "https" or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"})
    if (not all(values) or not valid_scheme or not url.hostname or url.username or url.password
            or url.query or url.fragment or url.path != f"/api/integrations/{provider}/callback"):
        raise ProviderError("OAuth is not configured")
    cipher()
    return values


def configured(provider):
    try:
        configuration(provider)
        return True
    except (ProviderError, ValueError):
        return False


def provider_request(method, url, **kwargs):
    try:
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client:
            with client.stream(method, url, **kwargs) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > 2_000_000:
                        raise ProviderError("Provider response exceeds the size limit")
                # iter_bytes() has already removed the upstream content encoding.
                headers = httpx.Headers(response.headers)
                headers.pop("content-encoding", None)
                headers.pop("content-length", None)
                return httpx.Response(response.status_code, headers=headers, content=bytes(body))
    except httpx.HTTPError:
        raise ProviderError("Provider unavailable") from None


def provider_json(method, url, **kwargs):
    response = provider_request(method, url, **kwargs)
    if not response.is_success:
        raise ProviderError(f"Provider returned HTTP {response.status_code}")
    try:
        value = response.json()
        if not isinstance(value, dict):
            raise ValueError
        return value
    except ValueError:
        raise ProviderError("Invalid provider response") from None


def public_connection(link):
    if not link:
        return None
    expiry = utc(link.expires_at)
    return {
        "name": link.name, "picture": link.picture, "scopes": link.scopes.split(),
        "expires_at": expiry, "expired": expiry <= datetime.now(timezone.utc),
        "last_sync_at": utc(link.last_sync_at) if link.last_sync_at else None,
    }


def decode_identity(provider, client_id, token, nonce):
    _, _, jwks_url, issuer = ENDPOINTS[provider]
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise ValueError
        jwks = provider_json("GET", jwks_url)
        key = next(key for key in jwks["keys"] if key["kid"] == header["kid"])
        claims = jwt.decode(
            token, jwt.PyJWK.from_dict(key, algorithm="RS256").key, algorithms=["RS256"],
            issuer=(issuer, "accounts.google.com") if provider == "google" else issuer, audience=client_id,
            options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
        )
        if not hmac.compare_digest(claims["nonce"], nonce) or not claims["sub"]:
            raise ValueError
        audience = claims["aud"]
        if claims.get("azp", client_id) != client_id or (
            isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != client_id
        ):
            raise ValueError
        if len(claims["sub"]) > 255:
            raise ValueError
        return claims
    except (KeyError, TypeError, ValueError, StopIteration, jwt.PyJWTError):
        raise ProviderError("Invalid provider identity") from None


def safe_picture(value):
    if not isinstance(value, str) or len(value) > 2000:
        return None
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if parsed.scheme == "https" and not parsed.username and not parsed.password and (
        host == "licdn.com" or host.endswith(".licdn.com") or host.endswith(".googleusercontent.com")
    ):
        return value
    return None


def encode_tokens(data, prior=None):
    access = data.get("access_token")
    refresh = data.get("refresh_token") or (prior or {}).get("refresh_token")
    if not isinstance(access, str) or not access or (refresh and not isinstance(refresh, str)):
        raise ProviderError("Invalid provider token")
    try:
        lifetime = int(data["expires_in"])
        if not 0 < lifetime <= 366 * 86400:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ProviderError("Invalid token expiry") from None
    encrypted = cipher().encrypt(json.dumps({"access_token": access, "refresh_token": refresh}).encode()).decode()
    return encrypted, datetime.now(timezone.utc) + timedelta(seconds=lifetime)


def read_tokens(link):
    try:
        return json.loads(cipher().decrypt(link.encrypted_tokens.encode()))
    except (InvalidToken, ValueError):
        raise ProviderError("Reconnect the integration") from None


def access_token(link):
    client_id, secret, _ = configuration(link.provider)
    tokens = read_tokens(link)
    if utc(link.expires_at) > datetime.now(timezone.utc) + timedelta(seconds=45):
        return tokens["access_token"]
    if not tokens.get("refresh_token"):
        raise ProviderError("Integration expired; reconnect the account")
    data = provider_json("POST", ENDPOINTS[link.provider][1], data={
        "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
        "client_id": client_id, "client_secret": secret,
    })
    link.encrypted_tokens, link.expires_at = encode_tokens(data, tokens)
    if isinstance(data.get("scope"), str):
        link.scopes = data["scope"]
    return data["access_token"]


@router.get("")
def connections(db=Depends(get_db), user=Depends(current_user)):
    return {
        provider: {"configured": configured(provider),
                   "connection": public_connection(db.get(Integration, (user.id, provider)))}
        for provider in ENDPOINTS
    }


@router.post("/{provider}/connect")
def connect(provider: Provider, options: ConnectOptions, request: Request,
            db=Depends(get_db), user=Depends(current_user)):
    try:
        client_id, _, callback = configuration(provider)
    except (ProviderError, ValueError):
        raise HTTPException(503, "This integration is unavailable") from None
    allowed = os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
    origin = request.headers.get("origin")
    if origin not in {value.strip() for value in allowed}:
        raise HTTPException(403, "Origin not allowed")

    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    scopes = ["openid", "profile"]
    extra = {}
    verifier = None
    if provider == "google":
        scopes.extend(["email", GMAIL_SEND if options.outgoing_email else GMAIL_READ])
        extra = {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}
        verifier = secrets.token_urlsafe(48)
        extra.update(code_challenge_method="S256", code_challenge=base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="))
    elif options.publishing:
        scopes.append(LINKEDIN_WRITE)
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    pending = db.scalar(select(OAuthTransaction).filter_by(user_id=user.id, provider=provider))
    now = datetime.now(timezone.utc)
    if pending and utc(pending.expires_at) > now + timedelta(minutes=9, seconds=45):
        raise HTTPException(429, "Wait 15 seconds before reconnecting")
    if pending:
        db.delete(pending)
        db.flush()
    db.add(OAuthTransaction(
        user_id=user.id, provider=provider, state_hash=hashlib.sha256(state.encode()).hexdigest(),
        nonce=nonce, verifier=verifier, scopes=" ".join(scopes), return_origin=origin,
        expires_at=now + timedelta(minutes=10),
    ))
    db.commit()
    return {"authorization_url": ENDPOINTS[provider][0] + "?" + urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": callback,
        "scope": " ".join(scopes), "state": state, "nonce": nonce, **extra,
    })}


@router.get("/{provider}/callback")
def callback(provider: Provider, state: str = "", code: str = "", error: str = "", db=Depends(get_db)):
    if not 32 <= len(state) <= 128:
        raise HTTPException(400, "Invalid or expired authorization")
    digest = hashlib.sha256(state.encode()).hexdigest()
    transaction = db.execute(update(OAuthTransaction).where(
        OAuthTransaction.state_hash == digest, OAuthTransaction.provider == provider,
        OAuthTransaction.used.is_(False), OAuthTransaction.expires_at > datetime.now(timezone.utc),
    ).values(used=True).returning(OAuthTransaction)).scalar_one_or_none()
    if not transaction:
        raise HTTPException(400, "Invalid or expired authorization")
    user_id, origin, nonce, verifier, scopes = (
        transaction.user_id, transaction.return_origin, transaction.nonce,
        transaction.verifier, transaction.scopes,
    )
    db.commit()

    outcome = "failed"
    try:
        if error or not code or len(code) > 4096:
            raise ProviderError("Authorization declined")
        client_id, secret, redirect_uri = configuration(provider)
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                "client_id": client_id, "client_secret": secret}
        if verifier:
            form["code_verifier"] = verifier
        data = provider_json("POST", ENDPOINTS[provider][1], data=form)
        claims = decode_identity(provider, client_id, data.get("id_token"), nonce)
        granted = data.get("scope", scopes)
        if not isinstance(granted, str):
            raise ProviderError("Invalid OAuth scopes")

        owner = db.scalar(select(User).filter_by(id=user_id, is_active=True).with_for_update())
        valid = db.scalar(select(OAuthTransaction).filter_by(state_hash=digest, used=True))
        if not owner or not valid:
            raise ProviderError("Authorization was cancelled")
        link = db.get(Integration, (user_id, provider))
        prior = read_tokens(link) if link and link.subject == claims["sub"] else None
        encrypted, expires_at = encode_tokens(data, prior)
        if not link:
            link = Integration(user_id=user_id, provider=provider)
            db.add(link)
        elif link.subject != claims["sub"]:
            raise ProviderError("Disconnect the current account before linking another")
        link.subject = claims["sub"]
        link.name = str(claims.get("name") or claims.get("email") or provider)[:320]
        link.picture = safe_picture(claims.get("picture"))
        email = claims.get("email")
        link.email = email[:320] if (provider == "google" and claims.get("email_verified") is True
                                    and isinstance(email, str)) else None
        link.scopes = granted
        link.encrypted_tokens, link.expires_at = encrypted, expires_at
        db.add(AuditLog(user_id=user_id, action="integration.connected", object_type=provider))
        db.commit()
        outcome = "connected"
    except (ProviderError, IntegrityError, ValueError):
        db.rollback()
    finally:
        db.execute(delete(OAuthTransaction).where(OAuthTransaction.state_hash == digest))
        db.commit()
    return RedirectResponse(
        f"{origin}/?section=Integrations&provider={provider}&connection={outcome}", status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.delete("/{provider}")
def disconnect(provider: Provider, db=Depends(get_db), user=Depends(current_user)):
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    link = db.get(Integration, (user.id, provider))
    tokens = None
    if link:
        if provider == "google":
            try:
                tokens = read_tokens(link)
            except ProviderError:
                pass
        db.delete(link)
    db.execute(delete(OAuthTransaction).filter_by(user_id=user.id, provider=provider))
    if provider == "google":
        db.execute(delete(AutomationRecord).where(
            AutomationRecord.user_id == user.id, AutomationRecord.kind.in_(("gmail_state", "email_event", "email_digest")),
        ))
    db.add(AuditLog(user_id=user.id, action="integration.disconnected", object_type=provider))
    db.commit()
    revoked = False
    if tokens:
        try:
            revoked = provider_request("POST", "https://oauth2.googleapis.com/revoke", data={
                "token": tokens.get("refresh_token") or tokens["access_token"],
            }).is_success
        except ProviderError:
            pass
    return {"disconnected": True, "provider_revoked": revoked}
