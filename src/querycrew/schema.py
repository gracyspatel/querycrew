"""What the LLM agents see about a database (DESIGN.md §5).

`schema_text` is the database's own `CREATE TABLE` statements, read from
`sqlite_master` through a read-only connection, unchanged and in the order the
database stores them. No sample rows. It is identical for every setup.
"""

from __future__ import annotations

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
