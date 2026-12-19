"""run_eval.py tests (T2.5): test-set guard, records, summary, traces. No real data or LLM."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
from run_eval import build_record, check_split_allowed, summarize  # noqa: E402

from querycrew.config import Config  # noqa: E402
from querycrew.executor import ExecResult  # noqa: E402
from querycrew.state import Attempt, CallLog  # noqa: E402
from querycrew.trace import to_jsonable  # noqa: E402

QUESTION = {"question_id": 7, "db_id": "toy", "question": "How many members?",
            "evidence": "", "SQL": "SELECT COUNT(*) FROM member", "difficulty": "simple"}


@pytest.fixture
def cfg(tmp_path):
    path = tmp_path / "dev_databases/toy/toy.sqlite"
    path.parent.mkdir(parents=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE member (id INTEGER)")
    conn.executemany("INSERT INTO member VALUES (?)", [(1,), (2,)])
    conn.commit()
    conn.close()
    return Config(data_dir=tmp_path)


def call(cost=0.001):
    return CallLog(role="sql_writer", provider="fake", model="fake", input_tokens=100,
                   output_tokens=10, cost_usd=cost, latency_s=0.1)


def final_state(history, status="answered", calls=1):
    return {"setup": "B", "run_id": "B-7-x", "status": status, "attempt": len(history), "max_attempts": 3,
            "history": history, "llm_calls": [call() for _ in range(calls)], "exec_error": None}


# --- Test-set guard ---------------------------------------------------------------------


def test_test_split_refused_without_final_run():
    with pytest.raises(SystemExit, match="TEST split"):
        check_split_allowed("test", final_run=False)


def test_practice_and_explicit_final_run_allowed():
    check_split_allowed("practice", final_run=False)
    check_split_allowed("test", final_run=True)


# --- Records ----------------------------------------------------------------------------


def test_record_scores_every_executed_attempt(cfg):
    history = [
        Attempt(attempt=1, sql="SELECT COUNT(*) FROM member", row_count=1, verdict="reject", feedback="x"),
        Attempt(attempt=2, sql="SELECT nope", exec_error="no such column"),
        Attempt(attempt=3, sql="SELECT 5", row_count=1, verdict="approve"),
    ]
    record = build_record(QUESTION, "practice", final_state(history, calls=3), 1.234, cfg)
    assert record["attempt_correct"] == [True, None, False]  # rescue/break data (EVAL §6.3)
    assert record["final_sql"] == "SELECT 5" and record["correct"] is False
    assert record["reviewer_verdicts"] == ["reject", "approve"]
    assert record["attempt_verdicts"] == ["reject", None, "approve"]  # one per attempt, for the 2x2
    assert record["n_llm_calls"] == 3 and record["input_tokens"] == 300
    assert record["max_call_input_tokens"] == 100 and record["schema_style"] == cfg.schema_style
    assert record["cost_usd"] == pytest.approx(0.003) and record["latency_s"] == 1.234
    assert "question" not in record  # records never hold question text


def test_record_nothing_executed_is_incorrect(cfg):
    history = [Attempt(attempt=1, sql="SELECT nope", exec_error="no such column")]
    record = build_record(QUESTION, "practice", final_state(history, status="gave_up"), 0.5, cfg)
    assert record["correct"] is False and record["final_sql"] is None
    assert record["attempt_correct"] == [None]


# --- Summary ----------------------------------------------------------------------------


def rec(db, correct, latency, near=False, status="answered"):
    return {"db_id": db, "correct": correct, "latency_s": latency, "float_near_miss": near,
            "status": status, "n_llm_calls": 1, "input_tokens": 100, "output_tokens": 10,
            "cost_usd": 0.001}


def test_summary_overall_and_by_database():
    s = summarize([rec("a", True, 1.0), rec("a", False, 3.0, near=True), rec("b", True, 2.0, status="gave_up")])
    assert (s["n"], s["correct"]) == (3, 2) and s["ex"] == pytest.approx(2 / 3)
    assert s["ex_by_db"]["a"] == {"n": 2, "correct": 1, "ex": 0.5}
    assert s["float_near_misses"] == 1 and s["status"] == {"answered": 2, "gave_up": 1}
    assert s["latency_median_s"] == 2.0 and s["total_cost_usd"] == pytest.approx(0.003)


def test_summary_empty():
    assert summarize([]) == {"n": 0}


# --- Traces -----------------------------------------------------------------------------


def test_trace_caps_rows_and_is_json():
    result = ExecResult(columns=["n"], rows=[(i,) for i in range(50)], row_count=50)
    data = to_jsonable({"exec_result": result, "history": [Attempt(attempt=1, sql="S")]}, max_rows=20)
    assert len(data["exec_result"]["rows"]) == 20 and data["exec_result"]["row_count"] == 50
    json.dumps(data)  # must not raise


# --- T3.3: --ids and the attempt-limit safety net ---------------------------------------


from run_eval import check_attempt_limit, parse_ids  # noqa: E402


def test_parse_ids():
    assert parse_ids("9, 10,16") == [9, 10, 16] and parse_ids(None) is None
    with pytest.raises(SystemExit):
        parse_ids("9,x")


def test_attempt_limit_safety_net():
    check_attempt_limit({"run_id": "B-1", "attempt": 3, "max_attempts": 3})
    with pytest.raises(RuntimeError, match="4 attempts > limit 3"):
        check_attempt_limit({"run_id": "B-1", "attempt": 4, "max_attempts": 3})


# --- Explainer diagnostics in records (T4.2) -----------------------------------------------

from querycrew.executor import format_preview  # noqa: E402


def test_record_checks_numbers_in_the_explainer_answer(cfg):
    history = [Attempt(attempt=1, sql="SELECT COUNT(*) FROM member", row_count=1, verdict="approve")]
    final = final_state(history)
    final.update(final_answer="There are 2 members, about 7 of them active.", assumptions=[],
                 exec_result=ExecResult(columns=["n"], rows=[(2,)], row_count=1,
                                        preview=format_preview(["n"], [(2,)], 20)))
    record = build_record(QUESTION, "practice", final, 1.0, cfg)
    assert record["answer_unsupported_numbers"] == ["7"] and record["explainer_error"] is None


def test_record_has_no_answer_check_without_an_answer(cfg):
    history = [Attempt(attempt=1, sql="SELECT COUNT(*) FROM member", row_count=1)]
    record = build_record(QUESTION, "practice", final_state(history), 1.0, cfg)
    assert record["answer_unsupported_numbers"] is None  # Setups A and B have no final_answer


def test_summary_counts_explainer_diagnostics():
    records = [dict(rec("x", True, 1.0), answer_unsupported_numbers=[], explainer_error=None),
               dict(rec("x", False, 1.0), answer_unsupported_numbers=["7"], explainer_error=None),
               dict(rec("x", False, 1.0), answer_unsupported_numbers=None, explainer_error="Explainer: down"),
               rec("x", False, 1.0)]  # an older record without the fields
    summary = summarize(records)
    assert (summary["answers_checked"], summary["answers_with_unsupported_numbers"],
            summary["explainer_errors"]) == (2, 1, 1)
