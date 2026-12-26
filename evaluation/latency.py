"""Times the legacy pipeline and the agent on the same questions, one after the other.

python -m evaluation.latency    needs Ollama and an otherwise idle machine, takes about 15 minutes
"""

import statistics
from pathlib import Path

from evaluation import golden
from evaluation.systems import load

REPORT = Path(__file__).parent / "reports" / "latency.md"
EVERY = 7  # every seventh development question, so all kinds are covered


def main() -> None:
    questions = [q for q in golden.load_questions("dev") if not q.history][::EVERY]
    rows = []
    for name in ("legacy", "agent:qwen3.5:4b"):
        ask = load(name)
        ask("Hello", [])  # loads the model into memory, not counted
        seconds = [ask(q.question, []).seconds for q in questions]
        rows.append(
            f"| {name} | {statistics.median(seconds):.1f} s | {min(seconds):.1f} s "
            f"| {max(seconds):.1f} s |"
        )
        print(rows[-1], flush=True)
    REPORT.write_text(
        "# Time per answer\n\nWritten by `python -m evaluation.latency`. Do not edit.\n\n"
        f"The same {len(questions)} development questions on an idle laptop, "
        "model already loaded.\n\n"
        "| System | Median | Fastest | Slowest |\n|---|---|---|---|\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
