"""Deterministic guest parsing. The model may propose names, but only host-typed addresses can be invited."""
from __future__ import annotations

import re

EMAIL_RE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
BUDGET_RE = re.compile(
    r"\$\s*(\d+(?:\.\d{1,2})?)|\bbudget\s*(?:of|is|:)?\s*\$?\s*(\d+(?:\.\d{1,2})?)|\b(\d+(?:\.\d{1,2})?)\s*dollars\b",
    re.I,
)
TIME_RE = re.compile(r"\b(\d{1,2}:\d{2}\s*(?:am|pm)?|\d{1,2}\s*(?:am|pm))\b", re.I)
DATE_RE = re.compile(
    r"\b((?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?|\d{1,2}/\d{1,2}(?:/\d{2,4})?)\b",
    re.I,
)
CONFIRM_RE = re.compile(
    r"^\s*(yes|yep|yeah|yup|confirm(?:ed)?|send(?: them| the invitations| the emails| it)?|please send|go ahead|do it|looks good)\b",
    re.I,
)
NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}
CUISINES = ("italian", "indian", "asian", "mexican", "chinese", "japanese", "thai", "french", "mediterranean", "american")
_NAME_STOP = {
    "and", "at", "invite", "please", "email", "emails", "guest", "guests", "for", "with",
    "send", "ask", "contact", "to", "can", "you", "my", "friend", "the", "a", "an",
    "dinner", "christmas", "hosting", "love", "budget", "invitation", "invitations",
    "is", "email", "address",
}


def valid_email(value: str) -> bool:
    value = (value or "").strip()
    if not EMAIL_RE.fullmatch(value):
        return False
    local, _, domain = value.partition("@")
    return bool(local) and "." in domain and ".." not in value and not value.startswith(".")


def parse_budget(text: str) -> float | None:
    match = BUDGET_RE.search(text or "")
    if not match:
        return None
    raw = next(g for g in match.groups() if g)
    amount = float(raw)
    return amount if amount >= 0 else None


def parse_time(text: str) -> str | None:
    match = TIME_RE.search(text or "")
    return match.group(1) if match else None


def parse_date(text: str) -> str | None:
    match = DATE_RE.search(text or "")
    return match.group(1) if match else None


def parse_cuisine(text: str) -> str | None:
    low = (text or "").lower()
    for cuisine in CUISINES:
        if re.search(rf"\b{cuisine}\b", low):
            return cuisine.title()
    return None


def _as_count(token: str) -> int | None:
    token = (token or "").strip().lower()
    if token.isdigit():
        value = int(token)
        return value if 1 <= value <= 20 else None
    return NUMBER_WORDS.get(token)


def parse_headcount(text: str, invited: int = 0, host_attending: bool = True) -> int | None:
    """Return total diners when the host stated a count. None means unknown."""
    low = (text or "").lower()
    match = re.search(
        r"\b(?:inviting|invite)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:people|guests|friends)\b",
        low,
    )
    if match:
        invited_n = _as_count(match.group(1)) or 0
        return invited_n + (1 if host_attending else 0)
    match = re.search(
        r"\b(?:for|of)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
        r"(?:\s+(?:people|guests|diners|of us))?(?:\s*,?\s*including (?:myself|me))?\b",
        low,
    )
    if match and (match.group(0).find("people") >= 0 or match.group(0).find("guest") >= 0 or match.group(0).find("diner") >= 0 or "including" in match.group(0) or re.search(r"\bdinner for\b", low)):
        return _as_count(match.group(1))
    match = re.search(
        r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+"
        r"(?:people|guests|diners)\b(?:\s*,?\s*including (?:myself|me))?",
        low,
    )
    if match:
        return _as_count(match.group(1))
    match = re.search(r"\b(?:there will be|we'll be|we will be)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b", low)
    if match:
        return _as_count(match.group(1))
    match = re.search(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+of us\b", low)
    if match:
        return _as_count(match.group(1))
    if re.search(r"\b(my wife and i|my husband and i|my partner and i)\b", low):
        friends = re.search(r"\b(?:hosting|inviting)\s+(\d+|one|two|three|four|five|six)\s+(?:friends|people|guests)\b", low)
        extra = _as_count(friends.group(1)) if friends else invited
        return 2 + (extra or 0)
    if invited:
        return invited + (1 if host_attending else 0)
    return None


def parse_host_name(text: str) -> str | None:
    raw = text or ""
    patterns = [
        r"\bmy name is\s+([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+)?)\b",
        r"\b(?:hi|hello|hey)[,!]?\s+(?:i am|i'm)\s+([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+)?)\b",
        r"\b(?:i am|i'm)\s+([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+)?)\b",
        r"\bthis is\s+([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+)?)\b",
        r"\b([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+)?)\s+here\b",
    ]
    blocked = _NAME_STOP | {
        "hosting", "planning", "inviting", "looking", "hoping", "trying", "going",
        "vegetarian", "vegan", "allergic", "the", "a", "an",
    }
    for pattern in patterns:
        match = re.search(pattern, raw, re.I)
        if not match:
            continue
        name = " ".join(part[:1].upper() + part[1:] for part in match.group(1).split())
        first = name.split()[0].lower()
        if first in blocked or name.lower() in blocked:
            continue
        if re.search(rf"\binvite\s+{re.escape(name)}\b", raw, re.I):
            continue
        return name
    return None


def _clean_name(candidate: str) -> str:
    words = [re.sub(r"[^A-Za-z.'-]", "", part) for part in (candidate or "").replace("'s", "").split()]
    kept = []
    for word in words:
        if not word:
            continue
        if word.lower() in _NAME_STOP and not kept:
            continue
        kept.append(word)
    while kept and kept[0].lower() in _NAME_STOP:
        kept.pop(0)
    name = " ".join(kept).strip(" -:")
    if not name or name.lower() in _NAME_STOP:
        return ""
    return " ".join(part[:1].upper() + part[1:] for part in name.split())


def _usable_guest_name(name: str) -> bool:
    if not name:
        return False
    for part in name.split():
        token = re.sub(r"[^a-z]", "", part.lower())
        if token in _NAME_STOP:
            return False
    return True


def _name_from_prefix(prefix: str) -> str:
    text = (prefix or "").strip()
    patterns = [
        r"([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+){0,2})\s*<\s*$",
        r"([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+){0,2})\s*(?:at|:|-)\s*$",
        r"(?:invite|email|contact|ask)\s+([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+)?)\s*$",
        r"invitation to\s+([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+)?)\s*$",
        r"([A-Za-z][A-Za-z.'-]+(?:\s+[A-Za-z][A-Za-z.'-]+)?)\s*'s email(?: address)?(?: is)?\s*$",
        r"friend\s+([A-Za-z][A-Za-z.'-]+?)(?:'s)?\s*$",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            name = _clean_name(match.group(1))
            if _usable_guest_name(name):
                return name
    tail = EMAIL_RE.sub(" ", re.split(r"[\n,;]", text)[-1])
    words = [word for word in tail.split() if word]
    if words:
        name = _clean_name(" ".join(words[-2:]))
        if _usable_guest_name(name):
            return name
    return ""


def parse_guest_entries(text: str) -> list[dict]:
    """Return unique guests in message order. Names drop instruction words such as Invite or Please."""
    found: list[dict] = []
    seen: set[str] = set()
    text = text or ""
    for match in EMAIL_RE.finditer(text):
        email = match.group(0).strip().lower()
        if email in seen or not valid_email(email):
            continue
        seen.add(email)
        prefix = text[: match.start()]
        name = _name_from_prefix(prefix)
        if not name:
            local = email.split("@")[0]
            if re.fullmatch(r"[A-Za-z][A-Za-z.'-]*", local):
                name = local[:1].upper() + local[1:]
            else:
                name = ""
        found.append({"name": name, "email": email})
    return found


def greeting_name(name: str | None) -> str:
    cleaned = _clean_name(name or "")
    return cleaned or "there"


def host_confirmed(text: str) -> bool:
    return bool(CONFIRM_RE.search(text or ""))


def emails_in_texts(texts: list[str]) -> set[str]:
    found: set[str] = set()
    for text in texts:
        for email in EMAIL_RE.findall(text or ""):
            if valid_email(email):
                found.add(email.lower())
    return found
