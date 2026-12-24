import asyncio
import json

from app import agentmail, dinners, mailbox, tools
from app.settings import settings
from tests.helpers import enable_agentmail_mock


def run_tool(name, args, ctx=None):
    return json.loads(asyncio.run(tools.run_tool(name, args, ctx or {})))


def test_send_email_uses_agentmail(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    dinners.upsert_guest(dinner_id, "Jordan", "jordan@example.com")
    dinners.confirm_invites(dinner_id)
    result = run_tool(
        "send_email",
        {"to": "jordan@example.com", "subject": "Dinner", "body": "You are invited."},
        {"dinner_id": dinner_id, "bot_id": "communicator"},
    )
    assert result["message_id"]
    assert agentmail.MOCK_SENT[0]["to"] == "jordan@example.com"


def test_send_email_requires_agentmail(monkeypatch):
    monkeypatch.setattr(settings, "agentmail_mock", False)
    monkeypatch.setattr(settings, "agentmail_api_key", None)
    result = run_tool("send_email", {"to": "jordan@example.com", "subject": "Dinner", "body": "You are invited."})
    assert "AGENTMAIL_API_KEY" in result["error"]


def test_placeholder_agentmail_key_uses_mock_send(monkeypatch):
    monkeypatch.setattr(settings, "agentmail_mock", False)
    monkeypatch.setattr(settings, "agentmail_api_key", "mock-agentmail-api-key")
    agentmail.reset_mock()
    assert mailbox.using_agentmail() is True
    result = run_tool("send_email", {"to": "jordan@example.com", "subject": "Dinner", "body": "You are invited."})
    assert result["message_id"]
    assert agentmail.MOCK_SENT[0]["to"] == "jordan@example.com"


def test_read_guest_replies_returns_stored_dinner_replies(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    dinner_id = dinners.create(mode="live")
    guest_id = dinners.upsert_guest(dinner_id, "Jordan", "jordan@example.com")
    dinners.save_reply(guest_id, {"attendance": "attending", "allergies": [{"ingredient": "peanuts"}]}, "attending")
    stored = run_tool("read_guest_replies", {"query": "from:jordan"}, {"dinner_id": dinner_id, "bot_id": "communicator"})
    assert stored["guests"][0]["guest"] == "Jordan"
    assert stored["guests"][0]["reply"]["allergies"][0]["ingredient"] == "peanuts"
    unbound = run_tool("read_guest_replies", {"query": "from:jordan"})
    assert unbound["guests"] == []
    assert "AgentMail" in unbound["note"]
