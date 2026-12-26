"""Compares keyword, vector and hybrid search on the same questions. No LLM is involved.

python -m evaluation.retrieval        writes evaluation/reports/retrieval.md
"""

from collections.abc import Sequence
from pathlib import Path

import yaml

from evaluation.report import wilson
from superstore_agent.search import DocumentIndex, Mode, open_index

MODES: tuple[Mode, ...] = ("keyword", "vector", "hybrid")
TOP = 5


def load() -> dict[str, list[dict[str, object]]]:
    text = (Path(__file__).parent / "golden" / "retrieval.yaml").read_text(encoding="utf-8")
    loaded: dict[str, list[dict[str, object]]] = yaml.safe_load(text)
    return loaded


def rank(index: DocumentIndex, question: dict[str, object], mode: Mode) -> int | None:
    """The position of the first right section, or None when it isn't found at all."""
    wanted = question["a"]
    assert isinstance(wanted, list)
    found = index.search(str(question["q"]), limit=len(index.chunks), mode=mode)
    names = [f"{chunk.source}#{chunk.heading}" for chunk in found]
    return next((i for i, name in enumerate(names, 1) if name in wanted), None)


def row(mode: str, ranks: Sequence[int | None]) -> str:
    n = len(ranks)
    hits = {k: sum(r is not None and r <= k for r in ranks) for k in (1, TOP)}
    mrr = sum(1 / r for r in ranks if r) / n
    low, high = wilson(hits[TOP], n)
    recall = f"{hits[TOP] / n:.0%} ({low:.0%} to {high:.0%})"
    return f"| {mode} | {hits[1] / n:.0%} | {recall} | {mrr:.2f} |"


def main() -> None:
    index = open_index()
    modes = MODES if index.mode == "vector" else MODES[:1]
    lines = [
        "# Document search",
        "",
        "Written by `python -m evaluation.retrieval`. Do not edit.",
        "",
        f"{len(index.chunks)} sections from {len({c.source for c in index.chunks})} synthetic "
        "documents. Recall@5: the right section is among the first five. MRR: 1 divided by its "
        "position, averaged.",
    ]
    for split, questions in load().items():
        title = {"dev": "Development", "heldout": "Held-out"}[split]
        lines += ["", f"## {title} set, {len(questions)} questions", ""]
        lines += [
            "| Search | Right one first | Recall@5, 95% interval | MRR |",
            "|---|---|---|---|",
        ]
        lines += [row(mode, [rank(index, q, mode) for q in questions]) for mode in modes]
    report = "\n".join(lines) + "\n"
    path = Path(__file__).parent / "reports" / "retrieval.md"
    path.write_text(report, encoding="utf-8", newline="\n")
    print(report)


if __name__ == "__main__":
    main()
