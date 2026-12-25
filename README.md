# Sleigh the Menu

Sleigh the Menu is a multi-agent AI application that plans Christmas dinner from a single conversation. Powered by Grok and AgentMail, four AI agents coordinate guest invitations, interpret dietary preferences, generate personalized recipes, and assemble a budget-aware grocery list.

Originally built by [Akshaj Kumar](https://github.com/akshajkumar8) and [Datt Patel](https://github.com/dattpatel99) at the **1Password × Grok Bot Santa's Agentathon** in San Francisco in December 2026.

**[Try Sleigh the Menu](https://sleigh-the-menu-production.up.railway.app)** · [Original Hackathon Repository](https://github.com/dattpatel99/hackathon-santa)

![Sleigh the Menu – Completed Christmas dinner with AI-generated recipes and grocery cart](./dinner-overview.png)

## Problem

Planning a holiday dinner involves coordinating invitations, tracking RSVPs, accommodating dietary restrictions, choosing recipes, and shopping within a budget. Much of that information arrives through unstructured conversations and email replies.

Sleigh the Menu brings these tasks together in a single application. The host describes their dinner, guests respond by email, and four specialized AI agents work together to produce a personalized menu and grocery list.

## Features

- **Conversational planning** — Specify guests, serving time, cuisine, and budget through a conversation with Chef Santa.
- **Automated invitations** — Review the guest list in a confirmation window, then send individual email invitations through AgentMail.
- **Guest status tracking** — See who has been invited, who has replied, and whose response is still outstanding in Dinner Elf HQ.
- **Guest confirmation emails** — After a reply is recorded, send that guest a confirmation of the attendance and dietary details stored for them.
- **Dietary preference extraction** — Distinguish confirmed allergies, severity, dietary restrictions, preferences, and dislikes from natural language replies.
- **Personalized menus** — Generate four-course menus with ingredient measurements, cooking instructions, preparation times, recipe sources when available, and a clear View recipe action.
- **Save Menu & Recipes** — Download a printable PDF cookbook of the current menu and all four recipes once they are ready.
- **Copy Recipe** — Copy an individual recipe as clean plain text for notes, documents, or messages.
- **Grocery planning** — Consolidate ingredients across recipes, estimate purchase costs, and provide retailer search links.
- **Pantry management** — Mark ingredients already on hand and automatically adjust estimated purchase costs.
- **Real-time updates** — Follow agent activity and dinner progress through Server-Sent Events.
- **Persistent sessions** — Return to an existing dinner without losing guest responses, recipes, or grocery selections.
- **Privacy and abuse prevention** — Browser-session isolation, host email verification, Cloudflare Turnstile, rate limiting, and automatic data expiration.
- **Demo mode** — Explore the complete planning experience without API keys or real emails.

## Architecture

Sleigh the Menu uses four specialized AI agents powered by Grok. The FastAPI backend coordinates their workflows, persists dinner state in SQLite, and streams real-time updates to the frontend through Server-Sent Events (SSE).

```mermaid
flowchart TD
    A[Host Browser] <-->|REST API and SSE| B[FastAPI Backend]

    B <-->|Dinner State| C[(SQLite)]
    B --> D[Agent Orchestrator]
    B <-->|Email| E[AgentMail]

    E <--> F[Guests]
    D <-->|Inference| G[xAI Grok]

    subgraph Agents[AI Agents]
        H[Chef Santa]
        I[Communicator]
        J[Chef]
        K[Shopper]
    end

    D --> H
    D --> I
    D --> J
    D --> K
```

| Agent | Responsibility |
| --- | --- |
| **Chef Santa** | Communicates with the host, collects dinner requirements, and reports progress. |
| **Communicator** | Manages guest invitations, responses, and dietary preferences. |
| **Chef** | Generates personalized four-course menus and structured recipes. |
| **Shopper** | Estimates grocery costs and provides retailer search links for recipe ingredients. |

### Workflow

1. The host describes the dinner and provides guest email addresses.
2. The host reviews the guest list, verifies their email, and confirms the invitations.
3. Communicator sends individual invitations through AgentMail.
4. Incoming replies are matched to their original invitations, processed into structured guest profiles, and acknowledged with a confirmation email to that guest.
5. Chef generates a personalized four-course menu based on the confirmed dinner requirements.
6. The backend consolidates recipe ingredients, and Shopper estimates grocery costs.
7. The host reviews recipes, adjusts pantry selections, and explores retailer links.

### Reliability

- Invitation-specific reply matching prevents historical guest responses from being reused across dinners.
- Signed webhooks and message deduplication support reliable email processing.
- Centralized retry handling manages temporary API failures and rate limits.
- Grocery pricing uses a fallback catalog when live searches are unavailable.
- Completed menus and grocery lists remain accessible when pricing is incomplete.
- Shopping retries preserve existing recipes and pantry selections.

## Technology Stack

| Component | Technology |
| --- | --- |
| Frontend | HTML, CSS, JavaScript |
| Backend | Python, FastAPI, Pydantic, ReportLab |
| AI | xAI Grok (`grok-4.7`) |
| Email | AgentMail, webhooks |
| Database | SQLite |
| Real-time communication | Server-Sent Events (SSE) |
| Security | Cloudflare Turnstile, email verification, signed webhooks |
| Deployment | Railway, Docker |
| Testing | pytest |

## Demo and Live Modes

### Demo Mode

Demo mode uses fictional guests and a scripted dinner planning workflow. It requires no API keys, sends no emails, and makes no paid model calls.

New visitors start in Demo mode.

### Live Mode

Live mode uses Grok for dinner planning and AgentMail for guest communication.

Hosts verify their email address before sending invitations. Successful verification is remembered for 30 days on the same browser. Every new dinner still requires explicit invitation confirmation.

Guest responses are processed independently for each dinner. Hosts can wait for additional replies or proceed with the available information.

## Getting Started

### Prerequisites

- Python 3
- pip
- An xAI API key for live AI planning
- An AgentMail API key for live email communication

API keys are optional when using Demo mode.

### Installation

Clone the repository.

```bash
git clone https://github.com/akshajkumar8/sleigh-the-menu.git
cd sleigh-the-menu
```

Create a virtual environment and install dependencies.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Configure `backend/.env` with the appropriate credentials if using Live mode.

### Run Locally

Start the FastAPI backend from `backend/`.

```bash
PYTHONPATH=. .venv/bin/uvicorn app.main:app --port 8000
```

Open [http://localhost:8000](http://localhost:8000) to access the application.

Alternatively, start the standalone frontend from the repository root in a second terminal.

```bash
python3 serve_frontend.py
```

Open [http://localhost:4173](http://localhost:4173).

Append `?new` to the application URL to start a fresh dinner.

## Configuration

Copy `backend/.env.example` to `backend/.env` for local development. Never commit credentials or environment files containing secrets.

### Core Environment Variables

| Variable | Purpose |
| --- | --- |
| `XAI_API_KEY` | API key for live Grok planning |
| `XAI_MODEL` | Model identifier, defaults to `grok-4.7` |
| `XAI_BASE_URL` | Defaults to `https://api.x.ai/v1` |
| `AGENTMAIL_API_KEY` | API key for live invitations and replies |
| `AGENTMAIL_INBOX_ID` | Existing AgentMail inbox identifier |
| `AGENTMAIL_USERNAME` | Defaults to `chefsanta` |
| `AGENTMAIL_DISPLAY_NAME` | Defaults to `Chef Santa` |
| `AGENTMAIL_WEBHOOK_SECRET` | Signing secret for incoming webhooks |
| `AGENTMAIL_MOCK` | Set to `1` to simulate email delivery locally |
| `MOCK_LLM` | Set to `1` to use the scripted planner |
| `DB_PATH` | SQLite database path, defaults to `sessions.db` |
| `MAIL_POLL` | Enables inbox polling when set to `1` |
| `MAIL_POLL_SECONDS` | Inbox polling interval in seconds |

<details>
<summary><strong>Production and security configuration</strong></summary>

| Variable | Purpose |
| --- | --- |
| `PUBLIC_DEPLOYMENT` | Enables public deployment safeguards |
| `PUBLIC_BASE_URL` | Public HTTPS origin |
| `CORS_ORIGINS` | Allowed frontend origins |
| `TRUST_PROXY` | Enables trusted reverse-proxy handling |
| `COOKIE_SECURE` | Enforces secure session cookies |
| `SESSION_SECRET` | Secret used for session and verification security |
| `REQUIRE_HOST_VERIFICATION` | Requires host email verification before live invitations |
| `TURNSTILE_SITE_KEY` | Public Cloudflare Turnstile site key |
| `TURNSTILE_SECRET_KEY` | Server-side Turnstile secret |
| `DINNER_RETENTION_DAYS` | Dinner retention period, defaults to `30` |
| `LIVE_MODE_ENABLED` | Set to `0` to disable live planning |
| `EMAIL_SENDING_ENABLED` | Set to `0` to disable outbound email |
| `DEMO_ONLY` | Set to `1` to restrict the application to Demo mode |

</details>

<details>
<summary><strong>Rate limits and usage controls</strong></summary>

| Variable | Configured limit |
| --- | --- |
| `MAX_GUESTS_PER_DINNER` | 25 |
| `MAX_LIVE_DINNERS_PER_HOST_PER_DAY` | 15 |
| `MAX_LIVE_DINNERS_PER_IP_PER_DAY` | 50 |
| `MAX_MESSAGES_PER_DINNER` | 50 |
| `MAX_CLARIFICATIONS_PER_GUEST` | 1 |
| `MAX_GLOBAL_EMAILS_PER_DAY` | 200 |
| `MAX_MODEL_CALLS_PER_DINNER` | 40 |
| `MAX_GLOBAL_MODEL_CALLS_PER_DAY` | 1000 |
| `MAX_VERIFICATION_ATTEMPTS_PER_HOUR` | 8 |
| `MAX_VERIFICATION_EMAILS_PER_HOUR` | 4 |
| `MAX_RECIPIENT_INVITES_PER_DAY` | 3 |

Host and IP live-dinner limits are independent. Switching modes, refreshing, restoring an existing dinner, and failed creation attempts do not consume a live-dinner quota. Verification and clarification emails count toward the global email allowance. Railway environment variables override these defaults.

</details>

## Deployment

The application is deployed on Railway using Docker. A single FastAPI process serves the frontend, REST API, and Server-Sent Events.

**Live application:** [sleigh-the-menu-production.up.railway.app](https://sleigh-the-menu-production.up.railway.app)

<details>
<summary><strong>Railway deployment instructions</strong></summary>

### Railway

1. Connect the GitHub repository to a Railway service.
2. Use the root `Dockerfile` and allow Railway to inject `PORT`.
3. Mount a persistent volume at `/data`.
4. Set `DB_PATH=/data/sessions.db`.
5. Configure the production environment variables.
6. Set the health check path to `/health`.
7. Generate a public HTTPS domain.

The deployment uses a single worker with persistent SQLite storage.

### AgentMail

Create a webhook in the AgentMail Console using the following endpoint.

```text
https://<your-public-host>/webhooks/agentmail
```

Subscribe to `message.received` and store the endpoint signing secret in `AGENTMAIL_WEBHOOK_SECRET`.

The backend verifies webhook signatures against the raw request body, deduplicates incoming events, and acknowledges delivery before processing guest responses asynchronously.

Inbox polling can also be enabled to recover delayed messages.

### Cloudflare Turnstile

Create a Turnstile widget for the public hostname and configure `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`.

The production application uses Invisible Turnstile to perform background verification before sending host verification emails.

</details>

## Testing

The backend test suite covers dinner workflows, guest response isolation, dietary extraction, email processing, grocery calculations, session management, rate limiting, and failure recovery.

Install the development dependencies and run the tests from the repository root.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
```

Tests use mocked AI and email services to avoid paid API calls and real email delivery.

## Privacy and Limitations

### Guest Privacy

Dinner records are isolated by browser session. Guest invitations are sent individually, and guest email addresses and dietary notes are not shared with other guests.

Dinner records are retained for 30 days by default. Hosts can delete their dinner using the application's deletion controls.

See the [Privacy Policy](https://sleigh-the-menu-production.up.railway.app/privacy.html) for additional details.

### Dietary Information

Dietary extraction assists with meal planning and may misinterpret unusual or ambiguous replies. Hosts should confirm dietary restrictions with guests and review ingredients, packaging, and cross-contact risks before serving.

### Grocery Pricing

Grocery prices are estimates obtained from live searches, a fallback price catalog, or demonstration fixtures. Some ingredients may have unavailable prices.

When pricing is incomplete, the application displays a subtotal for priced items and identifies the number of remaining unpriced ingredients.

Retailer links open search results for the clean ingredient name unless a verified product page is available. The application does not purchase groceries or place orders.

## Contributors

| Contributor | Contributions |
| --- | --- |
| [Akshaj Kumar](https://github.com/akshajkumar8) | Original frontend and user experience, followed by full-stack development, AgentMail integration, dietary extraction, recipe generation, grocery planning, testing, and production deployment. |
| [Datt Patel](https://github.com/dattpatel99) | Original backend architecture, agent integration, email connectivity, grocery search, credential management, and end-to-end testing. |

The original hackathon prototype used 1Password for credential management. Following the Agentathon, Akshaj continued development and deployed the application on Railway.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
