"""Host-message handling that must not depend on the model: guest capture, confirmation, and invitation sending."""
from __future__ import annotations

import re

from . import dinners, hostverify, mailbox
from .guests import (
    emails_in_texts,
    host_confirmed,
    parse_budget,
    parse_cuisine,
    parse_date,
    parse_guest_entries,
    parse_headcount,
    parse_host_name,
    parse_time,
)
from .settings import settings

CONFIRM_REVIEW = (
    "I've put together your guest list! Please review the invitation details before I send them. "
    "Open Review Your Invitations and choose Confirm & Send Invitations, or reply yes in this chat."
)
CONFIRM_PENDING = (
    "The invitations have not been sent yet. "
    "Use Review to open the invitation details and choose Confirm & Send Invitations, or reply yes in this chat. "
    "The chat Send button only sends a message here."
)


def absorb_host_details(did: str, text: str):
    budget = parse_budget(text)
    serve = parse_time(text)
    date = parse_date(text)
    cuisine = parse_cuisine(text)
    host = parse_host_name(text)
    if budget is not None or serve:
        dinners.set_meta(did, serve_time=serve, budget=budget)
    if date:
        dinners._x("UPDATE dinners SET event_date=? WHERE id=?", (date, did))
    guests = parse_guest_entries(text)
    if guests:
        room = max(0, settings.max_guests - len(dinners.guest_list(did)))
        guests = guests[:room]
        names = []
        for guest in guests:
            dinners.upsert_guest(did, guest["name"] or guest["email"].split("@")[0].title(), guest["email"])
            names.append(guest["name"] or guest["email"])
        if names:
            dinners.set_meta(did, guests=[g["name"] for g in dinners.guest_list(did)])
            dinners.set_workflow(did, "awaiting_confirmation")
            dinners.set_status(did, "Waiting for invitation confirmation")
    diner_count = parse_headcount(text, invited=len(dinners.guest_list(did)))
    dinners.set_dinner_details(did, cuisine=cuisine, diner_count=diner_count, host_name=host, event_date=date)


async def maybe_confirm_and_send(did: str, text: str) -> str | None:
    """If the host confirms a pending invitation list, send it. Returns a host-facing note or None."""
    if dinners.mode(did) == "demo" or settings.mock_llm:
        return None
    if not host_confirmed(text) or not dinners.guest_list(did):
        return None
    if dinners.workflow(did) not in ("awaiting_confirmation", "collecting"):
        if dinners.invites_confirmed(did):
            return "Those invitations have already been submitted."
        return None
    allowed = emails_in_texts(dinners.host_texts(did)) | dinners.authorized_emails(did)
    guests = [g for g in dinners.guest_list(did) if g["email"] in allowed]
    if not guests:
        return "I can only invite email addresses you typed in this chat."
    if settings.demo_only or not settings.live_mode_enabled:
        return "Live invitations are turned off. You can still run the demonstration."
    if not mailbox.live_email_ready() or not mailbox.inbound_ready():
        return "Live email is not configured. Set AGENTMAIL_API_KEY in backend/.env, then confirm the invitations again. Demonstration mode is still available."
    if not settings.email_sending_enabled:
        return "Email sending is turned off. Demonstration mode is still available."
    if hostverify.required() and not hostverify.is_verified(did):
        return "Verify your email address before I send invitations. I will not email guests until that check is complete."
    dinners.confirm_invites(did)
    sent, failed = [], []
    for guest in guests:
        if guest["status"] in ("invited", "replied"):
            continue
        result = await mailbox.send_invitation(did, guest, mailbox.host_name(did))
        if result.get("status") == "submitted":
            sent.append(guest["name"] or "your guest")
        else:
            failed.append(guest["name"] or "your guest")
    if sent:
        dinners.post_hq(did, "communicator", f"Invitation{'s' if len(sent) != 1 else ''} submitted for {', '.join(sent)}. Watching for replies.")
        dinners.set_workflow(did, "awaiting_replies")
        dinners.set_status(did, f"Waiting on replies from {len(sent)} guest{'s' if len(sent) != 1 else ''}")
    if failed:
        dinners.post_hq(did, "communicator", f"Could not submit invitations for {', '.join(failed)}. Those can be retried.")
    if sent and not failed:
        if len(sent) == 1:
            return f"I've submitted your invitation to {sent[0]}. I'll watch for a reply."
        return f"I've submitted invitations to all {len(sent)} guests. I'll watch for their replies."
    if sent and failed:
        return f"Invitations were submitted for {', '.join(sent)}. I could not submit {', '.join(failed)}."
    return "I could not submit the invitations. Nothing was marked as sent."


PROCEED_RE = re.compile(
    r"\b(proceed with (the )?available responses|plan with (the )?replies we have|continue with (the )?replies)\b",
    re.I,
)


async def maybe_proceed_with_available(did: str, text: str) -> str | None:
    if dinners.mode(did) == "demo" or not PROCEED_RE.search(text or ""):
        return None
    return await proceed_with_available(did)


async def proceed_with_available(did: str) -> str:
    notes = dinners.unresolved_guest_notes(did)
    replied = [g for g in dinners.guest_list(did) if g["status"] == "replied" or g["attendance"] == "declined"]
    if not replied:
        return "I need at least one guest reply before I can plan with the responses we have."
    dinners.mark_proceed(did)
    dinners.set_workflow(did, "preparing_menu")
    dinners.set_status(did, "Preparing the menu from the replies received")
    detail = " ".join(notes) if notes else "Every invited guest has a recorded response."
    from . import runner

    snap = dinners.authoritative_state(did)
    await runner.submit(
        did,
        "The host asked to proceed with the available guest responses. Plan only from confirmed replies. "
        "Do not assume dietary freedom for anyone who has not replied or still needs clarification. "
        f"Unresolved dietary information: {detail} "
        f"Diners: {snap.get('diner_count')}. Cuisine: {snap.get('cuisine')}. Budget: {snap.get('budget')}. "
        f"Confirmed allergies: {snap.get('confirmed_allergies')}. Preferences: {snap.get('guest_preferences')}.",
        wait=False,
        job="plan",
    )
    return (
        "I'll plan with the replies we have. "
        + (detail + " " if notes else "")
        + "Please review the menu carefully before cooking, especially for anyone whose restrictions are still unknown."
    )
