"""Backend orchestration for menu planning and grocery pricing.

Chef Santa still talks to the host. After replies are ready, the backend calls
Chef and Shopper directly so a dinner does not spend extra model rounds on
handoffs, repeated dinner-state prompts, or a second orchestration pass.
"""
from __future__ import annotations

import logging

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
        return {"error": blocked}
    ctx = {"dinner_id": did, "depth": 0, "revision": dinners.revision(did)}
    return await run_bot_once(bot_id, prompt, ctx)


def _menu_ready(did: str) -> bool:
    return grocery.menu_and_recipes_ready(did)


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
    if not _menu_ready(did):
        return {"ok": False, "stage": "menu", "error": "The menu is not ready yet.", "kind": "fatal"}
    grocery.fill_cart_from_recipes(did)
    dinners.set_workflow(did, "finding_groceries")
    dinners.set_status(did, "Finding groceries")
    dinners.clear_error(did, scope="shopping")
    dinners.post_hq(did, "shopper", "Shopper is pricing the grocery list from the saved recipes.")
    result = await _run_bot(did, "shopper", SHOPPER_PROMPT)
    grocery.fill_cart_from_recipes(did)
    cart = dinners.cart_state(did)
    if result.get("error"):
        kind = classify_model_error(RuntimeError(str(result["error"])))
        log.warning("grocery pricing failed dinner=%s kind=%s", did, kind)
        if complete.cart_ready(did):
            complete.maybe_complete(did, announce=True)
        dinners.set_workflow(did, "finding_groceries" if not complete.cart_ready(did) else "dinner_ready")
        dinners.set_status(did, "Grocery pricing needs another try")
        dinners.set_error(
            did,
            "Grocery pricing hit a temporary problem. Your menu and grocery list are still here.",
            scope="shopping",
            retry="retry-cart",
            detail=str(result["error"])[:240],
        )
        return {"ok": False, "stage": "shopping", "error": result["error"], "kind": kind, "cart_items": len(cart["items"])}
    if complete.cart_ready(did):
        complete.maybe_complete(did)
        return {"ok": True, "stage": "shopping", "cart_items": len(cart["items"]), "unpriced_count": cart.get("unpriced_count", 0)}
    dinners.set_status(did, "Grocery pricing needs another try")
    dinners.set_error(
        did,
        "Grocery pricing did not finish. Your menu and grocery list are still here.",
        scope="shopping",
        retry="retry-cart",
    )
    return {"ok": False, "stage": "shopping", "error": "cart incomplete", "kind": "fatal"}
