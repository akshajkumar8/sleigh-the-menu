"""Tool registry. Each tool = Python function + JSON schema. Add a tool with @tool(...)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from bots import resolve
from . import dinners
from .settings import settings


class ToolNotConfigured(Exception):
    pass


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., Any]

    def spec(self) -> dict:  # Responses API function-tool shape
        return {"type": "function", "name": self.name, "description": self.description, "parameters": self.parameters}


REGISTRY: dict[str, Tool] = {}
SERVER_TOOLS = {"web_search": {"type": "web_search"}}  # xAI server-side tools


def tool(name: str, description: str, parameters: dict):
    def deco(fn):
        REGISTRY[name] = Tool(name, description, parameters, fn)
        return fn
    return deco


def _did(ctx: dict) -> str:
    if not ctx.get("dinner_id"):
        raise ValueError("no dinner context: this tool only works inside /dinners")
    return ctx["dinner_id"]


def tool_specs(names: list[str]) -> list[dict]:
    return [SERVER_TOOLS[n] if n in SERVER_TOOLS else REGISTRY[n].spec() for n in names if n in SERVER_TOOLS or n in REGISTRY]


async def run_tool(name: str, args: dict, ctx: dict) -> str:
    """Execute a tool; always returns a string (errors go back to the model, not raised)."""
    t = REGISTRY.get(name)
    if not t:
        return json.dumps({"error": f"unknown tool {name}"})
    try:
        out = t.fn(ctx=ctx, **args)
        if hasattr(out, "__await__"):
            out = await out
        return out if isinstance(out, str) else json.dumps(out)
    except ToolNotConfigured as e:
        return json.dumps({"error": str(e)})
    except Exception as e:  # noqa: BLE001
        return json.dumps({"error": f"{type(e).__name__}: {e}"})


# ---- dinner-driving tools -------------------------------------------------------
@tool("post_to_hq", "Post a short (1-2 sentence) update to the Dinner Elf HQ feed. Your bot name is added automatically.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
def post_to_hq(ctx: dict, text: str):
    clean = _complete_hq(text)
    if re.search(r"\b(please draft|please retry|please price|shopper, please|chef, please)\b", clean, re.I):
        return {"ok": True, "skipped": "internal orchestration is not posted to HQ"}
    if re.search(r"\bsafe for\b", clean, re.I):
        clean = re.sub(r"Safe for [^.]+\.", "The proposed recipe excludes the recorded allergens. Please verify ingredients and packaging before serving.", clean, flags=re.I)
    dinners.post_hq(_did(ctx), ctx["bot_id"], clean)
    ctx["hq_posted"] = True
    return {"ok": True}


def _complete_hq(text: str, limit: int = 420) -> str:
    clean = re.sub(r"[*_`#]+", "", text or "").strip()
    clean = re.sub(r"\n{3,}", "\n\n", clean)
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if end >= 80:
        return cut[: end + 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > 40 else cut).rstrip() + "."


@tool("set_course", "Set or update one course on the menu card. Only pass fields you know; others are kept. cost = USD for the whole table.",
      {"type": "object", "properties": {"course": {"type": "string", "enum": dinners.COURSES}, "dish": {"type": "string"},
                                        "minutes": {"type": "integer"}, "cost": {"type": "number"}}, "required": ["course"]})
def set_course(ctx: dict, course: str, dish: str | None = None, minutes: int | None = None, cost: float | None = None):
    did = _did(ctx)
    if ctx.get("revision") and dinners.revision(did) != ctx["revision"]:
        return {"error": "Dinner state changed. Call get_dinner_state and revise the menu before saving it."}
    if dish:
        from .dietary import menu_conflicts
        dessert = [dish] if str(course).strip().lower() == "dessert" else []
        flags = menu_conflicts(dinners.guest_list(did), [dish], dessert)
        if flags:
            return {"error": "This dish conflicts with confirmed guest requirements: " + ", ".join(flags)}
    m = dinners.set_course(did, course, dish, minutes, cost)
    return {"ok": True, "total": m["total"], "remaining": m["remaining"]}


@tool("set_recipe", "Save the structured recipe for one course. Every ingredient needs item, quantity, and unit. Keep quantity and unit separate. If the same ingredient is used in two steps, list it twice. Include prep, cook, rest, and chill minutes.",
      {"type": "object", "properties": {
          "course": {"type": "string", "enum": dinners.COURSES},
          "dish": {"type": "string"},
          "description": {"type": "string"},
          "servings": {"type": "integer"},
          "prep_minutes": {"type": "integer"},
          "cook_minutes": {"type": "integer"},
          "rest_minutes": {"type": "integer"},
          "chill_minutes": {"type": "integer"},
          "ingredients": {"type": "array", "items": {"type": "object", "properties": {
              "item": {"type": "string"},
              "name": {"type": "string"},
              "quantity": {"type": ["string", "number"], "description": "numeric amount, e.g. 0.75 or 2"},
              "unit": {"type": "string", "description": "culinary unit such as tsp, tbsp, cup, lb, oz, clove, pinch, or loaf"},
              "notes": {"type": "string", "description": "optional preparation, e.g. minced or freshly ground"},
          }, "required": ["quantity", "unit"]}},
          "steps": {"type": "array", "items": {"type": "string"}},
          "dietary_notes": {"type": "array", "items": {"type": "string"}},
      }, "required": ["course", "dish", "ingredients", "steps"]})
def set_recipe(ctx: dict, course: str, dish: str, ingredients: list, steps: list, description: str | None = None,
               servings: int | None = None, prep_minutes: int | None = None, cook_minutes: int | None = None,
               rest_minutes: int | None = None, chill_minutes: int | None = None, dietary_notes: list | None = None):
    from .recipes import recipe_payload, validate_recipe
    did = _did(ctx)
    notes = dietary_notes or [
        "No listed allergen was identified in the proposed ingredients.",
        "The proposed recipe excludes the recorded allergens. Please verify ingredients and packaging before serving.",
    ]
    cleaned = []
    for note in notes:
        text = str(note)
        if re.search(r"\bsafe for\b", text, re.I):
            text = "The proposed recipe excludes the recorded allergens. Please verify ingredients and packaging before serving."
        cleaned.append(text)
    recipe = recipe_payload(
        str(course).strip().lower(), dish, description=description or "", servings=servings or dinners.diner_count(did) or 2,
        prep_minutes=prep_minutes, cook_minutes=cook_minutes, rest_minutes=rest_minutes, chill_minutes=chill_minutes,
        ingredients=ingredients, steps=steps, dietary_notes=cleaned,
    )
    issues = validate_recipe(recipe)
    if issues:
        return {"error": "Recipe is missing measurement units. Call set_recipe again with quantity and unit for every ingredient. " + "; ".join(issues)}
    dinners.set_recipe(did, recipe)
    if prep_minutes or cook_minutes:
        dinners.set_course(did, course, dish=dish, minutes=(prep_minutes or 0) + (cook_minutes or 0))
    return {"ok": True, "course": course, "time_label": recipe["time_label"]}


@tool("set_menu_meta", "Set menu title, serve time (e.g. '6:30 PM'), guest first names, and total budget in USD. Pass only what you know.",
      {"type": "object", "properties": {"title": {"type": "string"}, "serve_time": {"type": "string"},
                                        "guests": {"type": "array", "items": {"type": "string"}}, "budget": {"type": "number"}}})
def set_menu_meta(ctx: dict, title: str | None = None, serve_time: str | None = None, guests: list[str] | None = None, budget: float | None = None):
    m = dinners.set_meta(_did(ctx), title, serve_time, guests, budget)
    return {"ok": True, "total": m["total"], "remaining": m["remaining"]}


@tool("get_dinner_state", "Read the authoritative dinner facts: diner count, budget, cuisine, allergies, workflow, menu, and cart. Use this instead of asking another bot.",
      {"type": "object", "properties": {}})
def get_dinner_state(ctx: dict):
    return dinners.authoritative_state(_did(ctx))


@tool("set_status", "Set the short status pill text, e.g. 'Waiting on the wish list' or 'Emailing Maya, Theo'.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
def set_status(ctx: dict, text: str):
    did = _did(ctx)
    if dinners.workflow(did) == "awaiting_confirmation":
        dinners.set_status(did, "Waiting for invitation confirmation")
        return {
            "ok": True,
            "status": dinners.public_status(did),
            "note": "Invitations are still waiting for the host to confirm. Do not tell the host to press Send.",
        }
    dinners.set_status(did, text)
    return {"ok": True, "status": dinners.public_status(did)}


@tool("set_cart_item", "Add or update one grocery line in the shared cart (matched by item name). price = estimated USD for this whole line (quantity included). Use price 0 only when the item is free; if no reliable price exists, omit price and the line will show Price unavailable. Never invent a retailer product ID. Prefer a Walmart or Target search URL from the clean ingredient name unless a product page's identity and package size were verified. Keep recipe quantities on the cart line, not in the search URL. Never checks out. Include every required ingredient, including salt, pepper, oils, butter, flour, sugar, vanilla, herbs, and garnishes. Do not assume the host already owns pantry staples.",
      {"type": "object", "properties": {"course": {"type": "string", "enum": dinners.CART_COURSES, "description": "which dish the ingredient is for, or other"},
                                        "item": {"type": "string"}, "quantity": {"type": "string", "description": "e.g. '2 cans (15 oz)'"},
                                        "price": {"type": "number"}, "store": {"type": "string", "description": "retailer, e.g. Target"},
                                        "url": {"type": "string"}, "note": {"type": "string"}},
       "required": ["course", "item", "quantity"]})
def set_cart_item(ctx: dict, course: str, item: str, quantity, price: float | None = None, store: str | None = None, url: str | None = None, note: str | None = None):
    c = dinners.set_cart_item(_did(ctx), course, item, quantity, price, store, url, note)
    m = dinners.menu(ctx["dinner_id"])
    return {"ok": True, "cart_total": c["total"], "remaining": m["remaining"], "unpriced_count": c["unpriced_count"]}


@tool("clear_cart", "Remove all cart lines (or only the lines for one course).",
      {"type": "object", "properties": {"course": {"type": "string"}}})
def clear_cart(ctx: dict, course: str | None = None):
    c = dinners.clear_cart(_did(ctx), course)
    return {"ok": True, "cart_total": c["total"]}


# ---- inter-bot ----------------------------------------------------------------
@tool("ask_bot", "Ask another Dinner Elf bot to do something or answer a question. bot ids: communicator, chef, shopper.",
      {"type": "object", "properties": {"bot_id": {"type": "string"}, "question": {"type": "string"}}, "required": ["bot_id", "question"]})
async def ask_bot(ctx: dict, bot_id: str, question: str):
    from .agent import run_bot_once  # lazy: avoid import cycle
    target = resolve(bot_id)
    if not target:
        return {"error": f"unknown bot {bot_id}"}
    if ctx.get("depth", 0) >= 2:
        return {"error": "max ask_bot depth reached"}
    if target == ctx.get("bot_id"):
        return {"error": "a bot cannot ask itself"}
    did = ctx.get("dinner_id")
    prompt = question
    if did:
        prompt = (
            f"{question}\n\nUse get_dinner_state for authoritative facts. "
            "Do not ask another bot for them. If a model call fails with a rate limit, stop and report that error."
        )
    res = await run_bot_once(target, prompt, ctx)
    if res.get("error") and "rate" in str(res.get("error")).lower():
        res["retry"] = False
        res["error_kind"] = "rate_limit"
    if did and not res.get("error") and not res.get("posted_to_hq") and res.get("answer"):
        dinners.post_hq(did, target, _complete_hq(res["answer"]))
    return res


# ---- connector tools --------------------------------------------------------------
def _client() -> httpx.AsyncClient:  # one place to patch in tests
    return httpx.AsyncClient(timeout=20)


def _real(value: str | None) -> bool:
    return bool(value) and not value.strip().lower().startswith("mock-")


def _tell_hq(ctx: dict, text: str):
    if ctx.get("dinner_id"):
        dinners.post_hq(ctx["dinner_id"], ctx.get("bot_id") or "communicator", text)
        ctx["hq_posted"] = True


@tool("read_guest_replies", "Read-only: return the stored guest replies for this dinner. The model never searches a mailbox.",
      {"type": "object", "properties": {"query": {"type": "string", "description": "Optional filter; ignored because replies are already stored per dinner"}, "max_results": {"type": "integer"}}, "required": []})
async def read_guest_replies(ctx: dict, query: str = "", max_results: int = 5):
    if ctx.get("dinner_id"):
        guests = dinners.guest_list(ctx["dinner_id"])
        replies = [{"guest": g["name"], "attendance": g["attendance"], "reply": g["reply"], "status": g["status"]} for g in guests]
        return {"guests": replies, "note": "These are stored guest replies for this dinner only."}
    return {"guests": [], "note": "Guest replies are stored per dinner after AgentMail delivers them."}


@tool("send_email", "Send an email to a guest through AgentMail.",
      {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}}, "required": ["to", "subject", "body"]})
async def send_email(ctx: dict, to: str, subject: str, body: str):
    if ctx.get("dinner_id"):
        did = ctx["dinner_id"]
        if dinners.mode(did) == "demo":
            return {"error": "demo mode does not send email"}
        if not dinners.invites_confirmed(did):
            return {"error": "invitations need the host's confirmation before sending"}
        from . import hostverify, limits
        if not hostverify.is_verified(did):
            return {"error": "the host email must be verified before sending"}
        if not settings.email_sending_enabled or settings.demo_only:
            return {"error": "email sending is turned off"}
        allowed = {g["email"].lower() for g in dinners.guest_list(did)}
        recipient = to.strip().lower()
        if recipient not in allowed:
            return {"error": "that address was not confirmed by the host"}
        existing = [
            inv for inv in dinners.invitations(did)
            if inv["recipient"].lower() == recipient and inv["status"] in {"submitted", "replied"}
        ]
        if existing:
            return {"status": "submitted", "message_id": existing[0].get("message_id"), "thread_id": existing[0].get("thread_id")}
        if not limits.consume_email():
            return {"error": "the daily email allowance has been reached"}
    from . import agentmail, mailbox
    if not mailbox.using_agentmail():
        message = "not configured: set AGENTMAIL_API_KEY in backend/.env or the process environment"
        if ctx.get("dinner_id"):
            _tell_hq(ctx, "Live email is not configured. Set AGENTMAIL_API_KEY before sending invitations.")
        return {"error": message}
    html_body = f"<p>{body}</p>"
    result = await agentmail.send_message(to, subject, body, html_body, reply_to=mailbox.reply_inbox())
    if result.get("error"):
        if ctx.get("dinner_id"):
            _tell_hq(ctx, f"Email to {to} failed ({result['error'][:160]}).")
        return result
    return {"status": result.get("status"), "message_id": result.get("message_id"), "thread_id": result.get("thread_id")}
