"""Dinner resource: state + persisted event log (SQLite). Every mutation emits an event row;
the SSE endpoint just tails the events table, so reload == GET state + resume from last_event_id."""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timezone

from bots import BOTS
from .recipes import (
    categorize,
    classify_link,
    dumps as dump_recipe,
    grocery_url,
    link_label,
    loads as load_recipe,
    minutes_label,
    naturalize_recipe,
)
from .store import _db, _lock

COURSES = ["starter", "main", "side", "dessert"]  # lowercase keys, same as the frontend data-course attributes
DEFAULT_STATUS = "Waiting on the wish list"
SEED_CHAT = "Tell me who's coming for Christmas Dinner! Share their email addresses, your serving time and a budget if you have one."
SEED_HQ = [  # same intro lines the frontend showed before a plan started
    ("communicator", "Once the guest list lands, I'll write a check-in for each person and bring the replies back."),
    ("chef", "No guest list yet. I'll draft the menu as soon as the replies arrive."),
    ("shopper", "I'll build the cart when the ingredient list is ready."),
]

with _lock:
    _db.executescript("""
    CREATE TABLE IF NOT EXISTS dinners (id TEXT PRIMARY KEY, title TEXT, serve_time TEXT, guests TEXT, budget REAL, status TEXT, created REAL);
    CREATE TABLE IF NOT EXISTS chat (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, role TEXT, author TEXT, text TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS hq (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, bot TEXT, bot_display TEXT, text TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS courses (dinner_id TEXT, course TEXT, dish TEXT, minutes INTEGER, cost REAL, PRIMARY KEY (dinner_id, course));
    CREATE TABLE IF NOT EXISTS events (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, type TEXT, data TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS cart (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, course TEXT, item TEXT, quantity TEXT, price REAL, store TEXT, url TEXT, note TEXT);
    CREATE TABLE IF NOT EXISTS recipes (dinner_id TEXT, course TEXT, recipe TEXT, PRIMARY KEY (dinner_id, course));
    CREATE TABLE IF NOT EXISTS items (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, item TEXT);
    CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS guest_rows (
        id TEXT PRIMARY KEY, dinner_id TEXT, name TEXT, email TEXT, attendance TEXT, reply_json TEXT,
        status TEXT, clarification_count INTEGER, updated REAL
    );
    CREATE TABLE IF NOT EXISTS invitations (
        id TEXT PRIMARY KEY, dinner_id TEXT, guest_id TEXT, recipient TEXT, token TEXT, status TEXT,
        provider_id TEXT, failure TEXT, retries INTEGER, submitted REAL, message_id TEXT, thread_id TEXT
    );
    CREATE TABLE IF NOT EXISTS processed_mail (message_id TEXT PRIMARY KEY, dinner_id TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS quarantine (message_id TEXT PRIMARY KEY, reason TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS usage_log (n INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, dinner_id TEXT, ip TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS inbound_replies (
        message_id TEXT PRIMARY KEY, dinner_id TEXT, guest_id TEXT, body TEXT, received REAL
    );
    CREATE TABLE IF NOT EXISTS acknowledgments (
        id TEXT PRIMARY KEY, dinner_id TEXT, guest_id TEXT, inbound_message_id TEXT,
        fingerprint TEXT, status TEXT, provider_id TEXT, created REAL, updated REAL,
        UNIQUE(dinner_id, inbound_message_id)
    );
    """)
    cols = {r[1] for r in _db.execute("PRAGMA table_info(dinners)").fetchall()}
    for col, decl in (
        ("owner_hash", "TEXT"), ("mode", "TEXT"), ("host_name", "TEXT"), ("event_date", "TEXT"),
        ("workflow", "TEXT"), ("invites_confirmed", "INTEGER"), ("updated", "REAL"), ("model_calls", "INTEGER"),
        ("cuisine", "TEXT"), ("diner_count", "INTEGER"), ("host_attending", "INTEGER"), ("revision", "INTEGER"),
        ("timezone", "TEXT"), ("current_error", "TEXT"), ("completion_revision", "INTEGER"),
        ("host_email", "TEXT"), ("host_verified", "INTEGER"), ("proceed_available", "INTEGER"),
        ("message_count", "INTEGER"), ("shop_lock", "REAL"), ("authorized_emails", "TEXT"),
    ):
        if col not in cols:
            _db.execute(f"ALTER TABLE dinners ADD COLUMN {col} {decl}")
    cart_cols = {r[1] for r in _db.execute("PRAGMA table_info(cart)").fetchall()}
    for col, decl in (("owned", "INTEGER"), ("category", "TEXT"), ("price_status", "TEXT")):
        if col not in cart_cols:
            _db.execute(f"ALTER TABLE cart ADD COLUMN {col} {decl}")
    inv_cols = {r[1] for r in _db.execute("PRAGMA table_info(invitations)").fetchall()}
    for col, decl in (("thread_id", "TEXT"), ("last_inbound_id", "TEXT"), ("asked_questions", "TEXT")):
        if col not in inv_cols:
            _db.execute(f"ALTER TABLE invitations ADD COLUMN {col} {decl}")
    _db.commit()


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _q(sql: str, args=()):
    with _lock:
        return _db.execute(sql, args).fetchall()


def _x(sql: str, args=()):
    with _lock:
        cur = _db.execute(sql, args)
        _db.commit()
        return cur.lastrowid


def exists(did: str) -> bool:
    return bool(_q("SELECT 1 FROM dinners WHERE id=?", (did,)))


def create(owner_hash: str | None = None, mode: str = "live") -> str:
    did = uuid.uuid4().hex[:12]
    now = time.time()
    # Serve time stays a suggestion until the host confirms it. Budget stays unset until the host names one.
    _x(
        "INSERT INTO dinners (id,title,serve_time,guests,budget,status,created,owner_hash,mode,workflow,invites_confirmed,updated,model_calls) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (did, "Christmas Dinner", "6:30 PM", "[]", None, DEFAULT_STATUS, now, owner_hash, mode, "collecting", 0, now, 0),
    )
    _x("UPDATE dinners SET host_attending=1, revision=1, timezone=? WHERE id=?", ("America/Chicago", did))
    greeting = SEED_CHAT if mode != "demo" else (
        "This is a demonstration. The guests are fictional, no email is sent, and no paid model is called. "
        "Say start and I'll run the example Christmas dinner."
    )
    add_chat(did, "assistant", "Chef Santa", greeting)
    for bot, txt in SEED_HQ:
        post_hq(did, bot, txt)
    return did


def owned_by(did: str, owner_hash: str) -> bool:
    row = _q("SELECT owner_hash FROM dinners WHERE id=?", (did,))
    return bool(row) and row[0][0] == owner_hash


def mode(did: str) -> str:
    row = _q("SELECT mode FROM dinners WHERE id=?", (did,))
    return (row[0][0] if row and row[0][0] else "live")


def claim_shop_job(did: str) -> bool:
    """Atomically mark a dinner as having one active shopping job."""
    with _lock:
        cur = _db.execute(
            "UPDATE dinners SET shop_lock=? WHERE id=? AND (shop_lock IS NULL OR shop_lock=0)",
            (time.time(), did),
        )
        _db.commit()
        return cur.rowcount == 1


def release_shop_job(did: str) -> None:
    _x("UPDATE dinners SET shop_lock=NULL WHERE id=?", (did,))


def shop_job_locked(did: str) -> bool:
    row = _q("SELECT shop_lock FROM dinners WHERE id=?", (did,))
    return bool(row and row[0][0])


def dinner_ids() -> list[str]:
    return [row[0] for row in _q("SELECT id FROM dinners")]


def workflow(did: str) -> str:
    row = _q("SELECT workflow FROM dinners WHERE id=?", (did,))
    return (row[0][0] if row and row[0][0] else "collecting")


def set_workflow(did: str, value: str):
    _x("UPDATE dinners SET workflow=?, updated=? WHERE id=?", (value, time.time(), did))


def ensure_secret() -> str:
    row = _q("SELECT v FROM meta WHERE k='session_secret'")
    if row:
        return row[0][0]
    import secrets
    value = secrets.token_urlsafe(32)
    _x("INSERT OR IGNORE INTO meta (k,v) VALUES ('session_secret', ?)", (value,))
    row = _q("SELECT v FROM meta WHERE k='session_secret'")
    return row[0][0]


def bump_model_calls(did: str) -> int:
    _x("UPDATE dinners SET model_calls=COALESCE(model_calls,0)+1 WHERE id=?", (did,))
    return _q("SELECT COALESCE(model_calls,0) FROM dinners WHERE id=?", (did,))[0][0]


def model_calls(did: str) -> int:
    return _q("SELECT COALESCE(model_calls,0) FROM dinners WHERE id=?", (did,))[0][0]


def emit(did: str, type_: str, data: dict) -> int:
    return _x("INSERT INTO events (dinner_id,type,data,ts) VALUES (?,?,?,?)", (did, type_, json.dumps(data), time.time()))


def events_after(did: str, after: int, limit: int = 500) -> list[dict]:
    rows = _q("SELECT n,type,data FROM events WHERE dinner_id=? AND n>? ORDER BY n LIMIT ?", (did, after, limit))
    return [{"id": n, "type": t, "data": json.loads(d)} for n, t, d in rows]


def last_event_id(did: str) -> int:
    return _q("SELECT COALESCE(MAX(n),0) FROM events WHERE dinner_id=?", (did,))[0][0]


def current_error(did: str) -> dict | None:
    row = _q("SELECT current_error FROM dinners WHERE id=?", (did,))
    if not row or not row[0][0]:
        return None
    try:
        return json.loads(row[0][0])
    except json.JSONDecodeError:
        return None


def set_error(did: str, message: str, *, scope: str = "kitchen", retry: str | None = None, detail: str | None = None) -> dict:
    payload = {
        "message": message,
        "scope": scope,
        "retry": retry,
        "recoverable": bool(retry),
        "detail": detail,
        "event_id": last_event_id(did),
    }
    _x("UPDATE dinners SET current_error=?, updated=? WHERE id=?", (json.dumps(payload), time.time(), did))
    emit(did, "error.updated", payload)
    return payload


def clear_error(did: str, scope: str | None = None) -> None:
    current = current_error(did)
    if not current:
        return
    if scope and current.get("scope") not in {scope, "kitchen"} and not (scope == "shopping" and current.get("scope") == "shopping"):
        if current.get("scope") != scope:
            return
    _x("UPDATE dinners SET current_error=NULL, updated=? WHERE id=?", (time.time(), did))
    emit(did, "error.cleared", {"scope": current.get("scope")})


def completion_revision(did: str) -> int | None:
    row = _q("SELECT completion_revision FROM dinners WHERE id=?", (did,))
    if not row or row[0][0] is None:
        return None
    return int(row[0][0])


def set_completion_revision(did: str, revision: int) -> None:
    _x("UPDATE dinners SET completion_revision=? WHERE id=?", (int(revision), did))


def prune_tokens(did: str):
    _x("DELETE FROM events WHERE dinner_id=? AND type='chat.token'", (did,))


# ---- chat / hq ---------------------------------------------------------------
def add_chat(did: str, role: str, author: str, text: str, quick: bool = False) -> dict:
    """quick=True marks a mid-run Chef Santa reply (event only): the UI must not let it replace the live streaming bubble."""
    ts = time.time()
    n = _x("INSERT INTO chat (dinner_id,role,author,text,ts) VALUES (?,?,?,?,?)", (did, role, author, text, ts))
    m = {"id": f"m{n}", "role": role, "author": author, "text": text, "ts": iso(ts)}
    emit(did, "chat.message", {**m, "quick": True} if quick else m)
    return m


def replace_chat_text(did: str, message_n: int, text: str) -> None:
    _x("UPDATE chat SET text=? WHERE dinner_id=? AND n=?", (text, did, message_n))
    emit(did, "status.updated", {"text": public_status(did)})


def replace_hq_text(did: str, message_n: int, text: str) -> None:
    _x("UPDATE hq SET text=? WHERE dinner_id=? AND n=?", (text, did, message_n))
    emit(did, "status.updated", {"text": public_status(did)})


def last_completion_chat(did: str) -> tuple[int, str] | None:
    rows = _q(
        "SELECT n, text FROM chat WHERE dinner_id=? AND role='assistant' AND author='Chef Santa' ORDER BY n DESC",
        (did,),
    )
    for n, text in rows:
        lowered = (text or "").lower()
        if "merry christmas" in lowered and ("shopping list" in lowered or "four courses" in lowered):
            return int(n), text
    return None


def last_completion_shopper(did: str) -> tuple[int, str] | None:
    rows = _q("SELECT n, text FROM hq WHERE dinner_id=? AND bot='shopper' ORDER BY n DESC", (did,))
    for n, text in rows:
        lowered = (text or "").lower()
        if "shopping list" in lowered and ("priced" in lowered or "estimated total" in lowered or "unavailable" in lowered):
            return int(n), text
    return None


def post_hq(did: str, bot: str, text: str) -> dict:
    last = _q("SELECT bot, text FROM hq WHERE dinner_id=? ORDER BY n DESC LIMIT 1", (did,))
    if last and last[0][0] == bot and last[0][1] == text:
        row = _q("SELECT n, bot_display, ts FROM hq WHERE dinner_id=? ORDER BY n DESC LIMIT 1", (did,))[0]
        return {"id": f"h{row[0]}", "bot": bot, "bot_display": row[1], "text": text, "ts": iso(row[2])}
    ts = time.time()
    disp = BOTS[bot].name if bot in BOTS else bot
    n = _x("INSERT INTO hq (dinner_id,bot,bot_display,text,ts) VALUES (?,?,?,?,?)", (did, bot, disp, text, ts))
    m = {"id": f"h{n}", "bot": bot, "bot_display": disp, "text": text, "ts": iso(ts)}
    emit(did, "hq.message", m)
    return m


# ---- menu / status -----------------------------------------------------------
def parse_clock(value) -> tuple[int, int] | None:
    """'18:30' | '6:30 PM' | '7pm' | '7 PM' -> (hour24, minute)."""
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([ap]m)?\s*$", str(value), re.I)
    if not m:
        return None
    h, mi, mer = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if mer == "pm" and h < 12:
        h += 12
    if mer == "am" and h == 12:
        h = 0
    return (h, mi) if 0 <= h < 24 and 0 <= mi < 60 else None


def clock_label(hm: tuple[int, int]) -> str:
    """Same format as the frontend's clockLabel(): '6:30 PM', '7 PM'."""
    h, m = hm
    shown = h % 12 or 12
    suffix = "PM" if h >= 12 else "AM"
    return f"{shown}:{m:02d} {suffix}" if m else f"{shown} {suffix}"


def menu(did: str) -> dict:
    d = _q("SELECT title,serve_time,guests,budget FROM dinners WHERE id=?", (did,))[0]
    cs = {c: (dish, mins, cost) for c, dish, mins, cost in _q("SELECT course,dish,minutes,cost FROM courses WHERE dinner_id=?", (did,))}
    stored_recipes = {course: naturalize_recipe(load_recipe(raw)) for course, raw in _q("SELECT course, recipe FROM recipes WHERE dinner_id=?", (did,))}
    courses = []
    for c in COURSES:
        dish, mins, cost = cs.get(c, (None, None, None))
        recipe = stored_recipes.get(c) or {}
        time_label = recipe.get("time_label") or (minutes_label(fallback=mins) if mins is not None else None)
        courses.append({
            "course": c, "label": c.capitalize(), "dish": dish, "name": dish, "minutes": mins, "cost": cost,
            "time_label": time_label, "has_recipe": bool(recipe),
        })
    cart = cart_state(did)
    by_course: dict[str, float] = {}
    cart_courses = {it["course"] for it in cart["items"]}
    unpriced_courses = set()
    for it in cart["items"]:
        if it.get("owned"):
            continue
        if it.get("price") is None:
            unpriced_courses.add(it["course"])
            continue
        by_course[it["course"]] = round(by_course.get(it["course"], 0) + float(it["price"]), 2)
    for c in courses:  # priced cart lines replace the Chef estimate; unknown prices keep it
        if c["course"] not in cart_courses:
            c["cost_status"] = "estimated" if c["cost"] is not None else None
            continue
        if c["course"] in by_course:
            c["cost"] = by_course[c["course"]]
            c["cost_status"] = "estimated"
        elif c["course"] in unpriced_courses:
            c["cost_status"] = "unavailable"
        else:
            c["cost"] = 0
            c["cost_status"] = "owned"
    # budget math: cart total when the cart has items, else the course costs
    total = cart["purchase_total"] if cart["items"] else round(sum(c["cost"] or 0 for c in courses), 2)
    budget = d[3]
    remaining = None if budget is None else round(budget - total, 2)
    prices_complete = not cart.get("unpriced_count")
    hm = parse_clock(d[1]) if d[1] else None
    guests = json.loads(d[2])
    return {"title": d[0], "serve_time": d[1], "serve_time_24h": f"{hm[0]:02d}:{hm[1]:02d}" if hm else None,
            "guests": guests, "guest_count": diner_count(did) or len(guests), "courses": courses,
            "total": total, "budget": budget, "remaining": remaining,
            "over_budget": remaining is not None and remaining < 0,
            "prices_complete": prices_complete,
            "within_budget": bool(prices_complete and remaining is not None and remaining >= 0),
            "is_empty": not any(c["dish"] for c in courses)}


CART_COURSES = COURSES + ["other"]


def _present_quantity(item: str, quantity: str | None) -> str:
    text = str(quantity or "")
    if "milk" in (item or "").lower() and "gallon" in text.lower():
        return "1 quart"
    text = re.sub(r"\s*\(recipe uses about 1\.5 cups\)", "", text, flags=re.I).strip()
    return text


def _present_note(item: str, note: str | None) -> str | None:
    text = (note or "").strip()
    if not text:
        return None
    text = re.sub(r"\s*Not a peanut product\.?", "", text, flags=re.I)
    text = re.sub(r"(?:,?\s*)?(?:about\s+)?(?:\$\s*\d+(?:\.\d{2})?|\d+(?:\.\d+)?\s*cents?(?:\s*/\s*lb)?)", "", text, flags=re.I)
    text = re.sub(r"\s{2,}", " ", text)
    text = re.sub(r"\s+,", ",", text)
    text = re.sub(r"\.\s*\.", ".", text)
    text = re.sub(r",\s*\.", ".", text)
    text = text.strip(" ,;.")
    if text:
        text += "."
    lowered = text.lower()
    if any(token in lowered for token in ("peanut-free", "no peanut", "peanuts not listed", "does not contain", "allergen-free")):
        if "milk" in (item or "").lower():
            return "Buy one quart. Verify the carton and packaging before serving."
        return "Verify ingredients, packaging, and cross-contact before serving."
    return text or None


def _sanitize_cart_row(did: str, n: int, item: str, quantity: str | None, store: str | None, url: str | None, note: str | None) -> tuple[str, str | None, str | None]:
    quantity = _present_quantity(item, quantity)
    url = grocery_url(store, item, quantity, url) if (url or store or item) else url
    note = _present_note(item, note)
    _x("UPDATE cart SET quantity=?, url=?, note=? WHERE dinner_id=? AND n=?", (quantity, url, note, did, n))
    return quantity, url, note


def _cart_item(row) -> dict:
    n, course, item, quantity, price, store, url, note, owned, category, price_status = row
    quantity = _present_quantity(item, quantity)
    url = grocery_url(store, item, quantity, url) if (url or item) else url
    kind = classify_link(url)
    status = price_status or ("unavailable" if price is None else "estimated")
    if status not in {"estimated", "verified", "unavailable"}:
        status = "unavailable" if price is None else "estimated"
    if price is None:
        status = "unavailable"
    elif status == "verified":
        status = "estimated"
    return {
        "id": f"c{n}",
        "course": course,
        "item": item,
        "quantity": quantity,
        "price": None if price is None else float(price),
        "store": store,
        "url": url,
        "note": _present_note(item, note),
        "owned": bool(owned),
        "category": categorize(item),
        "price_status": status,
        "link_kind": kind,
        "link_label": link_label(kind, store),
        "package_size": quantity,
    }


def cart_state(did: str) -> dict:
    rows = _q(
        "SELECT n,course,item,quantity,price,store,url,note,owned,category,price_status FROM cart WHERE dinner_id=? ORDER BY n",
        (did,),
    )
    for row in rows:
        n, _course, item, quantity, _price, store, url, note, *_rest = row
        presented_qty = _present_quantity(item, quantity)
        presented_url = grocery_url(store, item, presented_qty, url) if (url or item) else url
        presented_note = _present_note(item, note)
        if presented_qty != quantity or presented_url != url or presented_note != note:
            _sanitize_cart_row(did, n, item, quantity, store, url, note)
    rows = _q(
        "SELECT n,course,item,quantity,price,store,url,note,owned,category,price_status FROM cart WHERE dinner_id=? ORDER BY n",
        (did,),
    )
    items = [_cart_item(row) for row in rows]
    priced = [i for i in items if i["price"] is not None]
    purchase = [i for i in priced if not i["owned"]]
    owned = [i for i in items if i["owned"]]
    unpriced = [i for i in items if i["price"] is None]
    purchase_total = round(sum(i["price"] for i in purchase), 2)
    recipe_total = round(sum(i["price"] for i in priced), 2)
    return {
        "items": items,
        "total": purchase_total,
        "purchase_total": purchase_total,
        "recipe_total": recipe_total,
        "owned_count": len(owned),
        "unpriced_count": len(unpriced),
        "prices_complete": not unpriced,
        "item_count": len(items),
    }


def _emit_cart(did: str):
    emit(did, "cart.updated", cart_state(did))
    emit(did, "menu.updated", menu(did))  # totals/remaining follow the cart


def set_cart_item(did: str, course: str, item: str, quantity, price, store=None, url=None, note=None, category=None, price_status=None) -> dict:
    course = str(course).strip().lower()
    if course not in CART_COURSES:
        raise ValueError(f"course must be one of {CART_COURSES}")
    if not str(item).strip():
        raise ValueError("item is required")
    if url is not None and url != "" and not re.match(r"^https?://", str(url)):
        raise ValueError("url must be an http(s) retailer page; never invent a product ID")
    quantity = _present_quantity(str(item), str(quantity))
    url = grocery_url(store, str(item), str(quantity), url) if (url or store or item) else url
    note = _present_note(str(item), note)
    if price is None or price == "":
        price_value = None
        price_status = price_status or "unavailable"
    else:
        price_value = float(price)
        if price_value < 0:
            raise ValueError("price must be >= 0")
        price_status = price_status or "estimated"
    category = categorize(str(item), category)
    q = _q("SELECT n, owned FROM cart WHERE dinner_id=? AND lower(item)=lower(?)", (did, item))
    if q:
        _x(
            "UPDATE cart SET course=?, quantity=?, price=?, store=?, url=?, note=?, category=?, price_status=? WHERE n=?",
            (course, str(quantity), price_value, store, url, note, category, price_status, q[0][0]),
        )
    else:
        _x(
            "INSERT INTO cart (dinner_id,course,item,quantity,price,store,url,note,owned,category,price_status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (did, course, str(item).strip(), str(quantity), price_value, store, url, note, 0, category, price_status),
        )
    _emit_cart(did)
    return cart_state(did)


def set_owned(did: str, item_id: str, owned: bool) -> dict:
    raw = str(item_id)[1:] if str(item_id).startswith("c") else str(item_id)
    if not raw.isdigit():
        raise ValueError("unknown cart item")
    row = _q("SELECT n FROM cart WHERE dinner_id=? AND n=?", (did, int(raw)))
    if not row:
        raise ValueError("unknown cart item")
    _x("UPDATE cart SET owned=? WHERE dinner_id=? AND n=?", (1 if owned else 0, did, int(raw)))
    _emit_cart(did)
    return cart_state(did)


def clear_cart(did: str, course=None) -> dict:
    if course:
        _x("DELETE FROM cart WHERE dinner_id=? AND course=?", (did, str(course).strip().lower()))
    else:
        _x("DELETE FROM cart WHERE dinner_id=?", (did,))
    _emit_cart(did)
    return cart_state(did)


WORKFLOW_STATUS = {
    "awaiting_confirmation": "Waiting for invitation confirmation",
    "awaiting_replies": "Waiting for guest replies",
    "reviewing_preferences": "Reviewing guest preferences",
    "awaiting_clarification": "Waiting for a clearer guest reply",
    "preparing_menu": "Preparing the menu",
    "finding_groceries": "Finding groceries",
    "dinner_ready": "Dinner ready",
}
STALE_STATUS = {
    "awaiting_replies": ("invitation confirmation", "waiting for your guest list", "waiting on the wish list"),
    "reviewing_preferences": ("invitation confirmation", "waiting for your guest list"),
    "awaiting_clarification": ("invitation confirmation", "waiting for your guest list"),
    "preparing_menu": ("invitation confirmation", "waiting for guest replies", "waiting for your guest list"),
    "finding_groceries": ("invitation confirmation", "waiting for the menu", "waiting for guest replies"),
    "dinner_ready": ("waiting for", "on hold", "unresolved", "invitation confirmation"),
}


def status(did: str) -> str:
    return _q("SELECT status FROM dinners WHERE id=?", (did,))[0][0]


def public_status(did: str) -> str:
    stored = status(did)
    workflow_ = workflow(did)
    lowered = (stored or "").lower()
    if workflow_ == "dinner_ready":
        return "Dinner ready"
    if workflow_ == "awaiting_confirmation":
        return WORKFLOW_STATUS["awaiting_confirmation"]
    if any(phrase in lowered for phrase in STALE_STATUS.get(workflow_, ())):
        return WORKFLOW_STATUS.get(workflow_, stored)
    return stored


def set_status(did: str, text: str):
    if status(did) != text:
        _x("UPDATE dinners SET status=? WHERE id=?", (text, did))
        emit(did, "status.updated", {"text": public_status(did)})


def set_meta(did: str, title=None, serve_time=None, guests=None, budget=None) -> dict:
    if title is not None:
        _x("UPDATE dinners SET title=? WHERE id=?", (title, did))
    if serve_time is not None:
        hm = parse_clock(serve_time)
        _x("UPDATE dinners SET serve_time=? WHERE id=?", (clock_label(hm) if hm else str(serve_time), did))
    if guests is not None:
        _x("UPDATE dinners SET guests=? WHERE id=?", (json.dumps(list(guests)), did))
    if budget is not None:
        _x("UPDATE dinners SET budget=? WHERE id=?", (float(budget), did))
    m = menu(did)
    emit(did, "menu.updated", m)
    return m


def clear_courses(did: str):
    _x("UPDATE courses SET dish=NULL, minutes=NULL, cost=NULL WHERE dinner_id=?", (did,))
    emit(did, "menu.updated", menu(did))


def set_recipe(did: str, recipe: dict) -> dict:
    course = str(recipe.get("course") or "").strip().lower()
    if course not in COURSES:
        raise ValueError(f"course must be one of {COURSES}")
    previous = get_recipe(did, course)
    recipe = naturalize_recipe(recipe) or recipe
    _x("INSERT OR REPLACE INTO recipes (dinner_id, course, recipe) VALUES (?,?,?)", (did, course, dump_recipe(recipe)))
    if previous and previous.get("dish") and recipe.get("dish") and previous.get("dish") != recipe.get("dish"):
        clear_cart(did, course)
    emit(did, "menu.updated", menu(did))
    return recipe


def get_recipe(did: str, course: str) -> dict | None:
    row = _q("SELECT recipe FROM recipes WHERE dinner_id=? AND course=?", (did, str(course).strip().lower()))
    if not row:
        return None
    recipe = naturalize_recipe(load_recipe(row[0][0]))
    if recipe:
        _x("INSERT OR REPLACE INTO recipes (dinner_id, course, recipe) VALUES (?,?,?)", (did, str(course).strip().lower(), dump_recipe(recipe)))
    return recipe


def list_recipes(did: str) -> dict:
    return {course: recipe for course in COURSES if (recipe := get_recipe(did, course))}


def list_recipes_readonly(did: str) -> dict:
    """Return naturalized recipes without writing them back to SQLite."""
    stored = {}
    for course, raw in _q("SELECT course, recipe FROM recipes WHERE dinner_id=?", (did,)):
        recipe = naturalize_recipe(load_recipe(raw))
        if recipe:
            stored[course] = recipe
    return stored


def set_course(did: str, course: str, dish=None, minutes=None, cost=None) -> dict:
    name = str(course).strip().lower()
    if name not in COURSES:
        raise ValueError(f"course must be one of {COURSES}")
    previous = _q("SELECT dish FROM courses WHERE dinner_id=? AND course=?", (did, name))
    _x("INSERT OR IGNORE INTO courses (dinner_id,course) VALUES (?,?)", (did, name))
    for col, val in (("dish", dish), ("minutes", minutes), ("cost", cost)):
        if val is not None:
            _x(f"UPDATE courses SET {col}=? WHERE dinner_id=? AND course=?", (val, did, name))
    if dish and previous and previous[0][0] and previous[0][0] != dish:
        _x("DELETE FROM recipes WHERE dinner_id=? AND course=?", (did, name))
        _x("DELETE FROM cart WHERE dinner_id=? AND course=?", (did, name))
        _emit_cart(did)
    m = menu(did)
    emit(did, "menu.updated", m)
    if all(c["dish"] for c in m["courses"]) and (m["guests"] or guest_list(did)):
        count = diner_count(did) or len(m["guests"]) or len(guest_list(did))
        set_status(did, f"Menu set for {count} diner{'s' if count != 1 else ''}")
        set_workflow(did, "finding_groceries")
    return m


def diner_count(did: str) -> int | None:
    row = _q("SELECT diner_count FROM dinners WHERE id=?", (did,))
    if row and row[0][0]:
        return int(row[0][0])
    guests = guest_list(did)
    host = _q("SELECT host_attending FROM dinners WHERE id=?", (did,))
    host_n = 1 if not host or host[0][0] in (None, 1) else 0
    return (len(guests) + host_n) if guests else None


def bump_revision(did: str) -> int:
    _x("UPDATE dinners SET revision=COALESCE(revision,1)+1, updated=? WHERE id=?", (time.time(), did))
    row = _q("SELECT COALESCE(revision,1) FROM dinners WHERE id=?", (did,))
    return int(row[0][0]) if row else 1


def revision(did: str) -> int:
    row = _q("SELECT COALESCE(revision,1) FROM dinners WHERE id=?", (did,))
    return int(row[0][0]) if row else 1


def set_dinner_details(did: str, **fields):
    allowed = {"cuisine", "diner_count", "host_attending", "host_name", "event_date", "timezone"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return
    cols = ", ".join(f"{k}=?" for k in updates)
    _x(f"UPDATE dinners SET {cols}, updated=? WHERE id=?", (*updates.values(), time.time(), did))
    bump_revision(did)


def dinner_details(did: str) -> dict:
    row = _q(
        "SELECT host_name, event_date, cuisine, diner_count, host_attending, timezone, revision FROM dinners WHERE id=?",
        (did,),
    )
    if not row:
        return {}
    host_name, event_date, cuisine, diners, host_attending, timezone, rev = row[0]
    return {
        "host_name": host_name,
        "event_date": event_date,
        "cuisine": cuisine,
        "diner_count": diners or diner_count(did),
        "host_attending": True if host_attending in (None, 1) else False,
        "timezone": timezone or "America/Chicago",
        "revision": rev or 1,
    }


def confirmation_payload(did: str) -> dict | None:
    if workflow(did) != "awaiting_confirmation":
        return None
    details = dinner_details(did)
    menu_ = menu(did)
    guests = [{"name": g["name"] or "Guest", "email": g["email"]} for g in guest_list(did)]
    return {
        "needed": True,
        "title": menu_["title"],
        "event_date": details.get("event_date"),
        "serve_time": menu_["serve_time"],
        "host_name": details.get("host_name"),
        "diner_count": details.get("diner_count"),
        "budget": menu_["budget"],
        "cuisine": details.get("cuisine"),
        "guests": guests,
    }


def store_inbound(message_id: str, dinner_id: str, guest_id: str, body: str):
    _x(
        "INSERT OR IGNORE INTO inbound_replies (message_id,dinner_id,guest_id,body,received) VALUES (?,?,?,?,?)",
        (message_id, dinner_id, guest_id, body, time.time()),
    )


def delete_inbound(message_id: str):
    if message_id:
        _x("DELETE FROM inbound_replies WHERE message_id=?", (message_id,))


def inbound_replies(did: str, guest_id: str | None = None) -> list[dict]:
    if guest_id:
        rows = _q(
            "SELECT message_id,guest_id,body,received FROM inbound_replies WHERE dinner_id=? AND guest_id=? ORDER BY received",
            (did, guest_id),
        )
    else:
        rows = _q(
            "SELECT message_id,guest_id,body,received FROM inbound_replies WHERE dinner_id=? ORDER BY received",
            (did,),
        )
    return [{"message_id": m, "guest_id": g, "body": b, "received": ts} for m, g, b, ts in rows]


def authoritative_state(did: str) -> dict:
    details = dinner_details(did)
    guests = guest_list(did)
    menu_ = menu(did)
    cart = cart_state(did)
    confirmed_allergies = []
    preferences = []
    unresolved = []
    for guest in guests:
        reply = guest.get("reply") or {}
        for allergy in reply.get("allergies") or []:
            confirmed_allergies.append({"guest": guest["name"], "ingredient": allergy.get("ingredient"), "severity": allergy.get("severity")})
        if reply.get("requires_clarification"):
            unresolved.append({"guest": guest["name"], "question": reply.get("clarification_question")})
        preferences.append({
            "guest": guest["name"],
            "diet": reply.get("diet"),
            "likes": reply.get("preferred_cuisines") or reply.get("preferred_foods"),
            "dislikes": reply.get("disliked_ingredients") or reply.get("disliked_foods"),
            "course_preferences": reply.get("course_preferences"),
        })
    return {
        "dinner_id": did,
        "revision": details.get("revision"),
        "host_name": details.get("host_name"),
        "host_attending": details.get("host_attending"),
        "event_date": details.get("event_date"),
        "serve_time": menu_["serve_time"],
        "timezone": details.get("timezone"),
        "budget": menu_["budget"],
        "currency": "USD",
        "cuisine": details.get("cuisine"),
        "diner_count": details.get("diner_count"),
        "invited_guests": [{"name": g["name"], "status": g["status"], "attendance": g["attendance"]} for g in guests],
        "confirmed_allergies": confirmed_allergies,
        "unresolved_safety_concerns": unresolved,
        "guest_preferences": preferences,
        "courses": menu_["courses"],
        "cart_total": cart["purchase_total"],
        "cart_items": len(cart["items"]),
        "unpriced_count": cart.get("unpriced_count", 0),
        "owned_count": cart.get("owned_count", 0),
        "recipes": {course: {"dish": recipe.get("dish"), "ingredients": recipe.get("ingredients")} for course, recipe in list_recipes(did).items()},
        "workflow": workflow(did),
        "status": public_status(did),
        "current_error": current_error(did),
    }


def state(did: str) -> dict:
    d = _q("SELECT created FROM dinners WHERE id=?", (did,))[0]
    details = dinner_details(did)
    return {
        "id": did,
        "created": iso(d[0]),
        "mode": mode(did),
        "workflow": workflow(did),
        "status": public_status(did),
        "revision": details.get("revision"),
        "host_name": details.get("host_name"),
        "event_date": details.get("event_date"),
        "cuisine": details.get("cuisine"),
        "diner_count": details.get("diner_count"),
        "confirmation": confirmation_payload(did),
        "host_verification": __import__("app.hostverify", fromlist=["public_state"]).public_state(did),
        "can_proceed": can_proceed(did),
        "menu": menu(did),
        "guests": guest_list(did),
        "guest_tracker": guest_tracker(did),
        "cart": cart_state(did),
        "recipes": list_recipes(did),
        "current_error": current_error(did),
        "chat": [{"id": f"m{n}", "role": r, "author": a, "text": t, "ts": iso(ts)}
                 for n, r, a, t, ts in _q("SELECT n,role,author,text,ts FROM chat WHERE dinner_id=? ORDER BY n", (did,))],
        "hq": [{"id": f"h{n}", "bot": b, "bot_display": bd, "text": t, "ts": iso(ts)}
               for n, b, bd, t, ts in _q("SELECT n,bot,bot_display,text,ts FROM hq WHERE dinner_id=? ORDER BY n", (did,))],
        "last_event_id": last_event_id(did),
    }


def summary(did: str) -> str:
    """Plain-text snapshot of the dinner for a short model call (status questions, mid-run replies)."""
    m, c = menu(did), cart_state(did)
    snap = authoritative_state(did)
    lines = [f"Dinner state: status={status(did)!r}; title={m['title']!r}; serve time={m['serve_time']}; diners={snap.get('diner_count')}; cuisine={snap.get('cuisine')}; guests={', '.join(m['guests']) or 'none yet'}; budget=${m['budget']}.",
             "Authoritative facts: " + json.dumps({k: snap[k] for k in ('diner_count','cuisine','budget','confirmed_allergies','workflow','serve_time','event_date')}),
             "Courses: " + "; ".join(f"{x['label']}={x['dish'] or 'not chosen yet'}" for x in m["courses"]) + ".",
             f"Cart: {len(c['items'])} items, total ${c['total']:.2f}."]
    hq = _q("SELECT bot_display,text FROM hq WHERE dinner_id=? ORDER BY n DESC LIMIT 6", (did,))[::-1]
    lines.append("Recent team (HQ) updates: " + (" | ".join(f"{b}: {t}" for b, t in hq) or "none"))
    return "\n".join(lines)


# ---- LLM item history for Chef Santa ---------------------------------------------
def load_items(did: str) -> list[dict]:
    return [json.loads(r[0]) for r in _q("SELECT item FROM items WHERE dinner_id=? ORDER BY n", (did,))]


def add_item(did: str, item: dict):
    _x("INSERT INTO items (dinner_id,item) VALUES (?,?)", (did, json.dumps(item)))


def host_texts(did: str) -> list[str]:
    return [t for (t,) in _q("SELECT text FROM chat WHERE dinner_id=? AND role='user' ORDER BY n", (did,))]


def upsert_guest(did: str, name: str, email: str) -> str:
    email = email.lower()
    row = _q("SELECT id FROM guest_rows WHERE dinner_id=? AND email=?", (did, email))
    if row:
        _x("UPDATE guest_rows SET name=?, updated=? WHERE id=?", (name, time.time(), row[0][0]))
        remember_authorized_email(did, email)
        return row[0][0]
    gid = uuid.uuid4().hex[:12]
    _x(
        "INSERT INTO guest_rows (id,dinner_id,name,email,attendance,reply_json,status,clarification_count,updated) VALUES (?,?,?,?,?,?,?,?,?)",
        (gid, did, name, email, "unknown", None, "draft", 0, time.time()),
    )
    remember_authorized_email(did, email)
    return gid


def authorized_emails(did: str) -> set[str]:
    row = _q("SELECT authorized_emails FROM dinners WHERE id=?", (did,))
    stored = []
    if row and row[0][0]:
        try:
            stored = json.loads(row[0][0])
        except json.JSONDecodeError:
            stored = []
    return {str(item).lower() for item in stored if item}


def remember_authorized_email(did: str, email: str) -> None:
    email = (email or "").strip().lower()
    if not email:
        return
    current = authorized_emails(did)
    if email in current:
        return
    current.add(email)
    _x("UPDATE dinners SET authorized_emails=?, updated=? WHERE id=?", (json.dumps(sorted(current)), time.time(), did))


def replace_draft_guests(did: str, guests: list[dict]) -> None:
    if invites_confirmed(did) or workflow(did) not in {"collecting", "awaiting_confirmation"}:
        raise ValueError("Invitations can only be edited before they are sent.")
    wanted = []
    seen = set()
    for guest in guests:
        email = str(guest.get("email") or "").strip().lower()
        name = str(guest.get("name") or "").strip() or email.split("@")[0].title()
        if not email or email in seen:
            continue
        from .guests import valid_email
        if not valid_email(email):
            raise ValueError("Each guest needs a valid email address.")
        seen.add(email)
        wanted.append({"name": name[:80], "email": email})
    if not wanted:
        raise ValueError("Add at least one guest email before confirming invitations.")
    existing = {guest["email"]: guest for guest in guest_list(did)}
    for email, guest in existing.items():
        if email not in seen:
            _x("DELETE FROM guest_rows WHERE id=?", (guest["id"],))
    for guest in wanted:
        upsert_guest(did, guest["name"], guest["email"])
        remember_authorized_email(did, guest["email"])
    set_meta(did, guests=[guest["name"] for guest in guest_list(did)])
    bump_revision(did)


def guest_list(did: str) -> list[dict]:
    rows = _q(
        "SELECT id,name,email,attendance,reply_json,status,clarification_count FROM guest_rows WHERE dinner_id=? ORDER BY updated",
        (did,),
    )
    out = []
    for gid, name, email, attendance, reply_json, status_, clar in rows:
        reply = json.loads(reply_json) if reply_json else None
        out.append({
            "id": gid, "name": name, "email": email, "attendance": attendance or "unknown",
            "status": status_, "reply": reply, "clarification_count": clar or 0,
        })
    return out


def _invitation_for_guest(did: str, guest_id: str) -> dict | None:
    for invitation in invitations(did):
        if invitation["guest_id"] == guest_id:
            return invitation
    return None


def guest_status_label(did: str, guest: dict) -> str:
    reply = guest.get("reply") or {}
    invitation = _invitation_for_guest(did, guest["id"])
    failure = str((invitation or {}).get("failure") or "").lower()
    if invitation and invitation.get("status") == "failed":
        if any(word in failure for word in ("deliver", "bounce", "undeliver")):
            return "Delivery failed"
        return "Invitation failed"
    if guest.get("status") == "failed":
        return "Invitation failed"
    if guest.get("status") == "needs_clarification" or reply.get("requires_clarification"):
        return "Awaiting clarification"
    if guest.get("attendance") == "declined" or guest.get("status") == "declined":
        return "Declined"
    if guest.get("attendance") == "attending" and guest.get("status") == "replied":
        return "Attending"
    if guest.get("status") == "replied":
        return "Reply received"
    if guest.get("status") == "invited":
        return "Awaiting reply"
    if invitation and invitation.get("status") == "queued":
        return "Invitation pending"
    if invitation and invitation.get("status") == "submitted":
        return "Invitation submitted"
    if workflow(did) == "awaiting_confirmation" or guest.get("status") in {None, "draft", "pending"}:
        return "Awaiting host confirmation"
    return "Awaiting reply"


def guest_has_responded(guest: dict) -> bool:
    return guest.get("status") in {"replied", "needs_clarification", "declined"} or guest.get("attendance") == "declined"


def guest_tracker(did: str) -> dict:
    guests = guest_list(did)
    rows = []
    for guest in guests:
        reply = guest.get("reply") or {}
        rows.append({
            "id": guest["id"],
            "name": guest["name"] or "Guest",
            "email": guest["email"],
            "attendance": guest.get("attendance") or "unknown",
            "status": guest.get("status"),
            "label": guest_status_label(did, guest),
            "responded": guest_has_responded(guest),
            "diet": reply.get("diet"),
            "dietary_restrictions": reply.get("dietary_restrictions") or [],
            "allergies": reply.get("allergies") or [],
            "intolerances": reply.get("intolerances") or [],
            "disliked_foods": reply.get("disliked_foods") or [],
            "disliked_ingredients": reply.get("disliked_ingredients") or [],
            "preferred_foods": reply.get("preferred_foods") or [],
            "preferred_cuisines": reply.get("preferred_cuisines") or [],
            "additional_notes": reply.get("additional_notes") or "",
            "requires_clarification": bool(reply.get("requires_clarification")),
        })
    responded = sum(1 for guest in rows if guest["responded"])
    attending = sum(1 for guest in rows if guest["attendance"] == "attending")
    declined = sum(1 for guest in rows if guest["attendance"] == "declined" or guest["label"] == "Declined")
    return {
        "guests": rows,
        "total": len(rows),
        "responded": responded,
        "attending": attending,
        "declined": declined,
        "awaiting": max(0, len(rows) - responded),
    }


def claim_acknowledgment(did: str, guest_id: str, inbound_message_id: str, fingerprint: str) -> str | None:
    ack_id = uuid.uuid4().hex[:12]
    now = time.time()
    key = inbound_message_id or f"guest:{guest_id}:{fingerprint}"
    try:
        _x(
            "INSERT INTO acknowledgments (id,dinner_id,guest_id,inbound_message_id,fingerprint,status,provider_id,created,updated) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (ack_id, did, guest_id, key, fingerprint, "pending", None, now, now),
        )
        return ack_id
    except Exception:
        return None


def acknowledgment_fingerprint_seen(did: str, guest_id: str, fingerprint: str) -> bool:
    row = _q(
        "SELECT 1 FROM acknowledgments WHERE dinner_id=? AND guest_id=? AND fingerprint=? AND status IN ('pending','submitted','simulated','uncertain')",
        (did, guest_id, fingerprint),
    )
    return bool(row)


def update_acknowledgment(ack_id: str, **fields):
    if not fields:
        return
    fields = {**fields, "updated": time.time()}
    cols = ", ".join(f"{k}=?" for k in fields)
    _x(f"UPDATE acknowledgments SET {cols} WHERE id=?", (*fields.values(), ack_id))


def acknowledgments(did: str) -> list[dict]:
    rows = _q(
        "SELECT id,guest_id,inbound_message_id,fingerprint,status,provider_id FROM acknowledgments WHERE dinner_id=? ORDER BY created",
        (did,),
    )
    return [
        {"id": i, "guest_id": g, "inbound_message_id": m, "fingerprint": f, "status": s, "provider_id": p}
        for i, g, m, f, s, p in rows
    ]


def guest_by_token(token: str) -> dict | None:
    row = _q("SELECT dinner_id, guest_id, id, recipient, status FROM invitations WHERE token=?", (token,))
    if not row:
        return None
    dinner_id, guest_id, inv_id, recipient, status_ = row[0]
    return {"dinner_id": dinner_id, "guest_id": guest_id, "invitation_id": inv_id, "recipient": recipient, "status": status_}


def save_reply(guest_id: str, reply: dict, attendance: str):
    _x(
        "UPDATE guest_rows SET reply_json=?, attendance=?, status=?, updated=? WHERE id=?",
        (json.dumps(reply), attendance, "replied", time.time(), guest_id),
    )


def set_guest_status(guest_id: str, status_: str):
    _x("UPDATE guest_rows SET status=?, updated=? WHERE id=?", (status_, time.time(), guest_id))


def add_invitation(did: str, guest_id: str, recipient: str, token: str) -> str:
    iid = uuid.uuid4().hex[:12]
    _x(
        "INSERT INTO invitations (id,dinner_id,guest_id,recipient,token,status,provider_id,failure,retries,submitted,message_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (iid, did, guest_id, recipient, token, "queued", None, None, 0, None, None),
    )
    return iid


def update_invitation(iid: str, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    _x(f"UPDATE invitations SET {cols} WHERE id=?", (*fields.values(), iid))


def invitations(did: str) -> list[dict]:
    rows = _q(
        "SELECT id,guest_id,recipient,token,status,provider_id,failure,retries,submitted,message_id,thread_id,last_inbound_id,asked_questions FROM invitations WHERE dinner_id=?",
        (did,),
    )
    keys = ("id", "guest_id", "recipient", "token", "status", "provider_id", "failure", "retries", "submitted", "message_id", "thread_id", "last_inbound_id", "asked_questions")
    return [dict(zip(keys, row)) for row in rows]


def _invitation_dict(row) -> dict:
    keys = (
        "id", "dinner_id", "guest_id", "recipient", "token", "status", "thread_id",
        "message_id", "provider_id", "submitted", "last_inbound_id",
    )
    return dict(zip(keys, row))


def _message_id_variants(message_id: str) -> tuple[str, ...]:
    raw = (message_id or "").strip()
    bare = raw.strip("<>")
    variants = []
    for item in (raw, bare, f"<{bare}>" if bare else ""):
        if item and item not in variants:
            variants.append(item)
    return tuple(variants)


def invitation_by_id(invitation_id: str) -> dict | None:
    if not invitation_id:
        return None
    rows = _q(
        "SELECT id,dinner_id,guest_id,recipient,token,status,thread_id,message_id,provider_id,submitted,last_inbound_id "
        "FROM invitations WHERE id=?",
        (invitation_id,),
    )
    if len(rows) != 1:
        return None
    return _invitation_dict(rows[0])


def invitation_matches_for_message(message_id: str) -> list[dict]:
    variants = _message_id_variants(message_id)
    if not variants:
        return []
    placeholders = ",".join("?" for _ in variants)
    rows = _q(
        "SELECT id,dinner_id,guest_id,recipient,token,status,thread_id,message_id,provider_id,submitted,last_inbound_id "
        f"FROM invitations WHERE message_id IN ({placeholders}) OR provider_id IN ({placeholders}) OR last_inbound_id IN ({placeholders})",
        variants + variants + variants,
    )
    matches = [_invitation_dict(row) for row in rows]
    seen = {item["id"] for item in matches}
    ack_rows = _q(
        f"SELECT dinner_id, guest_id FROM acknowledgments WHERE provider_id IN ({placeholders})",
        variants,
    )
    for dinner_id, guest_id in ack_rows:
        inv_rows = _q(
            "SELECT id,dinner_id,guest_id,recipient,token,status,thread_id,message_id,provider_id,submitted,last_inbound_id "
            "FROM invitations WHERE dinner_id=? AND guest_id=?",
            (dinner_id, guest_id),
        )
        for row in inv_rows:
            item = _invitation_dict(row)
            if item["id"] not in seen:
                matches.append(item)
                seen.add(item["id"])
    return matches


def invitation_by_message(message_id: str) -> dict | None:
    matches = invitation_matches_for_message(message_id)
    if len(matches) != 1:
        return None
    return matches[0]


def invitations_by_thread(thread_id: str) -> list[dict]:
    if not thread_id:
        return []
    rows = _q(
        "SELECT id,dinner_id,guest_id,recipient,token,status,thread_id,message_id,provider_id,submitted,last_inbound_id "
        "FROM invitations WHERE thread_id=?",
        (thread_id,),
    )
    return [_invitation_dict(row) for row in rows]


def invitation_by_thread(thread_id: str) -> dict | None:
    matches = invitations_by_thread(thread_id)
    if len(matches) != 1:
        return None
    return matches[0]


def invitations_for_recipient(email: str) -> list[dict]:
    rows = _q(
        "SELECT id,dinner_id,guest_id,recipient,token,status,thread_id FROM invitations WHERE recipient=? AND status IN ('submitted','replied')",
        (email.lower(),),
    )
    keys = ("id", "dinner_id", "guest_id", "recipient", "token", "status", "thread_id")
    return [dict(zip(keys, row)) for row in rows]


def open_invitations() -> list[dict]:
    rows = _q("SELECT id,dinner_id,guest_id,recipient,token,status,message_id,thread_id FROM invitations WHERE status IN ('submitted','replied')")
    keys = ("id", "dinner_id", "guest_id", "recipient", "token", "status", "message_id", "thread_id")
    return [dict(zip(keys, row)) for row in rows]


def mail_seen(message_id: str) -> bool:
    return bool(_q("SELECT 1 FROM processed_mail WHERE message_id=?", (message_id,)))


def claim_mail(message_id: str, dinner_id: str | None = None) -> bool:
    """Atomically record a mail or webhook id. Returns False when it was already claimed."""
    with _lock:
        cur = _db.execute(
            "INSERT OR IGNORE INTO processed_mail (message_id,dinner_id,ts) VALUES (?,?,?)",
            (message_id, dinner_id, time.time()),
        )
        _db.commit()
        return cur.rowcount == 1


def unclaim_mail(message_id: str):
    """Release a claim so a legitimate reply can be retried after a processing failure."""
    if message_id:
        _x("DELETE FROM processed_mail WHERE message_id=?", (message_id,))


def mark_mail(message_id: str, dinner_id: str | None):
    _x("INSERT OR IGNORE INTO processed_mail (message_id,dinner_id,ts) VALUES (?,?,?)", (message_id, dinner_id, time.time()))


def quarantine(message_id: str, reason: str):
    _x("INSERT OR IGNORE INTO quarantine (message_id,reason,ts) VALUES (?,?,?)", (message_id, reason, time.time()))


def log_usage(kind: str, dinner_id: str | None, ip: str | None):
    _x("INSERT INTO usage_log (kind,dinner_id,ip,ts) VALUES (?,?,?,?)", (kind, dinner_id, ip, time.time()))


def delete_dinner(did: str):
    for table in ("chat", "hq", "courses", "events", "cart", "items", "guest_rows", "invitations", "inbound_replies", "recipes", "acknowledgments"):
        _x(f"DELETE FROM {table} WHERE dinner_id=?", (did,))
    _x("DELETE FROM dinners WHERE id=?", (did,))


def confirm_invites(did: str):
    _x("UPDATE dinners SET invites_confirmed=1, workflow=?, updated=? WHERE id=?", ("sending", time.time(), did))


def host_message_count(did: str) -> int:
    row = _q("SELECT COUNT(*) FROM chat WHERE dinner_id=? AND role='user'", (did,))
    return int(row[0][0]) if row else 0


def can_proceed(did: str) -> bool:
    if mode(did) == "demo" or workflow(did) not in {"awaiting_replies", "reviewing_preferences", "awaiting_clarification"}:
        return False
    guests = guest_list(did)
    if not guests:
        return False
    replied = [g for g in guests if g["status"] == "replied" or g["attendance"] == "declined"]
    pending = [g for g in guests if g not in replied]
    return bool(replied) and bool(pending or any((g.get("reply") or {}).get("requires_clarification") for g in guests))


def mark_proceed(did: str):
    _x("UPDATE dinners SET proceed_available=1, updated=? WHERE id=?", (time.time(), did))


def proceeded(did: str) -> bool:
    row = _q("SELECT proceed_available FROM dinners WHERE id=?", (did,))
    return bool(row and row[0][0])


def unresolved_guest_notes(did: str) -> list[str]:
    notes = []
    for guest in guest_list(did):
        name = guest.get("name") or "A guest"
        reply = guest.get("reply") or {}
        if guest.get("attendance") == "declined":
            continue
        if guest.get("status") != "replied":
            notes.append(f"{name} has not replied, so their dietary needs are unknown.")
        elif reply.get("requires_clarification"):
            question = reply.get("clarification_question") or "their dietary details are still unclear"
            notes.append(f"{name} still needs to clarify: {question}")
    return notes


def invites_confirmed(did: str) -> bool:
    row = _q("SELECT invites_confirmed FROM dinners WHERE id=?", (did,))
    return bool(row and row[0][0])
