"""One interface to a language model, with a local and a hosted backend."""

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
import httpx
import ollama

log = logging.getLogger("superstore_agent")


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call: ToolCall
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class Usage:
    # All prompt tokens, including those read from or written to the provider's cache.
    prompt_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.prompt_tokens + other.prompt_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass(frozen=True)
class Completion:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = Usage()
    # The provider's own message, sent back unchanged. Claude needs its thinking blocks returned.
    raw: Any = None


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]


# A conversation is a list of user texts, model completions and tool results. It only ever grows.
Message = str | Completion | list[ToolResult]


class LLMError(Exception):
    """The model could not be reached or did not finish. The message is safe to show."""


class LLM(Protocol):
    @property
    def name(self) -> str: ...

    def chat(self, system: str, messages: list[Message], tools: list[Tool]) -> Completion: ...


class OllamaLLM:
    def __init__(self, model: str, context: int = 8192, client: Any = None) -> None:
        self.name = f"ollama/{model}"
        self._model = model
        # Ollama's default context is 4096 and it cuts longer prompts without an error.
        self._options = {"temperature": 0, "seed": 7, "num_ctx": context, "num_predict": 1024}
        self._client: Any = client or ollama.Client(timeout=600)

    def chat(self, system: str, messages: list[Message], tools: list[Tool]) -> Completion:
        try:
            response = self._client.chat(
                model=self._model,
                messages=[{"role": "system", "content": system}, *self._convert(messages)],
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": tool.name,
                            "description": tool.description,
                            "parameters": tool.parameters,
                        },
                    }
                    for tool in tools
                ],
                options=self._options,
                think=False,
                keep_alive="30m",
            )
        except ollama.ResponseError as error:
            if error.status_code == 500 and "syntax error" in error.error.lower():
                # The model wrote a broken tool call that Ollama could not read. The server is
                # fine, so treat it as an empty reply, which the agent asks the model to correct.
                log.warning("%s wrote an unreadable tool call: %s", self._model, error.error)
                return Completion("")
            raise LLMError(f"Ollama could not run {self._model}: {error.error}") from error
        except (ConnectionError, httpx.HTTPError) as error:
            raise LLMError("Ollama did not answer. Is it running?") from error
        calls = [
            ToolCall(f"call_{len(messages)}_{i}", call.function.name, dict(call.function.arguments))
            for i, call in enumerate(response.message.tool_calls or [])
        ]
        usage = Usage(response.prompt_eval_count or 0, response.eval_count or 0)
        return Completion((response.message.content or "").strip(), calls, usage)

    @staticmethod
    def _convert(messages: list[Message]) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for message in messages:
            if isinstance(message, str):
                converted.append({"role": "user", "content": message})
            elif isinstance(message, Completion):
                calls = [
                    {"function": {"name": call.name, "arguments": call.arguments}}
                    for call in message.tool_calls
                ]
                converted.append(
                    {"role": "assistant", "content": message.text, "tool_calls": calls}
                )
            else:
                converted += [
                    {"role": "tool", "tool_name": r.call.name, "content": r.content}
                    for r in message
                ]
        return converted


class ClaudeLLM:
    """Uses the credentials the SDK finds: ANTHROPIC_API_KEY or an `ant auth login` profile."""

    def __init__(self, model: str, effort: str = "low", client: Any = None) -> None:
        self.name = f"{model}/{effort}"
        self._model = model
        self._effort = effort
        self._client: Any = client or anthropic.Anthropic(timeout=60)

    def chat(self, system: str, messages: list[Message], tools: list[Tool]) -> Completion:
        try:
            response = self._client.messages.create(
                model=self._model,
                max_tokens=8000,
                system=system,
                messages=self._convert(messages),
                tools=[
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "input_schema": tool.parameters,
                    }
                    for tool in tools
                ],
                output_config={"effort": self._effort},
                # Tools and system prompt never change, so later requests read them from cache.
                cache_control={"type": "ephemeral"},
            )
        except anthropic.AuthenticationError as error:
            raise LLMError("The Claude API rejected the credentials.") from error
        except anthropic.RateLimitError as error:
            raise LLMError("The Claude API is rate limited. Try again shortly.") from error
        except anthropic.APIStatusError as error:
            raise LLMError(f"The Claude API returned an error ({error.status_code}).") from error
        except anthropic.APIConnectionError as error:
            raise LLMError("The Claude API could not be reached.") from error
        # At any other stop the tool calls may be cut off, so none of them may run.
        if response.stop_reason not in ("end_turn", "tool_use"):
            raise LLMError(f"The model stopped early ({response.stop_reason}).")
        used = response.usage
        read = used.cache_read_input_tokens or 0
        written = used.cache_creation_input_tokens or 0
        return Completion(
            "".join(block.text for block in response.content if block.type == "text").strip(),
            [
                ToolCall(block.id, block.name, dict(block.input))
                for block in response.content
                if block.type == "tool_use"
            ],
            Usage(used.input_tokens + read + written, used.output_tokens, read, written),
            raw=response.content,
        )

    @staticmethod
    def _convert(messages: list[Message]) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for message in messages:
            if isinstance(message, str):
                converted.append({"role": "user", "content": message})
            elif isinstance(message, Completion):
                converted.append({"role": "assistant", "content": message.raw})
            else:
                # All results of a turn go in one message, or the model stops calling in parallel.
                results = [
                    {
                        "type": "tool_result",
                        "tool_use_id": result.call.id,
                        "content": result.content,
                        "is_error": result.is_error,
                    }
                    for result in message
                ]
                converted.append({"role": "user", "content": results})
        return converted


# Dollars per million tokens: input, output, cache read, cache write (5 minutes).
# From Anthropic's price list as cached on 2026-12-10. Local models cost nothing per token.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-6": (4.00, 20.00, 0.20, 5.00),
}


def cost(model_name: str, usage: Usage) -> float | None:
    """Dollars for one answer. None when the price of a hosted model is unknown."""
    if model_name.startswith("ollama/"):
        return 0.0
    prices = PRICES.get(model_name.split("/")[0])
    if prices is None:
        return None
    plain = usage.prompt_tokens - usage.cache_read_tokens - usage.cache_write_tokens
    amounts = (plain, usage.output_tokens, usage.cache_read_tokens, usage.cache_write_tokens)
    return sum(a * p for a, p in zip(amounts, prices, strict=True)) / 1e6


def create(name: str) -> LLM:
    """`claude-...` uses the Claude API, anything else is an Ollama model."""
    if name.startswith("claude-"):
        model, _, effort = name.partition("/")
        return ClaudeLLM(model, effort or "low")
    return OllamaLLM(name.removeprefix("ollama/"))
