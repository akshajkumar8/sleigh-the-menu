# Sleigh the Menu backend

FastAPI backend for the Sleigh the Menu frontend (`index.html`, `js/app.js`). Chef Santa, Communicator, Chef, and Shopper run on the xAI Grok Responses API (`POST https://api.x.ai/v1/responses`, default model `grok-4.7`). The xAI key stays on the server.

UI mapping: left chat = `chat`, center menu card = `menu`, Dinner Elf HQ = `hq`, status pill = `status`.

## Run

```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env
# Demonstration: no keys, no email
MOCK_LLM=1 MAIL_POLL=0 PYTHONPATH=. uvicorn app.main:app --port 8000
# Live mode: set XAI_API_KEY and AGENTMAIL_API_KEY in .env
PYTHONPATH=. uvicorn app.main:app --port 8000
# Tests
pip install -r requirements-dev.txt
.venv/bin/pytest -q
```

From the repository root, serve the page with `python3 serve_frontend.py` and open [http://localhost:4173](http://localhost:4173). The API base is `window.SLEIGH_API_BASE` in `js/config.js`, or `?api=http://host:port`. `?new` starts a fresh dinner.

## Environment

Live planning needs `XAI_API_KEY`. Live email uses AgentMail only. Required live email variable: `AGENTMAIL_API_KEY`. Optional: `AGENTMAIL_INBOX_ID`, `AGENTMAIL_USERNAME`, `AGENTMAIL_DISPLAY_NAME`, `AGENTMAIL_WEBHOOK_SECRET`, `AGENTMAIL_MOCK`.

If AgentMail is not configured, live invitations are not sent and the host sees a configuration error. Demonstration mode still works.

Non-secret defaults live in `.env.example`: `XAI_MODEL`, `XAI_BASE_URL`, `DB_PATH`, `CORS_ORIGINS`, `MOCK_LLM`, `MOCK_DELAY`.

## Email

Communicator sends invitations through AgentMail after the host confirms the guest list. Replies return to the Chef Santa inbox and are matched by thread, reply headers, invitation token, and guest address. `read_guest_replies` returns stored replies for the current dinner. The model does not search a mailbox.

Local inbound mail can be polled. Public webhook delivery uses `POST /webhooks/agentmail` and requires `AGENTMAIL_WEBHOOK_SECRET`. The production webhook URL is `https://<your-public-host>/webhooks/agentmail`. Create the AgentMail webhook for `message.received`, store the `whsec_` signing secret server-side, verify Svix signatures against the raw body, and deduplicate on `event_id` and `message_id` so webhook retries and local polling cannot process the same reply twice. The endpoint returns `204` immediately after signature checks.

## Frontend flow

1. `POST /dinners` or `GET /dinners/{id}` for the saved dinner id.
2. Open `EventSource("/dinners/{id}/events")`.
3. `POST /dinners/{id}/messages` with the host text.
4. Reload restores the dinner from SQLite. A dinner id is not authorization; the `sleigh_session` cookie is.

## REST

- `GET /health` reports `mock_llm`, `xai_key_configured`, `model`, `live_ready`, `email_ready`, `email_provider`, and `demo_available`.
- `POST /dinners` creates a dinner for the current browser session.
- `GET /dinners/{id}` returns dinner state, including cart and guest progress.
- `POST /dinners/{id}/messages` accepts host chat. `?wait=true` is used by tests.
- `GET /dinners/{id}/events` streams chat, HQ, menu, cart, and status updates.
- `DELETE /dinners/{id}` deletes a dinner owned by the current session.
- `POST /webhooks/agentmail` accepts signed AgentMail events.

## Grocery cart

Shopper records cart lines with `set_cart_item`. The cart is never checked out. Prices are estimates. Links may be retailer search pages. Demonstration mode uses example prices and search URLs.

## Tests

Tests force mock mode, blank live keys, and do not call Grok or AgentMail. They cover dinner flow, cart, AgentMail mocks, guest extraction, recipes, pantry accounting, and session isolation.
