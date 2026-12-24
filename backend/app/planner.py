"""Backend orchestration for menu planning and grocery pricing.

Chef Santa still talks to the host. After replies are ready, the backend calls
Chef and Shopper directly so a dinner does not spend extra model rounds on
handoffs, repeated dinner-state prompts, or a second orchestration pass.
"""
from __future__ import annotations

import asyncio
import logging
import time

from . import complete, dinners, grocery, limits
from .agent import run_bot_once
from .retry import classify_model_error
from .settings import settings

log = logging.getLogger("sleigh.planner")

CHEF_PROMPT = (
    "Plan the Christmas menu from the authoritative dinner state already provided. "
    "Call get_dinner_state once if you need a field that is missing. "
    "Choose starter, main, side, and dessert. Save every course with set_course and set_recipe. "
    "Honor confirmed allergies and the requested cuisine. Do not assume a guest who has not replied has no restrictions. "
    "Do not ask another bot. Do not build or price the grocery cart. "
    "Save all four courses and recipes before you finish. Post one short HQ note."
)

SHOPPER_PROMPT = (
    "The grocery list already contains every saved recipe ingredient. "
    "Call get_dinner_state if needed, then price the existing cart lines. "
    "Use web_search only to estimate a price. Never invent a price or a verified product ID. "
    "If a reliable price is unavailable, keep the ingredient and leave the price empty. "
    "Do not change the menu or recipes. Do not remove ingredients. Do not ask another bot. "
    "Post one short HQ note when finished."
)


def _consume_model_budget(did: str) -> str | None:
    if dinners.model_calls(did) >= settings.max_model_calls_per_dinner:
        return "I've reached the planning limit for this dinner. Your saved menu and replies are still here."
    if not limits.consume("global", "all", "model", settings.max_global_model_calls_per_day):
        return "Live planning has reached today's model-use limit. Your saved dinner is still here, and demonstration mode still works."
    dinners.bump_model_calls(did)
    return None


async def _run_bot(did: str, bot_id: str, prompt: str) -> dict:
    blocked = _consume_model_budget(did)
    if blocked:
        log.warning("shop_job model_skipped dinner=%s bot=%s reason=budget", did, bot_id)
        return {"error": blocked}
    log.info("shop_job model_invoke dinner=%s bot=%s", did, bot_id)
    ctx = {"dinner_id": did, "depth": 0, "revision": dinners.revision(did)}
    started = time.perf_counter()
    result = await run_bot_once(bot_id, prompt, ctx)
    log.info(
        "shop_job model_done dinner=%s bot=%s duration_ms=%.1f error=%s",
        did,
        bot_id,
        (time.perf_counter() - started) * 1000,
        bool(result.get("error")),
    )
    return result


async def _run_shopper(did: str) -> dict:
    timeout = float(settings.grocery_price_timeout_seconds or 50)
    try:
        return await asyncio.wait_for(_run_bot(did, "shopper", SHOPPER_PROMPT), timeout=timeout)
    except asyncio.TimeoutError:
        log.warning("shop_job timeout dinner=%s timeout_s=%s", did, timeout)
        return {"error": "TimeoutError: grocery pricing timed out"}


def _menu_ready(did: str) -> bool:
    return grocery.menu_and_recipes_ready(did)


def _settle_pricing(did: str, result: dict, started: float) -> dict:
    grocery.fill_cart_from_recipes(did)
    grocery.apply_fallback_prices(did)
    cart = dinners.cart_state(did)
    duration_ms = (time.perf_counter() - started) * 1000
    ready = complete.cart_ready(did)
    error = result.get("error")
    if ready:
        complete.maybe_complete(did)
    if error:
        kind = classify_model_error(RuntimeError(str(error)))
        log.warning("shop_job failure dinner=%s kind=%s duration_ms=%.1f", did, kind, duration_ms)
        if ready and not cart.get("unpriced_count"):
            log.info("shop_job complete dinner=%s duration_ms=%.1f fallback=1 unpriced=0", did, duration_ms)
            return {"ok": True, "stage": "shopping", "cart_items": len(cart["items"]), "unpriced_count": 0, "fallback": True}
        dinners.set_workflow(did, "dinner_ready" if ready else "finding_groceries")
        dinners.set_status(did, "Dinner ready" if ready else "Grocery pricing needs another try")
        dinners.set_error(
            did,
            "Grocery pricing hit a temporary problem. Your menu and grocery list are still here.",
            scope="shopping",
            retry="retry-cart",
            detail=str(error)[:240],
        )
        return {"ok": False, "stage": "shopping", "error": error, "kind": kind, "cart_items": len(cart["items"])}
    if ready:
        log.info("shop_job complete dinner=%s duration_ms=%.1f unpriced=%s", did, duration_ms, cart.get("unpriced_count", 0))
        return {"ok": True, "stage": "shopping", "cart_items": len(cart["items"]), "unpriced_count": cart.get("unpriced_count", 0)}
    dinners.set_status(did, "Grocery pricing needs another try")
    dinners.set_error(
        did,
        "Grocery pricing did not finish. Your menu and grocery list are still here.",
        scope="shopping",
        retry="retry-cart",
    )
    log.warning("shop_job failure dinner=%s reason=cart_incomplete duration_ms=%.1f", did, duration_ms)
    return {"ok": False, "stage": "shopping", "error": "cart incomplete", "kind": "fatal"}


async def plan_menu(did: str) -> dict:
    dinners.set_workflow(did, "preparing_menu")
    dinners.set_status(did, "Preparing the menu")
    dinners.post_hq(did, "chef", "Chef is planning four courses from the confirmed guest replies.")
    if not _menu_ready(did):
        result = await _run_bot(did, "chef", CHEF_PROMPT)
        if result.get("error"):
            kind = classify_model_error(RuntimeError(str(result["error"])))
            log.warning("chef planning failed dinner=%s kind=%s", did, kind)
            if _menu_ready(did):
                grocery.fill_cart_from_recipes(did)
            return {"ok": False, "stage": "menu", "error": result["error"], "kind": kind}
        if not _menu_ready(did):
            return {"ok": False, "stage": "menu", "error": "Chef did not finish all four courses and recipes.", "kind": "fatal"}
    grocery.fill_cart_from_recipes(did)
    return await price_cart(did)


async def price_cart(did: str) -> dict:
    started = time.perf_counter()
    log.info("shop_job start dinner=%s", did)
    if not _menu_ready(did):
        log.warning("shop_job failure dinner=%s reason=menu_incomplete duration_ms=%.1f", did, (time.perf_counter() - started) * 1000)
        return {"ok": False, "stage": "menu", "error": "The menu is not ready yet.", "kind": "fatal"}
    grocery.fill_cart_from_recipes(did)
    dinners.set_workflow(did, "finding_groceries")
    dinners.set_status(did, "Finding groceries")
    dinners.clear_error(did, scope="shopping")
    dinners.post_hq(did, "shopper", "Shopper is pricing the grocery list from the saved recipes.")
    result = await _run_shopper(did)
    return _settle_pricing(did, result, started)


async def accept_shop_retry(did: str, wait: bool = False) -> dict:
    from . import runner

    if dinners.shop_job_locked(did) or not dinners.claim_shop_job(did):
        log.info("shop_job deduped dinner=%s running=%s locked=%s", did, runner.is_running(did), dinners.shop_job_locked(did))
        return {"dinner_id": did, "running": True, "queued": True, "deduped": True}
    log.info("shop_job accepted dinner=%s", did)
    dinners.clear_error(did, scope="shopping")
    dinners.set_workflow(did, "finding_groceries")
    dinners.set_status(did, "Finding groceries")
    try:
        res = await runner.submit(did, "Retry grocery pricing from the current menu.", wait=wait, job="shop")
    except Exception:
        dinners.release_shop_job(did)
        log.exception("shop_job failure dinner=%s reason=submit", did)
        raise
    if wait:
        dinners.release_shop_job(did)
    return {"dinner_id": did, "running": not wait, "queued": res["queued"], "deduped": False}


def recover_interrupted_jobs() -> int:
    recovered = 0
    for did in dinners.dinner_ids():
        workflow = dinners.workflow(did)
        locked = dinners.shop_job_locked(did)
        if not locked and workflow not in {"finding_groceries", "preparing_menu"}:
            continue
        dinners.release_shop_job(did)
        menu_ready = grocery.menu_and_recipes_ready(did)
        if menu_ready:
            grocery.fill_cart_from_recipes(did)
            grocery.apply_fallback_prices(did)
            cart = dinners.cart_state(did)
            if complete.cart_ready(did):
                complete.maybe_complete(did)
                if cart.get("unpriced_count"):
                    dinners.set_error(
                        did,
                        "Grocery pricing was interrupted. Your menu and grocery list are still here.",
                        scope="shopping",
                        retry="retry-cart",
                    )
                recovered += 1
                log.info("shop_job recovered dinner=%s stage=shopping", did)
                continue
            if cart.get("unpriced_count") or workflow == "finding_groceries":
                dinners.set_workflow(did, "finding_groceries")
                dinners.set_status(did, "Grocery pricing needs another try")
                dinners.set_error(
                    did,
                    "Grocery pricing was interrupted. Your menu and grocery list are still here.",
                    scope="shopping",
                    retry="retry-cart",
                )
                recovered += 1
                log.info("shop_job recovered dinner=%s stage=shopping", did)
                continue
        if workflow == "preparing_menu":
            dinners.set_error(
                did,
                "Menu planning was interrupted. Your dinner is still here.",
                scope="kitchen",
                retry="reload",
            )
            recovered += 1
            log.info("shop_job recovered dinner=%s stage=menu", did)
    return recovered
