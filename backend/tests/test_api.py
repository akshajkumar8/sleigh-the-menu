from fastapi.testclient import TestClient

from app.main import app
from app.settings import settings

client = TestClient(app)


def test_bots_endpoint_lists_the_four_dinner_roles():
    response = client.get("/bots")
    assert response.status_code == 200
    assert {bot["id"] for bot in response.json()} == {"chef_santa", "communicator", "chef", "shopper"}
    assert next(bot for bot in response.json() if bot["id"] == "chef_santa")["name"] == "Chef Santa"


def test_cors_allows_frontend_dev_origin():
    response = client.options(
        "/dinners",
        headers={"Origin": "http://localhost:4173", "Access-Control-Request-Method": "POST"},
    )
    assert response.headers.get("access-control-allow-origin") == "http://localhost:4173"


def test_legacy_session_requires_xai_key_when_not_mocked():
    settings.mock_llm = False
    settings.xai_api_key = None
    try:
        session_id = client.post("/sessions", json={"bot_id": "event_manager"}).json()["id"]
        assert client.get(f"/sessions/{session_id}").json()["bot_id"] == "chef_santa"
        response = client.post(f"/sessions/{session_id}/messages", json={"content": "hi"})
        assert response.status_code == 502 and "XAI_API_KEY" in response.text
        assert client.post("/sessions", json={"bot_id": "nope"}).status_code == 404
    finally:
        settings.mock_llm = True


def test_instacart_and_stub_tools_are_gone():
    names = {tool["name"] for tool in client.get("/tools").json()}
    assert not ({"search_products", "add_to_cart"} & names)
    assert {"set_cart_item", "clear_cart"} <= names
    shopper = next(bot for bot in client.get("/bots").json() if bot["id"] == "shopper")
    assert {"web_search", "set_cart_item", "clear_cart"} <= set(shopper["tools"])


def test_unknown_dinner_returns_not_found():
    assert client.get("/dinners/nope").status_code == 404
    assert client.post("/dinners/nope/messages", json={"content": "x"}).status_code == 404
    assert client.get("/dinners/nope/events").status_code == 404


def test_home_page_has_invitation_confirmation_controls():
    home = client.get("/")
    assert home.status_code == 200
    assert 'id="invite-confirm"' in home.text
    assert 'id="invite-send"' in home.text
    assert "Confirm &amp; Send Invitations" in home.text
    assert 'id="invite-confirm-body"' in home.text
    assert 'id="invite-dialog"' in home.text
    assert 'id="guest-status"' in home.text
    assert 'id="guest-dialog"' in home.text
    assert "View guests" in home.text
    assert 'id="guest-status-list"' in home.text
    assert "View recipe" in client.get("/js/app.js").text
    assert 'id="save-menu"' in home.text
    assert "Save Menu &amp; Recipes" in home.text
    assert 'id="recipe-copy"' in home.text
    assert "Copy Recipe" in home.text
    assert "Save Menu & Recipes" in client.get("/js/app.js").text
    assert "Copy Recipe" in client.get("/js/app.js").text
    script = client.get("/js/app.js")
    assert script.status_code == 200
    assert "This network has reached today's live dinner limit." in script.text
    assert "This browser has reached today's live dinner limit." in script.text
    assert "Live planning is turned off. Demonstration mode is still available." in script.text
    assert "This request was blocked. Reload the page and try again." in script.text
    assert "The kitchen had a server error." in script.text


def test_privacy_page_and_owner_can_delete_dinner():
    owner, other = TestClient(app), TestClient(app)
    dinner = owner.post("/dinners", json={"mode": "demo"}).json()
    privacy = owner.get("/privacy.html")
    assert privacy.status_code == 200
    assert "AgentMail" in privacy.text
    assert "Gmail" not in privacy.text and "SendGrid" not in privacy.text
    assert "We use Cloudflare Turnstile to help prevent automated abuse and protect the application." in privacy.text
    assert "Turnstile operates in the background" in privacy.text
    assert 'href="https://www.cloudflare.com/turnstile-privacy-policy/"' in privacy.text
    assert "Cloudflare's Turnstile Privacy Addendum" in privacy.text
    assert "Information We Collect" in privacy.text
    assert "How Your Information Is Used" in privacy.text
    assert "Guest Privacy" in privacy.text
    assert "Data Retention and Deletion" in privacy.text
    assert "Dietary Information" in privacy.text
    assert "Security and Abuse Prevention" in privacy.text
    assert "This page is a factual description of the app, not a compliance certification." not in privacy.text
    assert "xAI Grok API" in privacy.text
    assert "confirmation email" in privacy.text.lower()
    assert "download a PDF of the current menu and recipes" in privacy.text
    assert "They do not include guest names, email addresses, or private dietary records." in privacy.text
    assert other.delete(f"/dinners/{dinner['id']}").status_code == 404
    deleted = owner.delete(f"/dinners/{dinner['id']}")
    assert deleted.status_code == 200
    assert owner.get(f"/dinners/{dinner['id']}").status_code == 404


def test_sessions_cannot_read_each_others_dinners():
    first_client, second_client = TestClient(app), TestClient(app)
    first = first_client.post("/dinners", json={"mode": "live"}).json()
    second = second_client.post("/dinners", json={"mode": "live"}).json()
    assert first["id"] != second["id"]
    assert first_client.get(f"/dinners/{first['id']}").status_code == 200
    assert second_client.get(f"/dinners/{first['id']}").status_code == 404
    assert first_client.get(f"/dinners/{second['id']}").status_code == 404
