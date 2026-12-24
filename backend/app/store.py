"""SQLite session store (legacy generic /sessions endpoints; dinners live in dinners.py)."""
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .settings import settings

_db_path = Path(settings.db_path)
if _db_path.parent and str(_db_path.parent) not in {".", ""}:
    _db_path.parent.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()
_db = sqlite3.connect(str(_db_path), check_same_thread=False, timeout=10)
_db.execute("PRAGMA journal_mode=WAL")
_db.execute("PRAGMA busy_timeout=5000")
_db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, bot_id TEXT, created REAL)")
_db.execute("CREATE TABLE IF NOT EXISTS messages (n INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, msg TEXT, created REAL)")
_db.commit()


def create_session(bot_id: str) -> dict:
    sid = uuid.uuid4().hex
    with _lock:
        _db.execute("INSERT INTO sessions VALUES (?,?,?)", (sid, bot_id, time.time()))
        _db.commit()
    return {"id": sid, "bot_id": bot_id}


def get_session(sid: str) -> dict | None:
    with _lock:
        r = _db.execute("SELECT id, bot_id, created FROM sessions WHERE id=?", (sid,)).fetchone()
    return {"id": r[0], "bot_id": r[1], "created": r[2]} if r else None


def add_message(sid: str, msg: dict):
    with _lock:
        _db.execute("INSERT INTO messages (session_id, msg, created) VALUES (?,?,?)", (sid, json.dumps(msg), time.time()))
        _db.commit()


def history(sid: str) -> list[dict]:
    with _lock:
        rows = _db.execute("SELECT msg FROM messages WHERE session_id=? ORDER BY n", (sid,)).fetchall()
    return [json.loads(r[0]) for r in rows]
