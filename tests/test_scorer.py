"""Scorer tests (T2.3). Synthetic rows and a throwaway database only."""

import sqlite3

import pytest

from querycrew.scorer import (
    GoldQueryError,
    float_near_miss,
    pick_scored_sql,
    results_match,
    score,
)
from querycrew.state import Attempt

# --- results_match: BIRD strict EX ---------------------------------------------------


def test_row_order_ignored():
    assert results_match([(1,), (2,)], [(2,), (1,)])


def test_duplicate_rows_ignored():
    assert results_match([(1,), (1,), (2,)], [(1,), (2,)])


def test_column_names_ignored_because_only_values_are_compared():
    # The scorer receives rows only; "SELECT n AS total" and "SELECT n" give equal rows.
    assert results_match([("Ana", 3)], [("Ana", 3)])


def test_column_order_matters():
    assert not results_match([("Ana", 3)], [(3, "Ana")])


def test_floats_compared_exactly():
    assert not results_match([(0.3333,)], [(0.33333333,)])


def test_int_equals_float_as_in_python():
    assert results_match([(1,)], [(1.0,)])


def test_null_equals_null():
    assert results_match([(None, 2)], [(None, 2)])


def test_text_number_not_equal_to_integer():
    assert not results_match([("1",)], [(1,)])


def test_empty_equals_empty_but_not_nonempty():
    assert results_match([], [])
    assert not results_match([], [(1,)])


def test_extra_or_missing_row_is_wrong():
    assert not results_match([(1,), (2,), (3,)], [(1,), (2,)])


# --- float_near_miss: diagnostic only --------------------------------------------------


def test_near_miss_flagged_when_only_rounding_differs():
    assert float_near_miss([(0.33333333,)], [(0.3333,)])


def test_near_miss_false_for_exact_match():
    assert not float_near_miss([(0.5,)], [(0.5,)])


def test_near_miss_false_for_real_difference():
    assert not float_near_miss([(0.34,)], [(0.3333,)])


# --- pick_scored_sql ----------------------------------------------------------------------


def test_picks_last_attempt_that_ran():
    history = [
        Attempt(attempt=1, sql="SELECT 1", row_count=1, verdict="reject"),
        Attempt(attempt=2, sql="SELECT 2", row_count=1, verdict="reject"),
        Attempt(attempt=3, sql="SELECT bad", exec_error="no such column"),
    ]
    assert pick_scored_sql(history) == "SELECT 2"


def test_none_when_no_attempt_ran():
    history = [Attempt(attempt=1, sql="SELECT bad", exec_error="syntax error")]
    assert pick_scored_sql(history) is None
    assert pick_scored_sql([]) is None


def test_approval_not_required_for_scoring():
    history = [Attempt(attempt=1, sql="SELECT 1", row_count=1, verdict="reject")]
    assert pick_scored_sql(history) == "SELECT 1"


# --- score(): end to end on a tiny database ---------------------------------------------


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "toy.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (name TEXT, spent REAL)")
    conn.executemany("INSERT INTO t VALUES (?, ?)", [("Ana", 10.0), ("Ben", 20.0), ("Cy", 30.0)])
    conn.commit()
    conn.close()
    return path


def test_score_correct_despite_order_and_alias(db):
    result = score(
        "SELECT name AS who FROM t WHERE spent > 15 ORDER BY name DESC",
        "SELECT name FROM t WHERE spent > 15",
        db,
    )
    assert result.correct and result.pred_row_count == 2


def test_score_wrong_result(db):
    assert not score("SELECT name FROM t", "SELECT name FROM t WHERE spent > 15", db).correct


def test_score_near_miss_is_flagged_but_still_wrong(db):
    result = score("SELECT AVG(spent) / 3.0 FROM t", "SELECT ROUND(AVG(spent) / 3.0, 4) FROM t", db)
    assert not result.correct
    assert result.float_near_miss


def test_score_prediction_error_is_incorrect(db):
    result = score("SELECT nope FROM t", "SELECT name FROM t", db)
    assert not result.correct and "nope" in result.pred_error


def test_score_missing_prediction_is_incorrect(db):
    result = score(None, "SELECT name FROM t", db)
    assert not result.correct and result.pred_error


def test_score_raises_when_gold_fails_without_leaking_sql(db):
    with pytest.raises(GoldQueryError) as info:
        score("SELECT name FROM t", "SELECT secret_column FROM t", db)
    assert "secret_column" not in str(info.value)
