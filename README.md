# Sleigh the Menu

Sleigh the Menu is a multi-agent application that plans Christmas dinner from a single conversation. Powered by Grok and AgentMail, four AI agents coordinate guest invitations, interpret dietary preferences, generate personalized recipes, and assemble a grocery list within the host's budget. Originally built at the 1Password x Grok Bot Santa's Agentathon in San Francisco.

![Sleigh the Menu – Completed Christmas dinner with AI-generated recipes and grocery cart](./dinner-overview.png)

## Problem

Holiday dinner planning has to account for several guests at once: who is coming, what they cannot eat, what they prefer, and what still needs to be bought. Those details usually arrive as unstructured email replies. A useful planner has to collect them, keep confirmed allergies separate from preferences, and produce a menu the host can actually cook and shop for.

## Features

- Host chat with Chef Santa for guest emails, date, time, cuisine, and budget
- Invitation confirmation before any live email is sent
- Guest replies collected through AgentMail
- Dietary extraction that keeps allergies, denials, severity, and enjoyed foods distinct
- Four-course menu with recipes, measurements, and source links when available
- Grocery cart with estimated prices, pantry marking, and retailer search links
- Demonstration mode that needs no API keys and sends no email
- Browser-session isolation, dinner deletion, and a privacy page

## Architecture

Sleigh the Menu uses four AI agents powered by Grok. The FastAPI backend coordinates their workflows, persists dinner state in SQLite, and streams real-time updates to the frontend through Server-Sent Events (SSE).

```mermaid
flowchart TD
    A[Host Browser] --> B[Frontend]
    B -->|REST API| C[FastAPI Backend]
    C -->|Server-Sent Events| B

    C <-->|Dinner State| D[(SQLite)]
    C --> E[Agent Orchestration]
    E <-->|Model Inference| F[xAI Grok]

    subgraph Agents[AI Agents]
        G[Chef Santa]
        H[Communicator]
        I[Chef]
        J[Shopper]
    end

    E --> G
    E --> H
    E --> I
    E --> J

    C <-->|Invitations and Replies| K[AgentMail]
    K <-->|Email| L[Guests]
```

| Agent | Responsibility |
| --- | --- |
| **Chef Santa** | Coordinates the dinner planning workflow and communicates with the host. |
| **Communicator** | Manages guest invitations, responses, and dietary preferences. |
| **Chef** | Generates personalized four-course menus and structured recipes. |
| **Shopper** | Consolidates ingredients, estimates grocery costs, and provides retailer search links. |

## Technology stack

- Static frontend: HTML, CSS, and JavaScript
- Backend: Python, FastAPI, SQLite, and Server-Sent Events
- Model: xAI Grok (`grok-4.7`)
- Email: AgentMail
- Tests: pytest

## Local installation

```bash
cd backend
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

To run the backend test suite from a clean checkout, install the development requirements instead:

```bash
cd backend
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
```

Start the backend from `backend/`:

```bash
PYTHONPATH=. .venv/bin/uvicorn app.main:app --port 8000
```

In another terminal, from the repository root:

```bash
python3 serve_frontend.py
```

Open [http://localhost:4173](http://localhost:4173). The backend can also serve the page at [http://localhost:8000](http://localhost:8000). Use `?new` to start a fresh dinner.

## Environment variables

Copy `backend/.env.example` to `backend/.env`. Do not commit `.env`.

| Variable | Purpose |
|---|---|
| `XAI_API_KEY` | Required for live Grok planning |
| `XAI_MODEL` | Defaults to `grok-4.7` |
| `XAI_BASE_URL` | Defaults to `https://api.x.ai/v1` |
| `AGENTMAIL_API_KEY` | Required for live invitations and replies |
| `AGENTMAIL_INBOX_ID` | Optional existing inbox id |
| `AGENTMAIL_USERNAME` | Defaults to `chefsanta` |
| `AGENTMAIL_DISPLAY_NAME` | Defaults to `Chef Santa` |
| `AGENTMAIL_WEBHOOK_SECRET` | Required for public webhook delivery |
| `AGENTMAIL_MOCK` | `1` records mail locally and does not call AgentMail |
| `MOCK_LLM` | `1` runs the scripted demonstration planner |
| `DB_PATH` | SQLite path, default `sessions.db` |

If AgentMail is missing, live mode reports a configuration error and does not try another email provider.

## Demo mode and live mode

**Demo mode** uses the scripted planner. It needs no API keys, sends no email, and uses fictional guests.

**Live mode** needs `XAI_API_KEY` for planning. Real invitations also need `AGENTMAIL_API_KEY`. The host must confirm the guest list before invitations are sent. Guest replies are interpreted, then merged into the stored guest profile. Confirmed allergens stay excluded even when severity is unknown.

## Testing

Backend tests force mock mode, blank live keys, and do not call Grok or AgentMail:

```bash
cd backend
.venv/bin/pytest -q
```

## Privacy and dietary limitations

Guest emails, replies, and dietary notes are stored with the dinner and are visible only to the browser session that created it. Delete this dinner removes that dinner's stored records.

Dietary extraction is assistive. It can miss an unusual phrasing, and it is not a substitute for confirming restrictions with guests. The host should review the menu, recipes, and grocery labels before cooking or serving.

## Grocery pricing limitations

Cart prices are estimates from search results or demonstration fixtures. Some required items may have no price. Retailer links open search pages unless a verified product page is available. The app does not buy groceries or place orders.

## Contributors

Originally developed by [Akshaj Kumar](https://github.com/akshajkumar8) and [Datt Patel](https://github.com/dattpatel99) at the 1Password × Grok Bot Santa's Agentathon in San Francisco in December 2026.

Following the hackathon, Akshaj continued development of Sleigh the Menu, adding AgentMail integration, automated guest response processing, dietary preference extraction, personalized recipes, and budget-aware grocery planning.

The original prototype used 1Password for credential management.

[Original hackathon repository](https://github.com/dattpatel99/hackathon-santa)

## License

MIT. See [LICENSE](LICENSE).
