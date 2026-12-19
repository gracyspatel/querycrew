"""Gradio demo tests (T7.1): display functions and full runs through the handler.

FakeLLM + a throwaway database: no real model calls, no browser.
"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from gradio_app import (  # noqa: E402
    InputError,
    _unique,
    answer_markdown,
    build_app,
    make_handler,
    make_question,
    progress_markdown,
    shorten,
    step_line,
)

from querycrew.config import Config  # noqa: E402
from querycrew.llm import FakeLLM, LLMError  # noqa: E402
from querycrew.state import Attempt  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    """Config whose data_dir holds a 'student_club' toy database (a name the app accepts)."""
    path = tmp_path / "dev_databases/student_club/student_club.sqlite"
    path.parent.mkdir(parents=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE member (id INTEGER, name TEXT)")
    conn.executemany("INSERT INTO member VALUES (?, ?)", [(1, "Ana"), (2, "Ben")])
    conn.commit()
    conn.close()
    return Config(data_dir=tmp_path, llm_provider="fake")


def sql(text):
    return json.dumps({"sql": text})


def approve():
    return json.dumps({"checks": [{"requirement": "Count members", "evidence": "COUNT(*)", "met": True}]})


def reject(feedback="Return one number, not a list."):
    return json.dumps({"checks": [{"requirement": "One number", "evidence": feedback, "met": False}]})


def plan():
    return json.dumps({"interpretation": "Count every member.", "tables": ["member"],
                       "steps": ["count rows of member"], "assumptions": ["One row per member."]})


def explain(text="The club has 2 members."):
    return json.dumps({"answer": text})


def by_role(writer=(), reviewer=(), planner=(), explainer=()):
    scripts = {"sql_writer": list(writer), "reviewer": list(reviewer),
               "planner": list(planner), "explainer": list(explainer)}

    def answer(role, system, prompt):
        if not scripts[role]:
            raise AssertionError(f"unexpected extra {role} call")
        return scripts[role].pop(0)

    return FakeLLM(answer)


def run_all(llm, cfg, tmp_path, question="How many members?", setup="C", hint=""):
    """Run the handler to the end; return (all page updates, traces folder)."""
    traces = tmp_path / "traces"
    updates = list(make_handler(llm, cfg, traces)(question, "student_club", hint, setup))
    return updates, traces


# --- Pure functions -------------------------------------------------------------------------


def test_make_question_builds_a_record():
    record = make_question("  How many members? ", "superhero", " a hint ")
    assert record == {"question_id": "demo", "db_id": "superhero",
                      "question": "How many members?", "evidence": "a hint"}


@pytest.mark.parametrize("question, db", [("", "superhero"), ("   ", "superhero"), ("Q?", "toy")])
def test_make_question_rejects_bad_input(question, db):
    with pytest.raises(InputError):
        make_question(question, db, "")


def test_shorten_and_unique():
    assert shorten("a\n  b") == "a b"
    assert shorten("x" * 200, 10) == "x" * 9 + "…"
    assert _unique(["id", "name", "id"]) == ["id", "name", "id (2)"]


def test_step_lines():
    ran = {"status": "running", "attempt": 1, "history": [Attempt(attempt=1, sql="S", row_count=3)]}
    assert step_line({"sql_writer": {}}, ran) == "SQL Writer: wrote attempt 1"
    assert step_line({"executor": {}}, ran) == "Executor: query ran, 3 row(s)"
    err = {"status": "running", "history": [Attempt(attempt=1, sql="S", exec_error="no such column: x")]}
    assert step_line({"executor": {}}, err) == "Executor: database error (no such column: x)"
    rej = {"status": "running", "history": [Attempt(attempt=1, sql="S", row_count=0, verdict="reject",
                                                     feedback="Use a LEFT JOIN.")]}
    assert step_line({"reviewer": {}}, rej) == "Reviewer: rejected (Use a LEFT JOIN.)"
    two = {"status": "running", "history": [Attempt(attempt=1, sql="S", row_count=0, verdict="reject",
                                                     feedback="- Ties: list all\n- Rounding: 2 decimals")]}
    assert step_line({"reviewer": {}}, two) == "Reviewer: rejected (Ties: list all)"
    failed = {"status": "failed", "error": "Planner: Ollama call failed"}
    assert step_line({"planner": {}}, failed) == "Planner: failed (Planner: Ollama call failed)"
    assert step_line({"finish": None}, {"status": "gave_up"}).startswith("Finish: ⚠️ Gave up")


def test_progress_markdown():
    assert progress_markdown(["A", "B"], running=False) == "1. A\n2. B"
    assert "Working" in progress_markdown([], running=True)


def test_answer_for_setup_a_and_b_without_explainer():
    assert "result table below" in answer_markdown({"status": "answered", "setup": "A"})
    assert "approved by the Reviewer" in answer_markdown({"status": "answered", "setup": "B"})
    assert "unverified" in answer_markdown({"status": "gave_up", "setup": "B"})


# --- Full runs through the handler (FakeLLM) --------------------------------------------------


def test_setup_c_answered_shows_answer_table_work_and_saves_trace(cfg, tmp_path):
    llm = by_role([sql("SELECT COUNT(*) AS members FROM member")], [approve()], [plan()], [explain()])
    updates, traces = run_all(llm, cfg, tmp_path)
    progress, answer, (headers, rows), caption, work = updates[-1]

    assert "✅ Answered" in answer and "The club has 2 members." in answer
    assert headers == ["members"] and rows == [[2]] and "1 row(s)" in caption
    assert "#### Plan (Planner)" in work and "count rows of member" in work
    assert "SELECT COUNT(*) AS members FROM member" in work and "✅ approved" in work
    assert "Stopped because:** the Reviewer approved" in work
    assert progress.splitlines()[0] == "1. Planner: plan ready (tables: member)"
    assert "Working" not in progress  # the final update is not "running"
    assert len(updates) == 1 + 6 + 1  # start, one per node, final

    [trace_file] = traces.iterdir()
    trace = json.loads(trace_file.read_text())
    assert [next(iter(s)) for s in trace["steps"]] == [
        "planner", "sql_writer", "executor", "reviewer", "finish", "explainer"]


def test_setup_b_give_up_after_three_rejections(cfg, tmp_path):
    queries = ["SELECT name FROM member", "SELECT id FROM member", "SELECT id, name FROM member"]
    llm = by_role([sql(q) for q in queries], [reject()] * 3)
    updates, _ = run_all(llm, cfg, tmp_path, setup="B")
    _, answer, (headers, rows), caption, work = updates[-1]

    assert "Gave up" in answer and "unverified" in answer
    assert headers == ["id", "name"] and len(rows) == 2  # last result, labelled unverified
    assert work.count("#### Attempt") == 3 and "Attempt 3 of 3" in work
    assert "Feedback to the Writer:**\n\n- One number: Return one number, not a list." in work
    assert "attempt limit reached" in work and "2 retries" in work


def test_setup_a_database_error_has_no_table(cfg, tmp_path):
    llm = by_role([sql("SELECT nope FROM member")])
    updates, _ = run_all(llm, cfg, tmp_path, setup="A")
    _, answer, (headers, rows), caption, work = updates[-1]
    assert "Gave up" in answer
    assert headers == [] and rows == [] and "did not run" in caption
    assert "database error" in work


def test_llm_down_shows_failed_with_the_reason(cfg, tmp_path):
    def down(role, system, prompt):
        raise LLMError("Ollama call failed after 3 tries: ConnectionError. Is Ollama running (`ollama serve`)?")

    updates, _ = run_all(FakeLLM(down), cfg, tmp_path, setup="C")
    _, answer, _, _, work = updates[-1]
    assert "❌ Failed" in answer and "Is Ollama running" in answer
    assert "*No SQL was written.*" in work


def test_unexpected_exception_is_shown_not_raised(cfg, tmp_path):
    def broken(role, system, prompt):
        raise RuntimeError("boom")

    updates, traces = run_all(FakeLLM(broken), cfg, tmp_path, setup="A")
    assert "RuntimeError: boom" in updates[-1][1]
    assert not traces.exists()  # no trace for a run that crashed


def test_empty_question_gives_one_message_and_no_llm_call(cfg, tmp_path):
    llm = FakeLLM([])
    updates, _ = run_all(llm, cfg, tmp_path, question="  ")
    assert len(updates) == 1 and "Type a question first." in updates[0][1]
    assert llm.calls == []


def test_build_app_constructs(cfg):
    app = build_app(FakeLLM([]), cfg)
    assert app.title == "QueryCrew"
