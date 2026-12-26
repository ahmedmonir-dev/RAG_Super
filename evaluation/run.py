"""Asks a system every question, saves the raw answers, and writes a scored report.

python -m evaluation.run --system legacy             all questions, resuming an unfinished run
python -m evaluation.run --system legacy --rescore   grade the saved answers again, no LLM calls
python -m evaluation.run --system agent:llama3.2:3b --split dev
"""

import argparse
import json
import platform
import re
from dataclasses import asdict
from dataclasses import fields as dataclass_fields
from datetime import date
from pathlib import Path

from evaluation.golden import DOC_SPLITS, SPLITS, AnswerKey, Question, load_questions
from evaluation.report import Result, markdown
from evaluation.scoring import score
from evaluation.systems import Reply, Turn, load

REPORTS = Path(__file__).parent / "reports"


def _load(path: Path) -> dict[str, dict[str, object]]:
    if not path.exists():
        return {}
    records = map(json.loads, path.read_text(encoding="utf-8").splitlines())
    return {record["id"]: record for record in records}


def ask_all(system_name: str, questions: list[Question], path: Path) -> None:
    saved = _load(path)
    # An answer to an older wording of the question does not count.
    todo = [q for q in questions if saved.get(q.id, {}).get("question") != q.question]
    if not todo:
        return
    answer = load(system_name)
    for number, question in enumerate(todo, 1):
        turns: list[Turn] = []
        for earlier in question.history:
            before = answer(earlier, turns)
            turns.append(Turn(earlier, before.text, before.context))
        reply = answer(question.question, turns)
        record = {
            "id": question.id,
            "question": question.question,
            "history": [{"question": t.question, "answer": t.answer} for t in turns],
            "asked_on": date.today().isoformat(),
            **asdict(reply),
        }
        del record["context"]
        with path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"{number}/{len(todo)} {question.id} {reply.seconds:.0f}s", flush=True)


def grade_all(path: Path) -> list[Result]:
    saved, key, results = _load(path), AnswerKey(), []
    for split in (*SPLITS, *DOC_SPLITS):
        for question in load_questions(split):
            record = saved.get(question.id)
            if record is None or record["question"] != question.question:
                continue
            known = {f.name for f in dataclass_fields(Reply)}
            reply = Reply(**{k: v for k, v in record.items() if k in known})  # type: ignore[arg-type]
            graded = score(question, key.expected(question), reply.text, reply.kind)
            results.append(
                Result(
                    question.id,
                    split,
                    question.kind,
                    question.question,
                    reply.text,
                    graded.grade,
                    graded.detail,
                    reply.seconds,
                    reply.prompt_tokens,
                    reply.output_tokens,
                    reply.cost_usd,
                )
            )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--system", required=True, help="legacy, or agent:<model>")
    parser.add_argument("--split", choices=(*SPLITS, *DOC_SPLITS), help="default: dev and heldout")
    parser.add_argument("--limit", type=int, help="only the first N questions of each split")
    parser.add_argument("--rescore", action="store_true")
    args = parser.parse_args()

    REPORTS.mkdir(exist_ok=True)
    name = re.sub(r"[^\w.-]+", "_", args.system)
    answers = REPORTS / f"{name}.answers.jsonl"
    if not args.rescore:
        for split in [args.split] if args.split else SPLITS:
            ask_all(args.system, load_questions(split)[: args.limit], answers)

    results = grade_all(answers)
    asked = {r.split for r in results}
    total = sum(len(load_questions(s)) for s in (*SPLITS, *DOC_SPLITS) if s in asked)
    dates = sorted({str(record["asked_on"]) for record in _load(answers).values()})
    about = {
        "Questions answered": f"{len(results)} of {total}",
        "Answers collected": " to ".join(dict.fromkeys([dates[0], dates[-1]])),
        "Machine": f"{platform.system()}, {platform.processor()}",
    }
    report = markdown(args.system, about, results)
    (REPORTS / f"{name}.md").write_text(report, encoding="utf-8", newline="\n")
    grades = [asdict(r) for r in results]
    for grade in grades:
        del grade["answer"]  # already in the answers file
    text = json.dumps(grades, indent=1, ensure_ascii=False) + "\n"
    (REPORTS / f"{name}.grades.json").write_text(text, encoding="utf-8", newline="\n")
    print(report)


if __name__ == "__main__":
    main()
