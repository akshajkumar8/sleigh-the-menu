import asyncio
import json

from app import agentmail, dinners, tools
from app.settings import settings


def hq_texts(dinner_id):
    return [item["text"] for item in dinners.state(dinner_id)["hq"] if item["bot"] == "communicator"]


def test_missing_agentmail_is_explicit_and_posted_to_hq(monkeypatch):
    monkeypatch.setattr(settings, "agentmail_mock", False)
    monkeypatch.setattr(settings, "agentmail_api_key", None)
    monkeypatch.setattr(settings, "mock_llm", True)
    dinner_id = dinners.create(mode="live")
    dinners.upsert_guest(dinner_id, "Jordan", "jordan@example.com")
    dinners.confirm_invites(dinner_id)
    result = json.loads(
        asyncio.run(
            tools.run_tool(
                "send_email",
                {"to": "jordan@example.com", "subject": "s", "body": "b"},
                {"dinner_id": dinner_id, "bot_id": "communicator"},
            )
        )
    )
    assert "AGENTMAIL_API_KEY" in result["error"]
    assert any("AGENTMAIL_API_KEY" in text or "not configured" in text.lower() for text in hq_texts(dinner_id))


def test_agentmail_http_failure_is_explicit(monkeypatch):
    monkeypatch.setattr(settings, "agentmail_mock", False)
    monkeypatch.setattr(settings, "agentmail_api_key", "am.real")
    monkeypatch.setattr(settings, "mock_llm", True)

    async def boom(*_args, **_kwargs):
        return {"error": "AgentMail HTTP 403: inbox is not allowed to send", "status": 403}

    monkeypatch.setattr(agentmail, "send_message", boom)
    dinner_id = dinners.create(mode="live")
    dinners.upsert_guest(dinner_id, "Jordan", "jordan@example.com")
    dinners.confirm_invites(dinner_id)
    result = json.loads(
        asyncio.run(
            tools.run_tool(
                "send_email",
                {"to": "jordan@example.com", "subject": "s", "body": "b"},
                {"dinner_id": dinner_id, "bot_id": "communicator"},
            )
        )
    )
    assert result["status"] == 403
    assert "403" in result["error"]
    assert any("Email to jordan@example.com failed" in text for text in hq_texts(dinner_id))
