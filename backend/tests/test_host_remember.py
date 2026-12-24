import time

from fastapi.testclient import TestClient

from app import agentmail, dinners, hostverify
from app.main import app
from app.settings import settings
from tests.helpers import enable_agentmail_mock


def _client():
    return TestClient(app)


def _relax_limits(monkeypatch):
    monkeypatch.setattr(settings, "max_verification_attempts_per_hour", 1000)
    monkeypatch.setattr(settings, "max_verification_emails_per_hour", 1000)
    monkeypatch.setattr(settings, "daily_email_sends", 1000)


def _verify(client, email="host@example.com"):
    dinner = client.post("/dinners", json={"mode": "live"}).json()
    did = dinner["id"]
    started = client.post(f"/dinners/{did}/verify/start", json={"email": email})
    assert started.status_code == 200
    code = agentmail.MOCK_SENT[-1]["text"].split("verification code is ")[1][:6]
    confirmed = client.post(f"/dinners/{did}/verify/confirm", json={"code": code})
    assert confirmed.status_code == 200
    assert "remember_token" not in confirmed.json().get("verification", {})
    return did, confirmed


def test_verified_host_email_is_remembered_for_the_next_dinner(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    monkeypatch.setattr(settings, "require_host_verification", True)
    _relax_limits(monkeypatch)
    client = _client()
    first, confirmed = _verify(client)
    cookie = confirmed.cookies.get(hostverify.REMEMBER_COOKIE) or client.cookies.get(hostverify.REMEMBER_COOKIE)
    assert cookie
    set_cookie = confirmed.headers.get("set-cookie", "")
    assert "sleigh_host_verify=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "samesite=lax" in set_cookie.lower()
    monkeypatch.setattr(settings, "cookie_secure", True)
    from starlette.responses import Response
    secure_response = Response()
    hostverify.set_remember_cookie(secure_response, "token")
    assert "Secure" in secure_response.headers.get("set-cookie", "")

    second = client.post("/dinners", json={"mode": "live"}).json()
    assert second["id"] != first
    assert second["host_verification"]["verified"] is True
    assert second["host_verification"]["email"] == "host@example.com"
    assert dinners.invites_confirmed(second["id"]) is False
    assert second["guests"] == []
    assert hostverify.is_verified(second["id"]) is True
    assert dinners.guest_list(second["id"]) == []


def test_remembered_verification_does_not_copy_guest_dinner_data(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    monkeypatch.setattr(settings, "require_host_verification", True)
    _relax_limits(monkeypatch)
    client = _client()
    first, _confirmed = _verify(client)
    guest_id = dinners.upsert_guest(first, "Sarah", "sarah@example.com")
    dinners.save_reply(guest_id, {"attendance": "attending", "allergies": [{"ingredient": "peanuts"}]}, "attending")
    second = client.post("/dinners", json={"mode": "live"}).json()
    dinners.upsert_guest(second["id"], "Sarah", "sarah@example.com")
    guest = dinners.guest_list(second["id"])[0]
    assert guest["attendance"] == "unknown"
    assert guest["reply"] is None
    assert guest["status"] == "draft"


def test_remembered_verification_expires_and_is_not_extended(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    monkeypatch.setattr(settings, "require_host_verification", True)
    _relax_limits(monkeypatch)
    client = _client()
    _verify(client)
    row = dinners._q("SELECT expires FROM host_remembered WHERE revoked=0")[0]
    original_expires = row[0]
    later = client.post("/dinners", json={"mode": "live"}).json()
    assert later["host_verification"]["verified"] is True
    unchanged = dinners._q("SELECT expires FROM host_remembered WHERE revoked=0")[0][0]
    assert unchanged == original_expires

    dinners._x("UPDATE host_remembered SET expires=?", (time.time() - 5,))
    expired = client.post("/dinners", json={"mode": "live"}).json()
    assert expired["host_verification"]["verified"] is False
    assert hostverify.is_verified(expired["id"]) is False


def test_forgetting_verification_revokes_the_remembered_cookie(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    monkeypatch.setattr(settings, "require_host_verification", True)
    _relax_limits(monkeypatch)
    client = _client()
    did, _confirmed = _verify(client)
    forgotten = client.post(f"/dinners/{did}/verify/forget")
    assert forgotten.status_code == 200
    assert forgotten.json()["host_verification"]["verified"] is False
    nxt = client.post("/dinners", json={"mode": "live"}).json()
    assert nxt["host_verification"]["verified"] is False


def test_changing_host_email_requires_verification_again(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    monkeypatch.setattr(settings, "require_host_verification", True)
    _relax_limits(monkeypatch)
    client = _client()
    did, _confirmed = _verify(client, "host@example.com")
    started = client.post(f"/dinners/{did}/verify/start", json={"email": "other-host@example.com"})
    assert started.status_code == 200
    state = client.get(f"/dinners/{did}").json()
    assert state["host_verification"]["verified"] is False
    nxt = client.post("/dinners", json={"mode": "live"}).json()
    assert nxt["host_verification"]["verified"] is False


def test_remembered_verification_is_bound_to_one_browser_session(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    monkeypatch.setattr(settings, "require_host_verification", True)
    _relax_limits(monkeypatch)
    first_browser = _client()
    _verify(first_browser)
    other_browser = _client()
    dinner = other_browser.post("/dinners", json={"mode": "live"}).json()
    assert dinner["host_verification"]["verified"] is False
    assert dinner["host_verification"]["required"] is True


def test_client_cannot_mark_a_dinner_verified(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    monkeypatch.setattr(settings, "require_host_verification", True)
    _relax_limits(monkeypatch)
    client = _client()
    dinner = client.post("/dinners", json={"mode": "live", "host_verified": True, "verified": True}).json()
    assert dinner["host_verification"]["verified"] is False
    spoofed = client.post(
        f"/dinners/{dinner['id']}/verify/confirm",
        json={"code": "000000", "verified": True, "email": "host@example.com"},
    )
    assert spoofed.status_code == 400
    assert hostverify.is_verified(dinner["id"]) is False


def test_invitation_confirmation_is_still_required_after_remembered_verification(monkeypatch):
    enable_agentmail_mock(monkeypatch)
    monkeypatch.setattr(settings, "require_host_verification", True)
    _relax_limits(monkeypatch)
    monkeypatch.setattr(settings, "mock_llm", False)
    client = _client()
    _verify(client)
    dinner = client.post("/dinners", json={"mode": "live"}).json()
    did = dinner["id"]
    assert dinner["host_verification"]["verified"] is True
    dinners.upsert_guest(did, "Alex", "alex@example.com")
    dinners.set_workflow(did, "awaiting_confirmation")
    assert dinners.invites_confirmed(did) is False
    blocked = client.post(f"/dinners/{did}/messages?wait=true", json={"content": "Please wait"})
    assert blocked.status_code == 202
    assert dinners.invites_confirmed(did) is False
    assert all(item.get("to") != "alex@example.com" for item in agentmail.MOCK_SENT)
