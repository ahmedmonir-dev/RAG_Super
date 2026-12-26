"""The questions, and the correct answers computed from the raw CSV."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import duckdb
import yaml

from superstore_agent.data import load_sales

Split = Literal["dev", "heldout", "docs_dev", "docs_heldout"]
SPLITS: tuple[Split, ...] = ("dev", "heldout")
# Questions the legacy pipeline can't be asked, since it has no documents. Kept apart, so that both
# systems are compared on exactly the same questions.
DOC_SPLITS: tuple[Split, ...] = ("docs_dev", "docs_heldout")

MONTHS = (
    "January February March April May June July August September October November December"
).split()


@dataclass(frozen=True)
class Question:
    id: str
    kind: str
    question: str
    # How to score: values, rows, top, order, named, facts, refuse or clarify. See scoring.py.
    check: str
    sql: str | None = None
    # Earlier questions of the same conversation.
    history: list[str] = field(default_factory=list)
    # The column the answer's labels come from.
    by: str | None = None
    unit: Literal["percent"] | None = None
    # A "which is worst" question: the winner is the lowest value.
    lowest: bool = False
    # Patterns that must all be in the answer, and the documents that hold them.
    facts: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Expected:
    """rows holds (label, value) pairs, best first. Single numbers have an empty label."""

    rows: list[tuple[str, float]]
    # Every label the question could have been answered with.
    candidates: list[str]
    # Names from other columns, which the scorer must not mistake for candidates.
    others: list[str] = field(default_factory=list)


def load_questions(split: Split) -> list[Question]:
    path = Path(__file__).parent / f"{split}.yaml"
    return [Question(**item) for item in yaml.safe_load(path.read_text(encoding="utf-8"))]


def _label(value: Any, by: str | None) -> str:
    return MONTHS[int(value) - 1] if by == "month" else str(value)


class AnswerKey:
    """Runs the reference SQL on the raw rows, not on the system's own metric code."""

    def __init__(self) -> None:
        lines = load_sales()
        lines["year"] = lines["order_date"].dt.year
        lines["month"] = lines["order_date"].dt.month
        self._db = duckdb.connect()
        self._db.register("lines", lines)
        columns = ("category", "sub_category", "region", "state", "city")
        self._names = {str(name) for column in columns for name in lines[column].unique()}

    def expected(self, question: Question) -> Expected:
        if question.sql is None:
            return Expected([], [])
        rows = self._db.execute(question.sql).fetchall()
        if len(rows[0]) == 1:
            return Expected([("", float(rows[0][0]))], [])
        by = question.by
        if by == "quarter":
            candidates = ["Q1", "Q2", "Q3", "Q4"]
        else:
            found = self._db.execute(f'select distinct "{by}" from lines order by 1').fetchall()
            candidates = [_label(row[0], by) for row in found]
        labelled = [(_label(label, by), float(value)) for label, value in rows]
        return Expected(labelled, candidates, sorted(self._names - set(candidates)))
