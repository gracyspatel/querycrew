"""Scorer: execution accuracy with BIRD's strict EX rule (EVAL.md §5).

A prediction is correct when `set(predicted_rows) == set(gold_rows)`:
row order and duplicate rows are ignored, column names are ignored (only the
values, in column order, count), values are compared exactly (no float
rounding; 1 == 1.0 as in Python), and NULL equals NULL.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from querycrew.executor import DEFAULT_TIMEOUT_S, ExecResult, execute
from querycrew.state import Attempt

GOLD_TIMEOUT_S = 30.0  # DECISIONS D10 (2026-12-15): gold SQL gets BIRD's 30 s
NEAR_MISS_DECIMALS = 4

Rows = Iterable[tuple[Any, ...]]


class GoldQueryError(Exception):
    """A gold query failed during scoring. This should never happen after T1.5,
    so the run stops instead of counting the question as wrong."""


@dataclass
class ScoreResult:
    correct: bool
    float_near_miss: bool = False  # diagnostic only: never changes `correct`
    pred_error: str | None = None  # why the prediction could not be scored, if so
    pred_row_count: int | None = None
    gold_row_count: int | None = None


def results_match(pred_rows: Rows, gold_rows: Rows) -> bool:
    """BIRD strict EX: compare the results as sets of row tuples."""
    return set(pred_rows) == set(gold_rows)


def _round_floats(rows: Rows) -> set[tuple[Any, ...]]:
    return {
        tuple(round(v, NEAR_MISS_DECIMALS) if isinstance(v, float) else v for v in row)
        for row in rows
    }


def float_near_miss(pred_rows: Rows, gold_rows: Rows) -> bool:
    """True if the results differ exactly but match once floats are rounded."""
    pred_rows, gold_rows = list(pred_rows), list(gold_rows)
    if results_match(pred_rows, gold_rows):
        return False
    return _round_floats(pred_rows) == _round_floats(gold_rows)


def pick_scored_sql(history: list[Attempt]) -> str | None:
    """The SQL that gets scored: the last attempt that ran without error (DESIGN §7)."""
    for attempt in reversed(history):
        if attempt.sql and attempt.exec_error is None and attempt.row_count is not None:
            return attempt.sql
    return None


def run_gold(gold_sql: str, db_path: str | Path, timeout_s: float = GOLD_TIMEOUT_S) -> ExecResult:
    """Run a gold query once. Raises GoldQueryError (with no SQL or SQLite error text,
    so a test-set query is never printed) if it fails."""
    gold = execute(gold_sql, db_path, timeout_s=timeout_s)
    if not gold.ok:
        raise GoldQueryError(f"Gold query failed ({gold.error_kind}) on {Path(db_path).name}.")
    return gold


def score(
    pred_sql: str | None,
    gold_sql: str,
    db_path: str | Path,
    pred_timeout_s: float = DEFAULT_TIMEOUT_S,
    gold_timeout_s: float = GOLD_TIMEOUT_S,
) -> ScoreResult:
    """Score one prediction against the gold SQL on the same database.

    A missing prediction (no attempt ran) is incorrect. A failing gold query raises
    GoldQueryError.
    """
    if pred_sql is None:
        return ScoreResult(correct=False, pred_error="No SQL executed without error.")
    gold = run_gold(gold_sql, db_path, gold_timeout_s)
    return score_against(pred_sql, gold, db_path, pred_timeout_s)


def score_against(
    pred_sql: str, gold: ExecResult, db_path: str | Path, pred_timeout_s: float = DEFAULT_TIMEOUT_S
) -> ScoreResult:
    """Score one prediction against an already-computed gold result.
    Lets the runner execute the gold query once and score several attempts against it."""
    pred = execute(pred_sql, db_path, timeout_s=pred_timeout_s)
    if not pred.ok:
        return ScoreResult(correct=False, pred_error=pred.exec_error, gold_row_count=gold.row_count)

    return ScoreResult(
        correct=results_match(pred.rows, gold.rows),
        float_near_miss=float_near_miss(pred.rows, gold.rows),
        pred_row_count=pred.row_count,
        gold_row_count=gold.row_count,
    )
