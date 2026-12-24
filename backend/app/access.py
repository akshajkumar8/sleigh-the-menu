"""Anonymous host sessions. A dinner id alone is not authorization."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request, Response

from . import dinners
from .settings import settings

COOKIE = "sleigh_session"


def _secret() -> str:
    if settings.session_secret:
        return settings.session_secret
    return dinners.ensure_secret()


def hash_token(token: str) -> str:
    return hmac.new(_secret().encode(), token.encode(), hashlib.sha256).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def read_token(request: Request) -> str | None:
    return request.cookies.get(COOKIE)


def cookie_secure(request: Request | None = None) -> bool:
    if settings.cookie_secure or settings.public_deployment:
        return True
    if request is None:
        return False
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").split(",")[0].strip().lower()
    return proto == "https"


def set_cookie(response: Response, token: str, request: Request | None = None):
    response.set_cookie(
        COOKIE,
        token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=60 * 60 * 24 * 30,
        secure=cookie_secure(request),
    )


def owner_hash(request: Request) -> str | None:
    token = read_token(request)
    return hash_token(token) if token else None


def require_owner(request: Request, dinner_id: str) -> str:
    if not dinners.exists(dinner_id):
        raise HTTPException(404, "dinner not found")
    digest = owner_hash(request)
    if not digest or not dinners.owned_by(dinner_id, digest):
        raise HTTPException(404, "dinner not found")
    from . import hostverify

    hostverify.sync_remembered(request, dinner_id)
    return digest


def trust_proxy() -> bool:
    return bool(settings.trust_proxy or settings.public_deployment)


def client_ip(request: Request) -> str:
    if trust_proxy():
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def allowed_origins() -> set[str]:
    origins = {o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()}
    if settings.public_base_url:
        origins.add(settings.public_base_url.strip().rstrip("/"))
    return origins


def origin_allowed(request: Request) -> bool:
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if not origin:
        return True
    host = request.headers.get("host") or request.url.netloc
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    same = {f"{proto}://{host}", f"https://{host}", f"http://{host}"}
    return origin in allowed_origins() or origin in same


def now() -> float:
    return time.time()
