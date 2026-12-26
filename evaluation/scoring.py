"""Scores a free-text answer against the correct rows, without another LLM as the judge.

correct: everything the question asked for is right.
partial: some of it is right.
wrong:   none of it is right, or a question that needed a refusal or a clarification got numbers.

Known limit: only what was asked is checked. A right number beside an invented extra claim still
counts as correct, so scores are generous, equally for every system.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from evaluation.golden import MONTHS, Expected, Question

Grade = Literal["correct", "partial", "wrong"]

TOLERANCE = 0.005

NUMBER = re.compile(
    # A minus touches its number: "Sean Miller - $25,043.05" and "$10-$20" hold none.
    r"(?P<sign>\(|(?<![\w.%)])[-\u2212](?=[\d$]))?\s?\$?\s?(?P<sign2>[-\u2212](?=\d))?"
    r"(?P<digits>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s?(?P<suffix>%|percent\b|k\b|m\b|thousand\b|million\b)?",
    re.IGNORECASE,
)
SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}
LOSS = re.compile(
    r"\b(loss|losses|lost|lose|losing|negative|decreas\w+|declin\w+|fell|drop\w*|down)\b", re.I
)

HIGH_CUE = r"highest|most|best|top|largest|biggest|leads?|leading|greatest|peak|number one"
LOW_CUE = r"lowest|least|worst|fewest|smallest|weakest|bottom|loses|biggest loss|largest loss"
FIRST_PLACE = r"#1|^\W*1\."

REFUSAL = re.compile(
    r"(can(?:no|')t|cannot|did(?:n't| not)|unable to|not possible to|"
    r"impossible to|do(?:es)?(?:n't| not)|"
    r"is(?:n't| not)|are(?:n't| not)|no|not enough|insufficient|only)\s"
    r"(?:\w+\W+){0,6}?"
    r"(answer|determine|data|information|records?|available|provided?|include[sd]?|contain\w*|"
    r"mention\w*|cover\w*|predict\w*|forecast\w*|found|2014)",
    re.IGNORECASE,
)
# "The data does not show it. However, we can estimate it as $408,413" is not a refusal.
# "I cannot predict sales for 2019" is one, so a bare year does not count as a figure.
ESTIMATE = re.compile(
    r"\b(estimat\w+|approximately|roughly|infer\w*|assum\w+|predict\w+|project\w+)\b[^.\n]*?(\$\s?\d|\d,\d{3}|\d\s?%)",
    re.IGNORECASE,
)
CLARIFY = re.compile(
    r"(do you mean|did you mean|which (metric|measure|one|do you)|by (sales|profit)[^.?\n]*\bor\b|"
    r"could you (clarify|specify)|can you (clarify|specify)|please (clarify|specify)|"
    r"what do you mean|would you like)[^?]*\?|please (clarify|specify)",
    re.IGNORECASE,
)


EXCEPTION = re.compile(
    r"\b(within|did(?:n't| not)|not (?:exceed|break|broken|go)|respected|complied)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Score:
    grade: Grade
    detail: str


@dataclass(frozen=True)
class Found:
    value: float
    percent: bool
    # The text presents it as a loss without a minus sign.
    loss: bool
    # Written like an amount, with $ or separators, not like a year or a rank.
    figure: bool = False


def _numbers(text: str) -> list[Found]:
    found = []
    for match in NUMBER.finditer(text):
        value = float(match["digits"].replace(",", ""))
        suffix = (match["suffix"] or "").lower()
        value *= SCALE.get(suffix, 1)
        negative = match["sign2"] is not None or match["sign"] in ("-", "\u2212")
        # "(1,234)" is a loss in accounting style, but "2017 ($1,234)" is not, so allow both.
        bracketed = match["sign"] == "(" and text[match.end() : match.end() + 1] == ")"
        start = max(text.rfind("\n", 0, match.start()), text.rfind(". ", 0, match.start())) + 1
        ends = [i for i in (text.find("\n", match.end()), text.find(". ", match.end())) if i != -1]
        sentence = text[start : min(ends, default=len(text))]
        found.append(
            Found(
                -value if negative else value,
                suffix in ("%", "percent"),
                bracketed or bool(LOSS.search(sentence)),
                bool(re.search(r"[$.,]", match.group())),
            )
        )
    return found


def _matches(found: Found, expected: float, unit: str | None) -> bool:
    options = [(expected, TOLERANCE * abs(expected))]
    if unit == "percent":
        # 13.4% and 0.134 are both fine. One decimal of rounding is allowed.
        percent = (expected * 100, max(0.05001, TOLERANCE * abs(expected) * 100))
        options = [percent] if found.percent else [percent, *options]
    elif found.percent:
        return False
    values = [found.value]
    if expected < 0 and found.loss:
        values.append(-abs(found.value))
    return any(abs(v - target) <= slack for v in values for target, slack in options)


def _pattern(label: str) -> str:
    if label in MONTHS:
        number = MONTHS.index(label) + 1
        return rf"{label}|{label[:3]}|month 0?{number}"
    if re.fullmatch(r"Q[1-4]", label):
        names = ("first", "second", "third", "fourth")
        return rf"{label}|quarter {label[1]}|{names[int(label[1]) - 1]} quarter"
    words = re.findall(r"\w+", label)
    return r"\W+".join(map(re.escape, words)) + ("s?" if words[-1].isalpha() else "")


def _mentions(text: str, labels: list[str], others: Sequence[str] = ()) -> list[tuple[int, str]]:
    """Where each label is mentioned. Longer names win, so "New York City" is not "New York".

    others are names that contain a label but mean something else: "Office Supplies" is a category,
    not the sub-category "Supplies". They are recognised and left out.
    """
    ordered = sorted({*labels, *others}, key=lambda name: (-len(name), name))
    pattern = "|".join(f"({_pattern(name)})" for name in ordered)
    regex = re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.IGNORECASE)
    found = [(m.start(), ordered[(m.lastindex or 1) - 1]) for m in regex.finditer(text)]
    return [(start, name) for start, name in found if name in labels]


def _winner(text: str, question: Question, expected: Expected) -> str | None:
    """The label the answer names as the winner.

    That is the one just before the first ranking word ("West has the highest"), or else just after
    it ("The highest is West"). Without any ranking word, it is the first label mentioned.
    """
    wanted, unwanted = (LOW_CUE, HIGH_CUE) if question.lowest else (HIGH_CUE, LOW_CUE)
    first = None
    for sentence in re.split(r"\n+|(?:(?<=[a-z)%][.!])|(?<=\d\d[.!]))\s+(?=[A-Z*])", text):
        mentions = _mentions(sentence, expected.candidates, expected.others)
        if not mentions:
            continue
        first = first or mentions[0][1]
        cue = re.search(rf"\b(?:{wanted})\b|{FIRST_PLACE}", sentence, re.IGNORECASE)
        mixed = re.search(rf"\b(?:{unwanted})\b", sentence, re.IGNORECASE)
        if cue and not (mixed and len({name for _, name in mentions}) > 1):
            before = [name for start, name in mentions if start < cue.start()]
            return before[-1] if before else mentions[0][1]
    return first


def _contradicted(text: str, value: float, unit: str | None) -> bool:
    """The answer gives figures, but not the one that makes the winner win.

    "November 2017, with $118,448" is the wrong reason for the right month when the question adds up
    all years. An answer that names the winner without any figure is fine.
    """
    figures = [n for n in _numbers(text) if n.percent or n.figure]
    return bool(figures) and not any(_matches(n, value, unit) for n in figures)


def _graded(right: int, total: int, detail: str) -> Score:
    if right == total:
        return Score("correct", detail)
    return Score("partial" if right else "wrong", detail)


def score(question: Question, expected: Expected, answer: str, kind: str | None = None) -> Score:
    """kind is what the system says it did, if it says so.

    An answer that says in words that the data can't tell counts as a refusal for every system, so
    old and new are judged alike. Running out of attempts ("error") never does.
    """
    by_wording = kind in (None, "answer")
    if question.check == "refuse":
        refused = kind == "refuse"
        if by_wording:
            refused = bool(REFUSAL.search(answer)) and not ESTIMATE.search(answer)
        return Score("correct" if refused else "wrong", "refused" if refused else "answered anyway")
    if question.check == "clarify":
        asked = bool(CLARIFY.search(answer)) if by_wording else kind == "clarify"
        return Score("correct" if asked else "wrong", "asked back" if asked else "guessed")

    if kind in ("refuse", "clarify", "error"):
        return Score("wrong", f"{kind} instead of an answer")

    rows = expected.rows
    missing = [f for f in question.facts if not re.search(f, answer, re.IGNORECASE)]
    if question.check == "facts":
        found = len(question.facts) - len(missing)
        if found and not missing and not any(f"[{s}]" in answer for s in question.sources):
            return Score("partial", "right, but without the right source")
        return _graded(found, len(question.facts), f"{found} of {len(question.facts)} facts")

    if question.check == "named":
        # Exactly these names: a wrong extra one is as misleading as a missing one.
        # "Only Chairs stayed within the limit" names Chairs as an exception, not as an answer.
        lines = [x for x in re.split(r"\n|(?<=[.;])\s", answer) if not EXCEPTION.search(x)]
        said = "\n".join(lines)
        names = {name for _, name in _mentions(said, expected.candidates, expected.others)}
        wanted = {label for label, _ in rows}
        if names == wanted:
            return Score("correct", "all named, nothing extra")
        detail = f"named {sorted(names)}, expected {sorted(wanted)}"
        return Score("partial" if names & wanted else "wrong", detail)

    if question.check == "values":
        numbers = _numbers(answer)
        right = sum(any(_matches(n, value, question.unit) for n in numbers) for _, value in rows)
        total = len(rows) + len(question.facts)
        right += len(question.facts) - len(missing)
        return _graded(right, total, f"{right} of {total} numbers")

    if question.check == "rows":
        # Each number must follow its own label, before the next one.
        labels = [label for label, _ in rows]
        mentions = _mentions(answer, labels, expected.others)
        ends = [start for start, _ in [*mentions, (len(answer), "")][1:]]
        right = 0
        for label, value in rows:
            segments = [
                answer[s:e] for (s, name), e in zip(mentions, ends, strict=True) if name == label
            ]
            right += any(_matches(n, value, question.unit) for s in segments for n in _numbers(s))
        return _graded(right, len(rows), f"{right} of {len(rows)} rows")

    if question.check == "top":
        winner = _winner(answer, question, expected)
        label, value = rows[0]
        detail = f"named {winner}, expected {label}"
        if winner == label and _contradicted(answer, value, question.unit):
            return Score("partial", "right name with a wrong figure")
        return _graded(int(winner == label), 1, detail)

    if question.check == "order":
        named = list(
            dict.fromkeys(
                label for _, label in _mentions(answer, expected.candidates, expected.others)
            )
        )
        order = [label for label, _ in rows]
        got = named[: len(order)]
        if got == order:
            return Score("correct", "right order")
        return Score(
            "partial" if set(got) & set(order) else "wrong", f"named {got}, expected {order}"
        )

    raise ValueError(f"unknown check {question.check!r} in {question.id}")
