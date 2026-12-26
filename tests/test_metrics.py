import pytest
from pydantic import ValidationError

from evaluation.golden import AnswerKey, load_questions
from superstore_agent.errors import ToolError
from superstore_agent.metrics import MetricRequest, catalog


def ask(engine, **fields):
    return engine.query(MetricRequest(**fields))


def where(**values):
    return [{"field": field, "value": value} for field, value in values.items()]


def table(result):
    return {row[0]: row[1] for row in result.rows}


def test_facts_by_year(engine):
    result = ask(engine, metrics=["sales", "margin"], time_grain="year")
    assert [(y, round(s), round(m * 100, 1)) for y, s, m in result.rows] == [
        ("2014", 484247, 10.2),
        ("2015", 470533, 13.1),
        ("2016", 609206, 13.4),
        ("2017", 733215, 12.7),
    ]


def test_facts_by_region(engine):
    sales = ask(engine, metrics=["sales"], dimensions=["region"])
    profit = ask(engine, metrics=["profit"], dimensions=["region"])
    assert [(r, round(v)) for r, v in sales.rows] == [
        ("West", 725458),
        ("East", 678781),
        ("Central", 501240),
        ("South", 391722),
    ]
    assert [(r, round(v)) for r, v in profit.rows] == [
        ("West", 108418),
        ("East", 91523),
        ("South", 46749),
        ("Central", 39706),
    ]


def test_facts_counts(engine):
    result = ask(engine, metrics=["orders", "customers"])
    assert result.rows == [[5009, 793]]
    assert len(ask(engine, metrics=["sales"], dimensions=["state"], limit=200).rows) == 49


# Development questions written as requests. The answer key uses its own SQL on the raw rows, so
# agreement means two independent routes give the same number. Held-out questions stay unused.
DEV = {q.id: q for q in load_questions("dev")}
AS_REQUESTS = {
    "What were total sales in 2016?": dict(metrics=["sales"], filters=where(year=2016)),
    "What did the Consumer segment bring in, in sales?": dict(
        metrics=["sales"], filters=where(segment="Consumer")
    ),
    "how many orders did we get in 2017": dict(metrics=["orders"], filters=where(year=2017)),
    "What share of total sales, in percent, comes from California?": dict(
        metrics=["sales"], dimensions=["state"], filters=where(state="California"), share=True
    ),
    "How much more profit did the West make than the East?": dict(
        metrics=["profit"], compare=dict(dimension="region", first="West", second="East")
    ),
    "By how many dollars did 2017 sales beat 2016 sales?": dict(
        metrics=["sales"], compare=dict(dimension="year", first=2017, second=2016)
    ),
    "How many times larger are California's sales than Texas's?": dict(
        metrics=["sales"], compare=dict(dimension="state", first="California", second="Texas")
    ),
    "By what percentage did sales grow from 2014 to 2017?": dict(
        metrics=["sales"], compare=dict(dimension="year", first=2017, second=2014)
    ),
    "How much more did we sell in November than in October, all years combined?": dict(
        metrics=["sales"], compare=dict(dimension="month", first=11, second=10)
    ),
}


@pytest.mark.parametrize("text", AS_REQUESTS)
def test_agrees_with_the_answer_key(engine, text):
    question = next(q for q in DEV.values() if q.question == text)
    expected = AnswerKey().expected(question).rows[0][1]
    numbers = [value for value in ask(engine, **AS_REQUESTS[text]).rows[0] if value is not None]
    assert any(value == pytest.approx(expected) for value in numbers if not isinstance(value, str))


def test_growth_keeps_the_year_before_a_filtered_year(engine):
    result = ask(
        engine, metrics=["sales"], time_grain="year", growth=True, filters=where(year=2016)
    )
    year, sales, change, growth = result.rows[0]
    assert (year, round(sales), round(change), round(growth, 4)) == ("2016", 609206, 138673, 0.2947)


def test_growth_of_the_first_period_is_empty(engine):
    result = ask(engine, metrics=["sales"], time_grain="quarter", growth=True)
    assert result.rows[0] == ["2014-Q1", pytest.approx(result.rows[0][1]), None, None]
    assert len(result.rows) == 16


def test_growth_does_not_skip_a_period_without_sales(engine):
    """Compared with the month before only, never with the last month that had sales."""
    fields = dict(metrics=["sales"], time_grain="month", filters=where(state="Wyoming"))
    assert ask(engine, **fields, growth=True).rows[0][2:] == [None, None]
    maine = dict(metrics=["sales"], time_grain="month", filters=where(state="Maine"))
    months = [row[0] for row in ask(engine, **maine).rows]
    for month, _, change, _ in ask(engine, **maine, growth=True).rows:
        y, m = map(int, month.split("-"))
        before = f"{y - (m == 1)}-{(m - 2) % 12 + 1:02d}"
        assert (change is not None) == (before in months)


def test_growth_from_a_loss_is_empty_but_the_change_is_not(engine):
    compare = dict(dimension="state", first="California", second="Texas")
    result = ask(engine, metrics=["profit"], compare=compare)
    row = dict(zip([c.name for c in result.columns], result.rows[0], strict=True))
    assert row["profit Texas"] < 0
    assert row["profit_change"] > 0
    assert row["profit_growth"] is None


def test_shares_add_up_to_one_within_each_year(engine):
    result = ask(engine, metrics=["sales"], dimensions=["region"], time_grain="year", share=True)
    totals = {}
    for year, _, _, share in result.rows:
        totals[year] = totals.get(year, 0) + share
    assert totals == pytest.approx(dict.fromkeys(["2014", "2015", "2016", "2017"], 1.0))


def test_growth_and_share_together_with_filters(engine):
    result = ask(
        engine,
        metrics=["sales"],
        dimensions=["category"],
        time_grain="year",
        growth=True,
        share=True,
        filters=[*where(region="West", year=2017)],
    )
    assert [row[0] for row in result.rows] == ["2017"] * 3
    assert sum(row[-1] for row in result.rows) == pytest.approx(1)


def test_order_limit_and_truncation(engine):
    worst = ask(
        engine,
        metrics=["profit"],
        dimensions=["state"],
        order_by="profit",
        descending=False,
        limit=3,
    )
    assert [row[0] for row in worst.rows] == ["Texas", "Ohio", "Pennsylvania"]
    assert worst.truncated
    assert not ask(engine, metrics=["profit"], dimensions=["region"], limit=4).truncated


def test_names_are_matched_without_case(engine):
    assert table(
        ask(engine, metrics=["sales"], dimensions=["region"], filters=where(region="wEST"))
    )
    result = ask(engine, metrics=["sales"], filters=where(region=["West", "east"]))
    assert result.rows[0][0] == pytest.approx(725457.82 + 678781.24, abs=0.01)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        (dict(metrics=["profitt"]), "Did you mean profit"),
        (dict(metrics=["sales"], dimensions=["regon"]), "Did you mean region"),
        (dict(metrics=["sales"], filters=where(sub_category="Chair")), "Did you mean Chairs"),
        (dict(metrics=["sales"], filters=where(state="Hawaii")), "Unknown state"),
        (dict(metrics=["sales"], filters=where(year=2012)), "2014 to 2017"),
        (dict(metrics=["sales"], filters=where(country="Canada")), "Unknown filter field"),
        (dict(metrics=["sales"], filters=where(order_date="soon")), "must look like"),
        (dict(metrics=["sales"], dimensions=["region"], order_by="profit"), "Unknown order_by"),
        (dict(metrics=["margin"], dimensions=["region"], share=True), "no meaning"),
        (
            dict(metrics=["sales"], filters=where(state="Wyoming", year=2014)),
            "No sales match",
        ),
    ],
)
def test_errors_help_instead_of_guessing(engine, fields, message):
    with pytest.raises(ToolError, match=message):
        ask(engine, **fields)


@pytest.mark.parametrize(
    "fields",
    [
        dict(metrics=[]),
        dict(metrics=["sales"], growth=True),
        dict(metrics=["sales"], share=True),
        dict(metrics=["sales"], limit=100000),
        dict(metrics=["sales"], sql="drop table sales"),
        dict(metrics=["sales"], dimensions=["year"], time_grain="year"),
    ],
)
def test_requests_that_make_no_sense_are_invalid(fields):
    with pytest.raises(ValidationError):
        MetricRequest(**fields)


def test_values_never_enter_the_sql_text(engine):
    attack = "West' or 1=1; drop table sales; --"
    with pytest.raises(ToolError, match="Unknown region"):
        ask(engine, metrics=["sales"], filters=where(region=attack))
    result = ask(engine, metrics=["sales"], filters=where(region="West"))
    assert "West" not in result.sql
    assert result.parameters == ["West"]


def test_quotes_in_compared_names_are_safe(engine):
    names = [
        row[0]
        for row in ask(engine, metrics=["sales"], dimensions=["product"], limit=200).rows
        if '"' in row[0]
    ]
    compare = dict(dimension="product", first=names[0], second=names[1])
    assert len(ask(engine, metrics=["sales"], compare=compare).rows) == 1


@pytest.mark.parametrize("metric", catalog().metrics)
def test_every_metric_works_with_every_dimension(engine, metric):
    for dimension in catalog().dimensions:
        assert ask(engine, metrics=[metric], dimensions=[dimension]).rows


def test_a_filter_on_a_total_keeps_the_groups_that_pass(engine):
    request = MetricRequest(
        metrics=["sales"],
        dimensions=["customer"],
        filters=[{"field": "orders", "op": ">", "value": 12}],
    )
    result = engine.query(request)
    assert [c.name for c in result.columns] == ["customer", "sales", "orders"]
    assert result.rows and all(row[2] > 12 for row in result.rows)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"dimensions": []}, "needs a dimension"),
        ({"filters": [{"field": "max_discount", "op": ">", "value": 20}]}, "0.2"),
        ({"filters": [{"field": "discount", "op": ">", "value": 20}]}, "0.2"),
        ({"filters": [{"field": "orders", "op": "in", "value": [1, 2]}]}, "one number"),
        ({"filters": [{"field": "orders", "op": ">", "value": "many"}]}, "must be a number"),
    ],
)
def test_bad_filters_on_totals_are_explained(engine, change, message):
    request = {
        "metrics": ["sales"],
        "dimensions": ["region"],
        "filters": [{"field": "orders", "op": ">", "value": 5}],
    }
    with pytest.raises(ToolError, match=message):
        engine.query(MetricRequest(**(request | change)))


def test_a_value_in_the_wrong_field_is_told_where_it_belongs(engine):
    request = MetricRequest(
        metrics=["profit"], filters=[{"field": "product", "op": "=", "value": "tables"}]
    )
    with pytest.raises(ToolError, match="is a sub_category, not a product"):
        engine.query(request)


def test_comparing_years_measures_the_later_against_the_earlier(engine):
    # A model once passed 2014 first and reported 51% growth as a 34% fall.
    results = [
        ask(engine, metrics=["sales"], compare=dict(dimension="year", first=a, second=b)).rows
        for a, b in ((2014, 2017), (2017, 2014), ("2014", "2017"))
    ]
    for rows in results:
        assert rows[0][3] == pytest.approx(733215.2552 / 484247.4981 - 1, abs=1e-4)


def test_a_year_that_is_not_a_number_gives_a_clear_error(engine):
    with pytest.raises(ToolError, match="must be a number"):
        ask(engine, metrics=["sales"], compare=dict(dimension="year", first="last", second=2017))


def test_a_city_named_like_its_state_points_to_the_city(engine):
    with pytest.raises(ToolError, match="For the city, write New York City"):
        ask(engine, metrics=["margin"], filters=[dict(field="city", value="New York")])
