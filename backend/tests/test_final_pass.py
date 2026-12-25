import asyncio
import time
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app import agentmail, dinners, limits, mailbox
from app.main import app
from app.settings import settings
from tests.helpers import enable_agentmail_mock


def _client():
    return TestClient(app)


def _live_dinner_with_guest(monkeypatch, name="Sarah", email="sarah@example.com"):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    guest_id = dinners.upsert_guest(dinner_id, name, email)
    dinners.set_workflow(dinner_id, "awaiting_confirmation")
    return dinner_id, guest_id


def test_guest_tracker_separates_responses_from_attendance(monkeypatch):
    dinner_id, guest_id = _live_dinner_with_guest(monkeypatch)
    dinners.upsert_guest(dinner_id, "Michael", "michael@example.com")
    tracker = dinners.guest_tracker(dinner_id)
    assert tracker["total"] == 2
    assert tracker["responded"] == 0
    assert tracker["attending"] == 0
    assert all(guest["label"] == "Awaiting host confirmation" for guest in tracker["guests"])

    dinners.confirm_invites(dinner_id)
    guest = next(item for item in dinners.guest_list(dinner_id) if item["id"] == guest_id)
    assert asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))["status"] == "submitted"
    asyncio.run(mailbox.apply_reply(dinner_id, guest_id, "I am vegetarian and allergic to shellfish.", message_id="pref-only"))
    tracker = dinners.guest_tracker(dinner_id)
    sarah = next(guest for guest in tracker["guests"] if guest["id"] == guest_id)
    assert sarah["attendance"] != "attending"
    assert sarah["label"] in {"Reply received", "Awaiting clarification"}
    assert tracker["attending"] == 0
    assert tracker["responded"] >= 1


def test_attending_and_declined_tracker_labels(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch)
    michael = dinners.upsert_guest(dinner_id, "Michael", "michael@example.com")
    dinners.confirm_invites(dinner_id)
    for guest in dinners.guest_list(dinner_id):
        asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))
    asyncio.run(mailbox.apply_reply(dinner_id, sarah, "Yes, I am attending. No allergies.", message_id="sarah-yes"))
    asyncio.run(mailbox.apply_reply(dinner_id, michael, "Sorry, I can't make it.", message_id="michael-no"))
    tracker = dinners.guest_tracker(dinner_id)
    labels = {guest["name"]: guest["label"] for guest in tracker["guests"]}
    assert labels["Sarah"] == "Attending"
    assert labels["Michael"] == "Declined"
    assert tracker["responded"] == 2
    assert tracker["attending"] == 1
    assert tracker["declined"] == 1


def test_acknowledgment_is_sent_once_and_omits_other_guests(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch)
    dinners.upsert_guest(dinner_id, "Michael", "michael@example.com")
    dinners._x("UPDATE dinners SET host_name=?, event_date=? WHERE id=?", ("Alex", "December 25", dinner_id))
    dinners.confirm_invites(dinner_id)
    for guest in dinners.guest_list(dinner_id):
        asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))
    invite_count = len(agentmail.MOCK_SENT)
    asyncio.run(mailbox.apply_reply(
        dinner_id, sarah,
        "Yes, I am attending. I'm vegetarian and allergic to peanuts.",
        message_id="sarah-ack",
    ))
    acks = agentmail.MOCK_SENT[invite_count:]
    assert len(acks) == 1
    ack = acks[0]
    assert ack["to"] == "sarah@example.com"
    assert "michael@example.com" not in (ack.get("text") or "")
    assert "Michael" not in (ack.get("text") or "")
    assert "peanuts" in (ack.get("text") or "").lower()
    assert "allergen-free" not in (ack.get("text") or "").lower()
    subject = ack.get("subject") or ""
    assert "peanuts" not in subject.lower()
    asyncio.run(mailbox.apply_reply(
        dinner_id, sarah,
        "Yes, I am attending. I'm vegetarian and allergic to peanuts.",
        message_id="sarah-ack",
    ))
    assert len(agentmail.MOCK_SENT) == invite_count + 1
    assert dinners.acknowledgments(dinner_id)


def test_duplicate_content_does_not_resend_acknowledgment(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch)
    dinners.confirm_invites(dinner_id)
    guest = dinners.guest_list(dinner_id)[0]
    asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))
    asyncio.run(mailbox.apply_reply(dinner_id, sarah, "Yes, I am attending. No allergies.", message_id="first"))
    sent_after_first = len(agentmail.MOCK_SENT)
    asyncio.run(mailbox.apply_reply(dinner_id, sarah, "Yes, I am attending. No allergies.", message_id="second"))
    assert len(agentmail.MOCK_SENT) == sent_after_first


def test_correction_sends_updated_acknowledgment(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch)
    dinners.confirm_invites(dinner_id)
    guest = dinners.guest_list(dinner_id)[0]
    asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))
    asyncio.run(mailbox.apply_reply(dinner_id, sarah, "Yes, I am attending. No allergies.", message_id="orig"))
    first_acks = [item for item in agentmail.MOCK_SENT if "recorded" in (item.get("text") or "").lower() or "all set" in (item.get("subject") or "").lower() or item.get("in_reply_to")]
    asyncio.run(mailbox.apply_reply(dinner_id, sarah, "Yes, I am attending. I am now vegetarian.", message_id="fix"))
    texts = " ".join(item.get("text") or "" for item in agentmail.MOCK_SENT)
    assert "vegetarian" in texts.lower()
    assert len(dinners.acknowledgments(dinner_id)) >= 2
    assert first_acks


def test_clarification_does_not_send_misleading_acknowledgment(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch)
    dinners.confirm_invites(dinner_id)
    guest = dinners.guest_list(dinner_id)[0]
    asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))
    before = len(agentmail.MOCK_SENT)
    asyncio.run(mailbox.apply_reply(
        dinner_id, sarah,
        "I love peanuts and I am allergic to peanuts.",
        message_id="ambig",
    ))
    guest = dinners.guest_list(dinner_id)[0]
    if guest["status"] == "needs_clarification" or (guest.get("reply") or {}).get("requires_clarification"):
        ack_like = [
            item for item in agentmail.MOCK_SENT[before:]
            if "I've recorded" in (item.get("text") or "") or "You're all set" in (item.get("subject") or "")
        ]
        assert ack_like == []
        assert dinners.guest_tracker(dinner_id)["guests"][0]["label"] == "Awaiting clarification"


def test_demo_acknowledgment_does_not_send_email(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    client = _client()
    dinner = client.post("/dinners", json={"mode": "demo"}).json()
    client.post(f"/dinners/{dinner['id']}/messages?wait=true", json={"content": "Start the demo"})
    state = client.get(f"/dinners/{dinner['id']}").json()
    assert agentmail.MOCK_SENT == []
    assert state["guest_tracker"]["total"] == 4
    assert state["guest_tracker"]["attending"] == 3
    assert state["guest_tracker"]["declined"] == 1
    simulated = [item for item in dinners.acknowledgments(dinner["id"]) if item["status"] == "simulated"]
    assert len(simulated) == 4


def test_acknowledgment_respects_reserved_email_capacity(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch)
    dinners.confirm_invites(dinner_id)
    guest = dinners.guest_list(dinner_id)[0]
    asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))
    monkeypatch.setattr(settings, "daily_email_sends", 2)
    monkeypatch.setattr(limits, "remaining_emails", lambda: 2)
    before = len(agentmail.MOCK_SENT)
    asyncio.run(mailbox.apply_reply(dinner_id, sarah, "Yes, I am attending. No allergies.", message_id="quota"))
    assert dinners.guest_list(dinner_id)[0]["status"] == "replied"
    assert len(agentmail.MOCK_SENT) == before
    assert dinners.acknowledgments(dinner_id)[0]["status"] == "skipped"


def test_invitation_draft_updates_guests_and_blocks_other_sessions(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    owner, other = _client(), _client()
    dinner = owner.post("/dinners", json={"mode": "live"}).json()
    owner.post(
        f"/dinners/{dinner['id']}/messages?wait=true",
        json={"content": "Invite Sarah at sarah@example.com. Dinner at 7 PM. Budget $80."},
    )
    updated = owner.post(
        f"/dinners/{dinner['id']}/invitation-draft",
        json={
            "host_name": "Alex",
            "event_date": "December 25",
            "serve_time": "7 PM",
            "cuisine": "Italian",
            "budget": 100,
            "guests": [
                {"name": "Sarah", "email": "sarah@example.com"},
                {"name": "Michael", "email": "michael@example.com"},
            ],
        },
    )
    assert updated.status_code == 200
    emails = {guest["email"] for guest in updated.json()["confirmation"]["guests"]}
    assert emails == {"sarah@example.com", "michael@example.com"}
    assert other.post(
        f"/dinners/{dinner['id']}/invitation-draft",
        json={"guests": [{"name": "Eve", "email": "eve@example.com"}]},
    ).status_code == 404
    owner.post(f"/dinners/{dinner['id']}/confirm?wait=true")
    blocked = owner.post(
        f"/dinners/{dinner['id']}/invitation-draft",
        json={"guests": [{"name": "Sarah", "email": "sarah@example.com"}]},
    )
    assert blocked.status_code == 409


def test_tracker_is_hidden_from_other_sessions(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    owner, other = _client(), _client()
    dinner = owner.post("/dinners", json={"mode": "live"}).json()
    owner.post(
        f"/dinners/{dinner['id']}/messages?wait=true",
        json={"content": "Invite Sarah at sarah@example.com for Christmas dinner."},
    )
    assert owner.get(f"/dinners/{dinner['id']}").json()["guest_tracker"]["guests"]
    assert other.get(f"/dinners/{dinner['id']}").status_code == 404


def test_acknowledgment_escapes_guest_content(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch, name="Sarah", email="sarah@example.com")
    dinners._x("UPDATE dinners SET host_name=? WHERE id=?", ("Alex <script>", dinner_id))
    dinners.confirm_invites(dinner_id)
    guest = dinners.guest_list(dinner_id)[0]
    asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex <script>"))
    asyncio.run(mailbox.apply_reply(dinner_id, sarah, "Yes, I am attending. No allergies.", message_id="xss"))
    html_bodies = " ".join(item.get("html") or "" for item in agentmail.MOCK_SENT[1:])
    assert "<script>" not in html_bodies
    assert "Alex &lt;script&gt;" in html_bodies


def test_reply_to_acknowledgment_stays_on_the_same_guest(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch)
    dinners.confirm_invites(dinner_id)
    guest = dinners.guest_list(dinner_id)[0]
    asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))
    asyncio.run(mailbox.apply_reply(dinner_id, sarah, "Yes, I am attending. No allergies.", message_id="first-reply"))
    ack = next(item for item in dinners.acknowledgments(dinner_id) if item["provider_id"])
    follow = {
        "message_id": "<sarah-correction@example.com>",
        "from": "sarah@example.com",
        "extracted_text": "Yes, I am attending. I am now vegetarian.",
        "in_reply_to": ack["provider_id"],
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    assert asyncio.run(mailbox.ingest_agentmail(follow)) is True
    updated = dinners.guest_list(dinner_id)[0]
    assert updated["attendance"] == "attending"
    assert (updated.get("reply") or {}).get("diet") == "vegetarian"


def test_own_inbox_messages_are_ignored(monkeypatch):
    dinner_id, sarah = _live_dinner_with_guest(monkeypatch)
    dinners.confirm_invites(dinner_id)
    guest = dinners.guest_list(dinner_id)[0]
    asyncio.run(mailbox.send_invitation(dinner_id, guest, "Alex"))
    sent = agentmail.MOCK_SENT[-1]
    echoed = {
        "message_id": "<our-own-ack@example.com>",
        "thread_id": sent["thread_id"],
        "from": agentmail.inbox_address(),
        "extracted_text": "Yes, I am attending. No allergies.",
        "in_reply_to": sent["message_id"],
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    assert asyncio.run(mailbox.ingest_agentmail(echoed)) is False
    assert dinners.guest_list(dinner_id)[0]["status"] == "invited"


def test_schema_upgrade_adds_acknowledgments_table(tmp_path):
    import os
    import sqlite3
    import subprocess
    import sys
    from pathlib import Path

    db_path = tmp_path / "upgrade.db"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE dinners (id TEXT PRIMARY KEY, title TEXT, serve_time TEXT, guests TEXT, budget REAL, status TEXT, created REAL)")
    con.execute("INSERT INTO dinners (id, title, serve_time, guests, budget, status, created) VALUES ('abc123abc123', 'Christmas Dinner', '6:30 PM', '[]', NULL, 'Waiting', ?)", (time.time(),))
    con.commit()
    con.close()
    env = os.environ.copy()
    env["DB_PATH"] = str(db_path)
    env["MOCK_LLM"] = "1"
    env["MAIL_POLL"] = "0"
    subprocess.check_call(
        [sys.executable, "-c", "from app import dinners; assert dinners.exists('abc123abc123'); dinners.claim_acknowledgment('abc123abc123', 'g1', 'm1', 'fp')"],
        cwd=str(Path(__file__).resolve().parents[1]),
        env=env,
    )
    con = sqlite3.connect(db_path)
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    cols = {row[1] for row in con.execute("PRAGMA table_info(dinners)")}
    con.close()
    assert "acknowledgments" in tables
    assert "authorized_emails" in cols
