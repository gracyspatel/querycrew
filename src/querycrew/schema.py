"""What the LLM agents see about a database (DESIGN.md §5).

`schema_text` is the database's own `CREATE TABLE` statements, read from
`sqlite_master` through a read-only connection, unchanged and in the order the
database stores them. No sample rows. It is identical for every setup.
"""

from __future__ import annotations

import difflib
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

from querycrew.executor import connect_read_only


def db_path(data_dir: Path, db_id: str) -> Path:
    """Path of a BIRD database file: <data_dir>/dev_databases/<db_id>/<db_id>.sqlite."""
    return Path(data_dir) / "dev_databases" / db_id / f"{db_id}.sqlite"


def schema_text(path: str | Path) -> str:
    """Return the CREATE TABLE statements of every user table, separated by blank lines."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Database file not found: {path}")
    conn = connect_read_only(path)
    try:
        rows = conn.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL "
            "ORDER BY rowid"
        ).fetchall()
    finally:
        conn.close()
    return "\n\n".join(sql.strip() + ";" for (sql,) in rows)


@lru_cache(maxsize=32)
def schema_names(text: str) -> dict[str, tuple[str, ...]]:
    """Table -> column names, read from schema text (CREATE TABLE statements).

    The statements are run in a throwaway in-memory database and read back with
    PRAGMA table_info, so SQLite itself does the parsing (quoted names with spaces
    included). The real database file is never opened.
    """
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(text)
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {t: tuple(r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')) for t in tables}
    finally:
        conn.close()


_MISSING = re.compile(r"no such (column|table): (.+?)\s*$")


def similar_names(exec_error: str, text: str, n: int = 5) -> tuple[str, list[str]] | None:
    """For a 'no such column/table' error, return (missing name, close real names).

    Columns are listed as table.column. If the missing column exists under that exact
    name in some table (e.g. the query used the wrong alias), those come first.
    Returns None for any other error, or if nothing is close.
    """
    match = _MISSING.search(exec_error)
    if not match:
        return None
    kind, missing = match.group(1), match.group(2).strip().strip("`\"'[]")
    names = schema_names(text)
    if kind == "table":
        pool = {t.lower(): t for t in names}
        key = missing.lower()
    else:
        missing = missing.rsplit(".", 1)[-1]  # "T2.publisher_name" -> "publisher_name"
        pool = {f"{t}.{c}".lower(): f"{t}.{c}" for t, cols in names.items() for c in cols}
        key = missing.lower()
        exact = [full for low, full in pool.items() if low.rsplit(".", 1)[-1] == key]
        if exact:
            return missing, exact[:n]
        # Compare the missing name with the column part only.
        by_column: dict[str, list[str]] = {}
        for low, full in pool.items():
            by_column.setdefault(low.rsplit(".", 1)[-1], []).append(full)
        close = difflib.get_close_matches(key, by_column, n=n, cutoff=0.5)
        found = [full for c in close for full in by_column[c]][:n]
        return (missing, found) if found else None
    close = difflib.get_close_matches(key, pool, n=n, cutoff=0.5)
    return (missing, [pool[c] for c in close]) if close else None
