import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from bots import BOTS, resolve
from . import access, agentmail, dinners, mailbox, runner, store
from .agent import run_events
from .settings import settings
from .tools import REGISTRY

ROOT = Path(__file__).resolve().parents[2]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    mailbox.start_poller()
    yield


app = FastAPI(title="Sleigh the Menu", version="0.5.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def no_store_frontend(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".css", ".js")):
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


class NewMessage(BaseModel):
    content: str


class NewDinner(BaseModel):
    mode: str = "live"
    host_name: str | None = None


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
        access.set_cookie(response, token)
    return access.hash_token(token)


@app.post("/dinners", status_code=201)
def create_dinner(request: Request, response: Response, body: NewDinner | None = None):
    body = body or NewDinner()
    mode = "demo" if body.mode == "demo" or settings.demo_only else "live"
    if mode == "live" and not settings.live_mode_enabled:
        raise HTTPException(503, "Live planning is turned off. Demonstration mode is still available.")
    owner = _ensure_session(request, response)
    did = dinners.create(owner, mode)
    if body.host_name:
        dinners._x("UPDATE dinners SET host_name=? WHERE id=?", (body.host_name[:80], did))
    dinners.log_usage("dinner", did, access.client_ip(request))
    return _state(did)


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


@app.post("/dinners/{did}/retry-cart", status_code=202)
async def retry_cart(did: str, request: Request, wait: bool = False):
    access.require_owner(request, did)
    if dinners.menu(did)["is_empty"]:
        raise HTTPException(409, "The menu is not ready yet.")
    dinners.clear_error(did, scope="shopping")
    dinners.set_workflow(did, "finding_groceries")
    dinners.set_status(did, "Finding groceries")
    res = await runner.submit(did, "Retry the grocery cart from the current menu and diner count. Do not change the menu.", wait=wait)
    return {"dinner_id": did, "running": not wait, "queued": res["queued"]}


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


@app.post("/dinners/{did}/messages", status_code=202)
async def dinner_message(did: str, body: NewMessage, request: Request, wait: bool = False):
    access.require_owner(request, did)
    if len(body.content) > 4000:
        raise HTTPException(400, "That message is too long.")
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


@app.post("/webhooks/agentmail")
async def agentmail_webhook(request: Request):
    payload = await request.body()
    try:
        event = agentmail.verify_webhook(payload, dict(request.headers))
    except agentmail.AgentMailError:
        raise HTTPException(400, "Webhook signature could not be verified.")
    await mailbox.ingest_webhook(event)
    return Response(status_code=204)


@app.post("/sessions", status_code=201)
def create_session(body: NewSession):
    bid = resolve(body.bot_id)
    if not bid:
        raise HTTPException(404, f"unknown bot_id {body.bot_id}")
    return store.create_session(bid)


@app.get("/sessions/{sid}")
def get_session(sid: str):
    s = store.get_session(sid)
    if not s:
        raise HTTPException(404, "session not found")
    return {**s, "messages": store.history(sid)}


@app.post("/sessions/{sid}/messages")
async def post_message(sid: str, body: NewMessage, stream: bool = False):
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
