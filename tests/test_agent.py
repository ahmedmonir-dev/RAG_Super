"""The agent with a scripted model: no network, no cost, and every failure can be staged."""

import json
import logging

import pytest

from superstore_agent.agent import MAX_MODEL_CALLS, Agent, load_prompt, tools
from superstore_agent.llm import Completion, LLMError, ToolCall, Usage

WEST = {"metrics": ["sales"], "filters": [{"field": "region", "op": "=", "value": "West"}]}


class Script:
    """Plays back replies and records what it was sent."""

    name = "ollama/script"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, system, messages, tools):
        self.seen.append(list(messages))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


def say(text):
    return Completion(text, usage=Usage(100, 10))


def call(name, **arguments):
    return Completion("", [ToolCall("1", name, arguments)], Usage(100, 10))


def ask(db, *replies, question="What did the West sell?", history=None):
    script = Script(*replies)
    return Agent(script, db).ask(question, history), script


def test_a_tool_is_run_and_its_number_reaches_the_answer(db):
    answer, script = ask(db, call("query_metrics", **WEST), say("The West sold $725,457.82."))
    assert (answer.kind, answer.verified_prose) == ("answer", True)
    assert answer.steps == ["query_metrics"]
    assert "$725,457.82" in script.seen[1][-1][0].content
    assert answer.usage == Usage(200, 20)
    assert "location.region = ?" in answer.results[0].sql


def test_an_invented_number_is_sent_back_once_and_corrected(db):
    answer, script = ask(
        db,
        call("query_metrics", **WEST),
        say("The West sold $900,000."),
        say("The West sold $725,457.82."),
    )
    assert "$900,000" in script.seen[2][-1]
    assert answer.text == "The West sold $725,457.82."
    assert answer.steps == ["query_metrics", "rejected answer"]


def test_a_model_that_keeps_inventing_numbers_is_replaced_by_the_table(db):
    answer, _ = ask(db, call("query_metrics", **WEST), say("The West sold $900,000."))
    assert not answer.verified_prose
    assert "900,000" not in answer.text
    assert "$725,457.82" in answer.text


def test_an_answer_without_any_tool_is_never_shown(db):
    answer, _ = ask(db, say("The West sold $900,000, trust me."))
    assert answer.kind == "error"
    assert "900,000" not in answer.text


def test_a_tool_error_goes_back_to_the_model(db):
    typo = {"metrics": ["sales"], "filters": [{"field": "region", "op": "=", "value": "Wst"}]}
    answer, script = ask(
        db, call("query_metrics", **typo), call("query_metrics", **WEST), say("It is $725,457.82.")
    )
    result = script.seen[1][-1][0]
    assert result.is_error and "Did you mean West" in result.content
    assert answer.steps == ["error:query_metrics", "query_metrics"]


@pytest.mark.parametrize(
    "bad",
    [
        call("query_metrics", metrics=[]),
        call("query_metrics", nonsense=1),
        call("run_sql", sql="drop table sales"),
        call("run_sql"),
        call("delete_everything"),
    ],
)
def test_bad_calls_never_crash(db, bad):
    answer, script = ask(db, bad, call("query_metrics", **WEST), say("It is $725,457.82."))
    assert script.seen[1][-1][0].is_error
    assert answer.kind == "answer"


def test_an_endless_loop_stops(db):
    # Different requests each time, so only the step limit can end it.
    answer, llm = ask(db, *[call("query_metrics", metrics=[f"nonsense{i}"]) for i in range(20)])
    assert len(llm.seen) == MAX_MODEL_CALLS
    assert answer.kind == "error"


def test_repeating_a_failed_request_stops_early(db):
    answer, llm = ask(db, *[call("query_metrics", metrics=["nonsense"])] * 20)
    assert len(llm.seen) == 3
    assert answer.kind == "error"


def test_a_badly_formed_part_gets_an_example_of_the_right_form(db):
    _, llm = ask(
        db,
        call("query_metrics", metrics=["sales"], filters="year is 2016"),
        call("refuse", reason="x"),
    )
    (result,) = llm.seen[1][-1]
    assert result.is_error
    assert '"filters": [{"field": "year"' in result.content


def test_two_calls_in_one_turn_give_two_results(db):
    both = Completion(
        "",
        [
            ToolCall("a", "query_metrics", WEST),
            ToolCall("b", "query_metrics", {"metrics": ["orders"]}),
        ],
    )
    answer, script = ask(db, both, say("$725,457.82 in the West, 5,009 orders in all."))
    assert [r.call.id for r in script.seen[1][-1]] == ["a", "b"]
    assert answer.verified_prose


def test_clarify_and_refuse_end_the_turn(db):
    asked, script = ask(db, call("ask_user", question="Best by sales or by profit?"))
    assert (asked.kind, asked.text) == ("clarify", "Best by sales or by profit?")
    assert len(script.seen) == 1
    refused, _ = ask(db, call("refuse", reason="There is no data on returns."))
    assert refused.kind == "refuse"
    assert refused.text.startswith("I can't answer that from this data.")


def test_a_follow_up_sees_the_last_request_and_not_the_prose(db):
    first, _ = ask(db, call("query_metrics", **WEST), say("PROSE $725,457.82"))
    _, script = ask(
        db,
        call("query_metrics", metrics=["sales"]),
        say("ok"),
        question="What about the East?",
        history=[first.turn],
    )
    message = script.seen[0][0]
    assert json.dumps(WEST) in message
    assert "$725,457.82" in message
    assert "PROSE" not in message
    assert message.endswith("What about the East?")


def test_a_model_failure_is_logged_with_the_id_the_user_sees(db, caplog):
    with caplog.at_level(logging.INFO, logger="superstore_agent"):
        answer, _ = ask(db, LLMError("Ollama did not answer. Is it running?"))
    assert answer.kind == "error"
    assert answer.request_id in answer.text
    assert answer.request_id in caplog.text


def test_the_log_line_has_the_facts_but_not_the_question(db, caplog):
    with caplog.at_level(logging.INFO, logger="superstore_agent"):
        ask(db, call("query_metrics", **WEST), say("$725,457.82"), question="a private question")
    entry = json.loads(caplog.records[-1].message)
    assert entry["prompt"].startswith("agent_v2+")
    assert entry["prompt_tokens"] == 200
    assert entry["steps"] == ["query_metrics"]
    assert "private" not in caplog.text


def test_prompt_and_tools_name_every_metric_and_stay_the_same():
    text, version = load_prompt()
    assert "{" not in text
    assert "average_order_value" in text
    assert load_prompt() == (text, version)  # a changing prompt would defeat provider caching
    assert tools() == tools()
    assert "$ref" not in json.dumps([tool.parameters for tool in tools()])


def test_an_answer_that_ignores_the_year_asked_about_is_sent_back(db):
    """A real answer: the margin of all years, presented as the margin of 2017."""
    question = "What margin did Furniture make in 2017?"
    furniture = {"field": "category", "op": "=", "value": "Furniture"}
    year = {"field": "year", "op": "=", "value": 2017}
    every_year = call("query_metrics", metrics=["margin"], filters=[furniture])
    answer, script = ask(
        db,
        every_year,
        say("In 2017 it was 2.49%."),
        call("query_metrics", metrics=["margin"], filters=[furniture, year]),
        say("In 2017 it was 1.40%."),
        question=question,
    )
    assert "about 2017" in script.seen[2][-1]
    assert answer.text == "In 2017 it was 1.40%." and answer.verified_prose
    answer, _ = ask(db, every_year, say("In 2017 it was 2.49%."), question=question)
    assert answer.kind == "error" and answer.text.startswith("I couldn't")


def test_the_whole_period_needs_no_filter(db):
    total = call("query_metrics", metrics=["sales"])
    answer, _ = ask(db, total, say("$2,297,200.86."), question="Sales from 2014 to 2017?")
    assert answer.verified_prose


def test_a_repeated_request_is_pointed_out_and_never_becomes_the_answer(db):
    answer, script = ask(db, call("query_metrics", **WEST))
    assert "already have this result" in script.seen[2][-1][0].content
    assert answer.kind == "error"
