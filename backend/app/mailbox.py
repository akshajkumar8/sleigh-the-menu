"""Outbound invitations and inbound replies through AgentMail.
Processing does not depend on a browser or a model turn."""
from __future__ import annotations

import asyncio
import html
import json
import re
import secrets
import time
from datetime import datetime
from email.utils import parseaddr

from . import agentmail, dinners, hostverify, limits
from .dietary import extract_guest_reply, merge_reply
from .settings import settings
from .tools import ToolNotConfigured

TOKEN_RE = re.compile(r"\bstm-[a-f0-9]{10}\b", re.I)
# AgentMail timestamps and local invitation clocks can differ by a few seconds.
# Two minutes is unnecessary and would accept mail that arrived before the invitation.
CLOCK_SKEW_SECONDS = 15
QUOTE_RE = re.compile(r"\nOn .+ wrote:\n|\n-----Original Message-----|\nFrom: .+\nSent: ", re.I)
AUTO_RE = re.compile(r"out of (the )?office|automatic reply|auto[- ]reply|mail delivery failed|undeliverable", re.I)

_poll_task: asyncio.Task | None = None
_poll_lock = asyncio.Lock()
_reply_locks: dict[str, asyncio.Lock] = {}


def sanitize_guest_text(text: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", text or "")
    cleaned = cleaned.replace("\x00", " ")
    return cleaned[:4000]


def _reply_lock(did: str) -> asyncio.Lock:
    return _reply_locks.setdefault(did, asyncio.Lock())


def using_agentmail() -> bool:
    return agentmail.configured()


def email_provider() -> str:
    if using_agentmail():
        return "agentmail"
    return "none"


def live_email_ready() -> bool:
    return using_agentmail()


def inbound_ready() -> bool:
    return using_agentmail()


def reply_inbox() -> str | None:
    if using_agentmail():
        return agentmail.inbox_address()
    return None


def reply_address(token: str) -> str:
    return reply_inbox() or agentmail.inbox_address()


def invitation_bodies(guest_name: str, host_name: str, when: str, serve_time: str) -> tuple[str, str, str]:
    from .guests import greeting_name

    host = (host_name or "").strip()
    guest = greeting_name(guest_name)
    subject = f"You're invited to {host}'s Christmas dinner! 🎄" if host and host != "your host" else "You're invited to Christmas dinner! 🎄"
    opening = (
        f"{host} is hosting Christmas dinner, and I'm helping put together a menu everyone will enjoy!"
        if host and host != "your host"
        else "You're invited to Christmas dinner, and I'm helping put together a menu everyone will enjoy!"
    )
    text = (
        f"Hi {guest},\n\n"
        f"{opening}\n\n"
        f"{when}\n"
        f"{serve_time}\n\n"
        "Before I get cooking, I'd love to know:\n"
        "• Will you be joining us?\n"
        "• Do you have any food allergies or dietary restrictions?\n"
        "• Are there any dishes you particularly love or dislike?\n\n"
        "Simply reply to this email with your preferences, and I'll take care of the rest!\n\n"
        "Merry Christmas!\n\n"
        "Chef Santa\n"
        "Sleigh the Menu\n\n"
        "Chef Santa is an automated assistant helping coordinate this dinner.\n"
    )
    safe = {
        "guest": html.escape(guest),
        "opening": html.escape(opening),
        "when": html.escape(when),
        "time": html.escape(serve_time),
    }
    html_body = f"""<!DOCTYPE html>
<html><body style="margin:0;background:#fff6ee;color:#2a1418;font-family:Georgia,serif;">
  <div style="max-width:560px;margin:24px auto;background:#fffaf4;border:1px solid #e7c36a;border-radius:18px;padding:32px 28px;">
    <p style="margin:0 0 10px;color:#b42334;letter-spacing:.18em;font-size:12px;">SLEIGH THE MENU</p>
    <h1 style="margin:0 0 18px;font-weight:500;color:#9d2436;font-size:32px;">You're invited!</h1>
    <p style="margin:0 0 14px;">Hi {safe['guest']},</p>
    <p style="margin:0 0 18px;line-height:1.5;">{safe['opening']}</p>
    <p style="margin:0;color:#146b45;font-size:18px;">{safe['when']}</p>
    <p style="margin:4px 0 18px;color:#146b45;font-size:18px;">{safe['time']}</p>
    <p style="margin:0 0 8px;">Before I get cooking, I'd love to know:</p>
    <ul style="margin:0 0 16px;padding-left:18px;line-height:1.6;">
      <li>Will you be joining us?</li>
      <li>Do you have any food allergies or dietary restrictions?</li>
      <li>Are there any dishes you particularly love or dislike?</li>
    </ul>
    <p style="margin:0 0 16px;">Simply reply to this email with your preferences, and I'll take care of the rest!</p>
    <p style="margin:0;">Merry Christmas!</p>
    <p style="margin:12px 0 0;">Chef Santa<br>Sleigh the Menu</p>
    <p style="color:#7a534c;font-size:13px;margin-top:18px;">Chef Santa is an automated assistant helping coordinate this dinner.</p>
  </div>
</body></html>"""
    return subject, text, html_body


def strip_reply(text: str) -> str:
    text = (text or "").replace("\r\n", "\n")
    text = QUOTE_RE.split(text, maxsplit=1)[0]
    lines = []
    for line in text.split("\n"):
        if line.startswith(">"):
            continue
        if re.match(r"^--\s*$", line):
            break
        lines.append(line)
    return "\n".join(lines).strip()


def _sender_email(value) -> str:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    return parseaddr(str(value or ""))[1].lower()


async def send_invitation(did: str, guest: dict, host_name: str) -> dict:
    if dinners.mode(did) == "demo":
        return {"error": "demo mode does not send email", "status": "blocked"}
    if not settings.email_sending_enabled or settings.demo_only:
        return {"error": "Email sending is turned off.", "status": "blocked"}
    if not dinners.invites_confirmed(did):
        return {"error": "The host has not confirmed these invitations.", "status": "blocked"}
    if not hostverify.is_verified(did):
        return {"error": "Verify the host email before sending invitations.", "status": "blocked"}
    existing = [inv for inv in dinners.invitations(did) if inv["guest_id"] == guest["id"] and inv["status"] in {"submitted", "replied"}]
    if existing:
        return {"invitation_id": existing[0]["id"], "status": "submitted", "provider_id": existing[0].get("provider_id")}
    if not limits.consume("recipient", guest["email"].lower(), "invite", settings.max_recipient_invites_per_day):
        return {"error": "That guest address has already received the daily invitation limit.", "status": "blocked"}
    if not limits.consume_email():
        return {"error": "The daily email allowance has been reached. Invitations are paused.", "status": "blocked"}
    token = "stm-" + secrets.token_hex(5)
    iid = dinners.add_invitation(did, guest["id"], guest["email"], token)
    menu = dinners.menu(did)
    when = dinners_event_date(did) or "Christmas Day"
    subject, text, html_body = invitation_bodies(guest["name"], host_name, when, menu["serve_time"] or "6:30 PM")
    try:
        result = await deliver(guest["email"], subject, text, html_body, reply_address(token))
    except Exception as exc:  # noqa: BLE001
        dinners.update_invitation(iid, status="failed", failure=str(exc)[:240], retries=1)
        dinners.set_guest_status(guest["id"], "failed")
        return {"invitation_id": iid, "status": "failed", "error": "The invitation could not be submitted."}
    if result.get("error"):
        dinners.update_invitation(iid, status="failed", failure=str(result.get("error"))[:240], retries=1)
        dinners.set_guest_status(guest["id"], "failed")
        return {"invitation_id": iid, **result, "status": "failed"}
    dinners.update_invitation(
        iid, status="submitted", provider_id=result.get("provider_id"), message_id=result.get("message_id"),
        thread_id=result.get("thread_id"), submitted=time.time(),
    )
    dinners.set_guest_status(guest["id"], "invited")
    return {"invitation_id": iid, "status": "submitted", "provider_id": result.get("provider_id")}


def dinners_event_date(did: str) -> str | None:
    row = dinners._q("SELECT event_date, host_name FROM dinners WHERE id=?", (did,))
    return row[0][0] if row else None


def host_name(did: str) -> str:
    row = dinners._q("SELECT host_name FROM dinners WHERE id=?", (did,))
    return (row[0][0] if row and row[0][0] else "")


async def deliver(to: str, subject: str, text: str, html_body: str, reply_to: str) -> dict:
    if not using_agentmail():
        return {"error": "not configured: set AGENTMAIL_API_KEY in backend/.env or the process environment", "status": "blocked"}
    return await agentmail.send_message(to, subject, text, html_body, reply_to=reply_inbox() or reply_to)


def _header_safe(value: str) -> str:
    return re.sub(r"[\r\n]+", " ", value or "").strip()


def _plain(value: str) -> str:
    return html.escape(_header_safe(value), quote=True)


def acknowledgment_fingerprint(reply) -> str:
    reply = _as_reply(reply)
    allergies = ",".join(
        f"{item.ingredient}:{item.severity or 'unspecified'}" for item in (reply.allergies or [])
    )
    return "|".join([
        reply.attendance or "unknown",
        reply.diet or "unknown",
        allergies,
        ",".join(reply.dietary_restrictions or []),
        ",".join(reply.disliked_foods or reply.disliked_ingredients or []),
        "clarify" if reply.requires_clarification else "clear",
    ])


def acknowledgment_bodies(did: str, guest: dict, reply, correction: bool = False) -> tuple[str, str, str]:
    from .guests import greeting_name

    reply = _as_reply(reply)
    details = dinners.dinner_details(did)
    menu = dinners.menu(did)
    host = _header_safe(details.get("host_name") or "")
    guest_name = greeting_name(guest.get("name") or "")
    when = _header_safe(details.get("event_date") or "Christmas Day")
    serve = _header_safe(menu.get("serve_time") or "6:30 PM")
    dinner_label = f"{host}'s Christmas dinner" if host and host != "your host" else "Christmas dinner"
    if reply.attendance == "declined":
        subject = f"Thanks for letting me know about {dinner_label}"
    elif correction:
        subject = f"Updated details for {dinner_label}"
    else:
        subject = f"You're all set for {dinner_label}! 🎄" if reply.attendance == "attending" else f"Thanks for your reply about {dinner_label}"
    subject = _header_safe(subject)[:180]
    lines = [f"Hi {guest_name},", ""]
    if correction:
        lines.append(f"Thanks for the update. I've recorded the latest details for {dinner_label} on {when} at {serve}.")
    elif reply.attendance == "declined":
        lines.append(f"Thanks for letting me know. I've recorded that you won't be joining {dinner_label} on {when} at {serve}.")
    elif reply.attendance == "attending":
        lines.append(f"Thanks for getting back to me! I've recorded your preferences for {dinner_label} on {when} at {serve}.")
    else:
        lines.append(
            f"Thanks for getting back to me. I've recorded the details you shared for {dinner_label} on {when} at {serve}. "
            "I have not marked you as attending yet."
        )
    lines.append("")
    recorded = []
    if reply.attendance == "attending":
        recorded.append("Attendance: Attending")
    elif reply.attendance == "declined":
        recorded.append("Attendance: Declined")
    elif reply.attendance in {"maybe", "unknown"}:
        recorded.append("Attendance: Not confirmed yet")
    if reply.diet and reply.diet not in {"unknown", "none"}:
        recorded.append("Dietary preference: " + reply.diet.replace("_", "-").title())
    elif reply.dietary_restrictions:
        recorded.append("Dietary preference: " + ", ".join(reply.dietary_restrictions))
    if reply.allergies:
        recorded.append("Allergies: " + ", ".join(
            f"{item.ingredient} ({item.severity})" if item.severity and item.severity != "unspecified" else item.ingredient
            for item in reply.allergies
        ))
    avoids = list(dict.fromkeys([*(reply.disliked_foods or []), *(reply.disliked_ingredients or []), *(reply.intolerances or [])]))
    if avoids:
        recorded.append("Foods to avoid: " + ", ".join(avoids))
    if reply.attendance == "attending" and not reply.allergies and (not reply.diet or reply.diet in {"unknown", "none"}) and not avoids:
        recorded.append("Dietary preference: No restrictions recorded")
    lines.extend(recorded)
    if recorded:
        lines.append("")
    lines.extend([
        "Please review these details and reply to this email if anything needs correcting.",
        "",
        "Merry Christmas!",
        "",
        "Chef Santa",
        "Sleigh the Menu",
    ])
    text = "\n".join(lines) + "\n"
    html_rows = "".join(f"<p style=\"margin:0 0 6px;\">{_plain(item)}</p>" for item in recorded)
    html_body = f"""<!DOCTYPE html>
<html><body style="margin:0;background:#fff6ee;color:#2a1418;font-family:Georgia,serif;">
  <div style="max-width:560px;margin:24px auto;background:#fffaf4;border:1px solid #e7c36a;border-radius:18px;padding:32px 28px;">
    <p style="margin:0 0 10px;color:#b42334;letter-spacing:.18em;font-size:12px;">SLEIGH THE MENU</p>
    <h1 style="margin:0 0 18px;font-weight:500;color:#9d2436;font-size:28px;">{_plain(subject.replace(" 🎄", ""))}</h1>
    <p style="margin:0 0 14px;">Hi {_plain(guest_name)},</p>
    <p style="margin:0 0 16px;line-height:1.5;">{_plain(lines[2])}</p>
    {html_rows}
    <p style="margin:16px 0;">Please review these details and reply to this email if anything needs correcting.</p>
    <p style="margin:0;">Merry Christmas!</p>
    <p style="margin:12px 0 0;">Chef Santa<br>Sleigh the Menu</p>
  </div>
</body></html>"""
    return subject, text, html_body


async def maybe_acknowledge(did: str, guest_id: str, merged, previous, message_id: str | None) -> dict:
    guest = next((item for item in dinners.guest_list(did) if item["id"] == guest_id), None)
    if not guest:
        return {"status": "skipped", "reason": "guest missing"}
    reply = _as_reply(merged)
    if reply.requires_clarification or reply.extraction_method == "fallback":
        return {"status": "skipped", "reason": "clarification needed"}
    fingerprint = acknowledgment_fingerprint(reply)
    previous_reply = _as_reply(previous) if previous else None
    correction = bool(previous_reply and acknowledgment_fingerprint(previous_reply) != fingerprint)
    if previous_reply and not correction:
        return {"status": "skipped", "reason": "duplicate reply"}
    if dinners.acknowledgment_fingerprint_seen(did, guest_id, fingerprint) and not correction:
        return {"status": "skipped", "reason": "already acknowledged"}
    ack_id = dinners.claim_acknowledgment(did, guest_id, message_id or "", fingerprint)
    if not ack_id:
        return {"status": "skipped", "reason": "already claimed"}
    if dinners.mode(did) == "demo" or not settings.email_sending_enabled or settings.demo_only:
        dinners.update_acknowledgment(ack_id, status="simulated")
        dinners.post_hq(did, "communicator", f"Simulated acknowledgment recorded for {guest.get('name') or 'a guest'}. No email was sent.")
        dinners.emit(did, "guests.updated", {"guests": dinners.guest_list(did), "guest_tracker": dinners.guest_tracker(did)})
        return {"status": "simulated"}
    if limits.remaining_emails() <= 2:
        dinners.update_acknowledgment(ack_id, status="skipped")
        return {"status": "skipped", "reason": "email capacity reserved"}
    if not limits.consume_email():
        dinners.update_acknowledgment(ack_id, status="skipped")
        return {"status": "skipped", "reason": "daily email allowance reached"}
    subject, text, html_body = acknowledgment_bodies(did, guest, reply, correction=correction)
    invitation = next((inv for inv in dinners.invitations(did) if inv["guest_id"] == guest_id), None)
    reply_to_id = (invitation or {}).get("last_inbound_id") or message_id
    try:
        if using_agentmail() and reply_to_id:
            result = await agentmail.reply_message(reply_to_id, text, html_body, to=guest["email"])
        else:
            result = await deliver(guest["email"], subject, text, html_body, reply_inbox() or "")
    except Exception as exc:  # noqa: BLE001
        dinners.update_acknowledgment(ack_id, status="uncertain")
        print(f"acknowledgment send uncertain: {type(exc).__name__}", flush=True)
        return {"status": "uncertain"}
    if result.get("error"):
        dinners.update_acknowledgment(ack_id, status="failed")
        return {"status": "failed"}
    dinners.update_acknowledgment(ack_id, status="submitted", provider_id=result.get("provider_id") or result.get("message_id"))
    dinners.post_hq(did, "communicator", f"Acknowledgment submitted for {guest.get('name') or 'a guest'}.")
    return {"status": "submitted", **result}


def clarification_bodies(guest_name: str, question: str) -> tuple[str, str]:
    from .guests import greeting_name

    guest = greeting_name(guest_name)
    asked = (question or "").strip()
    if asked.lower().startswith("thanks"):
        asked = asked.split(".", 1)[-1].strip() or asked
    text = (
        f"Hi {guest},\n\n"
        "Thanks for getting back to me. I just have one quick question before I finish planning the menu.\n\n"
        f"{asked}\n\n"
        "Just reply here when you have a moment.\n\n"
        "Merry Christmas!\n"
        "Chef Santa\n"
    )
    html_body = f"""<!DOCTYPE html>
<html><body style="margin:0;background:#fff6ee;color:#2a1418;font-family:Georgia,serif;">
  <div style="max-width:560px;margin:24px auto;background:#fffaf4;border:1px solid #e7c36a;border-radius:18px;padding:28px;">
    <p style="margin:0 0 10px;color:#b42334;letter-spacing:.18em;font-size:12px;">SLEIGH THE MENU</p>
    <p>Hi {html.escape(guest)},</p>
    <p>Thanks for getting back to me. I just have one quick question before I finish planning the menu.</p>
    <p>{html.escape(asked)}</p>
    <p>Just reply here when you have a moment.</p>
    <p>Merry Christmas!<br>Chef Santa</p>
  </div>
</body></html>"""
    return text, html_body


async def send_clarification(did: str, guest: dict, question: str) -> dict:
    limit = getattr(settings, "max_clarifications", 2)
    if guest.get("clarification_count", 0) >= limit:
        return {"status": "skipped", "reason": "clarification limit"}
    token_row = next((inv for inv in dinners.invitations(did) if inv["guest_id"] == guest["id"]), None)
    if not token_row:
        return {"status": "skipped"}
    asked = []
    if token_row.get("asked_questions"):
        try:
            asked = json.loads(token_row["asked_questions"])
        except json.JSONDecodeError:
            asked = []
    normalized = re.sub(r"\s+", " ", (question or "").strip().lower())
    if normalized and normalized in {re.sub(r"\s+", " ", str(item).strip().lower()) for item in asked}:
        return {"status": "skipped", "reason": "question already asked"}
    if not settings.email_sending_enabled or settings.demo_only:
        return {"status": "skipped", "reason": "email sending is turned off"}
    if not limits.consume_email():
        return {"status": "skipped", "reason": "daily email allowance reached"}
    text, html_body = clarification_bodies(guest["name"], question)
    reply_to_id = token_row.get("last_inbound_id") or token_row.get("message_id")
    if using_agentmail() and reply_to_id:
        result = await agentmail.reply_message(reply_to_id, text, html_body, to=guest["email"])
    else:
        result = await deliver(guest["email"], "A quick question about dinner", text, html_body, reply_address(token_row["token"]))
    if not result.get("error"):
        asked.append(question)
        dinners.update_invitation(token_row["id"], asked_questions=json.dumps(asked))
        dinners._x("UPDATE guest_rows SET clarification_count=clarification_count+1 WHERE id=?", (guest["id"],))
    return result


def correlate(headers: dict, recipient_hint: str | None = None) -> dict | None:
    blob = " ".join(str(headers.get(k) or "") for k in ("to", "delivered-to", "subject", "x-original-to"))
    token_match = TOKEN_RE.search(blob)
    if token_match:
        found = dinners.guest_by_token(token_match.group(0).lower())
        if found:
            return found
    for header in ("in-reply-to", "references"):
        for message_id in re.findall(r"<[^>]+>|\S+", headers.get(header) or ""):
            found = dinners.invitation_by_message(message_id.strip("<>"))
            if found:
                return {**found, "invitation_id": found["id"]}
    return None


def _normalize_message_id(value: str) -> str:
    return str(value or "").strip().strip("<>")


def message_timestamp(message: dict) -> float | None:
    raw = message.get("timestamp") or message.get("created_at")
    if raw in (None, ""):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _header_ids(message: dict) -> list[str]:
    ids: list[str] = []
    if message.get("in_reply_to"):
        ids.append(str(message["in_reply_to"]))
    references = message.get("references") or []
    if isinstance(references, str):
        ids.extend(re.findall(r"<[^>]+>|\S+", references))
    else:
        ids.extend(str(item) for item in references)
    headers = message.get("headers") or {}
    if isinstance(headers, dict):
        ids.extend(re.findall(r"<[^>]+>|\S+", str(headers.get("In-Reply-To") or headers.get("in-reply-to") or "")))
        ids.extend(re.findall(r"<[^>]+>|\S+", str(headers.get("References") or headers.get("references") or "")))
    seen = set()
    ordered = []
    for item in ids:
        key = _normalize_message_id(item)
        if key and key not in seen:
            seen.add(key)
            ordered.append(item)
    return ordered


def _invitation_match(found: dict | None, how: str) -> dict | None:
    if not found:
        return None
    return {**found, "invitation_id": found.get("invitation_id") or found["id"], "match": how}


def correlate_agentmail(message: dict) -> dict | None:
    matched: dict[str, dict] = {}
    header_hit = False
    for message_id in _header_ids(message):
        rows = dinners.invitation_matches_for_message(message_id)
        if len(rows) > 1:
            return None
        if len(rows) == 1:
            header_hit = True
            matched[rows[0]["id"]] = _invitation_match(rows[0], "headers")
    thread_id = message.get("thread_id") or ""
    thread_matches = dinners.invitations_by_thread(thread_id)
    if len(thread_matches) > 1:
        return None
    if len(thread_matches) == 1:
        current = matched.get(thread_matches[0]["id"])
        matched[thread_matches[0]["id"]] = current or _invitation_match(thread_matches[0], "thread")
    token_match = TOKEN_RE.search(str(message.get("subject") or ""))
    token_hit = False
    if token_match:
        found = dinners.guest_by_token(token_match.group(0).lower())
        if found:
            invitation = dinners.invitation_by_id(found.get("invitation_id") or "")
            if invitation:
                token_hit = True
                current = matched.get(invitation["id"])
                matched[invitation["id"]] = current or _invitation_match(invitation, "token")
    if len(matched) != 1:
        return None
    chosen = next(iter(matched.values()))
    if header_hit:
        chosen["match"] = "headers"
    elif token_hit:
        chosen["match"] = "token"
    return chosen


def reply_belongs_to_invitation(message: dict, matched: dict) -> bool:
    submitted = matched.get("submitted")
    if submitted in (None, ""):
        return False
    received = message_timestamp(message)
    if received is None:
        return matched.get("match") in {"headers", "token"}
    return received + CLOCK_SKEW_SECONDS >= float(submitted)


async def poll_once() -> int:
    """Fetch recent inbox mail and process replies for open invitations. Returns newly stored replies."""
    if not inbound_ready():
        return 0
    # List the inbox even when no invitation is open, so local polling can be verified.
    if not dinners.open_invitations():
        await agentmail.list_messages()
        return 0
    return await poll_agentmail()


async def apply_reply(did: str, guest_id: str, body: str, message_id: str | None = None, received_at: float | None = None):
    async with _reply_lock(did):
        guest = next(g for g in dinners.guest_list(did) if g["id"] == guest_id)
        body = sanitize_guest_text(body)
        if message_id and any(item["message_id"] == message_id for item in dinners.inbound_replies(did, guest_id)):
            return False
        previous = guest.get("reply")
        incoming = await extract_guest_reply(body, previous)
        incoming.message_id = message_id
        incoming.received_at = received_at or time.time()
        merged = merge_reply(previous, incoming)
        if message_id:
            dinners.store_inbound(message_id, did, guest_id, body)
            token_row = next((inv for inv in dinners.invitations(did) if inv["guest_id"] == guest_id), None)
            if token_row:
                dinners.update_invitation(token_row["id"], last_inbound_id=message_id)
        try:
            committed = await _commit_reply(did, guest, merged, previous, body, send_email=True)
            if committed is not False:
                await maybe_acknowledge(did, guest_id, merged, previous, message_id)
            return committed
        except Exception:
            if message_id:
                dinners.delete_inbound(message_id)
            raise


def _guest_clarification_needed(reply, text: str) -> bool:
    if getattr(reply, "extraction_method", "") == "fallback":
        return False
    if not reply.requires_clarification or not (reply.clarification_question or "").strip():
        return False
    question = reply.clarification_question.lower()
    if "should i treat" in question and "as an allergy" in question:
        return "both enjoying and being allergic" in question
    return True


def _host_clarification_note(guest_name: str, reply, emailed: bool) -> str:
    name = guest_name or "A guest"
    if getattr(reply, "extraction_method", "") == "fallback":
        return (
            f"{name}'s reply could not be interpreted safely, so I have not planned the menu yet. "
            "I kept the original reply and did not send another email. Please review that reply before I continue."
        )
    question = (reply.clarification_question or "one detail is still unclear").rstrip(".")
    if emailed:
        return (
            f"{name} still needs to clarify one detail before I can plan the menu: {question}. "
            "I emailed them and I'm waiting for a clearer reply."
        )
    return (
        f"{name} still needs to clarify one detail before I can plan the menu: {question}. "
        "No new email was sent. Tell me if you want me to ask them, or wait if a question is already outstanding."
    )


async def _commit_reply(did: str, guest: dict, merged, previous, body: str, send_email: bool, wait_for_plan: bool | None = None):
    guest_id = guest["id"]
    dinners.save_reply(guest_id, merged.model_dump(), merged.attendance)
    dinners.bump_revision(did)
    note = _hq_note(guest["name"] or "A guest", merged, previous)
    if note:
        dinners.post_hq(did, "communicator", note)
    dinners.emit(did, "guests.updated", {"guests": dinners.guest_list(did), "guest_tracker": dinners.guest_tracker(did)})
    guest_followup = _guest_clarification_needed(merged, body)
    host_review = bool(merged.requires_clarification or merged.extraction_method == "fallback")
    if guest_followup or host_review:
        dinners.set_guest_status(guest_id, "needs_clarification")
        dinners.set_workflow(did, "awaiting_clarification")
        dinners.set_status(did, "Waiting for a clearer guest reply")
        emailed = False
        if guest_followup and send_email and guest.get("clarification_count", 0) < getattr(settings, "max_clarifications", 2):
            if dinners.mode(did) != "demo" and not settings.mock_llm and settings.email_sending_enabled:
                result = await send_clarification(
                    did,
                    {**guest, "clarification_count": guest.get("clarification_count", 0)},
                    merged.clarification_question,
                )
                emailed = not result.get("error") and result.get("status") != "skipped"
        dinners.add_chat(did, "assistant", "Chef Santa", _host_clarification_note(guest.get("name") or "A guest", merged, emailed))
        return
    guests = dinners.guest_list(did)
    replied = sum(1 for g in guests if g["status"] == "replied" or g["attendance"] == "declined")
    pending = [g for g in guests if g["status"] not in {"replied"} and g["attendance"] != "declined"]
    unresolved = [g for g in guests if (g.get("reply") or {}).get("requires_clarification")]
    if guests and dinners.proceeded(did) and replied:
        pending = []
        unresolved = []
    if guests and not pending and not unresolved:
        from .dietary import menu_conflicts
        from . import runner
        dishes = [course["dish"] for course in dinners.menu(did)["courses"] if course.get("dish")]
        dessert = [course["dish"] for course in dinners.menu(did)["courses"] if course.get("course") == "dessert" and course.get("dish")]
        conflicts = menu_conflicts(guests, dishes, dessert) if dishes else []
        if dishes and not conflicts:
            from .complete import cart_ready, maybe_complete
            if cart_ready(did):
                maybe_complete(did)
            else:
                dinners.set_workflow(did, "finding_groceries")
                count = dinners.diner_count(did) or len(guests)
                dinners.set_status(did, f"Menu set for {count} diner{'s' if count != 1 else ''}")
            return True
        if conflicts:
            dinners.clear_courses(did)
            dinners.clear_cart(did)
        if dinners.workflow(did) in {"preparing_menu", "finding_groceries", "dinner_ready"} or runner.is_running(did):
            dinners.set_status(did, "Preparing the menu")
            return True
        dinners.set_workflow(did, "preparing_menu")
        dinners.set_status(did, "Preparing the menu")
        snap = dinners.authoritative_state(did)
        wait = settings.mock_llm if wait_for_plan is None else wait_for_plan
        await runner.submit(
            did,
            "All invited guests have replied. Plan the Christmas menu from the authoritative dinner state. "
            f"Diners: {snap.get('diner_count')}. Cuisine: {snap.get('cuisine')}. Budget: {snap.get('budget')}. "
            f"Confirmed allergies: {snap.get('confirmed_allergies')}. Preferences: {snap.get('guest_preferences')}.",
            wait=wait,
            job="plan",
        )
    elif replied:
        dinners.set_workflow(did, "reviewing_preferences")
        dinners.set_status(did, f"{replied} of {len(guests)} guests replied")
    return True


def _as_reply(reply):
    if reply is None:
        return None
    if hasattr(reply, "allergies"):
        return reply
    from .dietary import GuestReply
    return GuestReply.model_validate(reply)


def _summary(name: str, reply) -> str:
    reply = _as_reply(reply)
    bits = [f"{name} replied."]
    if reply.attendance == "declined":
        bits.append("They can't make it.")
    elif reply.attendance == "attending":
        bits.append("They're coming.")
    if getattr(reply, "diet", None) and reply.diet not in {"unknown", "none"}:
        bits.append("Diet: " + reply.diet.replace("_", "-") + ".")
    elif reply.dietary_restrictions:
        bits.append("Diet: " + ", ".join(reply.dietary_restrictions) + ".")
    if reply.allergies:
        bits.append("Allergy: " + ", ".join(
            f"{a.ingredient} ({a.severity})" if a.severity and a.severity != "unspecified" else a.ingredient
            for a in reply.allergies
        ) + ".")
    if reply.intolerances:
        bits.append("Intolerance: " + ", ".join(reply.intolerances) + ".")
    if reply.requires_clarification:
        bits.append("This reply needs a clearer answer.")
    return " ".join(bits)


def _hq_note(name: str, reply, previous) -> str | None:
    note = _summary(name, reply)
    if not previous:
        return note
    earlier = _summary(name, previous)
    if note == earlier:
        return None
    current = _as_reply(reply)
    prior = _as_reply(previous)
    updates = []
    prior_sev = {a.ingredient: a.severity for a in prior.allergies}
    for allergy in current.allergies:
        if allergy.severity and allergy.severity != "unspecified" and prior_sev.get(allergy.ingredient) != allergy.severity:
            updates.append(f"the {allergy.ingredient} allergy is {allergy.severity}")
    denied = [item for item in current.explicitly_denied_allergies if item not in (prior.explicitly_denied_allergies or [])]
    if denied:
        updates.append("no " + ", ".join(denied) + " allergy")
    if current.diet != prior.diet and current.diet not in {"unknown", "none"}:
        updates.append("diet is " + current.diet.replace("_", "-"))
    if updates:
        return f"{name} confirmed " + "; ".join(updates) + "."
    return note


async def _poll_loop():
    while True:
        try:
            if settings.mail_poll and inbound_ready() and not agentmail.mock_mode():
                async with _poll_lock:
                    stored = await poll_once()
                print(f"mail poll ok stored={stored} interval={settings.mail_poll_seconds}", flush=True)
        except ToolNotConfigured:
            pass
        except Exception as exc:  # noqa: BLE001
            # Keep the loop alive; the next interval retries. Do not print secrets.
            print(f"mail poll failed: {type(exc).__name__}", flush=True)
        await asyncio.sleep(max(5.0, float(settings.mail_poll_seconds)))


async def poll_agentmail() -> int:
    stored = 0
    for item in await agentmail.list_messages():
        mid = item.get("message_id") or ""
        if not mid or dinners.mail_seen(mid):
            continue
        labels = {str(label).lower() for label in (item.get("labels") or [])}
        if "sent" in labels:
            dinners.mark_mail(mid, None)
            continue
        if await ingest_agentmail(item):
            stored += 1
    return stored


async def ingest_agentmail(message: dict) -> bool:
    mid = message.get("message_id") or message.get("id") or ""
    if not mid or dinners.mail_seen(mid):
        return False
    if not agentmail.mock_mode() and not (message.get("extracted_text") or message.get("text")):
        try:
            message = await agentmail.get_message(mid)
        except Exception:  # noqa: BLE001
            message = message
    body = (message.get("extracted_text") or "").strip() or strip_reply(message.get("text") or "")
    if not body and message.get("body_url"):
        body = await _fetch_body_url(str(message.get("body_url")))
    if not body:
        # A list preview is truncated. Do not treat it as the guest's full reply.
        return False
    if not dinners.claim_mail(mid):
        return False
    try:
        body = sanitize_guest_text(body)
        sender = _sender_email(message.get("from") or message.get("from_"))
        own_inbox = (agentmail.inbox_address() or "").strip().lower()
        if sender and own_inbox and sender == own_inbox:
            dinners.quarantine(mid, "ignored message from our inbox")
            return False
        matched = correlate_agentmail(message)
        if not matched:
            dinners.quarantine(mid, "could not match invitation")
            return False
        if not reply_belongs_to_invitation(message, matched):
            dinners.quarantine(mid, "reply predates the invitation or could not be timed")
            return False
        recipient = (matched.get("recipient") or "").lower()
        if not sender or sender != recipient:
            dinners.quarantine(mid, "sender did not match the invited guest")
            return False
        subject = message.get("subject") or ""
        if AUTO_RE.search(subject + " " + body):
            dinners.post_hq(matched["dinner_id"], "communicator", "An automatic reply arrived and was not treated as a guest response.")
            return False
        await apply_reply(matched["dinner_id"], matched["guest_id"], body, message_id=mid)
        return True
    except Exception:
        dinners.unclaim_mail(mid)
        raise


def _safe_body_url(url: str) -> bool:
    from urllib.parse import urlparse

    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        return False
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False
    if host.startswith("10.") or host.startswith("192.168.") or host.startswith("169.254."):
        return False
    return True


async def _fetch_body_url(url: str) -> str:
    if not _safe_body_url(url):
        return ""
    try:
        import httpx

        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            response = await client.get(url)
        if response.status_code >= 300:
            return ""
        data = response.json()
        return (data.get("extracted_text") or "").strip() or strip_reply(data.get("text") or "")
    except Exception:  # noqa: BLE001
        return ""


async def ingest_webhook(event: dict) -> bool:
    event_id = event.get("event_id") or ""
    event_key = f"event:{event_id}" if event_id else ""
    if event_key and not dinners.claim_mail(event_key):
        return False
    try:
        if event.get("event_type") != "message.received":
            return False
        message = event.get("message") or {}
        stored = await ingest_agentmail(message)
        mid = message.get("message_id") or message.get("id") or ""
        if not stored and mid and not dinners.mail_seen(mid) and event_key:
            # The body was not ready yet. Allow the webhook or poller to retry.
            dinners.unclaim_mail(event_key)
        return stored
    except Exception:
        if event_key:
            dinners.unclaim_mail(event_key)
        raise


def start_poller():
    global _poll_task
    if not settings.mail_poll:
        return
    if _poll_task is None or _poll_task.done():
        _poll_task = asyncio.create_task(_poll_loop())
