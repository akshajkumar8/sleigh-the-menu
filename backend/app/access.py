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


def set_cookie(response: Response, token: str):
    response.set_cookie(
        COOKIE,
        token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=60 * 60 * 24 * 30,
        secure=False,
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
    return digest


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def now() -> float:
    return time.time()
