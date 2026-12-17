"""Try the SQL Writer on a few PRACTICE questions (task T2.4 check). Never reads test.json.

Runs the Writer once per question with the configured LLM (Ollama by default),
executes its SQL read-only, scores it against the gold SQL, and prints everything:
practice questions may be read freely.

    .venv/bin/python eval/try_sql_writer.py          # first 3 practice questions
    .venv/bin/python eval/try_sql_writer.py --n 5
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from querycrew.agents.sql_writer import make_sql_writer  # noqa: E402
from querycrew.config import load_config  # noqa: E402
from querycrew.llm import make_llm  # noqa: E402
from querycrew.schema import db_path, schema_for  # noqa: E402
from querycrew.scorer import score  # noqa: E402

PRACTICE = REPO_ROOT / "data/splits/practice.json"  # practice only, by design


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=3, help="how many practice questions")
    n = parser.parse_args().n

    cfg = load_config()
    llm = make_llm(cfg)
    writer = make_sql_writer(llm)
    print(f"LLM: {llm.provider} / {llm.model}\n")

    correct = 0
    for q in json.loads(PRACTICE.read_text())[:n]:
        path = db_path(cfg.data_dir, q["db_id"])
        state = {"question": q["question"], "hint": q["evidence"] or None,
                 "schema_text": schema_for(path, cfg.schema_style), "attempt": 0, "history": [], "llm_calls": []}
        update = writer(state)
        print(f"[{q['question_id']}] {q['db_id']}: {q['question']}")
        print(f"  hint: {q['evidence'] or '(none)'}")
        if update.get("status") == "failed":
            print(f"  FAILED: {update['error']}\n")
            continue
        result = score(update["sql"], q["SQL"], path,
                       pred_timeout_s=cfg.exec_timeout_s, gold_timeout_s=cfg.gold_timeout_s)
        correct += result.correct
        tokens = sum(c.input_tokens for c in update["llm_calls"]), sum(c.output_tokens for c in update["llm_calls"])
        print(f"  predicted: {update['sql']}")
        print(f"  gold:      {q['SQL']}")
        print(f"  correct: {result.correct}  rows pred/gold: {result.pred_row_count}/{result.gold_row_count}"
              f"  error: {result.pred_error}  near-miss: {result.float_near_miss}")
        print(f"  calls: {len(update['llm_calls'])}  tokens in/out: {tokens[0]}/{tokens[1]}\n")
    print(f"Correct: {correct}/{n}")


if __name__ == "__main__":
    main()
