"""Runs one user turn for a dinner (mock or real) and emits events."""
from . import dinners, mock
from .agent import run_events
from .settings import settings

_running: set[str] = set()


def is_running(did: str) -> bool:
    return did in _running


async def run_turn(did: str, text: str):
    _running.add(did)
    try:
        if settings.mock_llm:
            await mock.run(did, text)
        else:
            items = dinners.load_items(did)
            user = {"role": "user", "content": text}
            items.append(user)
            dinners.add_item(did, user)
            ctx = {"dinner_id": did, "depth": 0}
            async for ev in run_events("chef_santa", items, ctx):
                if ev["type"] == "token":
                    dinners.emit(did, "chat.token", {"text": ev["text"]})
                elif ev["type"] == "text":
                    dinners.add_chat(did, "assistant", "Chef Santa", ev["text"])
                elif ev["type"] == "item":
                    dinners.add_item(did, ev["item"])
                elif ev["type"] == "error":
                    dinners.emit(did, "error", {"error": ev["error"]})
    except Exception as e:  # noqa: BLE001
        dinners.emit(did, "error", {"error": f"{type(e).__name__}: {e}"})
    finally:
        _running.discard(did)
        dinners.prune_tokens(did)
        dinners.emit(did, "done", {})
