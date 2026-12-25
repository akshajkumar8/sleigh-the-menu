"""Per-dinner background runs.

A dinner has at most one *orchestration* running (Chef Santa + the bots it calls). The user can still message at any
time: a message that arrives mid-run
  1. gets a quick Chef Santa reply right away (a short model call with the current dinner state as context), and
  2. is put in the dinner's inbox, which the orchestrator drains between tool rounds (agent.run_events calls ctx["drain"])
     and again when it thinks it is finished, so a message is never dropped. Whatever is still in the inbox when a run ends
     starts a follow-up turn.
SQLite writes are serialized by a threading lock in store.py (and every write is one short synchronous call on the event
loop); the per-dinner asyncio.Lock here guards the running flag / inbox hand-off.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from bots import BOTS
from . import complete, dinners, grocery, limits, mock, planner, workflow
from .guests import parse_guest_entries
from .agent import client, run_events
from .retry import call_with_retry
from .settings import settings

log = logging.getLogger("sleigh.runner")
_EMAIL_RE = __import__("re").compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", __import__("re").I)


def _safe_log(text: str) -> str:
    return _EMAIL_RE.sub("[redacted-email]", str(text or ""))[:240]

MID_RUN_PREFIX = "[The host wrote this while you were working]"
FALLBACK_REPLY = "Got it. I've passed that to the team and they'll work it in as soon as the current step finishes."
QUICK_INSTRUCTIONS = (
    "You are Chef Santa, the host's warm, brief assistant for a holiday dinner. Your team (Communicator, Chef, Shopper) is working in the "
    "background right now. Reply to the host's latest message in 1-2 short sentences. Answer status questions from the dinner state below. "
    "If the host asks for a change (for example 'make it vegetarian'), acknowledge it and say you've passed it to the team; never say it "
    "is already done. No lists, no markdown. Never tell the host to press Send. The chat Send button only sends a chat message. "
    "If invitation confirmation is pending, tell the host to open Review Your Invitations or reply yes in chat. "
    "Never claim invitations were sent unless the dinner state shows they were submitted."
)


@dataclass
class Pending:
    text: str
    mid_run: bool = False
    reply: str | None = None
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    job: str = "chat"

    def as_text(self) -> str:
        if not self.mid_run:
            return self.text
        out = f"{MID_RUN_PREFIX} {self.text}"
        if self.reply:
            out += f"\n[You already answered them in chat with: {self.reply}] Don't repeat that; act on the request."
        return out


@dataclass
class DinnerRun:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    inbox: list[Pending] = field(default_factory=list)
    running: bool = False
    recovering: bool = False
    tasks: set = field(default_factory=set)  # strong refs: worker + quick-reply tasks


_runs: dict[str, DinnerRun] = {}


def _run(did: str) -> DinnerRun:
    return _runs.setdefault(did, DinnerRun())


def is_running(did: str) -> bool:
    st = _runs.get(did)
    return bool(st and st.running)


def _spawn(st: DinnerRun, coro) -> asyncio.Task:
    t = asyncio.create_task(coro)
    st.tasks.add(t)
    t.add_done_callback(st.tasks.discard)
    return t


async def submit(did: str, text: str, wait: bool = False, job: str = "chat") -> dict:
    """Record nothing itself (the caller echoes the user message); starts a run, or queues the text into the running one.
    Returns {"queued": bool}. wait=True blocks until all background work for this dinner is finished (tests)."""
    st = _run(did)
    async with st.lock:
        if st.running:
            if job == "shop" and any(item.job == "shop" for item in st.inbox):
                log.info("shop_job deduped dinner=%s reason=already_queued", did)
                return {"queued": True, "deduped": True}
            p = Pending(text, mid_run=True, job=job)
            st.inbox.append(p)
            if job == "chat":
                _spawn(st, _quick_reply(did, p))
            else:
                p.ready.set()
            queued = True
        else:
            st.running = True
            _spawn(st, _worker(did, st, Pending(text, job=job)))
            queued = False
    if wait:
        while st.tasks:
            await asyncio.gather(*list(st.tasks), return_exceptions=True)
    return {"queued": queued}


async def _take(st: DinnerRun) -> list[Pending]:
    async with st.lock:
        taken, st.inbox[:] = list(st.inbox), []
    for p in taken:  # wait (briefly) for the quick reply so the orchestrator knows what was already said
        try:
            await asyncio.wait_for(p.ready.wait(), 20)
        except asyncio.TimeoutError:
            pass
    return taken


async def _worker(did: str, st: DinnerRun, first: Pending | str):
    dinners.emit(did, "run.state", {"running": True})
    batch = [first if isinstance(first, Pending) else Pending(first)]
    try:
        while batch:
            try:
                await _turn(did, st, batch)
                await _after_turn(did)
            except Exception as e:  # noqa: BLE001
                await _handle_run_error(did, e)
            async with st.lock:
                left, st.inbox[:] = list(st.inbox), []
                if not left:  # atomic with respect to submit(): a later message starts a fresh worker
                    st.running = False
                    dinners.release_shop_job(did)
                    dinners.prune_tokens(did)
                    dinners.emit(did, "run.state", {"running": False})
                    dinners.emit(did, "done", {})
            for p in left:
                await p.ready.wait()
            batch = left
    finally:
        if st.running:  # only reachable on cancellation
            st.running = False
            dinners.release_shop_job(did)
            dinners.emit(did, "done", {})


async def _turn(did: str, st: DinnerRun, batch: list[Pending]):
    demo = settings.mock_llm or dinners.mode(did) == "demo"
    if demo:
        if batch[0].mid_run:  # leftovers from a finished run: acknowledge them in HQ
            await mock.handle_notes(did, batch)
        elif dinners.mode(did) == "demo":
            await mock.run_demo(did, batch[0].text, drain=lambda: _take(st))
        else:
            await mock.run(did, batch[0].text, drain=lambda: _take(st))
            await mock.handle_notes(did, await _take(st))  # anything that arrived during the last step
        return
    text = batch[0].text
    job = batch[0].job or "chat"
    if job == "plan":
        result = await planner.plan_menu(did)
        if not result.get("ok") and result.get("stage") == "menu":
            dinners.set_error(
                did,
                "The kitchen hit a problem. Your dinner is still here.",
                scope="kitchen",
                retry="reload",
                detail=str(result.get("error") or "")[:240],
            )
        return
    if job == "shop":
        await planner.price_cart(did)
        return
    workflow.absorb_host_details(did, text)
    proceed_note = await workflow.maybe_proceed_with_available(did, text)
    if proceed_note:
        dinners.add_chat(did, "assistant", "Chef Santa", proceed_note)
        return
    note = await workflow.maybe_confirm_and_send(did, text)
    if note:
        dinners.add_chat(did, "assistant", "Chef Santa", note)
        return
    if dinners.workflow(did) == "awaiting_confirmation" and dinners.guest_list(did):
        if parse_guest_entries(text):
            dinners.add_chat(did, "assistant", "Chef Santa", workflow.CONFIRM_REVIEW)
            dinners.post_hq(did, "communicator", "Guest list is ready. Waiting for the host to confirm before any email is sent.")
        else:
            dinners.add_chat(did, "assistant", "Chef Santa", workflow.CONFIRM_PENDING)
        return
    items = dinners.load_items(did)
    for p in batch:
        user = {"role": "user", "content": p.as_text()}
        items.append(user)
        dinners.add_item(did, user)

    async def drain() -> list[dict]:
        return [{"role": "user", "content": p.as_text()} for p in await _take(st)]

    if dinners.model_calls(did) >= settings.max_model_calls_per_dinner:
        dinners.add_chat(did, "assistant", "Chef Santa", "I've reached the planning limit for this dinner. Your saved menu and replies are still here.")
        return
    if not limits.consume("global", "all", "model", settings.max_global_model_calls_per_day):
        dinners.add_chat(did, "assistant", "Chef Santa", "Live planning has reached today's model-use limit. Your saved dinner is still here, and demonstration mode still works.")
        return
    dinners.bump_model_calls(did)
    ctx = {"dinner_id": did, "depth": 0, "drain": drain, "revision": dinners.revision(did)}
    async for ev in run_events("chef_santa", items, ctx):
        if ev["type"] == "token":
            dinners.emit(did, "chat.token", {"text": ev["text"]})
        elif ev["type"] == "text":
            dinners.add_chat(did, "assistant", "Chef Santa", ev["text"])
        elif ev["type"] == "item":
            dinners.add_item(did, ev["item"])
        elif ev["type"] == "error":
            await _handle_run_error(did, RuntimeError(ev["error"]), detail=ev["error"])


def _shopping_incomplete(did: str) -> bool:
    menu = dinners.menu(did)
    if menu["is_empty"] or not all(course.get("dish") for course in menu["courses"]):
        return False
    return not complete.cart_ready(did)


async def _after_turn(did: str) -> None:
    workflow_ = dinners.workflow(did)
    launch_flow = workflow_ in {"finding_groceries", "preparing_menu", "dinner_ready", "reviewing_preferences"}
    current = dinners.current_error(did)
    if current and current.get("scope") == "shopping":
        grocery.fill_cart_from_recipes(did)
        grocery.apply_fallback_prices(did)
        if complete.cart_ready(did):
            complete.maybe_complete(did)
        return
    if launch_flow and grocery.menu_and_recipes_ready(did):
        grocery.fill_cart_from_recipes(did)
        grocery.apply_fallback_prices(did)
    if launch_flow and complete.cart_ready(did):
        complete.maybe_complete(did)
        return
    if launch_flow and _shopping_incomplete(did):
        grocery.fill_cart_from_recipes(did)
        grocery.apply_fallback_prices(did)
        if complete.cart_ready(did):
            complete.maybe_complete(did)
            return
        dinners.set_workflow(did, "finding_groceries")
        dinners.set_status(did, "Grocery pricing needs another try")
        dinners.set_error(
            did,
            "Grocery pricing did not finish. Your menu is still here.",
            scope="shopping",
            retry="retry-cart",
        )


async def _handle_run_error(did: str, exc: BaseException, detail: str | None = None) -> None:
    text = detail or f"{type(exc).__name__}: {exc}"
    log.warning("dinner %s run error: %s", did, _safe_log(text))
    dinners.emit(did, "error", {"error": text})
    menu_ready = grocery.menu_and_recipes_ready(did) or not dinners.menu(did)["is_empty"]
    if menu_ready and (_shopping_incomplete(did) or dinners.workflow(did) in {"finding_groceries", "dinner_ready"}):
        grocery.fill_cart_from_recipes(did)
        grocery.apply_fallback_prices(did)
        if complete.cart_ready(did):
            complete.maybe_complete(did)
            return
        dinners.set_workflow(did, "finding_groceries")
        dinners.set_status(did, "Grocery pricing needs another try")
        dinners.set_error(
            did,
            "Grocery pricing hit a temporary problem. Your menu is still here.",
            scope="shopping",
            retry="retry-cart",
            detail=text,
        )
        return
    dinners.set_error(
        did,
        "The kitchen hit a problem. Your dinner is still here.",
        scope="kitchen",
        retry="reload",
        detail=text,
    )


# ---- quick reply while the team is busy ---------------------------------------------
async def _quick_reply(did: str, p: Pending):
    try:
        try:
            reply = mock.quick_reply(did, p.text) if settings.mock_llm else await _model_quick_reply(did, p.text)
        except Exception as e:  # noqa: BLE001
            log.warning("quick reply failed for %s: %s", did, e)
            dinners.emit(did, "error", {"error": f"Quick reply failed ({type(e).__name__}: {e}); sent a holding reply instead."})
            reply = FALLBACK_REPLY
        p.reply = reply
        dinners.add_chat(did, "assistant", "Chef Santa", reply, quick=True)
    finally:
        p.ready.set()  # never leave the orchestrator waiting


async def _model_quick_reply(did: str, text: str) -> str:
    bot = BOTS["chef_santa"]
    resp = await call_with_retry(
        lambda: client().responses.create(
            model=bot.model or settings.xai_model, instructions=QUICK_INSTRUCTIONS + "\n\n" + dinners.summary(did),
            input=[{"role": "user", "content": text}], store=False, max_output_tokens=300),
        label="quick_reply",
    )
    out = (getattr(resp, "output_text", None) or "").strip()
    if not out:
        raise RuntimeError("empty reply from the model")
    return out
