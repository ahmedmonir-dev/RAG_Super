"""The agent: the model picks a tool, code runs it, the model explains, code checks the numbers."""

import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import duckdb
from pydantic import ValidationError

from superstore_agent.arguments import repair
from superstore_agent.errors import ToolError
from superstore_agent.llm import (
    LLM,
    Completion,
    LLMError,
    Message,
    Tool,
    ToolCall,
    ToolResult,
    Usage,
    cost,
)
from superstore_agent.metrics import MetricRequest, MetricsEngine, QueryResult, catalog
from superstore_agent.render import misplaced_numbers, table, unsupported_numbers
from superstore_agent.search import Chunk, DocumentIndex
from superstore_agent.sql_tool import run_sql

log = logging.getLogger("superstore_agent")

PROMPT_VERSION = "agent_v2"
MAX_MODEL_CALLS = 6
# How many earlier turns, and rows of each, a follow-up question can refer to.
CONTEXT_TURNS = 3
CONTEXT_ROWS = 5

Kind = Literal["answer", "clarify", "refuse", "error"]


@dataclass(frozen=True)
class PastTurn:
    """What a follow-up needs: the structured request and what it returned, not the prose."""

    question: str
    tool: str | None
    arguments: dict[str, Any]
    rows: str


@dataclass(frozen=True)
class Answer:
    text: str
    kind: Kind
    request_id: str
    model: str
    prompt_version: str
    seconds: float
    usage: Usage
    cost_usd: float | None
    results: list[QueryResult]
    turn: PastTurn
    # The document sections the answer names, or all that were read if it names none.
    sources: list[Chunk]
    # What happened, in order: tool names, "error:..." and "unsupported numbers".
    steps: list[str]
    # False when the model's own text was replaced by the plain table.
    verified_prose: bool


def load_prompt() -> tuple[str, str]:
    """The prompt and its version. The hash shows an edit that kept the same version name."""
    text = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
    known = catalog()
    metrics = "\n".join(f"- {name}: {m.description}" for name, m in known.metrics.items())
    fields = "\n".join(f"- {name}: {f.description}" for name, f in known.dimensions.items())
    only = "\n".join(f"- {n} (filter only): {f.description}" for n, f in known.filters_only.items())
    text = text.replace("{metrics}", metrics).replace("{fields}", f"{fields}\n{only}")
    return text, f"{PROMPT_VERSION}+{hashlib.sha256(text.encode()).hexdigest()[:8]}"


def _object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def tools() -> list[Tool]:
    """Flat schemas without $ref, because small models follow those better.

    MetricRequest still checks every call, so these only need to guide the model.
    """
    known = catalog()
    dimensions = {"type": "string", "enum": list(known.dimensions)}
    value = {"type": ["string", "number", "array"], "items": {"type": ["string", "number"]}}
    operators = ["=", "!=", "in", "not in", ">", ">=", "<", "<="]
    condition = _object(
        {
            "field": {"type": "string", "enum": list(known.filterable)},
            "op": {
                "type": "string",
                "enum": operators,
                "description": "> is more than, >= is at least, < is less than, <= is at most.",
            },
            "value": value,
        },
        ["field", "op", "value"],
    )
    side = {"type": ["string", "number"]}
    metric_request = _object(
        {
            "metrics": {"type": "array", "items": {"type": "string", "enum": list(known.metrics)}},
            "dimensions": {
                "type": "array",
                "items": dimensions,
                "description": "One row per value, such as region. Empty for a single total.",
            },
            "time_grain": {
                "type": "string",
                "enum": ["year", "quarter", "month"],
                "description": "One row per calendar period, in date order.",
            },
            "filters": {"type": "array", "items": condition},
            "order_by": {"type": "string", "description": "A metric or dimension in this request."},
            "descending": {"type": "boolean", "description": "true for best first (default)."},
            "limit": {"type": "integer", "description": "Number of rows, 1 to 200."},
            "growth": {
                "type": "boolean",
                "description": "Adds change and growth on the period before. Needs time_grain.",
            },
            "share": {
                "type": "boolean",
                "description": "Adds each row's share of the total. Needs a dimension.",
            },
            "compare": _object(
                {"dimension": dimensions, "first": side, "second": side},
                ["dimension", "first", "second"],
            )
            | {"description": "Two values side by side, with difference, growth and ratio."},
        },
        ["metrics"],
    )
    text = {"type": "string"}
    schema = (
        "sales(row_id, order_id, order_date, ship_date, ship_mode, customer_id, product_key, "
        "location_key, sales, quantity, discount, profit); "
        "product(product_key, product_id, product_name, sub_category, category); "
        "customer(customer_id, customer_name, segment); "
        "location(location_key, postal_code, city, state, region); "
        "date(date, year, quarter, month, month_name), joined on sales.order_date = date.date"
    )
    return [
        Tool(
            "query_metrics",
            "Computes metrics from the sales data, split and filtered as requested.",
            metric_request,
        ),
        Tool(
            "run_sql",
            f"One read-only DuckDB SELECT. Tables: {schema}. sales has one row per order line.",
            _object({"sql": text}, ["sql"]),
        ),
        Tool(
            "search_documents",
            "Finds passages in the company's policies, definitions, targets, category notes and "
            "quarterly reviews. They hold rules and reasons, not sales figures.",
            _object({"query": text}, ["query"]),
        ),
        Tool(
            "ask_user",
            "Asks the user one short question back. Use it when they say best, top, worst or good "
            "without saying by what: sales, profit, margin or units.",
            _object({"question": text}, ["question"]),
        ),
        Tool(
            "refuse",
            "Tells the user that this cannot be answered. Use it for figures on returned items, "
            "stock, shipping or other costs, marketing, staff, customer age or satisfaction, and "
            "for forecasts.",
            _object({"reason": text}, ["reason"]),
        ),
    ]


# A source as the answer names it, such as [returns-policy]. All document names have a hyphen or are
# one lowercase word, so "[1]" and "[West]" are not mistaken for one.
CITATION = re.compile(r"\[([a-z][a-z0-9]*(?:-[a-z0-9]+)*)\]")


def _sources(passages: list[Chunk]) -> list[str]:
    return list(dict.fromkeys(chunk.source for chunk in passages))


def _passages(chunks: list[Chunk]) -> str:
    return "\n\n".join(f"[{c.source}] {c.title}, {c.heading}: {c.text}" for c in chunks)


def _cited(text: str, passages: list[Chunk]) -> list[Chunk]:
    names = {match[1] for match in CITATION.finditer(text)}
    return [chunk for chunk in passages if chunk.source in names] or passages


# Shown when that part of a request was wrong: small models copy an example better than a rule.
EXAMPLES = {
    "filters": '"filters": [{"field": "year", "op": "=", "value": 2016}]',
    "compare": '"compare": {"dimension": "region", "first": "West", "second": "East"}',
}


def _validation_message(error: ValidationError) -> str:
    parts = [
        f"{'.'.join(map(str, item['loc'])) or 'request'}: {item['msg']}" for item in error.errors()
    ]
    wrong = {str(item["loc"][0]) for item in error.errors() if item["loc"]}
    examples = [text for name, text in EXAMPLES.items() if name in wrong]
    hint = f". Write it like this: {', '.join(examples)}" if examples else ""
    return "Invalid request. " + "; ".join(parts) + hint


def _request(call: ToolCall) -> tuple[str, str]:
    return call.name, json.dumps(call.arguments, sort_keys=True, default=str)


def _ignored_years(question: str, results: list[QueryResult]) -> list[str]:
    """Years named in the question when no request used any of them.

    The whole period, "2014 to 2017", needs no filter, so it never counts.
    """
    years = sorted(set(re.findall(r"\b201[4-7]\b", question)))
    if {"2014", "2017"} <= set(years):
        return []
    used = " ".join(
        f"{r.sql} {r.parameters} {[c.name for c in r.columns]} {r.rows}" for r in results
    )
    return [] if any(re.search(rf"(?<!\d){year}(?!\d)", used) for year in years) else years


@dataclass
class _Run:
    """The state of one question while it is being answered."""

    question: str
    usage: Usage = Usage()
    results: list[QueryResult] = field(default_factory=list)
    passages: list[Chunk] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    last_call: ToolCall | None = None
    failed: list[tuple[str, str]] = field(default_factory=list)
    # The model sent a request again that had already failed, so more tries won't help.
    stuck: bool = False
    # The results don't cover what was asked, so they must not be shown as the answer.
    off_target: bool = False
    succeeded: list[tuple[str, str]] = field(default_factory=list)
    on_step: Callable[[str], None] | None = None
    # Every model and tool call with its duration, for the log.
    trace: list[dict[str, Any]] = field(default_factory=list)

    @contextmanager
    def timed(self, name: str) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            took = round((time.perf_counter() - start) * 1000, 1)
            self.trace.append({"call": name, "ms": took})

    def step(self, name: str) -> None:
        self.steps.append(name)
        if self.on_step:
            self.on_step(name)

    def fail(self, call: ToolCall, message: str) -> ToolResult:
        self.step(f"error:{call.name}")
        request = _request(call)
        self.stuck = self.failed.count(request) >= 2
        self.failed.append(request)
        return ToolResult(call, message, is_error=True)


class Agent:
    def __init__(
        self, llm: LLM, db: duckdb.DuckDBPyConnection, documents: DocumentIndex | None = None
    ) -> None:
        self._llm = llm
        self._db = db
        self._engine = MetricsEngine(db)
        self._documents = documents or DocumentIndex([])
        self._tools = tools()
        self._system, self.prompt_version = load_prompt()
        self.model = llm.name
        self.documents_version = self._documents.version

    def ask(
        self,
        question: str,
        history: list[PastTurn] | None = None,
        on_step: Callable[[str], None] | None = None,
    ) -> Answer:
        """on_step hears each step as it happens. The text comes only at the end, once checked."""
        request_id = uuid.uuid4().hex[:12]
        run = _Run(question, on_step=on_step)
        start = time.perf_counter()
        verified = True
        try:
            text, kind, verified = self._loop(run, self._first_message(question, history or []))
        except LLMError as error:
            log.error("request %s: %s", request_id, error, exc_info=True)
            text, kind = f"Something went wrong: {error} (request {request_id})", "error"
        last = run.last_call
        rows = ""
        if last and last.name == "search_documents":
            rows = _passages(run.passages[:1])
        elif run.results:
            rows = "\n".join(table(run.results[-1]).split("\n")[: CONTEXT_ROWS + 1])
        answer = Answer(
            text=text,
            kind=kind,
            request_id=request_id,
            model=self._llm.name,
            prompt_version=self.prompt_version,
            seconds=time.perf_counter() - start,
            usage=run.usage,
            cost_usd=cost(self._llm.name, run.usage),
            results=run.results,
            turn=PastTurn(
                question, last.name if last else None, last.arguments if last else {}, rows
            ),
            sources=_cited(text, run.passages) if kind == "answer" else [],
            steps=run.steps,
            verified_prose=verified,
        )
        # One line per request. The question itself is left out, since users may type private data.
        log.info(
            json.dumps(
                {
                    "request_id": request_id,
                    "model": answer.model,
                    "prompt": answer.prompt_version,
                    "kind": kind,
                    "steps": run.steps,
                    "trace": run.trace,
                    "verified_prose": verified,
                    "seconds": round(answer.seconds, 2),
                    "prompt_tokens": run.usage.prompt_tokens,
                    "output_tokens": run.usage.output_tokens,
                    "cost_usd": answer.cost_usd,
                }
            )
        )
        return answer

    @staticmethod
    def _first_message(question: str, history: list[PastTurn]) -> str:
        if not history:
            return question
        earlier = []
        for turn in history[-CONTEXT_TURNS:]:
            request = f"{turn.tool} {json.dumps(turn.arguments, ensure_ascii=False)}"
            used = f"\nRequest: {request}\nResult:\n{turn.rows}" if turn.tool else ""
            earlier.append(f"Question: {turn.question}{used}")
        return (
            "Earlier in this conversation:\n" + "\n\n".join(earlier) + f"\n\nNow answer: {question}"
        )

    def _loop(self, run: _Run, first: str) -> tuple[str, Kind, bool]:
        messages: list[Message] = [first]
        corrected = False
        for _ in range(MAX_MODEL_CALLS):
            with run.timed("model"):
                reply = self._llm.chat(self._system, messages, self._tools)
            run.usage += reply.usage
            messages.append(reply)
            if reply.tool_calls:
                ended = self._final_call(run, reply)
                if ended:
                    return ended
                results = []
                for call in reply.tool_calls:
                    with run.timed(call.name):
                        results.append(self._run_tool(run, call))
                messages.append(results)
                if run.stuck:
                    break
                continue

            problem = self._problem(run, reply.text)
            if problem is None:
                return reply.text, "answer", True
            run.step("rejected answer")
            if corrected:
                break
            corrected = True
            messages.append(problem)

        if run.results and (run.steps[-1] != "rejected answer" or run.off_target):
            # The model was still searching, or the results miss part of the question. Showing
            # them as the answer would be wrong.
            closest = f"The closest result I have is:\n\n{table(run.results[-1])}"
            return f"I couldn't work out an answer to that. {closest}", "error", False
        if run.results:
            # Correct numbers without prose beat prose that could not be checked.
            return f"Here is the result:\n\n{table(run.results[-1])}", "answer", False
        if run.passages:
            return f"The documents say:\n\n{_passages(run.passages[:1])}", "answer", False
        # Not a refusal: the data may hold the answer, but the model never managed to ask for it.
        return "I couldn't work out an answer to that. Try asking it another way.", "error", True

    @staticmethod
    def _final_call(run: _Run, reply: Completion) -> tuple[str, Kind, bool] | None:
        """ask_user and refuse end the turn, unless the model also asked for data."""
        names = {call.name for call in reply.tool_calls}
        if names & {"query_metrics", "run_sql", "search_documents"}:
            return None
        for call in reply.tool_calls:
            if call.name == "ask_user" and call.arguments.get("question"):
                run.step("ask_user")
                return str(call.arguments["question"]), "clarify", True
            if call.name == "refuse":
                run.step("refuse")
                reason = str(call.arguments.get("reason") or "it isn't covered.")
                return f"I can't answer that from this data. {reason}", "refuse", True
        return None

    def _run_tool(self, run: _Run, call: ToolCall) -> ToolResult:
        if call.name == "search_documents":
            return self._search(run, call)
        try:
            if call.name == "query_metrics":
                result = self._engine.query(MetricRequest.model_validate(repair(call.arguments)))
            elif call.name == "run_sql":
                result = run_sql(self._db, str(call.arguments.get("sql", "")))
            else:
                raise ToolError(
                    f"{call.name} can't be used here. Use query_metrics, run_sql or "
                    "search_documents."
                )
        except ValidationError as error:
            return run.fail(call, _validation_message(error))
        except ToolError as error:
            return run.fail(call, str(error))
        run.step(call.name)
        run.results.append(result)
        run.last_call = call
        repeated = _request(call) in run.succeeded
        run.succeeded.append(_request(call))
        note = "You already have this result. Answer from it, or change the request.\n\n"
        return ToolResult(call, (note if repeated else "") + table(result))

    def _search(self, run: _Run, call: ToolCall) -> ToolResult:
        query = str(call.arguments.get("query") or "").strip()
        found = self._documents.search(query) if query and self._documents.chunks else []
        if not found:
            return run.fail(call, "No passage matches. Try other words, or refuse.")
        run.step(call.name)
        run.passages += [chunk for chunk in found if chunk not in run.passages]
        run.last_call = call
        return ToolResult(call, _passages(found))

    @staticmethod
    def _problem(run: _Run, text: str) -> str | None:
        """Why this answer can't be shown, in words the model can act on."""
        if not run.results and not run.passages:
            return (
                "Answer by calling a tool: query_metrics or run_sql for figures, search_documents "
                "for rules and reasons, ask_user if the question is ambiguous, refuse if nothing "
                "covers it."
            )
        if not text:
            return "Write the answer now, using the numbers from the tool result."
        run.off_target = False
        years = _ignored_years(run.question, run.results)
        if years:
            run.off_target = True
            return (
                f"The question is about {' and '.join(years)}, but no request used that. Call "
                f"query_metrics again with a filter on year, like this: {EXAMPLES['filters']}."
            )
        documents = [chunk.text for chunk in run.passages]
        # A source name such as [review-2017-q1] has digits that are not figures.
        prose = CITATION.sub("", text)
        wrong = unsupported_numbers(prose, run.question, run.results, documents)
        if wrong:
            return (
                f"These numbers are not in any tool result: {', '.join(wrong)}. Write the answer "
                "again, copying numbers exactly as shown. For a difference or ratio, call "
                f"query_metrics with compare or growth, for example {EXAMPLES['compare']}."
            )
        swapped = misplaced_numbers(prose, run.results, documents)
        if swapped:
            return (
                f"These numbers belong to another name: {', '.join(swapped)}. Write the answer "
                "again, keeping every name with the number from its own row."
            )
        if run.passages and not run.results and not CITATION.search(text):
            names = ", ".join(f"[{name}]" for name in _sources(run.passages))
            return f"Write the answer again and name its source in square brackets: {names}."
        unknown = {m[1] for m in CITATION.finditer(text)} - set(_sources(run.passages))
        if unknown:
            return f"These sources were not returned by a tool: {', '.join(sorted(unknown))}."
        return None
