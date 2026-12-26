"""The web app: a page, and one endpoint that streams the steps and then the checked answer.

superstore-web                                     http://127.0.0.1:8000
SUPERSTORE_MODEL=lfm3:1.7b superstore-web          another local model

The answer's text is not streamed word by word, because its numbers are checked first. What is
streamed is what the agent is doing.
"""

import json
import logging
import os
import queue
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.sse import format_sse_event
from pydantic import BaseModel, Field

from superstore_agent.agent import Agent
from superstore_agent.llm import create
from superstore_agent.metrics import QueryResult
from superstore_agent.render import show
from superstore_agent.search import open_index
from superstore_agent.service import Busy, RateLimit, Served, Service
from superstore_agent.warehouse import connect, data_version

log = logging.getLogger("superstore_agent")

DEFAULT_MODEL = "qwen3.5:4b"
PAGE = Path(__file__).parent / "static" / "index.html"
# The page runs only its own script and talks only to this server.
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
}


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    conversation_id: str | None = Field(default=None, max_length=64)


def _table(result: QueryResult) -> dict[str, Any]:
    return {
        "columns": [column.model_dump() for column in result.columns],
        "shown": [
            [show(v, c.unit) for v, c in zip(row, result.columns, strict=True)]
            for row in result.rows
        ],
        # Plain numbers for the chart, null for text.
        "values": [
            [float(v) if isinstance(v, int | float) else None for v in row] for row in result.rows
        ],
        "sql": result.sql,
        "parameters": [str(p) for p in result.parameters],
        "truncated": result.truncated,
    }


def payload(served: Served) -> dict[str, Any]:
    answer = served.answer
    return {
        "text": answer.text,
        "kind": answer.kind,
        "verified": answer.verified_prose,
        "cached": served.cached,
        "conversation_id": served.conversation_id,
        "request_id": answer.request_id,
        "model": answer.model,
        "prompt_version": answer.prompt_version,
        "seconds": round(answer.seconds, 1),
        "tokens": answer.usage.prompt_tokens + answer.usage.output_tokens,
        "steps": answer.steps,
        "results": [_table(result) for result in answer.results],
        "sources": [
            {"source": c.source, "title": c.title, "heading": c.heading, "text": c.text}
            for c in answer.sources
        ],
    }


def _event(name: str, data: dict[str, Any]) -> bytes:
    return format_sse_event(data_str=json.dumps(data, ensure_ascii=False), event=name)


def _stream(service: Service, body: Ask) -> Iterator[bytes]:
    events: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()

    def work() -> None:
        try:
            served = service.ask(
                body.question,
                body.conversation_id,
                lambda step: events.put(("step", {"name": step})),
            )
            events.put(("answer", payload(served)))
        except Busy as error:
            events.put(("error", {"message": str(error)}))
        except Exception:  # noqa: BLE001  the browser must hear about any failure
            log.exception("the request failed")
            events.put(("error", {"message": "Something went wrong. The log has the details."}))
        finally:
            events.put(None)

    threading.Thread(target=work, daemon=True).start()
    while (event := events.get()) is not None:
        yield _event(*event)


def create_app(service: Service | None = None, rate_limit: RateLimit | None = None) -> FastAPI:
    """service is given in tests. Otherwise it is built when the server starts."""
    state: dict[str, Service] = {"service": service} if service else {}
    limit = rate_limit or RateLimit()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if "service" not in state:
            model = os.environ.get("SUPERSTORE_MODEL", DEFAULT_MODEL)
            agent = Agent(create(model), connect(), open_index())
            state["service"] = Service(agent, data_version())
        yield

    app = FastAPI(title="Superstore Analytics Agent", lifespan=lifespan)

    @app.get("/", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(PAGE, headers=HEADERS)

    @app.get("/static/{name}", include_in_schema=False)
    def static(name: str) -> FileResponse:
        if name not in ("app.js", "style.css"):
            raise HTTPException(404)
        return FileResponse(PAGE.with_name(name), headers=HEADERS)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        ready = state["service"]
        cache = ready.answers
        return {"model": ready.model, "cache": {"hits": cache.hits, "misses": cache.misses}}

    @app.post("/api/ask")
    def ask(body: Ask, request: Request) -> StreamingResponse:
        try:
            limit.check(request.client.host if request.client else "unknown")
        except Busy as error:
            raise HTTPException(429, str(error)) from error
        return StreamingResponse(
            _stream(state["service"], body),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store"},
        )

    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # Only this computer can reach it, unless a container sets another address on purpose.
    host = os.environ.get("SUPERSTORE_HOST", "127.0.0.1")
    uvicorn.run(create_app(), host=host, port=int(os.environ.get("SUPERSTORE_PORT", "8000")))


if __name__ == "__main__":
    main()
