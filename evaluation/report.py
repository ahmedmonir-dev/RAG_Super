"""Turns graded answers into a report with 95% intervals."""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import mean, median

from evaluation.scoring import Grade

GRADES: tuple[Grade, ...] = ("correct", "partial", "wrong")


@dataclass(frozen=True)
class Result:
    id: str
    split: str
    kind: str
    question: str
    answer: str
    grade: Grade
    detail: str
    seconds: float
    prompt_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None = None


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a proportion that holds up on small sets and near 0 or 1."""
    if total == 0:
        return 0.0, 1.0
    p = successes / total
    centre = p + z * z / (2 * total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return max(0.0, (centre - spread) / scale), min(1.0, (centre + spread) / scale)


def _row(name: str, results: Sequence[Result]) -> str:
    counts = Counter(r.grade for r in results)
    low, high = wilson(counts["correct"], len(results))
    share = counts["correct"] / len(results)
    cells = [name, str(len(results)), *(str(counts[g]) for g in GRADES)]
    return "| " + " | ".join([*cells, f"{share:.0%} ({low:.0%} to {high:.0%})"]) + " |"


def _p95(values: Sequence[float]) -> float:
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def _tokens(values: Sequence[int | None]) -> str:
    known = [v for v in values if v is not None]
    return f"{mean(known):,.0f}" if known else "not reported"


def _price(values: Sequence[float | None]) -> str:
    known = [v for v in values if v is not None]
    return f"${mean(known):.5f}, ${sum(known):.2f} in total" if known else "local model, no fee"


def markdown(system: str, about: dict[str, str], results: Sequence[Result]) -> str:
    header = [
        "| | Questions | Correct | Partial | Wrong | Correct, 95% interval |",
        "|---|" + "---|" * 5,
    ]
    lines = [
        f"# Evaluation: {system}",
        "",
        "Written by `python -m evaluation.run`. Do not edit.",
        "",
    ]
    lines += [f"- {key}: {value}" for key, value in about.items()]
    titles = {
        "heldout": "Held-out set",
        "dev": "Development set",
        "docs_heldout": "Document questions, held-out set",
        "docs_dev": "Document questions, development set",
    }
    for split, title in titles.items():
        chosen = [r for r in results if r.split == split]
        if not chosen:
            continue
        lines += ["", f"## {title}", "", *header]
        lines += [
            _row(kind, [r for r in chosen if r.kind == kind])
            for kind in dict.fromkeys(r.kind for r in chosen)
        ]
        lines.append(_row("**All**", chosen))
    seconds = [r.seconds for r in results]
    lines += [
        "",
        "## Cost per answer",
        "",
        f"- Latency: p50 {median(seconds):.1f} s, p95 {_p95(seconds):.1f} s",
        f"- Prompt tokens, mean: {_tokens([r.prompt_tokens for r in results])}",
        f"- Output tokens, mean: {_tokens([r.output_tokens for r in results])}",
        f"- Price, mean: {_price([r.cost_usd for r in results])}",
        "",
    ]
    return "\n".join(lines)
