"""Host email verification and Cloudflare Turnstile checks for live invitations."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

import httpx

from fastapi import Request, Response

from . import access, dinners, limits
from .guests import valid_email
from .settings import settings
from .store import _db, _lock

TURNSTILE_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

with _lock:
    _db.executescript("""
    CREATE TABLE IF NOT EXISTS host_verifications (
        dinner_id TEXT PRIMARY KEY, email TEXT, code_hash TEXT, expires REAL,
        attempts INTEGER, verified INTEGER, sent REAL
    );
    CREATE TABLE IF NOT EXISTS host_remembered (
        token_hash TEXT PRIMARY KEY, email TEXT NOT NULL, expires REAL NOT NULL,
        created REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
    );
    """)
    cols = {r[1] for r in _db.execute("PRAGMA table_info(dinners)").fetchall()}
    for col, decl in (("host_email", "TEXT"), ("host_verified", "INTEGER"), ("proceed_available", "INTEGER")):
        if col not in cols:
            _db.execute(f"ALTER TABLE dinners ADD COLUMN {col} {decl}")
    _db.commit()


REMEMBER_COOKIE = "sleigh_host_verify"


def _secret() -> str:
    return settings.session_secret or dinners.ensure_secret()


def _hash_code(dinner_id: str, code: str) -> str:
    return hmac.new(_secret().encode(), f"{dinner_id}:{code}".encode(), hashlib.sha256).hexdigest()


def _hash_remember_token(token: str) -> str:
    return hmac.new(_secret().encode(), f"host-verify:{token}".encode(), hashlib.sha256).hexdigest()


def remember_seconds() -> int:
    days = max(1, int(getattr(settings, "host_verify_remember_days", 30) or 30))
    return days * 24 * 60 * 60


def required() -> bool:
    return bool(settings.require_host_verification) and not settings.demo_only


def is_verified(dinner_id: str) -> bool:
    if not required():
        return True
    row = dinners._q("SELECT host_verified FROM dinners WHERE id=?", (dinner_id,))
    return bool(row and row[0][0])


def host_email(dinner_id: str) -> str | None:
    row = dinners._q("SELECT host_email FROM dinners WHERE id=?", (dinner_id,))
    return row[0][0] if row and row[0][0] else None


def public_state(dinner_id: str) -> dict:
    verified = is_verified(dinner_id) if dinners.mode(dinner_id) == "live" else True
    return {
        "required": required() and dinners.mode(dinner_id) == "live",
        "verified": verified,
        "email": host_email(dinner_id),
        "remembered": bool(verified and dinners.mode(dinner_id) == "live"),
        "turnstile_site_key": settings.turnstile_site_key or None,
    }


def read_remember_token(request: Request) -> str | None:
    token = (request.cookies.get(REMEMBER_COOKIE) or "").strip()
    return token or None


def remembered_record(token: str | None) -> dict | None:
    if not token:
        return None
    rows = dinners._q(
        "SELECT email, expires, revoked FROM host_remembered WHERE token_hash=?",
        (_hash_remember_token(token),),
    )
    if len(rows) != 1:
        return None
    email, expires, revoked = rows[0]
    if revoked or time.time() >= float(expires):
        return None
    return {"email": email, "expires": float(expires)}


def remembered_email(request: Request) -> str | None:
    record = remembered_record(read_remember_token(request))
    return record["email"] if record else None


def set_remember_cookie(response: Response, token: str, request: Request | None = None):
    response.set_cookie(
        REMEMBER_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=remember_seconds(),
        secure=access.cookie_secure(request),
    )


def clear_remember_cookie(response: Response, request: Request | None = None):
    response.delete_cookie(
        REMEMBER_COOKIE,
        path="/",
        httponly=True,
        samesite="lax",
        secure=access.cookie_secure(request),
    )


def issue_remembered(email: str) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    dinners._x(
        "INSERT INTO host_remembered (token_hash,email,expires,created,revoked) VALUES (?,?,?,?,0)",
        (_hash_remember_token(token), email.lower(), now + remember_seconds(), now),
    )
    return token


def revoke_token(token: str | None):
    if not token:
        return
    dinners._x("UPDATE host_remembered SET revoked=1 WHERE token_hash=?", (_hash_remember_token(token),))


def revoke_request(request: Request):
    revoke_token(read_remember_token(request))


def sync_remembered(request: Request, dinner_id: str):
    """Apply a still-valid remembered verification to this dinner. Never extends expiry."""
    if dinners.mode(dinner_id) != "live" or not required():
        return
    if is_verified(dinner_id):
        return
    record = remembered_record(read_remember_token(request))
    if not record:
        return
    current = (host_email(dinner_id) or "").lower()
    if current and current != record["email"]:
        return
    dinners._x(
        "UPDATE dinners SET host_email=?, host_verified=1, updated=? WHERE id=?",
        (record["email"], time.time(), dinner_id),
    )


def forget_dinner(dinner_id: str):
    dinners._x(
        "UPDATE dinners SET host_verified=0, updated=? WHERE id=?",
        (time.time(), dinner_id),
    )


async def verify_turnstile(token: str | None, ip: str | None) -> bool:
    secret = (settings.turnstile_secret_key or "").strip()
    if not secret:
        return not settings.public_deployment
    if not token:
        return False
    payload = {"secret": secret, "response": token}
    if ip:
        payload["remoteip"] = ip
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(TURNSTILE_URL, data=payload)
    if response.status_code >= 300:
        return False
    return bool(response.json().get("success"))


async def start(dinner_id: str, email: str, ip: str, turnstile_token: str | None = None) -> dict:
    if dinners.mode(dinner_id) != "live":
        return {"ok": False, "error": "Demonstration mode does not send verification email."}
    if not settings.live_mode_enabled or settings.demo_only:
        return {"ok": False, "error": "Live planning is turned off."}
    if not await verify_turnstile(turnstile_token, ip):
        return {"ok": False, "error": "The anti-abuse check did not succeed. Try again."}
    address = (email or "").strip().lower()
    if not valid_email(address):
        return {"ok": False, "error": "Enter a valid host email address."}
    if not limits.consume("ip", ip or "unknown", "verify_attempt", settings.max_verification_attempts_per_hour, limits.utc_hour()):
        return {"ok": False, "error": "Too many verification attempts. Wait and try again."}
    if not limits.consume("host", address, "verify_email", settings.max_verification_emails_per_hour, limits.utc_hour()):
        return {"ok": False, "error": "Too many verification emails were sent to that address. Wait and try again."}
    if not limits.consume_email():
        return {"ok": False, "error": "The daily email allowance has been reached. Invitations are paused."}
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = time.time()
    dinners._x(
        "INSERT INTO host_verifications (dinner_id,email,code_hash,expires,attempts,verified,sent) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(dinner_id) DO UPDATE SET email=excluded.email, code_hash=excluded.code_hash, expires=excluded.expires, "
        "attempts=0, verified=0, sent=excluded.sent",
        (dinner_id, address, _hash_code(dinner_id, code), now + settings.verification_code_ttl_seconds, 0, 0, now),
    )
    dinners._x("UPDATE dinners SET host_email=?, host_verified=0, updated=? WHERE id=?", (address, now, dinner_id))
    from . import mailbox

    text = (
        "Your Sleigh the Menu verification code is "
        f"{code}. It expires in 10 minutes and can be used once.\n\n"
        "If you did not start a Christmas dinner, you can ignore this email.\n"
    )
    html_body = (
        "<p>Your Sleigh the Menu verification code is "
        f"<strong>{code}</strong>.</p>"
        "<p>It expires in 10 minutes and can be used once.</p>"
    )
    result = await mailbox.deliver(address, "Your Sleigh the Menu verification code", text, html_body, mailbox.reply_inbox() or "")
    if result.get("error"):
        return {"ok": False, "error": "The verification email could not be sent."}
    return {"ok": True, "email": address}


def confirm(dinner_id: str, code: str, ip: str) -> dict:
    if not limits.consume("ip", ip or "unknown", "verify_attempt", settings.max_verification_attempts_per_hour, limits.utc_hour()):
        return {"ok": False, "error": "Too many verification attempts. Wait and try again."}
    row = dinners._q(
        "SELECT email, code_hash, expires, attempts, verified FROM host_verifications WHERE dinner_id=?",
        (dinner_id,),
    )
    if not row:
        return {"ok": False, "error": "Request a verification code first."}
    email, code_hash, expires, attempts, verified = row[0]
    if verified:
        return {"ok": True, "email": email}
    if attempts >= 5:
        return {"ok": False, "error": "That verification code can no longer be used. Request a new one."}
    dinners._x("UPDATE host_verifications SET attempts=attempts+1 WHERE dinner_id=?", (dinner_id,))
    offered = (code or "").strip()
    if time.time() > float(expires) or not hmac.compare_digest(code_hash, _hash_code(dinner_id, offered)):
        return {"ok": False, "error": "That verification code is invalid or expired."}
    dinners._x("UPDATE host_verifications SET verified=1, code_hash=? WHERE dinner_id=?", (_hash_code(dinner_id, secrets.token_hex(8)), dinner_id))
    dinners._x("UPDATE dinners SET host_verified=1, host_email=?, updated=? WHERE id=?", (email, time.time(), dinner_id))
    return {"ok": True, "email": email, "remember_token": issue_remembered(email)}
