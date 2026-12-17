"""Try the Planner on a few PRACTICE questions (task T4.1 check). Never reads test.json.

Runs the Planner once per question with the configured LLM (Ollama by default) and
prints each plan. It also compares the plan's tables with the tables the gold SQL
uses (practice gold may be read freely): a quick sign of whether plans point the
SQL Writer at the right data.

    .venv/bin/python eval/try_planner.py          # first 3 practice questions
    .venv/bin/python eval/try_planner.py --n 10
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from querycrew.agents.planner import make_planner  # noqa: E402
from querycrew.config import load_config  # noqa: E402
from querycrew.llm import make_llm  # noqa: E402
from querycrew.schema import db_path, schema_for, schema_names  # noqa: E402

PRACTICE = REPO_ROOT / "data/splits/practice.json"  # practice only, by design


def gold_tables(sql: str, schema: str) -> set[str]:
    """Schema tables named after FROM or JOIN in the gold SQL (a simple, good-enough scan)."""
    real = {name.lower(): name for name in schema_names(schema)}
    found = re.findall(r'\b(?:FROM|JOIN)\s+[`"\[]?([A-Za-z_][\w ]*?)[`"\]]?(?:\s|$|,|\))', sql, re.IGNORECASE)
    return {real[n.strip().lower()] for n in found if n.strip().lower() in real}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=3, help="how many practice questions")
    n = parser.parse_args().n

    cfg = load_config()
    llm = make_llm(cfg)
    planner = make_planner(llm)
    print(f"LLM: {llm.provider} / {llm.model}; schema: {cfg.schema_style}\n")

    covered = 0
    for q in json.loads(PRACTICE.read_text())[:n]:
        schema = schema_for(db_path(cfg.data_dir, q["db_id"]), cfg.schema_style)
        state = {"question": q["question"], "hint": q["evidence"] or None, "schema_text": schema,
                 "attempt": 0, "history": [], "llm_calls": []}
        update = planner(state)
        print(f"[{q['question_id']}] {q['db_id']}: {q['question']}")
        if update.get("status") == "failed":
            print(f"  FAILED: {update['error']}\n")
            continue
        plan = update["plan"]
        gold = gold_tables(q["SQL"], schema)
        ok = gold <= set(plan.tables)
        covered += ok
        print(f"  interpretation: {plan.interpretation}")
        print(f"  tables: {plan.tables}   gold uses: {sorted(gold)}   {'covers gold' if ok else 'MISSES some'}")
        for i, step in enumerate(plan.steps, 1):
            print(f"    {i}. {step}")
        print(f"  assumptions: {plan.assumptions or 'none'}")
        calls = update["llm_calls"]
        print(f"  calls: {len(calls)}  tokens in/out: {sum(c.input_tokens for c in calls)}/"
              f"{sum(c.output_tokens for c in calls)}\n")
    print(f"Plans covering every gold table: {covered}/{n}")


if __name__ == "__main__":
    main()
