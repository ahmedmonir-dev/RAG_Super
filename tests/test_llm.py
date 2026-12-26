"""Both backends against a stand-in client, so the request each provider gets is checked."""

from types import SimpleNamespace as Obj

import anthropic
import httpx2
import ollama
import pytest

from superstore_agent.llm import (
    ClaudeLLM,
    Completion,
    LLMError,
    OllamaLLM,
    Tool,
    ToolCall,
    ToolResult,
    Usage,
    cost,
    create,
)

TOOLS = [Tool("t", "does t", {"type": "object", "properties": {}})]
CALL = ToolCall("id1", "t", {"a": 1})


class Fake:
    def __init__(self, reply):
        self.reply = reply
        self.request = None
        self.messages = self

    def create(self, **request):
        self.request = request
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    chat = create


def claude_reply(stop="tool_use"):
    usage = Obj(
        input_tokens=10, output_tokens=5, cache_read_input_tokens=100, cache_creation_input_tokens=0
    )
    blocks = [
        Obj(type="thinking", thinking=""),
        Obj(type="text", text="hi"),
        Obj(type="tool_use", id="id1", name="t", input={"a": 1}),
    ]
    return Obj(stop_reason=stop, content=blocks, usage=usage)


def test_claude_request_and_reply():
    client = Fake(claude_reply())
    first = ClaudeLLM("claude-haiku-5-5", client=client).chat("sys", ["q"], TOOLS)
    assert first.tool_calls == [CALL]
    assert first.text == "hi"
    assert first.usage == Usage(110, 5, 100, 0)

    results = [ToolResult(CALL, "bad", is_error=True)]
    ClaudeLLM("claude-haiku-5-5", client=client).chat("sys", ["q", first, results], TOOLS)
    sent = client.request["messages"]
    assert sent[1] == {"role": "assistant", "content": first.raw}  # thinking blocks included
    assert sent[2]["content"][0]["tool_use_id"] == "id1"
    assert sent[2]["content"][0]["is_error"]
    assert client.request["tools"][0]["input_schema"] == TOOLS[0].parameters
    assert "temperature" not in client.request  # rejected by current Claude models


@pytest.mark.parametrize("stop", ["max_tokens", "refusal", "schema_enforcement_failed"])
def test_claude_calls_are_not_run_after_an_early_stop(stop):
    with pytest.raises(LLMError, match=stop):
        ClaudeLLM("claude-haiku-5-5", client=Fake(claude_reply(stop))).chat("s", ["q"], TOOLS)


def test_claude_failures_become_clear_messages():
    request = httpx2.Request("POST", "https://example.com")
    error = anthropic.APIConnectionError(request=request)
    with pytest.raises(LLMError, match="could not be reached"):
        ClaudeLLM("claude-haiku-5-5", client=Fake(error)).chat("s", ["q"], TOOLS)


def test_ollama_request_and_reply():
    message = Obj(content=" hi ", tool_calls=[Obj(function=Obj(name="t", arguments={"a": 1}))])
    client = Fake(Obj(message=message, prompt_eval_count=10, eval_count=5))
    first = OllamaLLM("m", client=client).chat("sys", ["q"], TOOLS)
    assert (first.text, first.usage) == ("hi", Usage(10, 5))
    assert first.tool_calls[0].arguments == {"a": 1}
    assert client.request["options"]["num_ctx"] == 8192
    OllamaLLM("m", client=client).chat("sys", ["q", first, [ToolResult(CALL, "42")]], TOOLS)
    assert client.request["messages"][-1] == {"role": "tool", "tool_name": "t", "content": "42"}
    assert client.request["messages"][0]["role"] == "system"


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ollama.ResponseError("model not found"), "could not run"),
        (ConnectionError(), "Is it running"),
    ],
)
def test_ollama_failures_become_clear_messages(error, message):
    with pytest.raises(LLMError, match=message):
        OllamaLLM("m", client=Fake(error)).chat("s", ["q"], TOOLS)


def test_an_unreadable_tool_call_is_an_empty_reply_and_not_a_crash():
    class Client:
        def chat(self, **request):
            raise ollama.ResponseError("XML syntax error on line 37: unexpected EOF", 500)

    assert OllamaLLM("m", client=Client()).chat("s", ["hi"], []) == Completion("")


def test_cost():
    usage = Usage(1_000_000, 1_000_000, 500_000, 100_000)
    # 400k plain at 0.10, 1M output at 0.50, 500k cached at 0.01, 100k written at 0.125
    assert cost("claude-haiku-5-5/low", usage) == pytest.approx(0.04 + 0.5 + 0.005 + 0.0125)
    assert cost("ollama/llama3.2:3b", usage) == 0
    assert cost("claude-unknown", usage) is None


def test_create_picks_the_backend(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    assert create("claude-haiku-5-5").name == "claude-haiku-5-5/low"
    assert create("claude-opus-5-6/medium").name == "claude-opus-5-6/medium"
    assert create("llama3.2:3b").name == "ollama/llama3.2:3b"


def test_completion_defaults():
    assert Completion("x").tool_calls == []
