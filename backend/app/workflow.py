"""Host-message handling that must not depend on the model: guest capture, confirmation, and invitation sending."""
from __future__ import annotations

from . import dinners, mailbox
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
        if len(dinners.guest_list(did)) + len(guests) > settings.max_guests and len(guests) > settings.max_guests:
            guests = guests[: settings.max_guests]
        names = []
        for guest in guests[: settings.max_guests]:
            dinners.upsert_guest(did, guest["name"] or guest["email"].split("@")[0].title(), guest["email"])
            names.append(guest["name"] or guest["email"])
        if names:
            dinners.set_meta(did, guests=[g["name"] for g in dinners.guest_list(did)])
            dinners.set_workflow(did, "awaiting_confirmation")
            dinners.set_status(did, "Waiting for invitation confirmation")
    diner_count = parse_headcount(text, invited=len(dinners.guest_list(did)))
    dinners.set_dinner_details(did, cuisine=cuisine, diner_count=diner_count, host_name=host, event_date=date)


def proposal_text(did: str) -> str:
    guests = dinners.guest_list(did)
    menu = dinners.menu(did)
    details = dinners.dinner_details(did)
    lines = ["Your Christmas dinner is almost ready to plan! Here's what I have so far.", ""]
    lines.append(menu["title"] or "Christmas dinner")
    when = " · ".join(part for part in (details.get("event_date"), menu["serve_time"]) if part)
    if when:
        lines.append(when)
    lines.append("")
    if details.get("host_name"):
        lines.append(f"Host: {details['host_name']}")
    if details.get("diner_count"):
        lines.append(f"Total diners: {details['diner_count']}")
    if menu["budget"] is not None:
        lines.append(f"Budget: ${menu['budget']:.0f}" if float(menu["budget"]).is_integer() else f"Budget: ${menu['budget']:.2f}")
    if details.get("cuisine"):
        lines.append(f"Cuisine: {details['cuisine']}")
    lines.append("")
    lines.append("Guest invitations")
    lines.append("")
    for guest in guests:
        lines.append(guest["name"] or "Guest")
        lines.append(guest["email"])
        lines.append("")
    if not details.get("host_name"):
        lines.append("If you tell me your name, I can put it on the invitation.")
        lines.append("")
    lines.append("Shall I send the invitation?" if len(guests) == 1 else "Shall I send these invitations?")
    return "\n".join(lines).strip()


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
    allowed = emails_in_texts(dinners.host_texts(did))
    guests = [g for g in dinners.guest_list(did) if g["email"] in allowed]
    if not guests:
        return "I can only invite email addresses you typed in this chat."
    if settings.demo_only or not settings.live_mode_enabled:
        return "Live invitations are turned off. You can still run the demonstration."
    if not mailbox.live_email_ready() or not mailbox.inbound_ready():
        return "Live email is not configured. Set AGENTMAIL_API_KEY in backend/.env, then confirm the invitations again. Demonstration mode is still available."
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
