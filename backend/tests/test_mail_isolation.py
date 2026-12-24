import asyncio
import time
from datetime import datetime, timedelta, timezone

from app import agentmail, dinners, mailbox
from app.dietary import extract_guest_reply
from tests.helpers import enable_agentmail_mock

HISTORICAL_REPLY = (
    "Yes, I will attend. I am non-vegetarian and allergic to peanuts. "
    "The peanut allergy is severe."
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ago(hours: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _invite(dinner_id: str, name: str, email: str, host: str = "Riley"):
    guest_id = dinners.upsert_guest(dinner_id, name, email)
    dinners.confirm_invites(dinner_id)
    guest = next(item for item in dinners.guest_list(dinner_id) if item["id"] == guest_id)
    result = asyncio.run(mailbox.send_invitation(dinner_id, guest, host))
    assert result["status"] == "submitted"
    return guest_id, agentmail.MOCK_SENT[-1]


def test_new_dinner_starts_with_a_fresh_guest_profile(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    first = dinners.create(mode="live")
    _invite(first, "Sarah", "sarah@example.com")
    asyncio.run(
        mailbox.apply_reply(first, dinners.guest_list(first)[0]["id"], HISTORICAL_REPLY)
    )
    second = dinners.create(mode="live")
    guest_id = dinners.upsert_guest(second, "Sarah", "sarah@example.com")
    guest = dinners.guest_list(second)[0]
    assert guest["id"] == guest_id
    assert guest["attendance"] == "unknown"
    assert guest["status"] == "draft"
    assert guest["reply"] is None
    assert dinners.guest_list(first)[0]["reply"]["allergies"]


def test_historical_reply_is_not_applied_to_a_later_dinner(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    historical = {
        "message_id": "<old-sarah-reply@example.com>",
        "thread_id": "thread-from-earlier-local-dinner",
        "from": "Sarah <sarah@example.com>",
        "subject": "Re: You're invited to Christmas dinner!",
        "extracted_text": HISTORICAL_REPLY,
        "in_reply_to": "<old-invite@example.com>",
        "timestamp": _ago(30),
    }
    assert asyncio.run(mailbox.ingest_agentmail(historical)) is False
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["status"] == "invited"
    assert guest["attendance"] == "unknown"
    assert guest["reply"] is None
    assert dinners.workflow(dinner_id) != "preparing_menu"
    assert sent["thread_id"] != historical["thread_id"]


def test_sender_email_alone_does_not_match_an_invitation(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _invite(dinner_id, "Sarah", "sarah@example.com")
    message = {
        "message_id": "<sender-only@example.com>",
        "from": "sarah@example.com",
        "extracted_text": HISTORICAL_REPLY,
        "timestamp": _now(),
    }
    assert mailbox.correlate_agentmail(message) is None
    assert asyncio.run(mailbox.ingest_agentmail(message)) is False
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["status"] == "invited"
    assert guest["reply"] is None


def test_reply_predating_the_invitation_is_rejected(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    message = {
        "message_id": "<too-early@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": HISTORICAL_REPLY,
        "in_reply_to": sent["message_id"],
        "timestamp": _ago(5),
    }
    assert asyncio.run(mailbox.ingest_agentmail(message)) is False
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["status"] == "invited"
    assert guest["attendance"] == "unknown"


def test_same_host_and_guest_emails_stay_isolated_across_dinners(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    first = dinners.create(mode="live")
    second = dinners.create(mode="live")
    dinners._x("UPDATE dinners SET host_email=?, host_verified=1 WHERE id IN (?,?)", ("host@example.com", first, second))
    _invite(first, "Sarah", "sarah@example.com", "Alex")
    first_sent = agentmail.MOCK_SENT[-1]
    _invite(second, "Sarah", "sarah@example.com", "Alex")
    reply = {
        "message_id": "<sarah-shared-host@example.com>",
        "thread_id": first_sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": HISTORICAL_REPLY,
        "in_reply_to": first_sent["message_id"],
        "timestamp": _now(),
    }
    assert asyncio.run(mailbox.ingest_agentmail(reply)) is True
    assert dinners.guest_list(first)[0]["attendance"] == "attending"
    second_guest = dinners.guest_list(second)[0]
    assert second_guest["status"] == "invited"
    assert second_guest["attendance"] == "unknown"
    assert second_guest["reply"] is None
    assert dinners.workflow(second) != "preparing_menu"


def test_same_guest_email_stays_isolated_across_dinners(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    first = dinners.create(mode="live")
    second = dinners.create(mode="live")
    _invite(first, "Sarah", "sarah@example.com", "Alex")
    first_sent = agentmail.MOCK_SENT[-1]
    _invite(second, "Sarah", "sarah@example.com", "Riley")
    second_sent = agentmail.MOCK_SENT[-1]
    reply = {
        "message_id": "<sarah-first-dinner@example.com>",
        "thread_id": first_sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": "Yes, I'll be there. Severe peanut allergy.",
        "in_reply_to": first_sent["message_id"],
        "timestamp": _now(),
    }
    assert asyncio.run(mailbox.ingest_agentmail(reply)) is True
    first_guest = dinners.guest_list(first)[0]
    second_guest = dinners.guest_list(second)[0]
    assert first_guest["status"] == "replied"
    assert first_guest["attendance"] == "attending"
    assert any(allergy["ingredient"] == "peanuts" for allergy in first_guest["reply"]["allergies"])
    assert second_guest["status"] == "invited"
    assert second_guest["attendance"] == "unknown"
    assert second_guest["reply"] is None
    assert second_sent["thread_id"] != first_sent["thread_id"]


def test_follow_up_reply_on_the_same_invitation_thread_is_kept(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    first = {
        "message_id": "<sarah-follow-1@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": "Yes, I'll be there. I'm vegetarian.",
        "in_reply_to": sent["message_id"],
        "timestamp": _now(),
    }
    second = {
        "message_id": "<sarah-follow-2@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": "The peanut allergy is severe.",
        "timestamp": _now(),
    }
    assert asyncio.run(mailbox.ingest_agentmail(first)) is True
    assert asyncio.run(mailbox.ingest_agentmail(second)) is True
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["status"] == "replied"
    assert guest["reply"]["diet"] == "vegetarian"
    assert any(allergy["ingredient"] == "peanuts" and allergy["severity"] == "severe" for allergy in guest["reply"]["allergies"])
    assert len(dinners.inbound_replies(dinner_id, guest["id"])) == 2


def test_poll_and_webhook_do_not_apply_the_same_message_twice(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    message = {
        "message_id": "<sarah-once@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": "Count me in. No allergies.",
        "in_reply_to": sent["message_id"],
        "timestamp": _now(),
    }
    agentmail.MOCK_INBOX.append(message)
    assert asyncio.run(mailbox.poll_agentmail()) == 1
    assert asyncio.run(mailbox.ingest_webhook({
        "event_id": "evt_same_message",
        "event_type": "message.received",
        "message": message,
    })) is False
    assert asyncio.run(mailbox.ingest_agentmail(message)) is False
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["status"] == "replied"
    assert len(dinners.inbound_replies(dinner_id, guest["id"])) == 1


def test_host_verification_reply_is_not_treated_as_a_guest_reply(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _invite(dinner_id, "Sarah", "sarah@example.com")
    message = {
        "message_id": "<host-verify-reply@example.com>",
        "thread_id": "thread-host-verification",
        "from": "host@example.com",
        "subject": "Re: Your Sleigh the Menu verification code",
        "extracted_text": "123456",
        "timestamp": _now(),
    }
    assert asyncio.run(mailbox.ingest_agentmail(message)) is False
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["status"] == "invited"
    assert guest["reply"] is None


def test_plus_address_does_not_match_a_different_invitation(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    message = {
        "message_id": "<plus-address@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah+dinner@example.com",
        "extracted_text": HISTORICAL_REPLY,
        "in_reply_to": sent["message_id"],
        "timestamp": _now(),
    }
    assert asyncio.run(mailbox.ingest_agentmail(message)) is False
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["status"] == "invited"
    assert guest["reply"] is None


def test_model_cannot_mark_attending_from_dietary_text_alone():
    from app.dietary import Allergy, GuestReply, validate_extracted_reply

    modeled = GuestReply(
        attendance="attending",
        allergies=[Allergy(ingredient="peanuts", severity="severe", evidence="I have a severe peanut allergy.")],
        extraction_method="grok",
    )
    checked = validate_extracted_reply(modeled, "I have a severe peanut allergy.")
    assert checked.attendance == "unknown"
    assert any(allergy.ingredient == "peanuts" for allergy in checked.allergies)


def test_dietary_reply_does_not_imply_attendance(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    message = {
        "message_id": "<diet-only@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": "I have a severe peanut allergy.",
        "in_reply_to": sent["message_id"],
        "timestamp": _now(),
    }
    assert asyncio.run(mailbox.ingest_agentmail(message)) is True
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["id"] == guest_id
    assert guest["attendance"] == "unknown"
    assert any(allergy["ingredient"] == "peanuts" for allergy in guest["reply"]["allergies"])


def test_unmatched_reply_does_not_start_menu_generation(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _invite(dinner_id, "Sarah", "sarah@example.com")
    dinners.set_workflow(dinner_id, "awaiting_replies")
    message = {
        "message_id": "<unmatched-history@example.com>",
        "thread_id": "thread-unknown-history",
        "from": "sarah@example.com",
        "extracted_text": HISTORICAL_REPLY,
        "timestamp": _ago(12),
    }
    agentmail.MOCK_INBOX.append(message)
    assert asyncio.run(mailbox.poll_agentmail()) == 0
    guest = dinners.guest_list(dinner_id)[0]
    assert guest["status"] == "invited"
    assert dinners.workflow(dinner_id) == "awaiting_replies"
    assert dinners.menu(dinner_id)["is_empty"]


def test_reply_one_minute_before_invitation_is_rejected(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    early = datetime.now(timezone.utc) - timedelta(seconds=60)
    message = {
        "message_id": "<minute-early@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": HISTORICAL_REPLY,
        "in_reply_to": sent["message_id"],
        "timestamp": early.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    assert asyncio.run(mailbox.ingest_agentmail(message)) is False
    assert dinners.guest_list(dinner_id)[0]["status"] == "invited"


def test_small_clock_skew_still_accepts_a_legitimate_reply(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    skewed = datetime.now(timezone.utc) - timedelta(seconds=2)
    message = {
        "message_id": "<skewed-reply@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": "Yes, I'll be there. No allergies.",
        "in_reply_to": sent["message_id"],
        "timestamp": skewed.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    assert asyncio.run(mailbox.ingest_agentmail(message)) is True
    assert dinners.guest_list(dinner_id)[0]["status"] == "replied"


def test_conflicting_invitation_identifiers_are_not_attached(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    first = dinners.create(mode="live")
    second = dinners.create(mode="live")
    _invite(first, "Sarah", "sarah@example.com", "Alex")
    first_sent = agentmail.MOCK_SENT[-1]
    _invite(second, "Sarah", "sarah@example.com", "Riley")
    second_sent = agentmail.MOCK_SENT[-1]
    message = {
        "message_id": "<conflict-ids@example.com>",
        "thread_id": second_sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": HISTORICAL_REPLY,
        "in_reply_to": first_sent["message_id"],
        "timestamp": _now(),
    }
    assert mailbox.correlate_agentmail(message) is None
    assert asyncio.run(mailbox.ingest_agentmail(message)) is False
    assert dinners.guest_list(first)[0]["reply"] is None
    assert dinners.guest_list(second)[0]["reply"] is None


def test_processing_failure_after_claim_can_be_retried(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    _guest_id, sent = _invite(dinner_id, "Sarah", "sarah@example.com")
    message = {
        "message_id": "<retry-after-failure@example.com>",
        "thread_id": sent["thread_id"],
        "from": "sarah@example.com",
        "extracted_text": "Yes, I'll be there. No allergies.",
        "in_reply_to": sent["message_id"],
        "timestamp": _now(),
    }

    async def boom(*_args, **_kwargs):
        raise RuntimeError("temporary extraction failure")

    monkeypatch.setattr(mailbox, "extract_guest_reply", boom)
    try:
        asyncio.run(mailbox.ingest_agentmail(message))
        raise AssertionError("processing failure should surface")
    except RuntimeError:
        pass
    assert dinners.mail_seen("<retry-after-failure@example.com>") is False
    monkeypatch.setattr(mailbox, "extract_guest_reply", extract_guest_reply)
    assert asyncio.run(mailbox.ingest_agentmail(message)) is True
    assert dinners.guest_list(dinner_id)[0]["status"] == "replied"