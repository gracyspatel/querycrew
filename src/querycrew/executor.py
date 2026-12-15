"""Executor: runs one SQL query against a BIRD SQLite database, read-only (DESIGN.md §4).

Plain code, no AI. It never raises on a bad query: every failure comes back as
data in `ExecResult.exec_error`, so the graph never crashes.

Safety is layered (defense in depth); any one layer alone would stop a write:
  1. Only a single SELECT / WITH statement is accepted (checked before running).
  2. The file is opened read-only (SQLite URI `mode=ro`).
  3. `PRAGMA query_only = ON` makes the connection refuse writes as well.
Python's sqlite3 also refuses to run more than one statement per `execute` call.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

# Defaults from DESIGN.md §8. Callers (config, T2.1) can pass other values.
DEFAULT_TIMEOUT_S = 10.0
DEFAULT_PREVIEW_ROWS = 20
MAX_CELL_CHARS = 100  # long text cells are cut in the preview only (never in `rows`)
_PROGRESS_STEPS = 1_000  # SQLite VM steps between timeout checks

ErrorKind = Literal["rejected", "timeout", "sql_error", "missing_db"]

# Leading whitespace and SQL comments (`-- ...` and `/* ... */`), so that
# "-- note\nSELECT ..." is still recognised as a SELECT.
_LEADING_COMMENTS = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/)*", re.DOTALL)


@dataclass
class ExecResult:
    """Outcome of running one query. On error, `exec_error` is set and `rows` is empty."""

    columns: list[str] = field(default_factory=list)
    rows: list[tuple[Any, ...]] = field(default_factory=list)  # full result, used by the scorer
    row_count: int = 0
    preview: str = ""  # first rows as text, the only part LLM agents see
    truncated: bool = False  # True if the preview shows fewer rows than `rows`
    exec_error: str | None = None
    error_kind: ErrorKind | None = None
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.exec_error is None


def check_select_only(sql: str) -> str | None:
    """Return an error message if `sql` is not a SELECT/WITH query, else None."""
    body = _LEADING_COMMENTS.sub("", sql)
    first_word = body.split(None, 1)[0].upper() if body.strip() else ""
    if first_word not in ("SELECT", "WITH"):
        return f"Only SELECT or WITH queries are allowed; got {first_word or 'an empty query'!r}."
    return None


def format_preview(columns: list[str], rows: list[tuple[Any, ...]], max_rows: int) -> str:
    """Format the first `max_rows` rows as a small pipe-separated table for an LLM prompt."""

    def cell(value: Any) -> str:
        text = "NULL" if value is None else str(value)
        return text if len(text) <= MAX_CELL_CHARS else text[: MAX_CELL_CHARS - 3] + "..."

    lines = [" | ".join(columns)]
    lines += [" | ".join(cell(v) for v in row) for row in rows[:max_rows]]
    if len(rows) > max_rows:
        lines.append(f"... (showing {max_rows} of {len(rows)} rows)")
    elif not rows:
        lines.append("(0 rows)")
    return "\n".join(lines)


def _connect_read_only(db_path: Path) -> sqlite3.Connection:
    """Open an existing SQLite file read-only (raises sqlite3.Error on failure)."""
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def execute(
    sql: str,
    db_path: str | Path,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    preview_rows: int = DEFAULT_PREVIEW_ROWS,
) -> ExecResult:
    """Run `sql` read-only on the database at `db_path`. Never raises for query problems."""
    start = time.perf_counter()

    def failed(kind: ErrorKind, message: str) -> ExecResult:
        return ExecResult(exec_error=message, error_kind=kind, elapsed_s=time.perf_counter() - start)

    rejection = check_select_only(sql)
    if rejection:
        return failed("rejected", rejection)

    db_path = Path(db_path)
    if not db_path.is_file():
        return failed("missing_db", f"Database file not found: {db_path}")

    deadline = start + timeout_s
    timed_out = False

    def past_deadline() -> int:
        # Called by SQLite every _PROGRESS_STEPS steps; a non-zero return aborts the query.
        nonlocal timed_out
        timed_out = time.perf_counter() > deadline
        return int(timed_out)

    conn = None
    try:
        conn = _connect_read_only(db_path)
        conn.set_progress_handler(past_deadline, _PROGRESS_STEPS)
        cursor = conn.execute(sql)
        rows = cursor.fetchall()  # rows are produced (and timed) here, not only in execute()
        columns = [d[0] for d in cursor.description or []]
    except sqlite3.Error as e:  # covers OperationalError, ProgrammingError, ...
        if timed_out:
            return failed("timeout", f"Query timed out after {timeout_s:g} s.")
        return failed("sql_error", f"{type(e).__name__}: {e}")
    finally:
        if conn is not None:
            conn.close()

    return ExecResult(
        columns=columns,
        rows=rows,
        row_count=len(rows),
        preview=format_preview(columns, rows, preview_rows),
        truncated=len(rows) > preview_rows,
        elapsed_s=time.perf_counter() - start,
    )
