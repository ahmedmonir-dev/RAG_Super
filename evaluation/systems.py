"""The systems that can be scored. Each answers one question, given the earlier turns."""

import importlib
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str
    # Whatever the system wants to remember about the turn.
    context: Any = None


@dataclass(frozen=True)
class Reply:
    text: str
    seconds: float
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    # answer, clarify, refuse or error, for systems that say so. Otherwise read from the text.
    kind: str | None = None
    steps: list[str] | None = None
    model: str | None = None
    prompt_version: str | None = None
    # Passed to the next turn, not saved.
    context: Any = None


System = Callable[[str, list[Turn]], Reply]


def legacy() -> System:
    """The original pipeline, unchanged. It needs chroma_db/, Ollama and legacy/requirements.txt."""
    from langchain_core.callbacks import BaseCallbackHandler

    class TokenCounter(BaseCallbackHandler):
        info: dict[str, Any] = {}

        def on_llm_end(self, response: Any, **kwargs: Any) -> None:
            self.info = response.generations[0][0].generation_info or {}

    sys.path.insert(0, str(ROOT / "legacy"))
    app = importlib.import_module("rag_app")
    counter = TokenCounter()
    app.llm.callbacks = [counter]

    def answer(question: str, history: list[Turn]) -> Reply:
        turns = [{"question": t.question, "answer": t.answer} for t in history]
        counter.info = {}
        start = time.perf_counter()
        text = app.generate_answer(question, turns)
        return Reply(
            text,
            time.perf_counter() - start,
            counter.info.get("prompt_eval_count"),
            counter.info.get("eval_count"),
        )

    return answer


def agent(model: str) -> System:
    """The tool-calling agent, with a Claude model or a local Ollama model."""
    from superstore_agent.agent import Agent
    from superstore_agent.llm import create
    from superstore_agent.search import open_index
    from superstore_agent.warehouse import connect

    app = Agent(create(model), connect(), open_index())

    def answer(question: str, history: list[Turn]) -> Reply:
        reply = app.ask(question, [turn.context for turn in history])
        return Reply(
            reply.text,
            reply.seconds,
            reply.usage.prompt_tokens,
            reply.usage.output_tokens,
            reply.cost_usd,
            reply.kind,
            reply.steps,
            reply.model,
            reply.prompt_version,
            reply.turn,
        )

    return answer


def load(name: str) -> System:
    """`legacy`, or `agent:` and a model, such as agent:llama3.2:3b or agent:claude-haiku-5-5."""
    if name == "legacy":
        return legacy()
    if name.startswith("agent:"):
        return agent(name.removeprefix("agent:"))
    raise ValueError(f"unknown system {name!r}")
