"""Bounded retries for transient model failures."""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Awaitable, Callable

log = logging.getLogger("sleigh.retry")

MAX_ATTEMPTS = 4
BASE_DELAY = 1.0
MAX_DELAY = 20.0

_cooldown_until = 0.0
_gate = asyncio.Lock()


def _status_code(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    return code if isinstance(code, int) else None


def _headers(exc: BaseException) -> dict:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or getattr(exc, "headers", None) or {}
    try:
        return {str(key).lower(): value for key, value in dict(headers).items()}
    except Exception:  # noqa: BLE001
        return {}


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
    headers = _headers(exc)
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def request_id(exc: BaseException | None = None, response: Any = None) -> str | None:
    for source in (exc, response, getattr(exc, "response", None) if exc is not None else None):
        if source is None:
            continue
        value = getattr(source, "request_id", None) or getattr(source, "_request_id", None)
        if value:
            return str(value)[:80]
        headers = getattr(source, "headers", None)
        if headers:
            try:
                mapped = {str(key).lower(): value for key, value in dict(headers).items()}
            except Exception:  # noqa: BLE001
                mapped = {}
            for key in ("x-request-id", "x-xai-request-id", "request-id"):
                if mapped.get(key):
                    return str(mapped[key])[:80]
    if exc is not None:
        headers = _headers(exc)
        for key in ("x-request-id", "x-xai-request-id", "request-id"):
            if headers.get(key):
                return str(headers[key])[:80]
    return None


def rate_limit_headers(exc: BaseException) -> dict[str, str]:
    headers = _headers(exc)
    keep = {}
    for key, value in headers.items():
        if key == "retry-after" or key.startswith("x-ratelimit") or key.startswith("x-rate-limit"):
            keep[key] = str(value)[:40]
    return keep


def usage_summary(response: Any) -> dict[str, int]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    out = {}
    for key in ("input_tokens", "output_tokens", "total_tokens", "prompt_tokens", "completion_tokens"):
        value = getattr(usage, key, None)
        if isinstance(value, int):
            out[key] = value
    return out


def backoff_seconds(attempt: int, retry_after: float | None = None) -> float:
    if retry_after is not None:
        delay = min(MAX_DELAY, retry_after)
    else:
        delay = min(MAX_DELAY, BASE_DELAY * (2 ** attempt))
    jitter = random.uniform(0, delay * 0.25)
    return delay + jitter


def note_rate_limit(delay: float) -> None:
    global _cooldown_until
    _cooldown_until = max(_cooldown_until, time.monotonic() + max(0.0, delay))


async def wait_for_cooldown() -> None:
    async with _gate:
        delay = _cooldown_until - time.monotonic()
    if delay > 0:
        await asyncio.sleep(delay)


def log_diagnostics(label: str, *, kind: str, attempt: int, latency_ms: float, exc: BaseException | None = None, response: Any = None) -> None:
    payload = {
        "label": label,
        "kind": kind,
        "attempt": attempt,
        "latency_ms": round(latency_ms, 1),
        "status": _status_code(exc) if exc is not None else 200,
        "request_id": request_id(exc, response),
        "rate_limit": rate_limit_headers(exc) if exc is not None else {},
        "usage": usage_summary(response) if response is not None else {},
        "error": type(exc).__name__ if exc is not None else None,
    }
    if kind == "ok":
        log.info("model_call %s", payload)
    else:
        log.warning("model_call %s", payload)


async def call_with_retry(fn: Callable[[], Awaitable[Any]], *, label: str = "model") -> Any:
    last: BaseException | None = None
    for attempt in range(MAX_ATTEMPTS):
        await wait_for_cooldown()
        started = time.perf_counter()
        try:
            result = await fn()
            log_diagnostics(label, kind="ok", attempt=attempt + 1, latency_ms=(time.perf_counter() - started) * 1000, response=result)
            return result
        except Exception as exc:  # noqa: BLE001
            last = exc
            kind = classify_model_error(exc)
            latency_ms = (time.perf_counter() - started) * 1000
            log_diagnostics(label, kind=kind, attempt=attempt + 1, latency_ms=latency_ms, exc=exc)
            if kind not in {"rate_limit", "transient"} or attempt == MAX_ATTEMPTS - 1:
                raise
            delay = backoff_seconds(attempt, retry_after_seconds(exc) if kind == "rate_limit" else None)
            if kind == "rate_limit":
                note_rate_limit(delay)
            log.warning("%s retrying in %.2fs", label, delay)
            await asyncio.sleep(delay)
    assert last is not None
    raise last
