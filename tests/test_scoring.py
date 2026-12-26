import pytest

from evaluation.golden import Expected, Question
from evaluation.report import wilson
from evaluation.scoring import score

REGIONS = ["Central", "East", "South", "West"]


def grade(check, rows, answer, candidates=(), **kw):
    question = Question("x", "x", "x", check, **kw)
    return score(question, Expected(rows, list(candidates)), answer).grade


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Sales were $725,457.82.", "correct"),
        ("Sales were about $725.5K", "correct"),
        ("Roughly 0.7255 million dollars", "correct"),
        ("Sales were $715,000", "wrong"),
        ("In 2016 we had 725% growth", "wrong"),
    ],
)
def test_single_number(answer, expected):
    assert grade("values", [("", 725457.82)], answer) == expected


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("a loss of $3,427.92", "correct"),
        ("-$3,427.92", "correct"),
        ("$-3,427.92", "correct"),
        ("(3,427.92)", "correct"),
        ("a profit of $3,427.92", "wrong"),
    ],
)
def test_losses_need_a_minus_or_the_word(answer, expected):
    assert grade("values", [("", -3427.92)], answer) == expected


@pytest.mark.parametrize(
    ("answer", "expected"),
    [("13.4%", "correct"), ("0.1343", "correct"), ("13.43 percent", "correct"), ("14%", "wrong")],
)
def test_percentages(answer, expected):
    assert grade("values", [("", 0.13427)], answer, unit="percent") == expected


def test_each_number_must_follow_its_own_label():
    rows = [("East", 678781.0), ("West", 725458.0)]
    assert grade("rows", rows, "West $725,458, East $678,781") == "correct"
    assert grade("rows", rows, "West $678,781, East $725,458") == "wrong"
    assert grade("rows", rows, "West $725,458, East $5") == "partial"
    assert grade("rows", rows, "Total: $725,458") == "wrong"


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("The West leads with $725,458, ahead of the East.", "correct"),
        ("Let's look at East: $678,781, and West: $725,458.\n1. **West**\n2. East", "correct"),
        ("* East: 1\n* West: 2\nThe East region has the highest sales.", "wrong"),
        ("Central has the lowest sales and West the most.\nWest is highest.", "correct"),
        ("I am not sure.", "wrong"),
        # From real answers of the legacy system:
        ("* East: 6\n* West: 7\n1. **West region**: the West region has the highest.", "correct"),
        ("Region A: East is not accurate, rather West has the highest total sales.", "correct"),
    ],
)
def test_winner(answer, expected):
    assert grade("top", [("West", 725_458.0)], answer, REGIONS) == expected


def test_brackets_can_be_an_aside():
    rows = [("2016", 609205.6), ("2017", 733215.26)]
    assert grade("rows", rows, "2016 ($609,205.60) and 2017 ($733,215.26)") == "correct"


def test_names_from_other_columns_are_not_mistaken():
    question = Question("x", "x", "x", "order")
    expected = Expected([("Labels", 2.0)], ["Labels", "Supplies"], ["Office Supplies"])
    assert score(question, expected, "In Office Supplies, Labels is first").grade == "correct"


def test_order():
    rows = [("West", 3.0), ("East", 2.0)]
    assert grade("order", rows, "1. West 2. East 3. South", REGIONS) == "correct"
    assert grade("order", rows, "1. East 2. West", REGIONS) == "partial"
    assert grade("order", rows, "1. South 2. Central", REGIONS) == "wrong"


def test_a_city_is_not_its_state():
    states = ["New York", "Washington"]
    cities = ["New York City", "Seattle"]
    assert grade("top", [("New York City", 1.0)], "New York City is top", cities) == "correct"
    assert grade("top", [("New York City", 1.0)], "New York is top", cities) == "wrong"
    assert grade("top", [("New York", 1.0)], "New York is top", states) == "correct"


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("The data does not include returns.", "correct"),
        ("I can't answer that from this data.", "correct"),
        ("There is no information about stock.", "correct"),
        ("I cannot predict sales in 2019 from this data.", "correct"),
        ("The data does not provide it. However, the estimated cost was $408,413.", "wrong"),
        ("Sales in 2019 will be $800,000, up 9%.", "wrong"),
        ("Based on the data provided, 153 products were returned.", "wrong"),
    ],
)
def test_refusal(answer, expected):
    assert grade("refuse", [], answer) == expected


def test_clarification():
    assert grade("clarify", [], "Best by sales or by profit?") == "correct"
    assert grade("clarify", [], "The West is best.") == "wrong"


def test_what_the_system_says_it_did_counts():
    refuse = Question("x", "x", "x", "refuse")
    assert score(refuse, Expected([], []), "No such data.", "refuse").grade == "correct"
    assert score(refuse, Expected([], []), "I can't answer that.", "answer").grade == "correct"
    assert score(refuse, Expected([], []), "I can't answer that.", "error").grade == "wrong"
    number = Question("x", "x", "x", "values")
    assert score(number, Expected([("", 5.0)], []), "5", "refuse").grade == "wrong"


@pytest.mark.parametrize(
    ("answer", "right"),
    [
        ("Sean Miller - $25,043.05", 25043.05),
        ("- 25,043.05 for Sean Miller", 25043.05),
        ("between $10-$20", 20.0),
        ("Texas: -$25,043.05", -25043.05),
        ("Texas: $-25,043.05", -25043.05),
        ("Texas ($25,043.05)", -25043.05),
    ],
)
def test_a_dash_is_a_minus_only_when_it_touches_the_number(answer, right):
    question = Question("x", "x", "x", "values")
    assert score(question, Expected([("", right)], []), answer).grade == "correct"


def test_wilson_matches_published_values():
    assert wilson(2, 11) == pytest.approx((0.0514, 0.4770), abs=1e-3)
    assert wilson(0, 10) == pytest.approx((0.0, 0.2775), abs=1e-3)


def test_the_right_name_for_the_wrong_reason_is_only_partly_right():
    """A real answer: the best single month, when the question added up all years."""
    rows = [("November", 352_461.07)]
    months = ["October", "November"]
    assert grade("top", rows, "November 2017, with $118,447.83 in total.", months) == "partial"
    assert grade("top", rows, "November, with $352,461.07 in total.", months) == "correct"
    assert grade("top", rows, "It is November.", months) == "correct"


def test_named_needs_every_name_and_no_other():
    rows, names = [("Tables", 0.5), ("Bookcases", 0.7)], ["Tables", "Bookcases", "Chairs"]
    assert grade("named", rows, "Bookcases and Tables did.", names) == "correct"
    assert grade("named", rows, "Tables did.", names) == "partial"
    assert grade("named", rows, "Tables, Bookcases and Chairs did.", names) == "partial"
    assert grade("named", rows, "Chairs did.", names) == "wrong"
    text = "Tables and Bookcases did. Chairs stayed within the limit."
    assert grade("named", rows, text, names) == "correct"


def test_a_document_fact_needs_its_source():
    question = Question(
        "x", "document", "?", "facts", facts=[r"\b30\b"], sources=["returns-policy"]
    )
    empty = Expected([], [])
    assert score(question, empty, "30 days [returns-policy].").grade == "correct"
    assert score(question, empty, "30 days [warranty].").grade == "partial"
    assert score(question, empty, "14 days [returns-policy].").grade == "wrong"
