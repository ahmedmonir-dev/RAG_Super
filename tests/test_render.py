import pytest

from superstore_agent.metrics import Column, QueryResult
from superstore_agent.render import misplaced_numbers, show, table, unsupported_numbers


def result(unit, *values, label="West"):
    return QueryResult(
        columns=[Column(name="region", unit="text"), Column(name="value", unit=unit)],
        rows=[[label, value] for value in values],
        sql="",
    )


@pytest.mark.parametrize(
    ("value", "unit", "text"),
    [
        (725457.8245, "usd", "$725,457.82"),
        (-3427.92, "usd", "-$3,427.92"),
        (0.14944, "percent", "14.94%"),
        (-0.0068, "points", "-0.68 percentage points"),
        (5009, "count", "5,009"),
        (3.958, "days", "3.96"),
        (None, "percent", "n/a"),
        ("2016-Q3", "text", "2016-Q3"),
        (2016, "unknown", "2016"),
        (0.1343, "unknown", "0.1343"),
    ],
)
def test_show(value, unit, text):
    assert show(value, unit) == text


@pytest.mark.parametrize(
    ("answer", "unit", "value"),
    [
        ("$725,457.82", "usd", 725457.8245),
        ("$725,458", "usd", 725457.8245),
        ("$725.5K", "usd", 725457.8245),
        ("$0.73 million", "usd", 725457.8245),
        ("a loss of $3,427.92", "usd", -3427.92),
        ("-$3,427.92", "usd", -3427.92),
        ("$-3,427.92", "usd", -3427.92),
        ("Sales fell by 2.83%", "percent", -0.02832),
        ("14.9%", "percent", 0.14944),
        ("14.94 percent", "percent", 0.14944),
        ("0.149", "percent", 0.14944),
        ("down 0.68 percentage points", "points", -0.0068),
        ("13.4%", "unknown", 0.1343),
        ("5,009 orders", "count", 5009),
    ],
)
def test_numbers_from_a_result_are_accepted(answer, unit, value):
    assert unsupported_numbers(answer, "", [result(unit, value)]) == []


@pytest.mark.parametrize(
    ("answer", "unit", "value"),
    [
        ("$725,467.82", "usd", 725457.8245),
        ("$726,000", "usd", 725457.8245),
        ("725,457.82%", "usd", 725457.8245),
        ("$14.94", "percent", 0.14944),
        ("15.1%", "percent", 0.14944),
        ("a profit of $3,427.92", "usd", -3427.92),
        ("-$725,457.82", "usd", 725457.8245),
        ("up 12% on last year", "usd", 725457.8245),
    ],
)
def test_other_numbers_are_not(answer, unit, value):
    assert len(unsupported_numbers(answer, "", [result(unit, value)])) == 1


def test_numbers_that_are_not_figures():
    data = result("usd", 10.0, 20.0, label="Xerox 1967")
    question = "Top 5 products in 2016?"
    answer = "In 2016 the top 5 were:\n1. Xerox 1967: $10.00\n2. Xerox 1967: $20.00"
    assert unsupported_numbers(answer, question, [data]) == []


def test_a_number_from_the_question_does_not_excuse_a_dollar_figure():
    assert unsupported_numbers("$2,016", "Sales in 2016?", [result("usd", 5.0)]) == ["$2,016"]


def test_a_sum_done_by_the_model_is_caught():
    data = result("usd", 100.0, 250.0)
    assert unsupported_numbers("Together $350.00", "", [data]) == ["$350.00"]


def test_the_table_says_when_rows_are_missing():
    cut = result("usd", 1.0).model_copy(update={"truncated": True})
    assert "more exist" in table(cut)


def test_a_dash_before_a_number_is_not_a_minus_sign():
    data = result("usd", 25043.0545)
    assert unsupported_numbers("1. Sean Miller - $25,043.05", "", [data]) == []
    assert unsupported_numbers("Sean Miller: -$25,043.05", "", [data]) == ["-$25,043.05"]


def margins():
    return QueryResult(
        columns=[Column(name="sub_category", unit="text"), Column(name="margin", unit="percent")],
        rows=[["Labels", 0.4442], ["Paper", 0.4339], ["Office Supplies", 0.17], ["Supplies", 0.1]],
        sql="",
    )


def test_a_real_number_beside_the_wrong_name_is_caught():
    # What qwen3.5:4b wrote: right numbers, right names, wrong pairs.
    answer = "The top 2 are:\n1. Paper (44.42%)\n2. Labels (43.39%)"
    assert misplaced_numbers(answer, [margins()]) == ["44.42% beside Paper", "43.39% beside Labels"]


@pytest.mark.parametrize(
    "answer",
    [
        "1. Labels (44.42%)\n2. Paper (43.39%)",
        "Office Supplies has 17.00%. Supplies has 10.00%.",
        "Labels leads Paper with 44.42% against 43.39%.",  # two names, left to the evaluation
        "The best margin is 44.42%.",
    ],
)
def test_numbers_beside_their_own_name_pass(answer):
    assert misplaced_numbers(answer, [margins()]) == []


def test_a_number_from_a_total_without_a_name_can_stand_anywhere():
    assert misplaced_numbers("Paper is part of $10.00.", [margins(), total()]) == []


def total():
    columns = [Column(name="sales", unit="usd")]
    return QueryResult(columns=columns, rows=[[10.0]], sql="")


def test_table_ranks_and_the_covered_years_are_not_figures():
    answer = "From 2014 to 2017:\n| Rank | Name | Margin |\n| 1 | Labels | 44.42% |"
    assert unsupported_numbers(answer, "", [margins()]) == []
    assert unsupported_numbers("Labels sold 12 units in 2013", "", [margins()]) == ["12", "2013"]
    assert misplaced_numbers("| 1 | Paper | 44.42% |", [margins()]) == ["44.42% beside Paper"]
