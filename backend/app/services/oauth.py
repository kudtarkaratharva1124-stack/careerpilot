"""Account linking through official authorization-code and OpenID Connect endpoints."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import os
import secrets
from typing import Literal
from urllib.parse import unquote, unquote_plus, urlencode, urlsplit

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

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
        "https://www.linkedin.com/oauth",
    ),
    "google": (
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "https://www.googleapis.com/oauth2/v3/certs",
        "https://accounts.google.com",
    ),
}
router = APIRouter(prefix="/api/integrations")
logger = logging.getLogger("uvicorn.error.careerpilot.oauth")
LINKEDIN_USERINFO = "https://api.linkedin.com/v2/userinfo"
PROVIDER_CODES = {
    "access_denied", "invalid_client", "invalid_grant", "invalid_request",
    "invalid_scope", "server_error", "temporarily_unavailable",
    "unauthorized_client", "unsupported_grant_type", "user_cancelled_login",
    "user_cancelled_authorize",
}


class CallbackAccessFilter(logging.Filter):
    def filter(self, record):
        # Uvicorn's access format passes the full request target as argument 2.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            target = unquote(str(args[2])).partition("?")[0].rstrip("/")
            if target.startswith("/api/integrations/") and target.endswith("/callback"):
                return False
        return True


logging.getLogger("uvicorn.access").addFilter(CallbackAccessFilter())


def callback_event(provider, reference, stage, outcome, category="-", status=None):
    level = logging.WARNING if outcome == "failed" else logging.INFO
    logger.log(level, "oauth_callback provider=%s reference=%s stage=%s outcome=%s category=%s upstream_status=%s",
               provider, reference, stage, outcome, category, status if status is not None else "-")


def safe_provider_code(value):
    return value if isinstance(value, str) and value in PROVIDER_CODES else "provider_rejected"



class ProviderError(Exception):
    """Safe provider error without request bodies, headers or response content."""

    def __init__(self, message, *, category="provider_error", status=None):
        super().__init__(message)
        self.category = category
        self.status = status


class ConnectOptions(BaseModel):
    publishing: bool = False
    outgoing_email: bool = False


def utc(now):
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def cipher():
    try:
        return Fernet(os.environ["INTEGRATION_ENCRYPTION_KEY"].encode())
    except (KeyError, ValueError, TypeError):
        raise ProviderError("Configure a valid integration encryption key", category="encryption_key") from None


def configuration(provider):
    prefix = provider.upper()
    values = tuple(os.getenv(f"{prefix}_{key}", "") for key in ("CLIENT_ID", "CLIENT_SECRET", "REDIRECT_URI"))
    url = urlsplit(values[2])
    valid_scheme = url.scheme == "https" or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"})
    if (not all(values) or not valid_scheme or not url.hostname or url.username or url.password
            or url.query or url.fragment or url.path != f"/api/integrations/{provider}/callback"):
        raise ProviderError("OAuth is not configured", category="configuration")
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
                        raise ProviderError("Provider response exceeds the size limit", category="response_size")
                # iter_bytes() has already removed the upstream content encoding.
                headers = httpx.Headers(response.headers)
                headers.pop("content-encoding", None)
                headers.pop("content-length", None)
                return httpx.Response(response.status_code, headers=headers, content=bytes(body))
    except httpx.TimeoutException:
        raise ProviderError("Provider unavailable", category="timeout") from None
    except httpx.DecodingError:
        raise ProviderError("Invalid provider response", category="content_decoding") from None
    except httpx.HTTPError:
        raise ProviderError("Provider unavailable", category="transport") from None


def provider_json(method, url, **kwargs):
    response = provider_request(method, url, **kwargs)
    if not response.is_success:
        try:
            payload = response.json()
            code = payload.get("error") if isinstance(payload, dict) else None
        except ValueError:
            code = None
        raise ProviderError(f"Provider returned HTTP {response.status_code}",
                            category=safe_provider_code(code), status=response.status_code)
    try:
        value = response.json()
        if not isinstance(value, dict):
            raise ValueError
        return value
    except ValueError:
        raise ProviderError("Invalid provider response", category="invalid_json") from None


def public_connection(link):
    if not link:
        return None
    expiry = utc(link.expires_at)
    return {
        "name": link.name, "picture": link.picture, "scopes": link.scopes.split(),
        "expires_at": expiry, "expired": expiry <= datetime.now(timezone.utc),
        "last_sync_at": utc(link.last_sync_at) if link.last_sync_at else None,
    }


def decode_identity(provider, client_id, token, nonce, access=None, *, reference=None):
    _, _, jwks_url, issuer = ENDPOINTS[provider]
    if not isinstance(token, str) or not token:
        raise ProviderError("Invalid provider identity", category="missing_id_token")
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str) or not header["kid"]:
            raise ValueError
    except (ValueError, jwt.PyJWTError):
        raise ProviderError("Invalid provider identity", category="token_header") from None

    try:
        jwks = provider_json("GET", jwks_url)
        key = next(key for key in jwks["keys"] if key.get("kid") == header["kid"])
        verify_key = jwt.PyJWK.from_dict(key, algorithm="RS256").key
    except ProviderError as exc:
        if reference:
            callback_event(provider, reference, "jwks", "failed", exc.category, exc.status)
        raise
    except (AttributeError, KeyError, TypeError, ValueError, StopIteration, jwt.PyJWTError):
        if reference:
            callback_event(provider, reference, "jwks", "failed", "signing_key")
        raise ProviderError("Invalid provider identity", category="signing_key") from None
    if reference:
        callback_event(provider, reference, "jwks", "ok")

    # Pin the live discovery issuer and the exact issuer in LinkedIn's OIDC guide.
    issuers = ((issuer, "https://www.linkedin.com") if provider == "linkedin"
               else (issuer, "accounts.google.com"))
    required = ["iss", "aud", "exp", "iat", "sub"]
    if nonce:
        required.append("nonce")
    try:
        claims = jwt.decode(token, verify_key, algorithms=["RS256"], issuer=issuers, audience=client_id,
                            options={"require": required})
    except jwt.MissingRequiredClaimError:
        raise ProviderError("Invalid provider identity", category="missing_claim") from None
    except jwt.InvalidIssuerError:
        raise ProviderError("Invalid provider identity", category="issuer") from None
    except jwt.InvalidAudienceError:
        raise ProviderError("Invalid provider identity", category="audience") from None
    except jwt.ExpiredSignatureError:
        raise ProviderError("Invalid provider identity", category="expired_id_token") from None
    except (ValueError, TypeError, jwt.PyJWTError):
        raise ProviderError("Invalid provider identity", category="signature_or_claims") from None

    token_nonce = claims.get("nonce")
    if nonce or token_nonce is not None:
        if not nonce or not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce.encode(), nonce.encode()):
            raise ProviderError("Invalid provider identity", category="nonce")
    audience = claims["aud"]
    if claims.get("azp", client_id) != client_id or (
        isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != client_id
    ):
        raise ProviderError("Invalid provider identity", category="authorized_party")
    if not claims["sub"] or len(claims["sub"]) > 255:
        raise ProviderError("Invalid provider identity", category="subject")
    if "at_hash" in claims:
        expected = base64.urlsafe_b64encode(hashlib.sha256((access or "").encode()).digest()[:16]).rstrip(b"=")
        actual = claims["at_hash"]
        if not access or not isinstance(actual, str) or not hmac.compare_digest(actual.encode(), expected):
            raise ProviderError("Invalid provider identity", category="access_token_binding")
    return claims


def granted_scopes(data, requested):
    scope = data.get("scope", requested)
    if not isinstance(scope, str):
        raise ProviderError("Invalid OAuth scopes", category="scope_format")
    granted = unquote_plus(scope).split()
    return " ".join(dict.fromkeys(granted))


def linkedin_profile(data, claims):
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        raise ProviderError("Invalid provider token", category="missing_access_token")
    profile = provider_json("GET", LINKEDIN_USERINFO, headers={"Authorization": f"Bearer {token}"})
    if profile.get("sub") != claims["sub"]:
        raise ProviderError("Invalid provider identity", category="userinfo_subject")
    return {key: profile.get(key) or claims.get(key) for key in ("name", "picture")}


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
        raise ProviderError("Invalid provider token", category="token_payload")
    try:
        lifetime = int(data["expires_in"])
        if not 0 < lifetime <= 366 * 86400:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ProviderError("Invalid token expiry", category="token_expiry") from None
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
        link.scopes = granted_scopes(data, link.scopes)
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

    state = secrets.token_urlsafe(32)
    # LinkedIn's web code flow does not advertise nonce in its ID token contract.
    # An empty marker distinguishes new LinkedIn requests from in-flight nonce-bound ones.
    nonce = secrets.token_urlsafe(32) if provider == "google" else ""
    scopes = ["openid", "profile"]
    extra = {}
    verifier = None
    if provider == "google":
        scopes.extend(["email", GMAIL_SEND if options.outgoing_email else GMAIL_READ])
        extra = {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true", "nonce": nonce}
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
        "scope": " ".join(scopes), "state": state, **extra,
    })}


@router.get("/{provider}/callback")
def callback(provider: Provider, state: str = "", code: str = "", error: str = "", db=Depends(get_db)):
    reference = secrets.token_hex(8)
    if not 32 <= len(state) <= 128:
        callback_event(provider, reference, "state", "failed", "missing_or_malformed")
        raise HTTPException(400, "Invalid or expired authorization")
    digest = hashlib.sha256(state.encode()).hexdigest()
    try:
        transaction = db.execute(update(OAuthTransaction).where(
            OAuthTransaction.state_hash == digest, OAuthTransaction.provider == provider,
            OAuthTransaction.used.is_(False), OAuthTransaction.expires_at > datetime.now(timezone.utc),
        ).values(used=True).returning(OAuthTransaction)).scalar_one_or_none()
        if not transaction:
            callback_event(provider, reference, "state", "failed", "unknown_expired_or_used")
            raise HTTPException(400, "Invalid or expired authorization")
        user_id, origin, nonce, verifier, scopes = (
            transaction.user_id, transaction.return_origin, transaction.nonce,
            transaction.verifier, transaction.scopes,
        )
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        callback_event(provider, reference, "state", "failed", "database")
        raise HTTPException(503, "Authorization is temporarily unavailable") from None

    callback_event(provider, reference, "state", "ok")
    outcome = "failed"
    stage = "authorization"
    try:
        if error or not code or len(code) > 4096:
            raise ProviderError("Authorization declined",
                                category=safe_provider_code(error) if error else "missing_or_malformed_code")
        stage = "configuration"
        client_id, secret, redirect_uri = configuration(provider)
        callback_event(provider, reference, stage, "ok")
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                "client_id": client_id, "client_secret": secret}
        if verifier:
            form["code_verifier"] = verifier
        stage = "token_exchange"
        data = provider_json("POST", ENDPOINTS[provider][1], data=form)
        callback_event(provider, reference, stage, "ok")

        stage = "id_token"
        access = data.get("access_token")
        claims = decode_identity(provider, client_id, data.get("id_token"), nonce,
                                 access if isinstance(access, str) else None, reference=reference)
        callback_event(provider, reference, stage, "ok")
        stage = "scope"
        granted = granted_scopes(data, scopes)
        callback_event(provider, reference, stage, "ok")
        profile = claims
        if provider == "linkedin":
            stage = "userinfo"
            profile = linkedin_profile(data, claims)
            callback_event(provider, reference, stage, "ok")

        stage = "account_binding"
        owner = db.scalar(select(User).filter_by(id=user_id, is_active=True).with_for_update())
        valid = db.scalar(select(OAuthTransaction).filter_by(state_hash=digest, used=True))
        if not owner or not valid:
            raise ProviderError("Authorization was cancelled", category="account_unavailable")
        link = db.get(Integration, (user_id, provider))
        if link and link.subject != claims["sub"]:
            raise ProviderError("Disconnect the current account before linking another", category="different_subject")
        callback_event(provider, reference, stage, "ok")

        stage = "encryption"
        # A fresh authorization can replace a token encrypted under an old key.
        # Retain a prior refresh token only when the provider omitted one and the key still works.
        prior = None
        if link and not data.get("refresh_token"):
            try:
                prior = read_tokens(link)
            except ProviderError:
                callback_event(provider, reference, stage, "failed", "prior_token_unreadable")
        encrypted, expires_at = encode_tokens(data, prior)
        callback_event(provider, reference, stage, "ok")

        stage = "persistence"
        if not link:
            link = Integration(user_id=user_id, provider=provider)
            db.add(link)
        link.subject = claims["sub"]
        link.name = str(profile.get("name") or claims.get("email") or provider)[:320]
        link.picture = safe_picture(profile.get("picture"))
        email = claims.get("email")
        link.email = email[:320] if (provider == "google" and claims.get("email_verified") is True
                                    and isinstance(email, str)) else None
        link.scopes = granted
        link.encrypted_tokens, link.expires_at = encrypted, expires_at
        db.add(AuditLog(user_id=user_id, action="integration.connected", object_type=provider))
        db.commit()
        callback_event(provider, reference, stage, "ok")
        outcome = "connected"
    except ProviderError as exc:
        db.rollback()
        callback_event(provider, reference, stage, "failed", exc.category, exc.status)
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        category = "constraint" if isinstance(exc, IntegrityError) else (
            "database" if isinstance(exc, SQLAlchemyError) else "invalid_value")
        callback_event(provider, reference, stage, "failed", category)
    finally:
        try:
            db.execute(delete(OAuthTransaction).where(OAuthTransaction.state_hash == digest))
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            callback_event(provider, reference, "cleanup", "failed", "database")
    callback_event(provider, reference, "redirect", outcome)
    query = {"section": "Integrations", "provider": provider, "connection": outcome}
    if outcome == "failed":
        query["reference"] = reference
    return RedirectResponse(
        f"{origin}/?{urlencode(query)}", status_code=303,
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
