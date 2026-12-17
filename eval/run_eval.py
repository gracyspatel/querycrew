"""Run one setup on one split and score it (task T2.5, EVAL.md §4-6).

    .venv/bin/python eval/run_eval.py --setup A --split practice
    .venv/bin/python eval/run_eval.py --setup A --split practice --limit 5
    .venv/bin/python eval/run_eval.py --setup B --split practice --ids 9,10,16,24

Writes, under eval/results/:
  <setup>_<split>_<timestamp>.jsonl          one record per question (EVAL §5), appended as it goes
  <setup>_<split>_<timestamp>_summary.json   EX overall and by database, cost, latency
  traces/<run_id>.json                       every node's update, in order (gitignored)

The TEST split is protected (CLAUDE.md rule 3): it runs only with --final-run, and
then prints the summary only, never per-question content.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from pydantic import BaseModel  # noqa: E402

from querycrew.agents.explainer import unsupported_numbers  # noqa: E402
from querycrew.config import Config, load_config  # noqa: E402
from querycrew.executor import ExecResult  # noqa: E402
from querycrew.llm import make_llm  # noqa: E402
from querycrew.schema import db_path  # noqa: E402
from querycrew.scorer import pick_scored_sql, run_gold, score_against  # noqa: E402
from querycrew.setups import SETUPS, build_graph, run_question  # noqa: E402
from querycrew.state import QueryState  # noqa: E402

SPLITS_DIR = REPO_ROOT / "data/splits"
GOLD_CHECK = REPO_ROOT / "data/gold_check.json"
RESULTS_DIR = REPO_ROOT / "eval/results"


# --- Inputs -----------------------------------------------------------------------------


def check_split_allowed(split: str, final_run: bool) -> None:
    """The test set runs only when Grace explicitly asks for the final run."""
    if split == "test" and not final_run:
        raise SystemExit(
            "Refusing to run on the TEST split. It is used once, for the final run only "
            "(CLAUDE.md rule 3). If Grace said 'final run', add --final-run."
        )


def excluded_ids(path: Path = GOLD_CHECK) -> set[int]:
    """Question IDs whose gold SQL failed the T1.5 check."""
    data = json.loads(path.read_text())
    return {q["question_id"] for q in data["questions"] if q["status"] != "ok"}


def parse_ids(text: str | None) -> list[int] | None:
    """'9,10, 16' -> [9, 10, 16]."""
    if not text:
        return None
    try:
        return [int(part) for part in text.split(",") if part.strip()]
    except ValueError:
        raise SystemExit(f"--ids must be comma-separated question IDs, got {text!r}") from None


def load_questions(split: str, limit: int | None, ids: list[int] | None = None) -> list[dict[str, Any]]:
    questions = json.loads((SPLITS_DIR / f"{split}.json").read_text())
    skip = excluded_ids()
    questions = [q for q in questions if q["question_id"] not in skip]
    if ids is not None:
        by_id = {q["question_id"]: q for q in questions}
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise SystemExit(f"Question IDs not in the {split} split (or excluded): {missing}")
        questions = [by_id[i] for i in ids]
    return questions[:limit] if limit else questions


def check_attempt_limit(final: QueryState) -> None:
    """Safety net on top of the routing tests: a run must never exceed its attempt limit
    (DECISIONS D11). If it did, the results would be wrong, so stop the whole run."""
    if final.get("attempt", 0) > final["max_attempts"]:
        raise RuntimeError(
            f"{final['run_id']}: {final['attempt']} attempts > limit {final['max_attempts']}. "
            "The graph wiring is broken; results are not valid."
        )


# --- One record per question ------------------------------------------------------------


def answer_check(question: dict[str, Any], final: QueryState) -> list[str] | None:
    """Numbers in the Explainer's answer that match nothing in the result, question or
    assumptions (diagnostic only). None when there is no LLM-written answer to check."""
    result = final.get("exec_result")
    if not final.get("final_answer") or final.get("explainer_error") or result is None or not result.ok:
        return None
    sources = [result.preview, question["question"], *(final.get("assumptions") or [])]
    return unsupported_numbers(final["final_answer"], sources)


def build_record(
    question: dict[str, Any], split: str, final: QueryState, latency_s: float, cfg: Config
) -> dict[str, Any]:
    """Score every executed attempt against the gold result (run once) and build the record."""
    check_attempt_limit(final)
    path = db_path(cfg.data_dir, question["db_id"])
    history = final.get("history") or []
    gold = run_gold(question["SQL"], path, cfg.gold_timeout_s)

    scores = [
        score_against(a.sql, gold, path, cfg.exec_timeout_s) if a.sql and a.row_count is not None else None
        for a in history
    ]
    # The scored attempt is the last one that executed (DESIGN §7) = the last one with a score.
    final_sql = pick_scored_sql(history)
    scored = next((s for s in reversed(scores) if s is not None), None)
    calls = final.get("llm_calls") or []

    return {
        "question_id": question["question_id"],
        "db_id": question["db_id"],
        "difficulty": question["difficulty"],
        "setup": final["setup"],
        "split": split,
        "run_id": final["run_id"],
        "provider": calls[0].provider if calls else None,
        "model": calls[0].model if calls else None,
        "correct": bool(scored and scored.correct),
        "status": final.get("status"),
        "attempts": final.get("attempt", 0),
        "final_sql": final_sql,
        "exec_error": final.get("exec_error"),
        "error": final.get("error"),
        "stop_reason": final.get("stop_reason"),
        # Setup C only (T4.2): Explainer problems and the faithfulness diagnostic (EVAL §6.5).
        "explainer_error": final.get("explainer_error"),
        "answer_unsupported_numbers": answer_check(question, final),
        "float_near_miss": bool(scored and scored.float_near_miss),
        "reviewer_verdicts": [a.verdict for a in history if a.verdict],
        # Lined up with attempt_sqls / attempt_correct; None = the Reviewer did not see it (EVAL §6.4).
        "attempt_verdicts": [a.verdict for a in history],
        "attempt_sqls": [a.sql for a in history],
        "attempt_correct": [s.correct if s else None for s in scores],  # None = did not execute
        "n_llm_calls": len(calls),
        "input_tokens": sum(c.input_tokens for c in calls),
        "max_call_input_tokens": max((c.input_tokens for c in calls), default=0),  # context check
        "schema_style": cfg.schema_style,
        "reviewer_sees_plan": cfg.reviewer_sees_plan,
        "output_tokens": sum(c.output_tokens for c in calls),
        "cost_usd": sum(c.cost_usd for c in calls),
        "latency_s": round(latency_s, 3),
    }


# --- Summary ----------------------------------------------------------------------------


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    """EVAL §6.1-6.2 for one setup on one split."""
    n = len(records)
    if n == 0:
        return {"n": 0}

    def mean(key: str) -> float:
        return sum(r[key] for r in records) / n

    by_db: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_db[r["db_id"]].append(r)
    latencies = [r["latency_s"] for r in records]
    correct = sum(r["correct"] for r in records)
    return {
        "n": n,
        "correct": correct,
        "ex": correct / n,
        "ex_by_db": {
            db: {"n": len(rs), "correct": sum(r["correct"] for r in rs),
                 "ex": sum(r["correct"] for r in rs) / len(rs)}
            for db, rs in sorted(by_db.items())
        },
        "status": dict(Counter(r["status"] for r in records)),
        "float_near_misses": sum(r["float_near_miss"] for r in records),
        "calls_per_q": mean("n_llm_calls"),
        "input_tokens_per_q": mean("input_tokens"),
        "output_tokens_per_q": mean("output_tokens"),
        "cost_per_q_usd": mean("cost_usd"),
        "total_cost_usd": sum(r["cost_usd"] for r in records),
        "latency_mean_s": statistics.mean(latencies),
        "latency_median_s": statistics.median(latencies),
        # Setup C only (EVAL §6.5 diagnostics); .get() so older records still summarize.
        "answers_checked": sum(r.get("answer_unsupported_numbers") is not None for r in records),
        "answers_with_unsupported_numbers": sum(bool(r.get("answer_unsupported_numbers")) for r in records),
        "explainer_errors": sum(bool(r.get("explainer_error")) for r in records),
    }


# --- Traces -----------------------------------------------------------------------------


def to_jsonable(value: Any, max_rows: int) -> Any:
    """Make a state / node update JSON-safe. Result rows are capped at `max_rows`
    (plus the full row_count) so traces stay small; the scorer never reads traces."""
    if isinstance(value, BaseModel):
        return value.model_dump()
    if isinstance(value, ExecResult):
        data = dataclasses.asdict(value)
        data["rows"] = [list(r) for r in value.rows[:max_rows]]
        data["rows_in_trace"] = len(data["rows"])
        return to_jsonable(data, max_rows)
    if isinstance(value, dict):
        return {str(k): to_jsonable(v, max_rows) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v, max_rows) for v in value]
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return value


def write_trace(path: Path, final: QueryState, steps: list[dict], max_rows: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    trace = {"steps": to_jsonable(steps, max_rows), "final_state": to_jsonable(dict(final), max_rows)}
    path.write_text(json.dumps(trace, indent=2, default=str) + "\n")


# --- Main -------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run one QueryCrew setup on one split.")
    parser.add_argument("--setup", choices=SETUPS, required=True)
    parser.add_argument("--split", choices=("practice", "test"), required=True)
    parser.add_argument("--limit", type=int, default=None, help="only the first N questions")
    parser.add_argument("--ids", default=None, help="only these question IDs, e.g. 9,10,16")
    parser.add_argument("--final-run", action="store_true", help="required for --split test")
    args = parser.parse_args(argv)
    check_split_allowed(args.split, args.final_run)
    quiet = args.split == "test"  # never print per-question test content

    cfg = load_config()
    llm = make_llm(cfg)
    graph = build_graph(args.setup, llm, cfg)
    questions = load_questions(args.split, args.limit, parse_ids(args.ids))

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    results_path = RESULTS_DIR / f"{args.setup}_{args.split}_{stamp}.jsonl"
    print(f"Setup {args.setup} on {args.split} ({len(questions)} questions), "
          f"LLM {llm.provider}/{llm.model} -> {results_path.relative_to(REPO_ROOT)}")

    records = []
    for i, q in enumerate(questions, 1):
        start = time.perf_counter()
        final, steps = run_question(q, args.setup, llm, cfg, graph=graph)
        record = build_record(q, args.split, final, time.perf_counter() - start, cfg)
        records.append(record)
        with results_path.open("a") as f:  # appended per question: a crash loses nothing done
            f.write(json.dumps(record) + "\n")
        write_trace(RESULTS_DIR / "traces" / f"{final['run_id']}.json", final, steps, cfg.preview_rows)
        if not quiet:
            print(f"  [{i}/{len(questions)}] q{q['question_id']:<4} {q['db_id']:<19} "
                  f"{'correct' if record['correct'] else 'wrong  '}  {record['status']:<8} "
                  f"{record['latency_s']:.1f}s")

    summary = summarize(records)
    summary.update(setup=args.setup, split=args.split, provider=llm.provider, model=llm.model,
                   schema_style=cfg.schema_style, reviewer_sees_plan=cfg.reviewer_sees_plan,
                   max_output_tokens=cfg.max_output_tokens, results_file=results_path.name,
                   max_call_input_tokens=max((r["max_call_input_tokens"] for r in records), default=0))
    summary_path = results_path.with_name(results_path.stem + "_summary.json")
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")

    print(f"\nEX: {summary['correct']}/{summary['n']} = {summary['ex']:.1%}")
    for db, s in summary["ex_by_db"].items():
        print(f"  {db:<19} {s['correct']}/{s['n']} = {s['ex']:.1%}")
    print(f"Status: {summary['status']}  float near-misses: {summary['float_near_misses']}")
    print(f"Per question: {summary['calls_per_q']:.2f} calls, "
          f"{summary['input_tokens_per_q']:.0f} in / {summary['output_tokens_per_q']:.0f} out tokens, "
          f"${summary['cost_per_q_usd']:.6f}; latency mean {summary['latency_mean_s']:.1f}s, "
          f"median {summary['latency_median_s']:.1f}s")
    if summary["answers_checked"] or summary["explainer_errors"]:
        print(f"Explainer: {summary['answers_with_unsupported_numbers']}/{summary['answers_checked']} answers "
              f"with unsupported numbers, {summary['explainer_errors']} explainer errors")
    print(f"Schema: {cfg.schema_style}; largest single prompt: {summary['max_call_input_tokens']} tokens "
          f"(num_ctx {cfg.ollama_num_ctx})")
    print(f"Total cost: ${summary['total_cost_usd']:.6f}  Summary: {summary_path.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
