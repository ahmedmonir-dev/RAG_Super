import re

import pytest

from evaluation import retrieval
from evaluation.golden import DOC_SPLITS, SPLITS, AnswerKey, load_questions
from evaluation.scoring import score
from superstore_agent.search import load_chunks

ALL = [q for split in SPLITS for q in load_questions(split)]
DOCS = [q for split in DOC_SPLITS for q in load_questions(split)]


@pytest.fixture(scope="module")
def key():
    return AnswerKey()


def test_size_and_split():
    assert len(ALL) >= 120
    assert 0.38 <= len(load_questions("heldout")) / len(ALL) <= 0.42


def test_no_question_or_answer_leaks_between_the_splits():
    assert len({q.id for q in ALL}) == len(ALL)
    dev, heldout = map(load_questions, SPLITS)
    assert not {q.question.lower() for q in dev} & {q.question.lower() for q in heldout}
    assert not {q.sql for q in dev if q.sql} & {q.sql for q in heldout if q.sql}


@pytest.mark.parametrize("question", [*ALL, *DOCS], ids=lambda q: q.id)
def test_the_right_answer_scores_as_correct(question, key):
    """Every answer key runs, and the scorer accepts a plain sentence that states it."""
    expected = key.expected(question)
    if question.check == "refuse":
        text = "I can't answer that from this data."
    elif question.check == "clarify":
        text = "Do you mean by sales or by profit?"
    else:
        percent = question.unit == "percent"
        shown = [(n, f"{v * 100:.1f}%" if percent else f"{v:,.2f}") for n, v in expected.rows]
        text = "\n".join(f"- {name}: {value}" for name, value in shown)
        values = [v for _, v in expected.rows]
        assert len(set(values)) == len(values) or question.check in ("rows", "named"), (
            "tie in the ranking"
        )
    if question.facts:
        # The passages themselves are the right answer.
        text += "\n" + "\n".join(f"{c.text} [{c.source}]" for c in load_chunks())
    if question.check == "named":
        text = ", ".join(name for name, _ in expected.rows)
    assert score(question, expected, text).grade == "correct"


def test_every_named_source_and_section_exists():
    chunks = load_chunks()
    assert {s for q in DOCS for s in q.sources} <= {c.source for c in chunks}
    sections = {f"{c.source}#{c.heading}" for c in chunks}
    assert {a for questions in retrieval.load().values() for q in questions for a in q["a"]} <= (
        sections
    )


def test_each_fact_stands_in_its_source():
    """Otherwise the pattern could never match, or would match by accident."""
    for question in DOCS:
        if question.check == "facts":
            text = " ".join(c.text for c in load_chunks() if c.source in question.sources)
            for fact in question.facts:
                assert re.search(fact, text, re.IGNORECASE), (question.id, fact)
