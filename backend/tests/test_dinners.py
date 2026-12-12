import json

from fastapi.testclient import TestClient

from app.main import app
from app.settings import settings

settings.mock_llm = True
settings.mock_delay = 0
c = TestClient(app)

MSG = "akshaj@example.com, datt@example.com. Dinner at 6:30 PM, budget $85."


def parse_sse(text):
    out = []
    for block in text.strip().split("\n\n"):
        ev = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in ev:
            out.append((int(ev["id"]), ev["event"], json.loads(ev["data"])))
    return out


def test_empty_dinner():
    d = c.post("/dinners").json()
    assert d["status"] == "Waiting on the wish list" and d["running"] is False
    assert [m["author"] for m in d["chat"]] == ["Chef Santa"]  # seeded greeting (same text as the old frontend)
    assert [h["bot_display"] for h in d["hq"]] == ["Communicator", "Chef", "Shopper"]  # seeded crew intros
    m = d["menu"]
    assert m["is_empty"] and [x["course"] for x in m["courses"]] == ["starter", "main", "side", "dessert"]
    assert [x["label"] for x in m["courses"]] == ["Starter", "Main", "Side", "Dessert"]
    assert all(x["dish"] is None for x in m["courses"]) and m["total"] == 0
    assert (m["serve_time"], m["serve_time_24h"], m["budget"], m["remaining"]) == ("6:30 PM", "18:30", 85.0, 85.0)


def test_full_flow_and_events():
    did = c.post("/dinners").json()["id"]
    r = c.post(f"/dinners/{did}/messages?wait=true", json={"content": MSG})
    assert r.status_code == 202
    evs = parse_sse(c.get(f"/dinners/{did}/events?after=0&follow=false").text)
    types = [e[1] for e in evs]
    assert types[-1] == "done"
    assert {"chat.message", "hq.message", "menu.updated", "status.updated"} <= set(types)
    assert "chat.token" not in types  # tokens pruned after the run
    assert [e[0] for e in evs] == sorted(e[0] for e in evs)

    s = c.get(f"/dinners/{did}").json()
    m = s["menu"]
    assert m["guests"] == ["Akshaj", "Datt"] and m["serve_time"] == "6:30 PM" and m["title"] == "Holiday dinner"
    assert [(x["dish"], x["minutes"], x["cost"]) for x in m["courses"]] == [
        ("Citrus fennel salad", 20, 4.62), ("Chickpea tomato stew", 40, 7.21),
        ("Cranberry rice pilaf", 30, 4.34), ("Olive oil citrus cake", 55, 4.27)]
    assert (m["total"], m["budget"], m["remaining"], m["over_budget"]) == (20.44, 85.0, 64.56, False)
    assert s["status"] == "Menu set for 2 guests"
    assert [x["role"] for x in s["chat"]] == ["assistant", "user", "assistant", "assistant"]
    assert s["chat"][2]["text"].startswith("Wish received. I'll have Communicator email Akshaj, Datt,")
    assert s["chat"][-1]["author"] == "Chef Santa" and "$20.44" in s["chat"][-1]["text"]
    assert {h["bot"] for h in s["hq"]} == {"communicator", "chef", "shopper"}
    assert all(h["bot_display"] and h["ts"] for h in s["hq"])
    assert any("Chickpea tomato stew is about $7.21" in h["text"] for h in s["hq"])
    assert [e for e in evs if e[1] == "menu.updated"][-1][2] == m  # menu.updated carries the full menu
    # resume: nothing after last_event_id; Last-Event-ID header wins over ?after
    assert parse_sse(c.get(f"/dinners/{did}/events?after={s['last_event_id']}&follow=false").text) == []
    assert parse_sse(c.get(f"/dinners/{did}/events?after=0&follow=false", headers={"Last-Event-ID": str(s["last_event_id"])}).text) == []


def test_parsing_and_status_flow():
    did = c.post("/dinners").json()["id"]
    c.post(f"/dinners/{did}/messages?wait=true", json={"content": "Maya, Theo and Nana at 7pm, budget of $60"})
    s = c.get(f"/dinners/{did}").json()
    assert s["menu"]["guests"] == ["Maya", "Theo", "Nana"] and s["menu"]["serve_time"] == "7 PM" and s["menu"]["serve_time_24h"] == "19:00"
    assert s["menu"]["budget"] == 60.0 and s["menu"]["remaining"] == 39.56 and s["menu"]["over_budget"] is False
    assert s["status"] == "Menu set for 3 guests"
    evs = parse_sse(c.get(f"/dinners/{did}/events?after=0&follow=false").text)
    statuses = [e[2]["text"] for e in evs if e[1] == "status.updated"]
    assert statuses[0] == "Emailing Maya, Theo, Nana" and statuses[-1] == "Menu set for 3 guests"


def test_no_guests_asks_again():
    did = c.post("/dinners").json()["id"]
    c.post(f"/dinners/{did}/messages?wait=true", json={"content": "hello there?"})
    s = c.get(f"/dinners/{did}").json()
    assert s["menu"]["is_empty"] and s["chat"][-1]["text"].startswith("Send the emails or names")


def test_unknown_dinner():
    assert c.get("/dinners/nope").status_code == 404
    assert c.post("/dinners/nope/messages", json={"content": "x"}).status_code == 404
    assert c.get("/dinners/nope/events").status_code == 404
