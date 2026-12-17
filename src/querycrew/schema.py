"""What the LLM agents see about a database (DESIGN.md §5).

Two styles, chosen by config (`SCHEMA_STYLE`); every setup in a run gets the same one:
- plain: the database's own `CREATE TABLE` statements, read from `sqlite_master`
  through a read-only connection, unchanged and in stored order.
- rich (T3.6): the same statements, each followed by SQL comment lines, one per
  column: BIRD's column description and value notes, plus the column's most
  frequent values. Being comments, they keep the text valid SQL, so
  `schema_names` still parses it.
"""

from __future__ import annotations

import csv
import difflib
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

from querycrew.executor import connect_read_only


def db_path(data_dir: Path, db_id: str) -> Path:
    """Path of a BIRD database file: <data_dir>/dev_databases/<db_id>/<db_id>.sqlite."""
    return Path(data_dir) / "dev_databases" / db_id / f"{db_id}.sqlite"


_TABLES_SQL = (
    "SELECT name, sql FROM sqlite_master "
    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL "
    "ORDER BY rowid"
)
EXAMPLES_PER_COLUMN = 3
MAX_EXAMPLE_CHARS = 40
MAX_NOTE_CHARS = 200


def _check_file(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Database file not found: {path}")


def schema_text(path: str | Path) -> str:
    """Return the CREATE TABLE statements of every user table, separated by blank lines."""
    path = Path(path)
    _check_file(path)
    conn = connect_read_only(path)
    try:
        rows = conn.execute(_TABLES_SQL).fetchall()
    finally:
        conn.close()
    return "\n\n".join(sql.strip() + ";" for _, sql in rows)


# --- Rich style (T3.6) -------------------------------------------------------------------


def _clean(text: str | None) -> str:
    """One line, BIRD's "commonsense evidence:" label removed."""
    text = re.sub(r"commonsense (evidence|reasoning)\s*:?", "", text or "", flags=re.IGNORECASE)
    return " ".join(text.split())


def _same_words(a: str, b: str) -> bool:
    """True if a description only repeats the column name (case, spaces, _ ignored)."""
    return re.sub(r"[\s_]", "", a.lower()) == re.sub(r"[\s_]", "", b.lower())


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def read_descriptions(folder: Path, table: str) -> dict[str, dict[str, str]]:
    """BIRD's <folder>/<table>.csv as {column name in lower case: row}; {} if there is no file.
    File names may differ in case from table names; most files are UTF-8 (some with a
    byte-order mark), a few are Latin-1."""
    files = {f.stem.lower(): f for f in folder.glob("*.csv")} if folder.is_dir() else {}
    file = files.get(table.lower())
    if file is None:
        return {}
    raw = file.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    rows = csv.DictReader(text.splitlines(keepends=True))
    return {(r.get("original_column_name") or "").strip().lower(): r for r in rows}


def _examples(conn: sqlite3.Connection, table: str, column: str) -> str:
    """The column's most frequent non-NULL values (ties broken by value, so the text is stable)."""
    rows = conn.execute(
        f'SELECT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL '
        f'GROUP BY "{column}" ORDER BY COUNT(*) DESC, "{column}" LIMIT {EXAMPLES_PER_COLUMN}'
    ).fetchall()
    return ", ".join(
        repr(_shorten(v, MAX_EXAMPLE_CHARS) if isinstance(v, str) else v) for (v,) in rows
    )


def column_note(column: str, row: dict[str, str], examples: str) -> str:
    """One comment line, e.g. `--   "status": the status of the event. Examples: 'Open', 'Closed'`."""
    parts = []
    description = _clean(row.get("column_description"))
    if description and not _same_words(description, column):
        parts.append(description.rstrip("."))
    values = _clean(row.get("value_description"))
    if values:
        parts.append(_shorten(values, MAX_NOTE_CHARS).rstrip("."))
    if examples:
        parts.append(f"Examples: {examples}")
    return f'--   "{column}"' + (": " + ". ".join(parts) if parts else "")


@lru_cache(maxsize=16)
def _rich_schema_text(path: Path) -> str:
    folder = path.parent / "database_description"
    conn = connect_read_only(path)
    try:
        blocks = []
        for table, sql in conn.execute(_TABLES_SQL).fetchall():
            notes = read_descriptions(folder, table)
            columns = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
            lines = [sql.strip() + ";", f"-- Columns of {table}:"]
            lines += [
                column_note(c, notes.get(c.lower(), {}), _examples(conn, table, c)) for c in columns
            ]
            blocks.append("\n".join(lines))
    finally:
        conn.close()
    return "\n\n".join(blocks)


def rich_schema_text(path: str | Path) -> str:
    """CREATE TABLE statements plus one comment line per column (description, value notes,
    most frequent values). Cached per database file: it is the same for every question."""
    path = Path(path).resolve()
    _check_file(path)
    return _rich_schema_text(path)


def schema_for(path: str | Path, style: str) -> str:
    """The schema text in the configured style ("plain" or "rich")."""
    if style == "plain":
        return schema_text(path)
    if style == "rich":
        return rich_schema_text(path)
    raise ValueError(f"Unknown schema style {style!r}; use 'plain' or 'rich'.")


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
