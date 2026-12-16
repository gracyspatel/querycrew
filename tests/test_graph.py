"""Graph tests (T2.5): nodes, routing and Setup A end to end. FakeLLM + throwaway database."""

import json
import sqlite3

import pytest

from querycrew.config import Config
from querycrew.graph import finish, make_executor_node, route_after_writer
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
