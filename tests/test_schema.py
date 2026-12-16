"""schema.py tests (T2.4): a throwaway database only."""

import sqlite3

import pytest

from querycrew.schema import db_path, schema_text


def test_schema_text_lists_tables_in_order_without_rows(tmp_path):
    path = tmp_path / "toy.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE member (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)")
    conn.execute("CREATE TABLE event (id INTEGER, member_id INTEGER REFERENCES member(id))")
    conn.execute("CREATE INDEX idx_event ON event(member_id)")
    conn.execute("INSERT INTO member (name) VALUES ('Secret Row Value')")
    conn.commit()
    conn.close()

    text = schema_text(path)
    assert text.index("CREATE TABLE member") < text.index("CREATE TABLE event")
    assert "sqlite_sequence" not in text  # internal table left out
    assert "CREATE INDEX" not in text
    assert "Secret Row Value" not in text  # no sample rows (DESIGN §5)
    assert text.count(";") == 2


def test_missing_database_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        schema_text(tmp_path / "nope.sqlite")
    assert not (tmp_path / "nope.sqlite").exists()


def test_db_path_layout(tmp_path):
    assert db_path(tmp_path, "superhero") == tmp_path / "dev_databases/superhero/superhero.sqlite"
