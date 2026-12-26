"""What the web app needs around the agent: conversations, an answer cache and limits."""

import json
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace

from superstore_agent.agent import CONTEXT_TURNS, Agent, Answer, PastTurn
from superstore_agent.cache import Cache, key

log = logging.getLogger("superstore_agent")


class Busy(Exception):
    """A limit was reached. The message is meant for the user."""


@dataclass(frozen=True)
class Served:
    answer: Answer
    conversation_id: str
    cached: bool


class RateLimit:
    """At most `limit` questions per client in any `seconds` seconds."""

    def __init__(
        self, limit: int = 10, seconds: float = 60, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._limit, self._seconds, self._clock = limit, seconds, clock
        self._seen: Cache[deque[float]] = Cache(size=1000, ttl_seconds=seconds, clock=clock)
        self._lock = threading.Lock()

    def check(self, client: str) -> None:
        with self._lock:
            now = self._clock()
            times = self._seen.get(client) or deque()
            while times and now - times[0] >= self._seconds:
                times.popleft()
            if len(times) >= self._limit:
                raise Busy(f"That is more than {self._limit} questions in {self._seconds:.0f} s.")
            times.append(now)
            self._seen.put(client, times)


class Service:
    def __init__(
        self,
        agent: Agent,
        data_version: str,
        max_waiting: int = 3,
        daily_tokens: int = 2_000_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._agent = agent
        self._versions = (agent.model, agent.prompt_version, data_version, agent.documents_version)
        self.answers: Cache[Answer] = Cache(size=500, ttl_seconds=24 * 3600, clock=clock)
        # The server keeps the turns, so a client can't send a made-up history.
        self._conversations: Cache[list[PastTurn]] = Cache(size=500, clock=clock)
        # A laptop runs one model at a time. Others wait, up to a limit.
        self._one_at_a_time = threading.Lock()
        self._places = threading.BoundedSemaphore(max_waiting + 1)
        self._daily_tokens = daily_tokens
        self._spent = 0
        self._clock = clock
        self._day_started = clock()

    @property
    def model(self) -> str:
        return self._agent.model

    def ask(
        self,
        question: str,
        conversation_id: str | None = None,
        on_step: Callable[[str], None] | None = None,
    ) -> Served:
        question = " ".join(question.split())
        history = (self._conversations.get(conversation_id) if conversation_id else None) or []
        if not conversation_id or not history:
            conversation_id = uuid.uuid4().hex
        # Case and final punctuation don't change a question. Earlier turns do, and so does
        # anything in the versions, so an edited prompt or new data never serves an old answer.
        wording = question.lower().rstrip("?.! ")
        earlier = [(t.tool, t.arguments, t.question) for t in history[-CONTEXT_TURNS:]]
        name = key(wording, earlier, self._versions)

        answer = self.answers.get(name)
        cached = answer is not None
        if answer is None:
            answer = self._fresh(question, history, on_step)
            if answer.kind != "error":
                self.answers.put(name, answer)
        else:
            answer = replace(answer, request_id=uuid.uuid4().hex[:12], seconds=0.0)
            log.info(json.dumps({"request_id": answer.request_id, "cached": True}))
        self._conversations.put(conversation_id, [*history, answer.turn][-CONTEXT_TURNS:])
        return Served(answer, conversation_id, cached)

    def _fresh(
        self, question: str, history: list[PastTurn], on_step: Callable[[str], None] | None
    ) -> Answer:
        if not self._places.acquire(blocking=False):
            raise Busy("Too many questions are waiting. Try again in a minute.")
        try:
            with self._one_at_a_time:
                if self._clock() - self._day_started >= 24 * 3600:
                    self._spent, self._day_started = 0, self._clock()
                if self._spent >= self._daily_tokens:
                    raise Busy("Today's token budget is used up. Try again tomorrow.")
                answer = self._agent.ask(question, history, on_step)
                self._spent += answer.usage.prompt_tokens + answer.usage.output_tokens
                return answer
        finally:
            self._places.release()
