from random import Random

import pytest

from superstore_agent.arguments import repair

YEAR = {"field": "year", "op": "=", "value": "2016"}


@pytest.mark.parametrize(
    ("sent", "meant"),
    [
        # Exactly what llama3.2:3b sent for "What were total sales in 2016?"
        (
            {"filters": '[{"field": "year", "op": "==", "value": "2016"}]', "metrics": "['sales']"},
            {"filters": [YEAR], "metrics": ["sales"]},
        ),
        ({"metrics": "sales"}, {"metrics": ["sales"]}),
        ({"metrics": ["sales"], "order_by": "", "limit": None}, {"metrics": ["sales"]}),
        ({"filters": {"field": "year", "op": "=", "value": "2016"}}, {"filters": [YEAR]}),
        ({"filters": [{"field": "state", "op": "=", "value": ""}]}, {}),
        ({"compare": {"dimension": "", "first": "", "second": ""}}, {}),
        ({"dimensions": ["year"], "time_grain": "year"}, {"time_grain": "year"}),
        ({"time_grain": "state"}, {"dimensions": ["state"]}),
        ({"dimensions": ["state"], "time_grain": "year"},) * 2,
        (
            {"dimensions": ["region"], "compare": {"dimension": "region", "first": "West"}},
            {"compare": {"dimension": "region", "first": "West"}},
        ),
    ],
)
def test_wrapping_is_repaired(sent, meant):
    assert repair(sent) == meant


@pytest.mark.parametrize(
    "arguments",
    [
        {"metrics": ["revenue"]},
        {"filters": [{"field": "region", "op": "=", "value": "Wst"}]},
        {"metrics": "[broken"},
        {"filters": [{"field": "discount", "op": "=", "value": 0}]},
        {"growth": False},
    ],
)
def test_meaning_is_never_changed(arguments):
    fixed = repair(arguments)
    if arguments == {"metrics": "[broken"}:
        assert fixed == {"metrics": ["[broken"]}  # still fails validation, with a clear message
    else:
        assert fixed == arguments


def test_code_in_an_argument_is_not_run():
    attack = "[__import__('os').getcwd()]"
    assert repair({"metrics": attack}) == {"metrics": [attack]}


def test_a_comparison_drops_only_what_it_already_does():
    sides = {"dimension": "year", "first": 2017, "second": 2014}
    sent = {"metrics": ["sales"], "time_grain": "year", "growth": True, "compare": sides}
    assert repair(sent) == {"metrics": ["sales"], "compare": sides}
    kept = {"metrics": ["sales"], "time_grain": "month", "compare": sides}
    assert repair(kept) == kept


def test_month_twice_is_one_split_only_within_one_year():
    sent = {"metrics": ["sales"], "dimensions": ["month"], "time_grain": "month"}
    assert repair(sent) == sent
    one_year = sent | {"filters": [{"field": "year", "op": "=", "value": 2016}]}
    assert "dimensions" not in repair(one_year)


def test_a_forgotten_last_bracket_is_added():
    sent = {"metrics": ["sales"], "filters": '[{"field": "year", "op": "=", "value": 2016}'}
    assert repair(sent)["filters"] == [{"field": "year", "op": "=", "value": 2016}]


def test_no_shape_of_arguments_makes_the_repair_crash():
    """The model once sent a comparison without a dimension, and the whole request crashed."""
    pieces = [None, "", "year", "[", '{"a": 1', [], ["year"], [None], {}, {"dimension": "year"}, 5]
    keys = ["metrics", "dimensions", "filters", "time_grain", "compare", "growth"]
    random = Random(7)
    for _ in range(5_000):
        repair({key: random.choice(pieces) for key in random.sample(keys, random.randint(0, 6))})
