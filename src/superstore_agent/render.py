"""Shows results as text, and checks that an answer contains no number the results don't."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from superstore_agent.metrics import QueryResult


def show(value: Any, unit: str) -> str:
    """The value as the model should copy it, so it never has to convert anything."""
    if value is None:
        return "n/a"
    if isinstance(value, str) or unit == "text":
        return str(value)
    if unit == "usd":
        return f"{'-' if value < 0 else ''}${abs(value):,.2f}"
    if unit == "percent":
        return f"{value * 100:.2f}%"
    if unit == "points":
        return f"{value * 100:.2f} percentage points"
    if unit in ("ratio", "days"):
        return f"{value:,.2f}"
    if isinstance(value, float):
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    return f"{value:,}" if unit == "count" and isinstance(value, int) else str(value)


def table(result: QueryResult) -> str:
    lines = [" | ".join(column.name for column in result.columns)]
    lines += [
        " | ".join(show(v, c.unit) for v, c in zip(row, result.columns, strict=True))
        for row in result.rows
    ]
    if result.truncated:
        lines.append(f"(only the first {len(result.rows)} rows are shown, more exist)")
    return "\n".join(lines)


NUMBER = re.compile(
    # A sign touches its number. "Sean Miller - $25,043.05" and "$10-$20" hold no minus.
    r"(?P<minus>(?<![\w.%)])[-\u2212])?(?P<dollar>\$\s?)?(?P<minus2>[-\u2212])?"
    r"(?P<digits>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<suffix>%|percent(?:age points)?\b|k\b|m\b|thousand\b|million\b))?",
    re.IGNORECASE,
)
SCALES = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}
# Words that turn "$500" into minus 500.
NEGATIVE = re.compile(
    r"\b(loss|losses|lost|lose|loses|losing|negative|fell|fall|down|decreas\w+|declin\w+|drop\w*|"
    r"less|lower|fewer|shr[aiu]nk)\b",
    re.IGNORECASE,
)
# "1. " in a list, or a rank such as "| 1 |" in the first cell of a table row.
LIST_MARKER = re.compile(r"^\s*(?:\d+[.)]\s|\|\s*\d{1,2}\s*(?=\|))", re.MULTILINE)
# The years the data covers may be named in any answer.
COVERED_YEARS = {"2014", "2015", "2016", "2017"}


@dataclass(frozen=True)
class _Known:
    value: float
    unit: str


def _known(results: Iterable[QueryResult]) -> tuple[list[_Known], str]:
    """All numbers in the results, and all their text, where names such as "2016-03" are found."""
    numbers: list[_Known] = []
    texts: list[str] = []
    for result in results:
        numbers.append(_Known(len(result.rows), "count"))
        for row in result.rows:
            for value, column in zip(row, result.columns, strict=True):
                if isinstance(value, bool) or value is None:
                    continue
                if isinstance(value, int | float) and column.unit != "text":
                    numbers.append(_Known(float(value), column.unit))
                else:
                    texts.append(str(value))
        texts += [column.name for column in result.columns]
        texts += [str(parameter) for parameter in result.parameters]
    return numbers, "\n".join(texts)


def _supported(match: re.Match[str], sentence: str, known: list[_Known]) -> bool:
    digits = match["digits"].replace(",", "")
    suffix = (match["suffix"] or "").lower()
    scale = SCALES.get(suffix, 1.0)
    shown = float(digits) * scale
    # "13.4" may stand for anything that rounds to 13.4.
    decimals = len(digits.partition(".")[2])
    slack = 0.5 * 10**-decimals * scale * 1.0001
    percent = suffix == "%" or suffix.startswith("percent")
    minus = bool(match["minus"] or match["minus2"])
    for item in known:
        if percent:
            if item.unit not in ("percent", "points", "unknown"):
                continue
            targets = [item.value * 100]
            if item.unit == "unknown":
                targets.append(item.value)
        elif match["dollar"]:
            if item.unit not in ("usd", "unknown"):
                continue
            targets = [item.value]
        else:
            # Without a sign, a share may be written as 0.134 or as 13.4 percentage points.
            targets = [item.value]
            if item.unit in ("percent", "points"):
                targets.append(item.value * 100)
        for target in targets:
            if abs((-shown if minus else shown) - target) <= slack:
                return True
            if not minus and target < 0 and NEGATIVE.search(sentence):
                if abs(shown + target) <= slack:
                    return True
    return False


# Documents write small numbers as words, and an answer may use digits.
WORDS = {
    w: str(n)
    for n, w in enumerate(
        "one two three four five six seven eight nine ten eleven twelve".split(), start=1
    )
}


def _written(match: re.Match[str]) -> tuple[bool, float, str]:
    """A number as written: with a dollar sign or not, its value, and its suffix."""
    suffix = (match["suffix"] or "").lower()
    if suffix.startswith("percent"):
        suffix = "%"
    value = float(match["digits"].replace(",", "")) * SCALES.get(suffix, 1.0)
    return bool(match["dollar"]), value, "%" if suffix == "%" else ""


def _in_documents(documents: Iterable[str]) -> set[tuple[bool, float, str]]:
    text = "\n".join(documents)
    text = re.sub(
        rf"\b({'|'.join(WORDS)})\b", lambda m: WORDS[m.group().lower()], text, flags=re.IGNORECASE
    )
    return {_written(match) for match in NUMBER.finditer(text)}


def unsupported_numbers(
    answer: str, question: str, results: Iterable[QueryResult], documents: Iterable[str] = ()
) -> list[str]:
    """Numbers in the answer that come from neither the tool results nor the question.

    Numbers from documents must be written the same way there: "30%" does not support "$30".

    This proves where each number came from. It cannot prove that the number is next to the right
    name, which is why answers are also scored in evaluation/.
    """
    known, names = _known(results)
    text = LIST_MARKER.sub(lambda m: " " * len(m.group()), answer)
    # Names such as "Xerox 1967" or "2016-Q3" contain digits that are not figures.
    for name in sorted({*names.split("\n")}, key=len, reverse=True):
        if re.search(r"\d", name) and not re.fullmatch(r"[\d.]+", name):
            text = text.replace(name, " " * len(name))
    plain = {t.replace(",", "") for t in re.findall(r"\d[\d,]*(?:\.\d+)?", f"{question}\n{names}")}
    plain |= COVERED_YEARS
    quoted = _in_documents(documents)
    unsupported = []
    for match in NUMBER.finditer(text):
        # A year or a "top 5" repeated from the question or from a label, not a figure.
        bare = not match["dollar"] and match["digits"].replace(",", "") in plain
        if bare or _written(match) in quoted:
            continue
        start = max(text.rfind("\n", 0, match.start()), text.rfind(". ", 0, match.start())) + 1
        stops = [i for i in (text.find("\n", match.end()), text.find(". ", match.end())) if i >= 0]
        sentence = text[start : min(stops, default=len(text))]
        if not _supported(match, sentence, known):
            unsupported.append(match.group().strip())
    return unsupported


def _segments(text: str) -> list[str]:
    return [part for part in re.split(r"\n|(?<=[.;!?])\s", text) if part.strip()]


def misplaced_numbers(
    answer: str, results: Iterable[QueryResult], documents: Iterable[str] = ()
) -> list[str]:
    """Numbers that stand beside a name they don't belong to, such as "Paper (44.42%)".

    Only clear cases count: the line names exactly one known name, and every row that holds the
    number is about another one. Lines with several names are left to the evaluation. A limit quoted
    from a document may stand beside any name.
    """
    rows: list[tuple[set[str], list[_Known]]] = []
    for result in results:
        text_columns = [i for i, column in enumerate(result.columns) if column.unit == "text"]
        for row in result.rows:
            names = {str(row[i]) for i in text_columns if re.search(r"[^\W\d_]", str(row[i]))}
            numbers = [
                _Known(float(value), column.unit)
                for value, column in zip(row, result.columns, strict=True)
                if isinstance(value, int | float) and not isinstance(value, bool)
            ]
            rows.append((names, numbers))
    quoted = _in_documents(documents)
    known_names = sorted({name for names, _ in rows for name in names}, key=len, reverse=True)

    misplaced = []
    for segment in _segments(LIST_MARKER.sub("", answer)):
        rest, found = segment, set()
        for name in known_names:
            # Longest first, so "Office Supplies" is not also read as "Supplies".
            pattern = rf"(?<!\w){re.escape(name)}(?!\w)"
            if re.search(pattern, rest, re.IGNORECASE):
                found.add(name)
                rest = re.sub(pattern, " ", rest, flags=re.IGNORECASE)
        if len(found) != 1:
            continue
        (name,) = found
        for match in NUMBER.finditer(rest):
            if _written(match) in quoted:
                continue
            if not (match["dollar"] or match["suffix"] or re.search(r"[.,]", match["digits"])):
                continue  # A bare "3" or "2016" is too often a rank or a year.
            owners = [names for names, numbers in rows if _supported(match, rest, numbers)]
            if owners and not any(name in names or not names for names in owners):
                misplaced.append(f"{match.group().strip()} beside {name}")
    return misplaced
