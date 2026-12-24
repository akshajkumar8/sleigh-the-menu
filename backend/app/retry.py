"""Bounded retries for transient model failures."""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Any, Awaitable, Callable

log = logging.getLogger("sleigh.retry")

MAX_ATTEMPTS = 4
BASE_DELAY = 1.0
MAX_DELAY = 20.0


def _status_code(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    return code if isinstance(code, int) else None


def _error_text(exc: BaseException) -> str:
    parts = [type(exc).__name__, str(exc)]
    body = getattr(exc, "body", None)
    if body:
        parts.append(str(body))
    response = getattr(exc, "response", None)
    text = getattr(response, "text", None)
    if text:
        parts.append(str(text)[:500])
    return " ".join(parts).lower()


def classify_model_error(exc: BaseException) -> str:
    """Return rate_limit, quota, transient, or fatal."""
    text = _error_text(exc)
    status = _status_code(exc)
    quota_markers = (
        "insufficient_quota",
        "exceeded your current quota",
        "credit balance",
        "out of credits",
        "billing",
        "payment required",
    )
    if status == 402 or any(marker in text for marker in quota_markers):
        return "quota"
    if status == 429 or "ratelimit" in type(exc).__name__.lower() or "error code: 429" in text or "rate limit" in text:
        return "rate_limit"
    if status in {500, 502, 503, 504} or "timeout" in text or "temporarily unavailable" in text:
        return "transient"
    return "fatal"


def retry_after_seconds(exc: BaseException) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or getattr(exc, "headers", None) or {}
    raw = None
    if headers:
        raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def backoff_seconds(attempt: int, retry_after: float | None = None) -> float:
    if retry_after is not None:
        delay = min(MAX_DELAY, retry_after)
    else:
        delay = min(MAX_DELAY, BASE_DELAY * (2 ** attempt))
    jitter = random.uniform(0, delay * 0.25)
    return delay + jitter


async def call_with_retry(fn: Callable[[], Awaitable[Any]], *, label: str = "model") -> Any:
    last: BaseException | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            return await fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            kind = classify_model_error(exc)
            log.warning("%s failure kind=%s attempt=%s/%s error=%s", label, kind, attempt + 1, MAX_ATTEMPTS, exc)
            if kind not in {"rate_limit", "transient"} or attempt == MAX_ATTEMPTS - 1:
                raise
            delay = backoff_seconds(attempt, retry_after_seconds(exc) if kind == "rate_limit" else None)
            log.warning("%s retrying in %.2fs", label, delay)
            await asyncio.sleep(delay)
    assert last is not None
    raise last
