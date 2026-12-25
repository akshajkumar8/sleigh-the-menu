"""Persistent, atomic abuse counters and dinner retention."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from .settings import settings
from .store import _db, _lock

with _lock:
    _db.executescript("""
    CREATE TABLE IF NOT EXISTS rate_counters (
        scope TEXT, key TEXT, kind TEXT, window TEXT, count INTEGER,
        PRIMARY KEY (scope, key, kind, window)
    );
    """)
    _db.commit()


def utc_day(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).strftime("%Y-%m-%d")


def utc_hour(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).strftime("%Y-%m-%dT%H")


def current(scope: str, key: str, kind: str, window: str) -> int:
    with _lock:
        row = _db.execute(
            "SELECT count FROM rate_counters WHERE scope=? AND key=? AND kind=? AND window=?",
            (scope, key, kind, window),
        ).fetchone()
    return int(row[0]) if row else 0


def consume(scope: str, key: str, kind: str, limit: int, window: str | None = None) -> bool:
    """Increment a counter only when it is still below limit. Returns False when the limit is already reached."""
    if limit < 0:
        return True
    window = window or utc_day()
    with _lock:
        _db.execute("BEGIN IMMEDIATE")
        try:
            row = _db.execute(
                "SELECT count FROM rate_counters WHERE scope=? AND key=? AND kind=? AND window=?",
                (scope, key, kind, window),
            ).fetchone()
            used = int(row[0]) if row else 0
            if used >= limit:
                _db.execute("COMMIT")
                return False
            if row:
                _db.execute(
                    "UPDATE rate_counters SET count=count+1 WHERE scope=? AND key=? AND kind=? AND window=?",
                    (scope, key, kind, window),
                )
            else:
                _db.execute(
                    "INSERT INTO rate_counters (scope,key,kind,window,count) VALUES (?,?,?,?,1)",
                    (scope, key, kind, window),
                )
            _db.execute("COMMIT")
            return True
        except Exception:
            _db.execute("ROLLBACK")
            raise


def _count_locked(scope: str, key: str, kind: str, window: str) -> int:
    row = _db.execute(
        "SELECT count FROM rate_counters WHERE scope=? AND key=? AND kind=? AND window=?",
        (scope, key, kind, window),
    ).fetchone()
    return int(row[0]) if row else 0


def _increment_locked(scope: str, key: str, kind: str, window: str, used: int) -> None:
    if used:
        _db.execute(
            "UPDATE rate_counters SET count=count+1 WHERE scope=? AND key=? AND kind=? AND window=?",
            (scope, key, kind, window),
        )
    else:
        _db.execute(
            "INSERT INTO rate_counters (scope,key,kind,window,count) VALUES (?,?,?,?,1)",
            (scope, key, kind, window),
        )


def consume_live_dinner(owner: str, ip: str | None, host_limit: int, ip_limit: int | None = None) -> str | None:
    """Consume host and optional IP live-dinner quotas together.

    Returns None on success, or 'host' / 'ip' when that limit is already reached.
    Neither counter is incremented unless both checks pass.
    """
    window = utc_day()
    with _lock:
        _db.execute("BEGIN IMMEDIATE")
        try:
            host_used = 0
            if host_limit >= 0:
                host_used = _count_locked("host", owner, "live_dinner", window)
                if host_used >= host_limit:
                    _db.execute("COMMIT")
                    return "host"
            ip_used = 0
            if ip_limit is not None and ip_limit >= 0 and ip:
                ip_used = _count_locked("ip", ip, "live_dinner", window)
                if ip_used >= ip_limit:
                    _db.execute("COMMIT")
                    return "ip"
            if host_limit >= 0:
                _increment_locked("host", owner, "live_dinner", window, host_used)
            if ip_limit is not None and ip_limit >= 0 and ip:
                _increment_locked("ip", ip, "live_dinner", window, ip_used)
            _db.execute("COMMIT")
            return None
        except Exception:
            _db.execute("ROLLBACK")
            raise


def release_live_dinner(owner: str, ip: str | None = None) -> None:
    """Undo a live-dinner quota consume when dinner creation fails after the counters moved."""
    window = utc_day()
    with _lock:
        _db.execute("BEGIN IMMEDIATE")
        try:
            for scope, key in (("host", owner), ("ip", ip)):
                if not key:
                    continue
                used = _count_locked(scope, key, "live_dinner", window)
                if used <= 1:
                    _db.execute(
                        "DELETE FROM rate_counters WHERE scope=? AND key=? AND kind=? AND window=?",
                        (scope, key, "live_dinner", window),
                    )
                elif used > 1:
                    _db.execute(
                        "UPDATE rate_counters SET count=count-1 WHERE scope=? AND key=? AND kind=? AND window=?",
                        (scope, key, "live_dinner", window),
                    )
            _db.execute("COMMIT")
        except Exception:
            _db.execute("ROLLBACK")
            raise


def consume_email(kind: str = "email") -> bool:
    if not settings.email_sending_enabled or settings.demo_only:
        return False
    return consume("global", "all", kind, settings.daily_email_sends)


def remaining_emails() -> int:
    used = current("global", "all", "email", utc_day())
    return max(0, settings.daily_email_sends - used)


def purge_expired_dinners() -> int:
    from . import dinners

    days = max(1, int(settings.retention_days))
    cutoff = time.time() - days * 86400
    rows = dinners._q("SELECT id FROM dinners WHERE COALESCE(updated, created) < ?", (cutoff,))
    for (did,) in rows:
        dinners.delete_dinner(did)
    return len(rows)
