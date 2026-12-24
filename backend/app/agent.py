"""Agent loop on the xAI Responses API (POST /v1/responses) with client-side function calling."""
from __future__ import annotations

import json
from typing import AsyncIterator

from openai import AsyncOpenAI

from bots import BOTS
from .retry import call_with_retry
from .settings import settings
from .tools import run_tool, tool_specs

_client: AsyncOpenAI | None = None


class NoApiKey(Exception):
    pass


def client() -> AsyncOpenAI:
    global _client
    if not settings.xai_api_key:
        raise NoApiKey("XAI_API_KEY is not set. Put it in backend/.env or the process environment, or start with MOCK_LLM=1 for the demonstration.")
    if _client is None:
        # Application code owns retries. SDK retries would multiply 429 traffic.
        _client = AsyncOpenAI(api_key=settings.xai_api_key, base_url=settings.xai_base_url, max_retries=0)
    return _client


async def _drain(ctx: dict) -> list[dict]:
    fn = ctx.get("drain")
    return list(await fn()) if fn else []


async def run_events(bot_id: str, items: list[dict], ctx: dict | None = None) -> AsyncIterator[dict]:
    """Yields: token{text} | text{text} (assistant text of a round) | tool_call | tool_result | item{item} | error | done.
    New Responses-API input items are appended to items in place (and yielded as 'item')."""
    bot = BOTS[bot_id]
    ctx = {**(ctx or {}), "bot_id": bot_id}
    specs = tool_specs(bot.tools)
    instructions = bot.prompt
    if ctx.get("dinner_id"):
        from . import dinners
        instructions += "\n\nAuthoritative dinner state:\n" + dinners.summary(ctx["dinner_id"])
    try:
        c = client()
        for _ in range(settings.max_tool_rounds):
            stream = await call_with_retry(
                lambda: c.responses.create(model=bot.model or settings.xai_model, instructions=instructions,
                                           input=items, tools=specs, stream=True, store=False),
                label=f"{bot_id}.responses",
            )
            text, calls = "", []
            async for ev in stream:
                if ev.type == "response.output_text.delta":
                    text += ev.delta
                    yield {"type": "token", "text": ev.delta}
                elif ev.type == "response.output_item.done" and getattr(ev.item, "type", "") == "function_call":
                    calls.append(ev.item)
                elif ev.type in ("response.failed", "error"):
                    raise RuntimeError(str(getattr(ev, "response", None) or getattr(ev, "message", ev)))
            if text:
                it = {"role": "assistant", "content": text}
                items.append(it)
                yield {"type": "item", "item": it}
                yield {"type": "text", "text": text}
            if not calls:
                late = await _drain(ctx)  # a message that arrived during this last round must not be dropped
                if late:
                    for it in late:
                        items.append(it)
                        yield {"type": "item", "item": it}
                    continue
                yield {"type": "done"}
                return
            for fc in calls:
                it = {"type": "function_call", "call_id": fc.call_id, "name": fc.name, "arguments": fc.arguments or "{}"}
                items.append(it)
                yield {"type": "item", "item": it}
            for fc in calls:
                try:
                    args = json.loads(fc.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                yield {"type": "tool_call", "id": fc.call_id, "name": fc.name, "arguments": args}
                result = await run_tool(fc.name, args, ctx)
                yield {"type": "tool_result", "id": fc.call_id, "name": fc.name, "result": result}
                it = {"type": "function_call_output", "call_id": fc.call_id, "output": result}
                items.append(it)
                yield {"type": "item", "item": it}
            for it in await _drain(ctx):  # new host messages join the conversation between tool rounds
                items.append(it)
                yield {"type": "item", "item": it}
        yield {"type": "error", "error": "max tool rounds exceeded"}
    except Exception as e:  # noqa: BLE001
        yield {"type": "error", "error": f"{type(e).__name__}: {e}"}


async def run_bot_once(bot_id: str, question: str, ctx: dict) -> dict:
    """Stateless one-shot used by ask_bot. Returns {bot_id, answer} or {error}."""
    items = [{"role": "user", "content": question}]
    answer, err = "", None
    sub = {**ctx, "depth": ctx.get("depth", 0) + 1, "hq_posted": False, "drain": None}  # only Chef Santa reads the host inbox
    async for ev in run_events(bot_id, items, sub):
        if ev["type"] == "text":
            answer = ev["text"]
        elif ev["type"] == "error":
            err = ev["error"]
    if err:
        return {"error": err}
    return {"bot_id": bot_id, "answer": answer, "posted_to_hq": sub.get("hq_posted", False)}
