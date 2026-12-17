"""Compare two result files and compute the loop metrics (EVAL §6.3-6.4).

Usage (practice files only during development):
    .venv/bin/python eval/compare.py --a eval/results/A_....jsonl --b eval/results/B_....jsonl

Reads only result records (IDs, SQL, scores). It never opens the splits or gold SQL.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

Record = dict[str, Any]


def load_records(path: Path) -> list[Record]:
    """One JSON record per line, as written by run_eval.py."""
    with path.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def first_correct(record: Record) -> bool:
    """Was attempt 1 right? An attempt that did not execute counts as wrong (decided in T3.4)."""
    per_attempt = record.get("attempt_correct") or []
    return bool(per_attempt and per_attempt[0] is True)


def normalize_sql(sql: str | None) -> str:
    """Same rule as the SQL Writer's duplicate guard: collapse whitespace, drop a trailing ';'."""
    return " ".join((sql or "").split()).rstrip(";").rstrip()


# --- EVAL §6.3 loop behavior ------------------------------------------------------------


def loop_metrics(records: list[Record]) -> dict[str, Any]:
    """Retry, rescue, break and give-up counts over all questions of one setup."""
    first_wrong = [r for r in records if not first_correct(r)]
    first_right = [r for r in records if first_correct(r)]
    return {
        "n": len(records),
        "retried": sum(1 for r in records if r.get("attempts", 0) > 1),
        "rescued": sum(1 for r in first_wrong if r["correct"]),
        "broken": sum(1 for r in first_right if not r["correct"]),
        "gave_up": sum(1 for r in records if r.get("status") == "gave_up"),
        "first_wrong": len(first_wrong),  # denominators for the conditional rates
        "first_right": len(first_right),
    }


# --- EVAL §6.4 Reviewer quality ---------------------------------------------------------


def reviewer_matrix(records: list[Record]) -> dict[str, Any]:
    """Every verdict compared with whether that attempt's result really matched gold."""
    cells = {"correct_approval": 0, "false_approval": 0, "false_rejection": 0, "correct_rejection": 0}
    for r in records:
        verdicts = r.get("attempt_verdicts")
        if verdicts is None:
            continue  # older file without aligned verdicts, or Setup A
        for verdict, correct in zip(verdicts, r.get("attempt_correct") or []):
            if verdict is None or correct is None:
                continue  # not reviewed, or did not execute
            if verdict == "approve":
                cells["correct_approval" if correct else "false_approval"] += 1
            else:
                cells["false_rejection" if correct else "correct_rejection"] += 1
    wrong = cells["false_approval"] + cells["correct_rejection"]
    right = cells["correct_approval"] + cells["false_rejection"]
    cells["false_approval_rate"] = cells["false_approval"] / wrong if wrong else None
    cells["false_rejection_rate"] = cells["false_rejection"] / right if right else None
    return cells


# --- Paired A vs B ----------------------------------------------------------------------


def paired(a: list[Record], b: list[Record]) -> dict[str, Any]:
    """Question-by-question comparison on the questions both files contain."""
    a_by_id = {r["question_id"]: r for r in a}
    b_by_id = {r["question_id"]: r for r in b}
    shared = sorted(a_by_id.keys() & b_by_id.keys())
    out: dict[str, Any] = {"n": len(shared), "both": [], "only_a": [], "only_b": [], "neither": 0,
                           "same_first_sql": 0}
    for qid in shared:
        ra, rb = a_by_id[qid], b_by_id[qid]
        if ra["correct"] and rb["correct"]:
            out["both"].append(qid)
        elif ra["correct"]:
            out["only_a"].append(qid)
        elif rb["correct"]:
            out["only_b"].append(qid)
        else:
            out["neither"] += 1
        # Sanity check: B's first attempt uses A's prompt, so at temperature 0 it should match A.
        sqls_a, sqls_b = ra.get("attempt_sqls") or [None], rb.get("attempt_sqls") or [None]
        if normalize_sql(sqls_a[0]) == normalize_sql(sqls_b[0]):
            out["same_first_sql"] += 1
    return out


# --- Report -----------------------------------------------------------------------------


def pct(num: int, den: int) -> str:
    return f"{num}/{den} = {100 * num / den:.1f}%" if den else f"{num}/0"


def rate(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def report(a: list[Record], b: list[Record]) -> str:
    lines = []
    for name, records in (("A", a), ("B", b)):
        n = len(records)
        right = sum(1 for r in records if r["correct"])
        calls = sum(r["n_llm_calls"] for r in records) / n if n else 0
        tokens = sum(r["input_tokens"] for r in records) / n if n else 0
        lines.append(f"Setup {name}: EX {pct(right, n)}, {calls:.2f} calls/q, {tokens:.0f} input tokens/q")

    m = loop_metrics(b)
    lines += [
        "",
        "Loop behavior (B, EVAL §6.3):",
        f"  retry rate    {pct(m['retried'], m['n'])}",
        f"  rescue rate   {pct(m['rescued'], m['n'])}   (of attempt-1-wrong: {pct(m['rescued'], m['first_wrong'])})",
        f"  break rate    {pct(m['broken'], m['n'])}   (of attempt-1-right: {pct(m['broken'], m['first_right'])})",
        f"  give-up rate  {pct(m['gave_up'], m['n'])}",
    ]

    rv = reviewer_matrix(b)
    lines += [
        "",
        "Reviewer verdicts vs truth (B, EVAL §6.4), one count per reviewed attempt:",
        "                 result right   result wrong",
        f"  approved       {rv['correct_approval']:>12}   {rv['false_approval']:>12}",
        f"  rejected       {rv['false_rejection']:>12}   {rv['correct_rejection']:>12}",
        f"  false approval rate {rate(rv['false_approval_rate'])}, "
        f"false rejection rate {rate(rv['false_rejection_rate'])}",
    ]

    p = paired(a, b)
    lines += [
        "",
        f"Paired A vs B ({p['n']} shared questions):",
        f"  both right {len(p['both'])} {p['both']}",
        f"  only A     {len(p['only_a'])} {p['only_a']}",
        f"  only B     {len(p['only_b'])} {p['only_b']}",
        f"  neither    {p['neither']}",
        f"  sanity: B attempt 1 == A's SQL on {pct(p['same_first_sql'], p['n'])}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Compare Setup A and Setup B result files.")
    parser.add_argument("--a", type=Path, required=True, help="Setup A results .jsonl")
    parser.add_argument("--b", type=Path, required=True, help="Setup B (or C) results .jsonl")
    parser.add_argument("--final-run", action="store_true",
                        help="Allow test-split result files (only after Grace's final run).")
    args = parser.parse_args(argv)
    for path in (args.a, args.b):
        if "_test_" in path.name and not args.final_run:
            raise SystemExit(f"Refusing to read test-split results without --final-run: {path.name}")
    print(report(load_records(args.a), load_records(args.b)))


if __name__ == "__main__":
    main()
