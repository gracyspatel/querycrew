"""Graph tests (T2.5): nodes, routing and Setup A end to end. FakeLLM + throwaway database."""

import json
import sqlite3

import pytest

from querycrew.config import Config
import copy

from querycrew.graph import (
    finish,
    make_executor_node,
    route_after_executor,
    route_after_reviewer,
    route_after_writer,
)
from querycrew.llm import FakeLLM
from querycrew.setups import build_graph, initial_state, run_question
from querycrew.state import Attempt

QUESTION = {"question_id": 7, "db_id": "toy", "question": "How many members?",
            "evidence": "", "SQL": "SELECT COUNT(*) FROM member", "difficulty": "simple"}


@pytest.fixture
def cfg(tmp_path):
    """Config whose data_dir holds one toy database in BIRD's layout."""
    path = tmp_path / "dev_databases/toy/toy.sqlite"
    path.parent.mkdir(parents=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE member (id INTEGER, name TEXT)")
    conn.executemany("INSERT INTO member VALUES (?, ?)", [(1, "Ana"), (2, "Ben")])
    conn.commit()
    conn.close()
    return Config(data_dir=tmp_path, llm_provider="fake")


def reply(sql):
    return json.dumps({"sql": sql})


# --- Routing and finish (pure) -----------------------------------------------------------


def test_route_after_writer():
    assert route_after_writer({"status": "running"}) == "executor"
    assert route_after_writer({"status": "failed"}) == "finish"


@pytest.mark.parametrize(
    "state, status",
    [
        ({"status": "running", "history": [Attempt(attempt=1, sql="S", row_count=2)]}, "answered"),
        ({"status": "running", "history": [Attempt(attempt=1, sql="S", exec_error="bad")]}, "gave_up"),
        ({"status": "running", "history": [Attempt(attempt=1, sql="S", row_count=2, verdict="reject")]}, "gave_up"),
        ({"status": "running", "history": [Attempt(attempt=1, sql="S", row_count=2, verdict="approve")]}, "answered"),
        ({"status": "running", "history": []}, "gave_up"),
    ],
)
def test_finish_sets_status(state, status):
    assert finish(state) == {"status": status}


def test_finish_keeps_failed():
    assert finish({"status": "failed", "history": []}) == {}


# --- Executor node ------------------------------------------------------------------------


def test_executor_node_success_fills_attempt(cfg):
    update = make_executor_node(cfg)({"sql": "SELECT name FROM member", "db_id": "toy", "attempt": 1})
    assert update["exec_error"] is None and update["exec_result"].row_count == 2
    assert update["history"] == [Attempt(attempt=1, row_count=2, exec_error=None)]


def test_executor_node_error_is_data(cfg):
    update = make_executor_node(cfg)({"sql": "SELECT nope FROM member", "db_id": "toy", "attempt": 1})
    assert "nope" in update["exec_error"]
    assert update["history"][0].row_count is None


# --- Setup A end to end ---------------------------------------------------------------------


def test_initial_state_for_setup_a(cfg):
    state = initial_state(QUESTION, "A", cfg)
    assert state["max_attempts"] == 1 and state["hint"] is None
    assert "CREATE TABLE member" in state["schema_text"]
    assert state["status"] == "running" and state["run_id"].startswith("A-7-")


def test_setup_a_answered(cfg):
    final, steps = run_question(QUESTION, "A", FakeLLM([reply("SELECT COUNT(*) FROM member")]), cfg)
    assert final["status"] == "answered"
    assert final["history"] == [Attempt(attempt=1, sql="SELECT COUNT(*) FROM member", row_count=1)]
    assert final["exec_result"].rows == [(2,)]
    assert [next(iter(s)) for s in steps] == ["sql_writer", "executor", "finish"]


def test_setup_a_gives_up_on_database_error(cfg):
    final, _ = run_question(QUESTION, "A", FakeLLM([reply("SELECT nope FROM member")]), cfg)
    assert final["status"] == "gave_up" and final["attempt"] == 1  # no retry in Setup A


def test_setup_a_writer_failure_skips_executor(cfg):
    final, steps = run_question(QUESTION, "A", FakeLLM(["bad", "still bad"]), cfg)
    assert final["status"] == "failed" and "invalid output twice" in final["error"]
    assert [next(iter(s)) for s in steps] == ["sql_writer", "finish"]


def test_setups_b_and_c_not_built_yet(cfg):
    with pytest.raises(NotImplementedError):
        build_graph("B", FakeLLM(), cfg)


# --- T3.2: routing after the Executor (DESIGN §6, one case per table row) ------------------


def ex_state(setup="B", attempt=1, max_attempts=3, exec_error=None, status="running"):
    return {"setup": setup, "attempt": attempt, "max_attempts": max_attempts,
            "exec_error": exec_error, "status": status}


@pytest.mark.parametrize(
    "state, expected",
    [
        # hard failure (e.g. missing database) -> finish, even with attempts left
        (ex_state(status="failed", exec_error="Database file not found"), "finish"),
        # database error, attempts left -> retry
        (ex_state(attempt=1, exec_error="no such column"), "sql_writer"),
        (ex_state(attempt=2, exec_error="no such column"), "sql_writer"),
        # database error, limit reached -> finish (gave_up)
        (ex_state(attempt=3, exec_error="no such column"), "finish"),
        # no error: Setup A ends, Setups B and C go to the Reviewer
        (ex_state(setup="A", max_attempts=1), "finish"),
        (ex_state(setup="B"), "reviewer"),
        (ex_state(setup="C", attempt=3), "reviewer"),  # review even on the last attempt
        # Setup A with its limit of 1: a database error also ends the run
        (ex_state(setup="A", max_attempts=1, exec_error="no such column"), "finish"),
    ],
)
def test_route_after_executor(state, expected):
    assert route_after_executor(state) == expected


def test_route_after_executor_needs_the_executor_to_have_run():
    state = ex_state()
    del state["exec_error"]
    with pytest.raises(ValueError):
        route_after_executor(state)


# --- T3.2: routing after the Reviewer --------------------------------------------------------


def rv_state(verdict, attempt=1, max_attempts=3, status="running"):
    return {"setup": "B", "attempt": attempt, "max_attempts": max_attempts,
            "verdict": verdict, "status": status}


@pytest.mark.parametrize(
    "state, expected",
    [
        (rv_state("approve"), "finish"),                         # answered
        (rv_state("approve", attempt=3), "finish"),
        (rv_state("reject", attempt=1), "sql_writer"),            # retry with feedback
        (rv_state("reject", attempt=2), "sql_writer"),
        (rv_state("reject", attempt=3), "finish"),                # limit reached: gave_up
        (rv_state(None, status="failed"), "finish"),              # invalid output twice
        (rv_state("reject", attempt=1, max_attempts=1), "finish"),  # limit read from state
    ],
)
def test_route_after_reviewer(state, expected):
    assert route_after_reviewer(state) == expected


def test_route_after_reviewer_without_verdict_is_a_bug():
    with pytest.raises(ValueError):
        route_after_reviewer(rv_state(None))


def test_routing_functions_do_not_change_the_state():
    for route, state in ((route_after_executor, ex_state(exec_error="x")),
                         (route_after_reviewer, rv_state("reject"))):
        before = copy.deepcopy(state)
        route(state)
        assert state == before


@pytest.mark.parametrize(
    "state, status",
    [
        # finish gives the right final status at the end of each routing path
        ({"status": "running", "history": [Attempt(attempt=3, sql="S", exec_error="e")]}, "gave_up"),
        ({"status": "running", "history": [Attempt(attempt=3, sql="S", row_count=1, verdict="reject")]}, "gave_up"),
        ({"status": "running", "history": [Attempt(attempt=2, sql="S", row_count=1, verdict="approve")]}, "answered"),
    ],
)
def test_finish_after_each_route(state, status):
    assert finish(state) == {"status": status}


# --- T3.2: missing database is a hard failure -----------------------------------------------


def test_missing_database_fails_instead_of_retrying(cfg):
    update = make_executor_node(cfg)({"sql": "SELECT 1", "db_id": "no_such_db", "attempt": 1})
    assert update["status"] == "failed" and update["error"].startswith("Executor:")
    state = {"setup": "B", "attempt": 1, "max_attempts": 3, **update}
    assert route_after_executor(state) == "finish"


def test_sql_error_stays_retryable(cfg):
    update = make_executor_node(cfg)({"sql": "SELECT nope FROM member", "db_id": "toy", "attempt": 1})
    assert "status" not in update
