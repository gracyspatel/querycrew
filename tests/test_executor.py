"""Executor tests (T2.2). They use a tiny throwaway database, never the BIRD files."""

import sqlite3

import pytest

from querycrew.executor import check_select_only, execute, format_preview


@pytest.fixture
def db(tmp_path):
    """A small database with one table of 3 rows."""
    path = tmp_path / "toy.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE member (id INTEGER, name TEXT, spent REAL)")
    conn.executemany(
        "INSERT INTO member VALUES (?, ?, ?)", [(1, "Ana", 10.5), (2, "Ben", None), (3, "Cy", 70.0)]
    )
    conn.commit()
    conn.close()
    return path


def count_rows(path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT COUNT(*) FROM member").fetchone()[0]
    finally:
        conn.close()


# --- Normal queries -----------------------------------------------------------------


def test_select_returns_rows_and_columns(db):
    result = execute("SELECT id, name FROM member ORDER BY id", db)
    assert result.ok
    assert result.columns == ["id", "name"]
    assert result.rows == [(1, "Ana"), (2, "Ben"), (3, "Cy")]
    assert result.row_count == 3
    assert not result.truncated


def test_with_query_and_leading_comment_allowed(db):
    sql = "-- members who spent\n/* block */ WITH s AS (SELECT * FROM member) SELECT COUNT(*) FROM s;"
    result = execute(sql, db)
    assert result.ok and result.rows == [(3,)]


def test_null_kept_in_rows_and_shown_as_null_in_preview(db):
    result = execute("SELECT spent FROM member WHERE id = 2", db)
    assert result.rows == [(None,)]
    assert "NULL" in result.preview


def test_empty_result_is_ok(db):
    result = execute("SELECT * FROM member WHERE id = 99", db)
    assert result.ok and result.rows == [] and "(0 rows)" in result.preview


# --- Writes are blocked ---------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM member",
        "UPDATE member SET name = 'x'",
        "DROP TABLE member",
        "INSERT INTO member VALUES (4, 'D', 1.0)",
        "PRAGMA writable_schema = ON",
        "ATTACH DATABASE 'other.db' AS o",
        "  -- sneaky\n DELETE FROM member",
    ],
)
def test_non_select_rejected_before_running(db, sql):
    result = execute(sql, db)
    assert result.error_kind == "rejected"
    assert count_rows(db) == 3


def test_write_hidden_after_select_is_blocked(db):
    # Passes the keyword check, but sqlite3 refuses a second statement.
    result = execute("SELECT 1; DELETE FROM member", db)
    assert result.error_kind == "sql_error"
    assert count_rows(db) == 3


def test_write_inside_with_blocked_by_read_only_connection(db):
    # Starts with WITH, so it passes the keyword check; the read-only layers must stop it.
    result = execute("WITH x AS (SELECT 1) DELETE FROM member", db)
    assert result.error_kind == "sql_error"
    assert "readonly" in result.exec_error.lower() or "read-only" in result.exec_error.lower()
    assert count_rows(db) == 3


# --- Errors are returned as data -------------------------------------------------------


def test_bad_query_returns_error_without_raising(db):
    result = execute("SELECT no_such_column FROM member", db)
    assert not result.ok
    assert result.error_kind == "sql_error"
    assert "no_such_column" in result.exec_error
    assert result.rows == []


def test_missing_database_returns_error(tmp_path):
    result = execute("SELECT 1", tmp_path / "nope.sqlite")
    assert result.error_kind == "missing_db"
    assert not (tmp_path / "nope.sqlite").exists()  # read-only open must not create a file


def test_empty_query_rejected(db):
    assert execute("   ", db).error_kind == "rejected"


# --- Timeout -----------------------------------------------------------------------------


def test_timeout_stops_long_query(db):
    endless = "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT COUNT(*) FROM c"
    result = execute(endless, db, timeout_s=0.2)
    assert result.error_kind == "timeout"
    assert result.elapsed_s < 2


# --- Preview -----------------------------------------------------------------------------


def test_preview_truncates_rows_but_rows_stay_full(db):
    result = execute("SELECT id FROM member", db, preview_rows=2)
    assert result.row_count == 3 and len(result.rows) == 3
    assert result.truncated
    assert "showing 2 of 3 rows" in result.preview


def test_preview_cuts_long_cells():
    preview = format_preview(["t"], [("x" * 500,)], max_rows=20)
    assert len(preview.splitlines()[1]) == 100


def test_check_select_only_accepts_lowercase():
    assert check_select_only("select 1") is None
    assert check_select_only("with a as (select 1) select * from a") is None
