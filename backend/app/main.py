import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from bots import BOTS, resolve
from . import access, agentmail, cookbook, dinners, hostverify, limits, mailbox, planner, runner, store, workflow
from .agent import run_events
from .guests import valid_email
from .settings import settings
from .tools import REGISTRY

ROOT = Path(__file__).resolve().parents[2]


async def _retention_loop():
    while True:
        await asyncio.sleep(3600)
        try:
            limits.purge_expired_dinners()
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    limits.purge_expired_dinners()
    planner.recover_interrupted_jobs()
    mailbox.start_poller()
    retention = asyncio.create_task(_retention_loop())
    yield
    retention.cancel()


app = FastAPI(title="Sleigh the Menu", version="0.5.0", lifespan=lifespan)
_cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
if settings.public_base_url:
    _cors_origins.append(settings.public_base_url.strip().rstrip("/"))
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def no_store_frontend(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.url.path != "/webhooks/agentmail":
        if not access.origin_allowed(request):
            return Response("Cross-origin request blocked.", status_code=403)
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".css", ".js")):
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if settings.public_deployment:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


class NewMessage(BaseModel):
    content: str


class NewDinner(BaseModel):
    mode: str = "live"
    host_name: str | None = None
    turnstile_token: str | None = None


class VerifyStart(BaseModel):
    email: str
    turnstile_token: str | None = None


class VerifyConfirm(BaseModel):
    code: str


class NewSession(BaseModel):
    bot_id: str


def _state(did: str) -> dict:
    return {**dinners.state(did), "running": runner.is_running(did)}


def _live_ready() -> bool:
    return bool(settings.xai_api_key) and mailbox.live_email_ready() and mailbox.inbound_ready() and settings.live_mode_enabled and not settings.demo_only


@app.get("/health")
def health():
    return {
        "ok": True,
        "mock_llm": settings.mock_llm,
        "xai_key_configured": bool(settings.xai_api_key),
        "model": settings.xai_model,
        "live_ready": _live_ready(),
        "email_ready": mailbox.live_email_ready() and mailbox.inbound_ready(),
        "email_provider": mailbox.email_provider(),
        "demo_available": True,
    }


@app.get("/bots")
def list_bots():
    return [{"id": b.id, "name": b.name, "description": b.description, "model": b.model or settings.xai_model,
             "tools": b.tools, "prompt_source": b.prompt_source} for b in BOTS.values()]


@app.get("/tools")
def list_tools():
    return [{"name": t.name, "description": t.description, "parameters": t.parameters} for t in REGISTRY.values()]


def _ensure_session(request: Request, response: Response) -> str:
    token = access.read_token(request)
    if not token:
        token = access.new_token()
        access.set_cookie(response, token, request)
    return access.hash_token(token)


@app.get("/config")
def public_config():
    return {
        "default_mode": "demo" if settings.public_deployment else "live",
        "demo_available": True,
        "live_ready": _live_ready(),
        "verification_required": hostverify.required(),
        "turnstile_site_key": settings.turnstile_site_key or None,
        "public_deployment": settings.public_deployment,
    }


@app.post("/dinners", status_code=201)
async def create_dinner(request: Request, response: Response, body: NewDinner | None = None):
    body = body or NewDinner()
    requested = "demo" if body.mode == "demo" else "live"
    if requested == "live" and (settings.demo_only or not settings.live_mode_enabled):
        raise HTTPException(503, "Live planning is turned off. Demonstration mode is still available.")
    mode = requested
    owner = _ensure_session(request, response)
    ip = access.client_ip(request)
    ip_cap = settings.max_live_dinners_per_ip_per_day if settings.public_deployment else None
    consumed_live = False
    if mode == "live":
        blocked = limits.consume_live_dinner(owner, ip, settings.daily_live_dinners, ip_cap)
        if blocked == "host":
            raise HTTPException(429, "This host has reached today's live dinner limit.")
        if blocked == "ip":
            raise HTTPException(429, "This network has reached today's live dinner limit.")
        consumed_live = True
    try:
        did = dinners.create(owner, mode)
        if body.host_name:
            dinners._x("UPDATE dinners SET host_name=? WHERE id=?", (body.host_name[:80], did))
        hostverify.sync_remembered(request, did)
        dinners.log_usage("dinner", did, access.client_ip(request))
        return _state(did)
    except Exception:
        if consumed_live:
            limits.release_live_dinner(owner, ip if ip_cap is not None else None)
        raise


@app.get("/dinners/{did}")
def get_dinner(did: str, request: Request):
    access.require_owner(request, did)
    return _state(did)


@app.delete("/dinners/{did}")
def delete_dinner(did: str, request: Request):
    access.require_owner(request, did)
    dinners.delete_dinner(did)
    return {"ok": True}


class HostUpdate(BaseModel):
    host_name: str | None = None


class InvitationGuest(BaseModel):
    name: str | None = None
    email: str


class InvitationDraft(BaseModel):
    host_name: str | None = None
    event_date: str | None = None
    serve_time: str | None = None
    budget: float | None = None
    cuisine: str | None = None
    diner_count: int | None = None
    guests: list[InvitationGuest] | None = None


@app.post("/dinners/{did}/confirm", status_code=202)
async def confirm_invitations(did: str, request: Request, wait: bool = False):
    access.require_owner(request, did)
    dinners.add_chat(did, "user", "You", "Yes")
    res = await runner.submit(did, "yes", wait=wait)
    return {"dinner_id": did, "running": not wait, "queued": res["queued"]}


@app.post("/dinners/{did}/host")
def update_host(did: str, body: HostUpdate, request: Request):
    access.require_owner(request, did)
    if body.host_name:
        dinners.set_dinner_details(did, host_name=body.host_name[:80])
    return _state(did)


@app.post("/dinners/{did}/invitation-draft")
def update_invitation_draft(did: str, body: InvitationDraft, request: Request):
    access.require_owner(request, did)
    if dinners.invites_confirmed(did) or dinners.workflow(did) not in {"collecting", "awaiting_confirmation"}:
        raise HTTPException(409, "Invitations can only be edited before they are sent.")
    if body.guests is not None:
        if len(body.guests) > settings.max_guests:
            raise HTTPException(400, f"This dinner can include at most {settings.max_guests} guests.")
        cleaned = []
        seen = set()
        for guest in body.guests:
            email = (guest.email or "").strip().lower()
            if not valid_email(email):
                raise HTTPException(400, "Each guest needs a valid email address.")
            if email in seen:
                continue
            seen.add(email)
            cleaned.append({"name": (guest.name or "").strip()[:80], "email": email})
        try:
            dinners.replace_draft_guests(did, cleaned)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if body.serve_time or body.budget is not None:
        dinners.set_meta(did, serve_time=body.serve_time, budget=body.budget)
    details = {}
    if body.host_name:
        details["host_name"] = body.host_name[:80]
    if body.event_date:
        details["event_date"] = body.event_date[:80]
    if body.cuisine:
        details["cuisine"] = body.cuisine[:80]
    if body.diner_count is not None:
        details["diner_count"] = max(1, min(int(body.diner_count), settings.max_guests + 1))
    if details:
        dinners.set_dinner_details(did, **details)
    if dinners.guest_list(did):
        dinners.set_workflow(did, "awaiting_confirmation")
        dinners.set_status(did, "Waiting for invitation confirmation")
    dinners.emit(did, "guests.updated", {"guests": dinners.guest_list(did), "guest_tracker": dinners.guest_tracker(did)})
    return _state(did)


@app.post("/dinners/{did}/retry-cart", status_code=202)
async def retry_cart(did: str, request: Request, wait: bool = False):
    access.require_owner(request, did)
    if dinners.menu(did)["is_empty"]:
        raise HTTPException(409, "The menu is not ready yet.")
    return await planner.accept_shop_retry(did, wait=wait)


class PantryUpdate(BaseModel):
    item_id: str
    owned: bool


@app.post("/dinners/{did}/pantry")
def update_pantry(did: str, body: PantryUpdate, request: Request):
    access.require_owner(request, did)
    try:
        cart = dinners.set_owned(did, body.item_id, body.owned)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"cart": cart, "menu": dinners.menu(did)}


@app.get("/dinners/{did}/recipes/{course}")
def get_recipe(did: str, course: str, request: Request):
    access.require_owner(request, did)
    recipe = dinners.get_recipe(did, course)
    if not recipe:
        raise HTTPException(404, "recipe not found")
    cart = dinners.cart_state(did)
    recipe = {**recipe, "estimated_cost": next((c["cost"] for c in dinners.menu(did)["courses"] if c["course"] == course), None)}
    recipe["cart_items"] = [item for item in cart["items"] if item["course"] in {course, "other"}]
    return recipe


@app.get("/dinners/{did}/menu.pdf")
def download_menu_pdf(did: str, request: Request):
    access.require_owner(request, did)
    if not cookbook.recipes_ready(did):
        raise HTTPException(409, "The menu and recipes are not ready to save yet.")
    try:
        pdf, filename = cookbook.build_pdf(did)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception:
        raise HTTPException(500, "The PDF could not be prepared.")
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "private, no-store, max-age=0",
        "Pragma": "no-cache",
    }
    return Response(content=pdf, media_type="application/pdf", headers=headers)


@app.post("/dinners/{did}/messages", status_code=202)
async def dinner_message(did: str, body: NewMessage, request: Request, wait: bool = False):
    access.require_owner(request, did)
    if len(body.content) > 4000:
        raise HTTPException(400, "That message is too long.")
    if dinners.host_message_count(did) >= settings.max_messages_per_dinner:
        raise HTTPException(429, "This dinner has reached its message limit.")
    msg = dinners.add_chat(did, "user", "You", body.content)
    res = await runner.submit(did, body.content, wait=wait)
    return {"dinner_id": did, "message": msg, "running": not wait, "queued": res["queued"]}


@app.get("/dinners/{did}/events")
async def dinner_events(did: str, request: Request, after: int | None = None, follow: bool = True):
    access.require_owner(request, did)
    h = request.headers.get("last-event-id")
    if h and h.isdigit():
        after = int(h)
    elif after is None:
        after = dinners.last_event_id(did)

    async def gen():
        cur, idle = after, 0.0
        yield "retry: 2000\n\n"
        while True:
            evs = dinners.events_after(did, cur)
            for e in evs:
                cur = e["id"]
                yield f"id: {e['id']}\nevent: {e['type']}\ndata: {json.dumps(e['data'])}\n\n"
            if not follow:
                return
            if await request.is_disconnected():
                return
            if evs:
                idle = 0.0
            else:
                await asyncio.sleep(0.1)
                idle += 0.1
                if idle >= 15:
                    idle = 0.0
                    yield ": ping\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/dinners/{did}/verify/start")
async def start_verification(did: str, body: VerifyStart, request: Request, response: Response):
    access.require_owner(request, did)
    address = (body.email or "").strip().lower()
    remembered = hostverify.remembered_email(request)
    if remembered and address and remembered != address:
        hostverify.revoke_request(request)
        hostverify.clear_remember_cookie(response, request)
        hostverify.forget_dinner(did)
    result = await hostverify.start(did, body.email, access.client_ip(request), body.turnstile_token)
    if not result.get("ok"):
        raise HTTPException(400, result.get("error") or "Verification could not start.")
    return {**_state(did), "verification": result}


@app.post("/dinners/{did}/verify/confirm")
def confirm_verification(did: str, body: VerifyConfirm, request: Request, response: Response):
    access.require_owner(request, did)
    result = hostverify.confirm(did, body.code, access.client_ip(request))
    if not result.get("ok"):
        raise HTTPException(400, result.get("error") or "Verification failed.")
    token = result.pop("remember_token", None)
    if token:
        hostverify.revoke_request(request)
        hostverify.set_remember_cookie(response, token, request)
    public = {key: value for key, value in result.items() if key != "remember_token"}
    return {**_state(did), "verification": public}


@app.post("/dinners/{did}/verify/forget")
def forget_verification(did: str, request: Request, response: Response):
    access.require_owner(request, did)
    hostverify.revoke_request(request)
    hostverify.forget_dinner(did)
    hostverify.clear_remember_cookie(response, request)
    return _state(did)


@app.post("/dinners/{did}/proceed", status_code=202)
async def proceed_dinner(did: str, request: Request):
    access.require_owner(request, did)
    note = await workflow.proceed_with_available(did)
    dinners.add_chat(did, "assistant", "Chef Santa", note)
    return {"dinner_id": did, "note": note, "state": _state(did)}


@app.post("/webhooks/agentmail")
async def agentmail_webhook(request: Request, background: BackgroundTasks):
    if settings.public_deployment and not settings.agentmail_webhook_secret:
        raise HTTPException(503, "Webhook delivery is not configured.")
    payload = await request.body()
    try:
        event = agentmail.verify_webhook(payload, dict(request.headers))
    except agentmail.AgentMailError:
        raise HTTPException(400, "Webhook signature could not be verified.")
    background.add_task(mailbox.ingest_webhook, event)
    return Response(status_code=204)


def _legacy_sessions_allowed():
    if settings.public_deployment:
        raise HTTPException(404, "not found")


@app.post("/sessions", status_code=201)
def create_session(body: NewSession):
    _legacy_sessions_allowed()
    bid = resolve(body.bot_id)
    if not bid:
        raise HTTPException(404, f"unknown bot_id {body.bot_id}")
    return store.create_session(bid)


@app.get("/sessions/{sid}")
def get_session(sid: str):
    _legacy_sessions_allowed()
    s = store.get_session(sid)
    if not s:
        raise HTTPException(404, "session not found")
    return {**s, "messages": store.history(sid)}


@app.post("/sessions/{sid}/messages")
async def post_message(sid: str, body: NewMessage, stream: bool = False):
    _legacy_sessions_allowed()
    s = store.get_session(sid)
    if not s:
        raise HTTPException(404, "session not found")
    items = store.history(sid)
    user = {"role": "user", "content": body.content}
    items.append(user)
    store.add_message(sid, user)

    if stream:
        async def gen():
            async for ev in run_events(s["bot_id"], items, {}):
                if ev["type"] == "item":
                    store.add_message(sid, ev["item"])
                else:
                    yield f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    final, tool_events, err = None, [], None
    async for ev in run_events(s["bot_id"], items, {}):
        if ev["type"] == "item":
            store.add_message(sid, ev["item"])
        elif ev["type"] == "text":
            final = ev["text"]
        elif ev["type"] in ("tool_call", "tool_result"):
            tool_events.append(ev)
        elif ev["type"] == "error":
            err = ev["error"]
    if err:
        raise HTTPException(502, err)
    return {"session_id": sid, "reply": final, "tool_events": tool_events}


if (ROOT / "index.html").exists():
    app.mount("/css", StaticFiles(directory=ROOT / "css"), name="css")
    app.mount("/js", StaticFiles(directory=ROOT / "js"), name="js")

    @app.get("/")
    def home():
        return FileResponse(ROOT / "index.html")

    @app.get("/privacy.html")
    def privacy():
        return FileResponse(ROOT / "privacy.html")
