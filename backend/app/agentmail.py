"""AgentMail REST client. Mock mode records sends and never calls the network."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import quote

import httpx

from .settings import settings
from .tools import ToolNotConfigured, _client, _real

API = "https://api.agentmail.to/v0"
CLIENT_ID = "sleigh-the-menu-chef-santa"
MOCK_SENT: list[dict] = []
MOCK_INBOX: list[dict] = []
_inbox_id: str | None = None


class AgentMailError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


def mock_mode() -> bool:
    key = (settings.agentmail_api_key or "").strip().lower()
    return bool(settings.agentmail_mock) or key.startswith("mock-")


def configured() -> bool:
    return mock_mode() or _real(settings.agentmail_api_key)


def inbox_address() -> str:
    if settings.agentmail_inbox_id and "@" in settings.agentmail_inbox_id:
        return settings.agentmail_inbox_id.strip()
    username = (settings.agentmail_username or "chefsanta").strip() or "chefsanta"
    return f"{username}@agentmail.to"


def reset_mock():
    MOCK_SENT.clear()
    MOCK_INBOX.clear()
    global _inbox_id
    _inbox_id = None


def _headers() -> dict[str, str]:
    key = settings.agentmail_api_key
    if not _real(key):
        raise ToolNotConfigured("not configured: set AGENTMAIL_API_KEY in backend/.env or the process environment")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _error(response: httpx.Response) -> AgentMailError:
    code = None
    message = response.text[:300]
    try:
        body = response.json()
        message = str(body.get("message") or body.get("error") or message)
        code = body.get("code")
        suggestions = body.get("suggestions")
        if suggestions:
            message = f"{message} Available usernames: {', '.join(map(str, suggestions[:5]))}."
    except Exception:  # noqa: BLE001
        pass
    return AgentMailError(message, response.status_code, code)


async def ensure_inbox() -> str:
    """Return the existing Chef Santa inbox. Live mode looks the inbox up and does not create one."""
    global _inbox_id
    if mock_mode():
        _inbox_id = settings.agentmail_inbox_id or inbox_address()
        return _inbox_id
    if _inbox_id:
        return _inbox_id
    wanted = (settings.agentmail_inbox_id or inbox_address()).strip()
    async with _client() as client:
        response = await client.get(f"{API}/inboxes/{quote(wanted, safe='@.')}", headers=_headers())
        if response.status_code == 200:
            data = response.json()
            _inbox_id = data.get("inbox_id") or data.get("email") or wanted
            return _inbox_id
        listed = await client.get(f"{API}/inboxes", headers=_headers(), params={"limit": 20})
    if listed.status_code >= 300:
        raise _error(response if response.status_code >= 300 else listed)
    for item in listed.json().get("inboxes") or []:
        address = (item.get("inbox_id") or item.get("email") or "").lower()
        if address == wanted.lower() or address == inbox_address().lower():
            _inbox_id = item.get("inbox_id") or item.get("email")
            return _inbox_id
    raise AgentMailError(f"inbox {wanted} was not found on this AgentMail account", 404, "not_found")


async def reply_message(message_id: str, text: str, html_body: str, to: str | None = None) -> dict:
    if mock_mode():
        token = secrets.token_hex(6)
        reply_id = f"<mock-reply-{token}@agentmail.to>"
        thread_id = None
        for item in MOCK_SENT:
            if item.get("message_id") == message_id:
                thread_id = item.get("thread_id")
                break
        record = {
            "to": to, "subject": "Re: dinner", "text": text, "html": html_body,
            "message_id": reply_id, "thread_id": thread_id or f"thread-mock-{token}",
            "in_reply_to": message_id, "inbox_id": inbox_address(),
        }
        MOCK_SENT.append(record)
        return {"status": "submitted", "provider_id": reply_id, "message_id": reply_id, "thread_id": record["thread_id"]}
    inbox_id = await ensure_inbox()
    payload: dict[str, Any] = {"text": text, "html": html_body}
    if to:
        payload["to"] = [to]
    async with _client() as client:
        response = await client.post(
            f"{API}/inboxes/{quote(inbox_id, safe='@.')}/messages/{quote(message_id, safe='')}/reply",
            headers=_headers(),
            json=payload,
        )
    if response.status_code >= 300:
        err = _error(response)
        return {"error": f"AgentMail HTTP {err.status}: {err}", "status": err.status, "code": err.code}
    data = response.json()
    return {
        "status": "submitted",
        "provider_id": data.get("message_id"),
        "message_id": data.get("message_id"),
        "thread_id": data.get("thread_id"),
    }


async def send_message(to: str, subject: str, text: str, html_body: str, reply_to: str | None = None) -> dict:
    if mock_mode():
        token = secrets.token_hex(6)
        message_id = f"<mock-{token}@agentmail.to>"
        thread_id = f"thread-mock-{token}"
        record = {
            "to": to, "subject": subject, "text": text, "html": html_body,
            "reply_to": reply_to, "message_id": message_id, "thread_id": thread_id,
            "inbox_id": inbox_address(),
        }
        MOCK_SENT.append(record)
        return {"status": "submitted", "provider_id": message_id, "message_id": message_id, "thread_id": thread_id}
    inbox_id = await ensure_inbox()
    payload: dict[str, Any] = {"to": [to], "subject": subject, "text": text, "html": html_body}
    if reply_to:
        payload["reply_to"] = reply_to
    async with _client() as client:
        response = await client.post(
            f"{API}/inboxes/{quote(inbox_id, safe='@.')}/messages/send",
            headers=_headers(),
            json=payload,
        )
    if response.status_code >= 300:
        err = _error(response)
        return {"error": f"AgentMail HTTP {err.status}: {err}", "status": err.status, "code": err.code}
    data = response.json()
    return {
        "status": "submitted",
        "provider_id": data.get("message_id"),
        "message_id": data.get("message_id"),
        "thread_id": data.get("thread_id"),
    }


async def list_messages(limit: int = 20) -> list[dict]:
    if mock_mode():
        return list(MOCK_INBOX)
    inbox_id = await ensure_inbox()
    async with _client() as client:
        response = await client.get(
            f"{API}/inboxes/{quote(inbox_id, safe='@.')}/messages",
            headers=_headers(),
            params={"limit": max(1, min(int(limit), 50))},
        )
    if response.status_code >= 300:
        raise _error(response)
    return list(response.json().get("messages") or [])


async def get_message(message_id: str) -> dict:
    if mock_mode():
        for item in MOCK_INBOX:
            if item.get("message_id") == message_id:
                return item
        raise AgentMailError("message not found", 404)
    inbox_id = await ensure_inbox()
    async with _client() as client:
        response = await client.get(
            f"{API}/inboxes/{quote(inbox_id, safe='@.')}/messages/{quote(message_id, safe='')}",
            headers=_headers(),
        )
    if response.status_code >= 300:
        raise _error(response)
    return response.json()


def verify_webhook(payload: bytes, headers: dict[str, str], secret: str | None = None, tolerance: int = 300) -> dict:
    """Verify a Svix-signed AgentMail webhook and return the parsed payload."""
    secret = secret if secret is not None else settings.agentmail_webhook_secret
    if not secret:
        raise AgentMailError("AGENTMAIL_WEBHOOK_SECRET is not set")
    lowered = {str(k).lower(): str(v) for k, v in headers.items()}
    msg_id = lowered.get("svix-id") or lowered.get("webhook-id") or ""
    timestamp = lowered.get("svix-timestamp") or lowered.get("webhook-timestamp") or ""
    signature = lowered.get("svix-signature") or lowered.get("webhook-signature") or ""
    if not (msg_id and timestamp and signature):
        raise AgentMailError("missing webhook signature headers")
    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise AgentMailError("invalid webhook timestamp") from exc
    if abs(time.time() - ts) > tolerance:
        raise AgentMailError("webhook timestamp is outside the allowed window")
    raw_secret = secret[6:] if secret.startswith("whsec_") else secret
    try:
        key = base64.b64decode(raw_secret)
    except Exception as exc:  # noqa: BLE001
        raise AgentMailError("webhook secret is not valid base64") from exc
    signed = f"{msg_id}.{timestamp}.".encode() + payload
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    offered = []
    for part in signature.split():
        if "," in part:
            version, value = part.split(",", 1)
            if version == "v1":
                offered.append(value)
    if not any(hmac.compare_digest(expected, value) for value in offered):
        raise AgentMailError("webhook signature did not match")
    try:
        return json.loads(payload.decode())
    except json.JSONDecodeError as exc:
        raise AgentMailError("webhook payload is not JSON") from exc


def sign_webhook(payload: bytes, secret: str, msg_id: str = "msg_test", timestamp: int | None = None) -> dict[str, str]:
    """Build Svix headers for tests."""
    timestamp = int(time.time() if timestamp is None else timestamp)
    raw_secret = secret[6:] if secret.startswith("whsec_") else secret
    key = base64.b64decode(raw_secret)
    signed = f"{msg_id}.{timestamp}.".encode() + payload
    digest = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    return {"svix-id": msg_id, "svix-timestamp": str(timestamp), "svix-signature": f"v1,{digest}"}
