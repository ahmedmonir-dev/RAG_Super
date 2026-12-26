import json
import threading

import pytest
from fastapi.testclient import TestClient

from superstore_agent.agent import Agent
from superstore_agent.api import create_app
from superstore_agent.service import Busy, RateLimit, Service
from tests.test_agent import WEST, Script, call, say

ANSWER = "The West sold $725,457.82."


def service(db, *replies, version="v1", **options):
    script = Script(*(replies or (call("query_metrics", **WEST), say(ANSWER))))
    return Service(Agent(script, db), version, **options), script


def test_the_same_question_is_answered_from_the_cache(db):
    app, script = service(db)
    first = app.ask("What did the West sell?")
    again = app.ask("  what did the west   sell ")
    assert (first.cached, again.cached) == (False, True)
    assert again.answer.text == ANSWER and len(script.seen) == 2
    assert again.answer.request_id != first.answer.request_id


def test_a_follow_up_is_not_answered_from_another_conversation(db):
    replies = [call("query_metrics", **WEST), say(ANSWER)] * 3
    app, script = service(db, *replies)
    first = app.ask("What did the West sell?")
    alone = app.ask("And now?")
    after = app.ask("And now?", first.conversation_id)
    assert not alone.cached and not after.cached
    assert "Earlier in this conversation" in script.seen[-1][0]


def test_an_unknown_conversation_starts_a_new_one(db):
    app, _ = service(db)
    assert app.ask("What did the West sell?", "made-up").conversation_id != "made-up"


def test_failures_are_not_cached(db):
    app, _ = service(db, say("no tool"))
    assert app.ask("Hello?").answer.kind == "error"
    assert not app.ask("Hello?").cached


def test_the_token_budget_stops_new_work_but_not_the_cache(db):
    now = [0.0]
    app, _ = service(db, daily_tokens=100, clock=lambda: now[0])
    app.ask("What did the West sell?")
    assert app.ask("What did the West sell?").cached
    with pytest.raises(Busy, match="budget"):
        app.ask("Something else?")
    now[0] = 24 * 3600
    app.ask("Something else?")


def test_only_so_many_questions_may_wait(db):
    app, script = service(db, max_waiting=0)
    entered, leave = threading.Event(), threading.Event()
    plain = script.chat

    def slow(*args):
        entered.set()
        leave.wait(5)
        return plain(*args)

    script.chat = slow
    thread = threading.Thread(target=app.ask, args=("What did the West sell?",))
    thread.start()
    entered.wait(5)
    with pytest.raises(Busy, match="waiting"):
        app.ask("Another?")
    leave.set()
    thread.join()


def test_rate_limit_per_client():
    now = [0.0]
    limit = RateLimit(2, 60, lambda: now[0])
    limit.check("a")
    limit.check("a")
    limit.check("b")
    with pytest.raises(Busy):
        limit.check("a")
    now[0] = 60
    limit.check("a")


def events(response):
    found = []
    for block in response.text.replace("\r\n", "\n").strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.split("\n"))
        found.append((fields["event"], json.loads(fields["data"])))
    return found


def test_the_endpoint_streams_steps_and_then_the_answer(db):
    with TestClient(create_app(service(db)[0])) as client:
        got = events(client.post("/api/ask", json={"question": "What did the West sell?"}))
        assert [name for name, _ in got] == ["step", "answer"]
        answer = got[-1][1]
        assert answer["text"] == ANSWER and answer["verified"]
        assert answer["results"][0]["shown"] == [["$725,457.82"]]
        assert "?" in answer["results"][0]["sql"]
        assert answer["results"][0]["parameters"] == ["West"]
        assert client.get("/api/health").json()["cache"] == {"hits": 0, "misses": 1}


def test_the_endpoint_checks_its_input_and_limits(db):
    with TestClient(create_app(service(db)[0], RateLimit(limit=1))) as client:
        assert client.post("/api/ask", json={"question": ""}).status_code == 422
        assert client.post("/api/ask", json={"question": "x" * 501}).status_code == 422
        assert client.post("/api/ask", json={"question": "a"}).status_code == 200
        assert client.post("/api/ask", json={"question": "a"}).status_code == 429


def test_a_crash_is_reported_without_its_details(db):
    app, script = service(db)
    script.chat = lambda *_: 1 / 0
    with TestClient(create_app(app)) as client:
        ((name, data),) = events(client.post("/api/ask", json={"question": "a"}))
        assert name == "error" and "division" not in data["message"]


def test_the_page_and_only_its_own_files_are_served(db):
    with TestClient(create_app(service(db)[0])) as client:
        page = client.get("/")
        assert "Superstore" in page.text
        assert "default-src 'none'" in page.headers["content-security-policy"]
        assert client.get("/static/app.js").status_code == 200
        assert client.get("/static/..%2fapi.py").status_code == 404
        assert client.get("/static/api.py").status_code == 404
