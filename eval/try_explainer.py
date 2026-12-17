"""Try the Explainer on a few PRACTICE questions (task T4.2 check). Never reads test.json.

For each practice question where the Setup A rich-schema baseline ran but was wrong:
  1. the Planner writes a plan (for real assumptions);
  2. the Explainer explains the gold SQL's result as an accepted answer;
  3. the Explainer explains Setup A's wrong result as the unverified last attempt
     of a run that gave up.
It prints both answers and any numbers in them that match nothing in the result,
question or assumptions (the EVAL §6.5 diagnostic).

    .venv/bin/python eval/try_explainer.py          # 3 questions (9 LLM calls)
    .venv/bin/python eval/try_explainer.py --n 5
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from querycrew.agents.explainer import make_explainer, unsupported_numbers  # noqa: E402
from querycrew.agents.planner import make_planner  # noqa: E402
from querycrew.config import load_config  # noqa: E402
from querycrew.executor import execute  # noqa: E402
from querycrew.llm import make_llm  # noqa: E402
from querycrew.schema import db_path, schema_for  # noqa: E402

PRACTICE = REPO_ROOT / "data/splits/practice.json"  # practice only, by design
BASELINE = REPO_ROOT / "eval/results/A_practice_20261217-113619.jsonl"  # T3.6, rich schema


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=3, help="how many practice questions")
    n = parser.parse_args().n

    cfg = load_config()
    llm = make_llm(cfg)
    planner, explainer = make_planner(llm), make_explainer(llm)
    print(f"LLM: {llm.provider} / {llm.model}\n")

    questions = {q["question_id"]: q for q in json.loads(PRACTICE.read_text())}
    baseline = [json.loads(line) for line in BASELINE.read_text().splitlines()]
    wrong = [r for r in baseline if r["status"] == "answered" and not r["correct"]][:n]

    flagged = 0
    for r in wrong:
        q = questions[r["question_id"]]
        path = db_path(cfg.data_dir, q["db_id"])
        state = {"question": q["question"], "hint": q["evidence"] or None,
                 "schema_text": schema_for(path, cfg.schema_style), "llm_calls": []}
        plan_update = planner(state)
        assumptions = [] if plan_update.get("status") == "failed" else plan_update["assumptions"]
        print(f"[{q['question_id']}] {q['db_id']}: {q['question']}")
        print(f"  assumptions: {assumptions or 'none'}")

        for status, sql in (("answered", q["SQL"]), ("gave_up", r["final_sql"])):
            result = execute(sql, path, timeout_s=cfg.gold_timeout_s, preview_rows=cfg.preview_rows)
            update = explainer({**state, "status": status, "assumptions": assumptions,
                                "exec_result": result})
            answer = update["final_answer"]
            bad = unsupported_numbers(answer, [result.preview, q["question"], *assumptions])
            flagged += bool(bad)
            label = "gold result, accepted" if status == "answered" else "A's wrong result, unverified"
            print(f"  [{label}] result: {result.preview.replace(chr(10), ' | ')[:150]}")
            print(f"    answer: {answer}")
            print(f"    unsupported numbers: {bad or 'none'}"
                  + (f"   explainer_error: {update['explainer_error']}" if update.get("explainer_error") else ""))
        print()
    print(f"Answers with unsupported numbers: {flagged}/{2 * len(wrong)}")


if __name__ == "__main__":
    main()
