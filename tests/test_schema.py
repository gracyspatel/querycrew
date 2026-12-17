"""schema.py tests (T2.4): a throwaway database only."""

import sqlite3

import pytest

from querycrew.schema import db_path, schema_names, schema_text, similar_names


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


# --- Names for the similar-name hint (T3.5) ----------------------------------------------

TEXT = ('CREATE TABLE schools (CDSCode TEXT, School TEXT);\n'
        'CREATE TABLE frpm (CDSCode TEXT, "School Type" TEXT);')


def test_schema_names_parses_quoted_columns():
    assert schema_names(TEXT) == {"schools": ("CDSCode", "School"), "frpm": ("CDSCode", "School Type")}


@pytest.mark.parametrize(
    "error, expected",
    [
        ("no such column: School Type", ("School Type", ["frpm.School Type"])),  # wrong table
        ("no such column: T2.cdscode", ("cdscode", ["schools.CDSCode", "frpm.CDSCode"])),  # alias, case
        ("no such table: school", ("school", ["schools"])),
        ('near "FORM": syntax error', None),
        ("no such column: zzzzzz", None),
    ],
)
def test_similar_names(error, expected):
    assert similar_names(error, TEXT) == expected


def test_similar_names_best_match_first():
    missing, names = similar_names("no such column: Schol", TEXT)  # typo
    assert missing == "Schol" and names[0] == "schools.School" and len(names) <= 5


# --- Rich style (T3.6) --------------------------------------------------------------------

from querycrew.schema import rich_schema_text, schema_for  # noqa: E402


@pytest.fixture
def described_db(tmp_path):
    """A toy database with BIRD-style description files covering the messy cases."""
    folder = tmp_path / "toy"
    (folder / "database_description").mkdir(parents=True)
    path = folder / "toy.sqlite"
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE event (id INTEGER, status TEXT, "Event Name" TEXT, note TEXT)')
    conn.executemany("INSERT INTO event VALUES (?, ?, ?, NULL)",
                     [(1, "Closed", "Kickoff"), (2, "Closed", "Retreat"), (3, "Open", "Gala"),
                      (4, "Planning", "Quiz"), (5, "Closed", "A" * 60)])
    conn.execute("CREATE TABLE member (id INTEGER, name TEXT)")
    conn.commit()
    conn.close()
    # UTF-8 with a byte-order mark, a trailing space in a name, a multi-line note,
    # a description that only repeats the column name, and BIRD's boilerplate label.
    (folder / "database_description" / "Event.csv").write_bytes(
        "\ufefforiginal_column_name,column_name,column_description,data_format,value_description\n"
        "id,,id,integer,\n"
        'status ,,the status of the event,text,"Closed / Open / Planning\ncommonsense evidence: Closed means done."\n'
        "Event Name,,the name of the event,text,\n".encode("utf-8")
    )
    # Latin-1 file (not valid UTF-8).
    (folder / "database_description" / "member.csv").write_bytes(
        "original_column_name,column_name,column_description,data_format,value_description\n"
        "name,,the member's name (é),text,\n".encode("latin-1")
    )
    return path


def test_rich_keeps_create_table_and_adds_column_notes(described_db):
    text = rich_schema_text(described_db)
    assert text.startswith('CREATE TABLE event (id INTEGER, status TEXT, "Event Name" TEXT, note TEXT);')
    assert "-- Columns of event:" in text and "-- Columns of member:" in text
    status = next(line for line in text.splitlines() if line.startswith('--   "status"'))
    assert status == ('--   "status": the status of the event. Closed / Open / Planning Closed means done. '
                      "Examples: 'Closed', 'Open', 'Planning'")  # most frequent first, ties by value


def test_rich_skips_repeated_names_and_handles_edge_cases(described_db):
    lines = rich_schema_text(described_db).splitlines()
    assert '--   "id": Examples: 1, 2, 3' in lines  # description "id" only repeated the name
    assert '--   "note"' in lines  # all NULL and undescribed: just the name
    assert any("the member's name (é)" in line for line in lines)  # Latin-1 file read
    name = next(line for line in lines if line.startswith('--   "Event Name"'))
    assert "'" + "A" * 37 + "...'" in name  # long values are shortened


def test_rich_is_still_valid_sql_for_schema_names(described_db):
    names = schema_names(rich_schema_text(described_db))
    assert names == {"event": ("id", "status", "Event Name", "note"), "member": ("id", "name")}


def test_rich_without_description_files(tmp_path):
    path = tmp_path / "bare.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.execute("INSERT INTO t VALUES (7)")
    conn.commit()
    conn.close()
    assert rich_schema_text(path) == "CREATE TABLE t (x INTEGER);\n-- Columns of t:\n--   \"x\": Examples: 7"


def test_schema_for_styles(described_db):
    assert schema_for(described_db, "plain") == schema_text(described_db)
    assert schema_for(described_db, "rich") == rich_schema_text(described_db)
    with pytest.raises(ValueError):
        schema_for(described_db, "fancy")
