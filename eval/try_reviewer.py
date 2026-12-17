"""Try the Reviewer on PRACTICE questions (task T3.1 check). Never reads test.json.

For each practice question where the Setup A baseline ran but was wrong, the
Reviewer judges two results:
  - the gold SQL's result      -> correct, so it should APPROVE
  - the baseline's wrong SQL   -> wrong,   so it should REJECT
It prints every verdict and a small version of the EVAL §6.4 table.

    .venv/bin/python eval/try_reviewer.py           # 5 questions (10 reviews)
    .venv/bin/python eval/try_reviewer.py --n 10
    .venv/bin/python eval/try_reviewer.py --n 30 --out reviews.json   # save verdicts to compare versions
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from querycrew.agents.reviewer import make_reviewer  # noqa: E402
from querycrew.config import load_config  # noqa: E402
from querycrew.executor import execute  # noqa: E402
from querycrew.llm import make_llm  # noqa: E402
from querycrew.schema import db_path, schema_for  # noqa: E402
from querycrew.state import Attempt  # noqa: E402

PRACTICE = REPO_ROOT / "data/splits/practice.json"  # practice only, by design
BASELINE = REPO_ROOT / "eval/results/A_practice_20261217-045808.jsonl"  # T2.6


def review(reviewer, question: dict, sql: str, cfg) -> tuple[str, str, str | None, int]:
    path = db_path(cfg.data_dir, question["db_id"])
    result = execute(sql, path, timeout_s=cfg.exec_timeout_s, preview_rows=cfg.preview_rows)
    if not result.ok:
        raise RuntimeError(f"q{question['question_id']}: SQL did not run: {result.exec_error}")
    state = {"question": question["question"], "hint": question["evidence"] or None,
             "schema_text": schema_for(path, cfg.schema_style), "sql": sql, "exec_result": result, "attempt": 1,
             "history": [Attempt(attempt=1, sql=sql, row_count=result.row_count)], "llm_calls": []}
    update = reviewer(state)
    if update.get("status") == "failed":
        return "FAILED", update["error"], None, result.row_count
    attempt = update["history"][0]
    return update["verdict"], attempt.reason, attempt.feedback, result.row_count


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=5, help="how many practice questions")
    parser.add_argument("--out", type=Path, help="save every verdict as JSON (to compare Reviewer versions)")
    args = parser.parse_args()
    n = args.n
    saved: list[dict] = []

    cfg = load_config()
    llm = make_llm(cfg)
    reviewer = make_reviewer(llm)
    print(f"LLM: {llm.provider} / {llm.model}\n")

    questions = {q["question_id"]: q for q in json.loads(PRACTICE.read_text())}
    baseline = [json.loads(line) for line in BASELINE.read_text().splitlines()]
    wrong = [r for r in baseline if r["status"] == "answered" and not r["correct"]][:n]

    table = {("gold", "approve"): 0, ("gold", "reject"): 0,
             ("wrong", "approve"): 0, ("wrong", "reject"): 0, ("any", "FAILED"): 0}
    for r in wrong:
        q = questions[r["question_id"]]
        print(f"[{q['question_id']}] {q['db_id']}: {q['question']}")
        for kind, sql in (("gold", q["SQL"]), ("wrong", r["final_sql"])):
            verdict, reason, feedback, rows = review(reviewer, q, sql, cfg)
            expected = "approve" if kind == "gold" else "reject"
            mark = "ok " if verdict == expected else "MISS"
            table[(kind if verdict != "FAILED" else "any", verdict)] += 1
            saved.append({"question_id": q["question_id"], "kind": kind, "rows": rows,
                          "verdict": verdict, "reason": reason, "feedback": feedback})
            print(f"  {mark} {kind:<5} ({rows} rows) -> {verdict}: {reason}")
            if feedback:
                print(f"        feedback: {feedback}")
        print()

    print("                 approved   rejected")
    print(f"  gold (correct)  {table[('gold', 'approve')]:>8}   {table[('gold', 'reject')]:>8}"
          "   <- rejections here are false rejections")
    print(f"  baseline wrong  {table[('wrong', 'approve')]:>8}   {table[('wrong', 'reject')]:>8}"
          "   <- approvals here are false approvals")
    if table[("any", "FAILED")]:
        print(f"  failed (invalid output twice): {table[('any', 'FAILED')]}")
    if args.out:
        args.out.write_text(json.dumps(saved, indent=1))
        print(f"\nSaved {len(saved)} verdicts to {args.out}")


if __name__ == "__main__":
    main()
