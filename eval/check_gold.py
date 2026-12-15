"""Gold SQL sanity check (task T1.5, EVAL.md §4 step 2).

Runs every gold query in the practice and test splits through the Executor,
read-only, twice. A question is excluded from evaluation if its gold query
errors, times out, or returns a different result on the second run.

Run from the repo root:
    .venv/bin/python eval/check_gold.py

Writes data/gold_check.json. It records only IDs, statuses, error *types*,
row counts and timings: never question text, SQL, or error messages (SQLite
messages can quote parts of the query). The split files are never modified.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from querycrew.executor import DEFAULT_TIMEOUT_S, ExecResult, execute  # noqa: E402

SPLITS = ("practice", "test")
SPLITS_DIR = REPO_ROOT / "data/splits"
DB_DIR = REPO_ROOT / "data/raw/dev_databases"
OUTPUT_PATH = REPO_ROOT / "data/gold_check.json"
RUNS = 2


def db_path(db_id: str) -> Path:
    return DB_DIR / db_id / f"{db_id}.sqlite"


def error_type(result: ExecResult) -> str | None:
    """Short, content-free error label, e.g. 'timeout' or 'OperationalError'."""
    if result.ok:
        return None
    if result.error_kind == "sql_error":
        return result.exec_error.split(":", 1)[0]  # exception class name only
    return result.error_kind


def check_question(q: dict, split: str) -> dict:
    """Run one gold query RUNS times and classify it."""
    results = [execute(q["SQL"], db_path(q["db_id"])) for _ in range(RUNS)]
    first = results[0]

    failed = next((r for r in results if not r.ok), None)
    if failed is not None:
        status = "timeout" if failed.error_kind == "timeout" else "error"
    elif any(set(r.rows) != set(first.rows) for r in results[1:]):
        # Same comparison the scorer uses (EVAL §5): rows as a set.
        status = "nondeterministic"
    else:
        status = "ok"

    return {
        "question_id": q["question_id"],
        "split": split,
        "db_id": q["db_id"],
        "status": status,
        "error_type": error_type(failed) if failed else None,
        "row_count": first.row_count if status == "ok" else None,
        "empty_result": status == "ok" and first.row_count == 0,
        "max_seconds": round(max(r.elapsed_s for r in results), 3),
    }


def main() -> None:
    records = []
    for split in SPLITS:
        questions = json.loads((SPLITS_DIR / f"{split}.json").read_text())
        records += [check_question(q, split) for q in questions]
    records.sort(key=lambda r: r["question_id"])

    OUTPUT_PATH.write_text(
        json.dumps(
            {
                "description": "T1.5 gold SQL check. Questions whose status is not 'ok' are excluded.",
                "runs_per_query": RUNS,
                "timeout_s": DEFAULT_TIMEOUT_S,
                "questions": records,
            },
            indent=2,
        )
        + "\n"
    )

    # Counts and IDs only: no question text, SQL or error messages.
    for split in SPLITS:
        rows = [r for r in records if r["split"] == split]
        statuses = Counter(r["status"] for r in rows)
        empty = sum(r["empty_result"] for r in rows)
        slowest = max(r["max_seconds"] for r in rows)
        print(f"{split:<9} n={len(rows):<4} {dict(sorted(statuses.items()))}  "
              f"empty results: {empty}  slowest: {slowest:.2f} s")
    excluded = [r for r in records if r["status"] != "ok"]
    print(f"Excluded: {len(excluded)}")
    for r in excluded:
        print(f"  question_id={r['question_id']} split={r['split']} db={r['db_id']} "
              f"status={r['status']} error_type={r['error_type']}")
    print(f"Wrote {OUTPUT_PATH.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
