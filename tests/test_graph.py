"""Graph tests (T2.5): nodes, routing and Setup A end to end. FakeLLM + throwaway database."""

from dataclasses import replace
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
    assert route_after_writer({"status": "running", "stop_reason": "repeated_query"}) == "finish"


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


def test_unknown_setup_rejected(cfg):
    with pytest.raises(ValueError):
        build_graph("D", FakeLLM(), cfg)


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


# --- T3.3: Setup B, the retry loop end to end -------------------------------------------------


GOOD = "SELECT COUNT(*) FROM member"
BAD_COLUMN = "SELECT nope FROM member"
# Distinct queries per attempt, so these loop tests exercise the attempt limit,
# not the duplicate-query guard (tested in test_sql_writer.py).
GOODS = ["SELECT COUNT(*) FROM member", "SELECT COUNT(id) FROM member", "SELECT COUNT(name) FROM member"]
BADS = ["SELECT nope1 FROM member", "SELECT nope2 FROM member", "SELECT nope3 FROM member"]


def approve(evidence="COUNT(*) over member."):
    return json.dumps({"checks": [{"requirement": "Count all members", "evidence": evidence, "met": True}]})


def reject(feedback="Count the members instead of listing them."):
    return json.dumps({"checks": [{"requirement": "Answer is one number", "evidence": feedback, "met": False}]})


def by_role(writer, reviewer, planner=(), explainer=()):
    """A FakeLLM with a separate script per role (lists are consumed in order)."""
    scripts = {"sql_writer": list(writer), "reviewer": list(reviewer),
               "planner": list(planner), "explainer": list(explainer)}

    def answer(role, system, prompt):
        if not scripts[role]:
            raise AssertionError(f"unexpected extra {role} call")
        return scripts[role].pop(0)

    return FakeLLM(answer)


def node_path(steps):
    return [next(iter(step)) for step in steps]


def run_b(cfg, llm):
    return run_question(QUESTION, "B", llm, cfg)


def test_setup_b_approve_first_time(cfg):
    final, steps = run_b(cfg, by_role([reply(GOOD)], [approve()]))
    assert node_path(steps) == ["sql_writer", "executor", "reviewer", "finish"]
    assert final["status"] == "answered" and final["attempt"] == 1
    assert len(final["llm_calls"]) == 2
    assert final["history"][0].verdict == "approve" and final["history"][0].reason


def test_setup_b_reject_then_approve_passes_feedback(cfg):
    llm = by_role([reply("SELECT name FROM member"), reply(GOOD)], [reject(), approve()])
    final, steps = run_b(cfg, llm)
    assert node_path(steps) == ["sql_writer", "executor", "reviewer"] * 2 + ["finish"]
    assert final["status"] == "answered" and final["attempt"] == 2
    second_writer_prompt = [c.prompt for c in llm.calls if c.role == "sql_writer"][1]
    assert "Count the members instead of listing them." in second_writer_prompt
    assert "Attempt 1:\nSELECT name FROM member" in second_writer_prompt
    assert [a.verdict for a in final["history"]] == ["reject", "approve"]


def test_setup_b_database_error_skips_reviewer(cfg):
    llm = by_role([reply(BAD_COLUMN), reply(GOOD)], [approve()])
    final, steps = run_b(cfg, llm)
    assert node_path(steps) == ["sql_writer", "executor", "sql_writer", "executor", "reviewer", "finish"]
    assert final["status"] == "answered" and len(final["llm_calls"]) == 3
    assert "no such column: nope" in [c.prompt for c in llm.calls if c.role == "sql_writer"][1]


def test_setup_b_always_rejected_stops_at_three_attempts(cfg):
    llm = by_role([reply(q) for q in GOODS], [reject()] * 3)  # a 4th call would raise
    final, steps = run_b(cfg, llm)
    assert node_path(steps) == ["sql_writer", "executor", "reviewer"] * 3 + ["finish"]
    assert final["status"] == "gave_up" and final["attempt"] == 3 == final["max_attempts"]
    assert len(final["llm_calls"]) == 6 and len(final["history"]) == 3


def test_setup_b_always_database_error_stops_at_three(cfg):
    llm = by_role([reply(q) for q in BADS], [])
    final, steps = run_b(cfg, llm)
    assert node_path(steps) == ["sql_writer", "executor"] * 3 + ["finish"]
    assert final["status"] == "gave_up" and final["attempt"] == 3
    assert all(c.role == "sql_writer" for c in llm.calls)


def test_setup_b_reviewer_invalid_twice_fails(cfg):
    final, steps = run_b(cfg, by_role([reply(GOOD)], ["nope", "still nope"]))
    assert node_path(steps) == ["sql_writer", "executor", "reviewer", "finish"]
    assert final["status"] == "failed" and "Reviewer returned invalid output twice" in final["error"]


def test_setup_b_limit_comes_from_config(tmp_path, cfg):
    cfg2 = Config(data_dir=cfg.data_dir, llm_provider="fake", max_attempts=2)
    final, _ = run_question(QUESTION, "B", by_role([reply(q) for q in GOODS[:2]], [reject()] * 2), cfg2)
    assert final["attempt"] == 2 and final["status"] == "gave_up"


def test_setup_b_stuck_writer_stops_early(cfg):
    # T3.5: attempt 2 repeats attempt 1 even after the duplicate re-ask -> stop, gave_up.
    llm = by_role([reply(GOOD), reply(GOOD), reply(GOOD)], [reject()])  # a 2nd review would raise
    final, steps = run_b(cfg, llm)
    assert node_path(steps) == ["sql_writer", "executor", "reviewer", "sql_writer", "finish"]
    assert final["status"] == "gave_up" and final["stop_reason"] == "repeated_query"
    assert final["attempt"] == 1 and len(final["history"]) == 1
    assert len(final["llm_calls"]) == 4  # writer, reviewer, writer, guard re-ask


# --- T4.3: Setup C (full crew) ------------------------------------------------------------

from querycrew.graph import route_after_planner  # noqa: E402
from querycrew.prompts import render  # noqa: E402


def plan(tables=("member",)):
    return json.dumps({"interpretation": "Count every member.", "tables": list(tables),
                       "steps": ["count rows of member"], "assumptions": ["Every row is one member."]})


def explain(text="There are 2 members."):
    return json.dumps({"answer": text})


def run_c(cfg, llm):
    return run_question(QUESTION, "C", llm, cfg)


def test_route_after_planner():
    assert route_after_planner({"status": "running"}) == "sql_writer"
    assert route_after_planner({"status": "failed"}) == "finish"


def test_setup_c_answered(cfg):
    llm = by_role([reply(GOOD)], [approve()], [plan()], [explain()])
    final, steps = run_c(cfg, llm)
    assert node_path(steps) == ["planner", "sql_writer", "executor", "reviewer", "finish", "explainer"]
    assert final["status"] == "answered" and final["final_answer"] == "There are 2 members."
    assert final["plan"].tables == ["member"] and final["assumptions"] == ["Every row is one member."]
    assert [c.role for c in final["llm_calls"]] == ["planner", "sql_writer", "reviewer", "explainer"]


def test_setup_c_plan_reaches_writer_and_reviewer(cfg):
    llm = by_role([reply(GOODS[0])], [approve()], [plan()], [explain()])
    run_c(cfg, llm)
    writer_prompt = next(c.prompt for c in llm.calls if c.role == "sql_writer")
    reviewer_prompt = next(c.prompt for c in llm.calls if c.role == "reviewer")
    assert "Plan to follow" in writer_prompt and "count rows of member" in writer_prompt
    assert "Plan the query was meant to follow" in reviewer_prompt


def test_setup_c_can_hide_the_plan_from_the_reviewer(cfg):
    """T4.4 experiment (REVIEWER_SEES_PLAN=false): the Writer still gets the plan."""
    llm = by_role([reply(GOODS[0])], [approve()], [plan()], [explain()])
    run_question(QUESTION, "C", llm, replace(cfg, reviewer_sees_plan=False))
    writer_prompt = next(c.prompt for c in llm.calls if c.role == "sql_writer")
    reviewer_prompt = next(c.prompt for c in llm.calls if c.role == "reviewer")
    assert "Plan to follow" in writer_prompt
    assert "Plan the query was meant to follow" not in reviewer_prompt


def test_setup_c_retry_loop_is_setup_bs(cfg):
    llm = by_role([reply(GOODS[0]), reply(GOODS[1])], [reject(), approve()], [plan()], [explain()])
    final, steps = run_c(cfg, llm)
    assert node_path(steps) == ["planner", "sql_writer", "executor", "reviewer",
                                "sql_writer", "executor", "reviewer", "finish", "explainer"]
    assert final["status"] == "answered" and final["attempt"] == 2


def test_setup_c_gave_up_gets_an_unverified_answer(cfg):
    llm = by_role([reply(q) for q in GOODS], [reject()] * 3, [plan()],
                  [explain("No reliable answer was found; the last, unverified attempt returned 2.")])
    final, _ = run_c(cfg, llm)
    assert final["status"] == "gave_up" and final["attempt"] == 3  # limit from config
    assert "unverified" in final["final_answer"]
    explainer_prompt = next(c.prompt for c in llm.calls if c.role == "explainer")
    assert "NOT accepted" in explainer_prompt


def test_setup_c_database_errors_only_get_the_fixed_message(cfg):
    llm = by_role([reply(q) for q in BADS], [], [plan()], [])  # no Explainer call allowed
    final, _ = run_c(cfg, llm)
    assert final["status"] == "gave_up" and final["final_answer"] == render("explainer", "no_result")


def test_setup_c_planner_failure_skips_to_the_fixed_message(cfg):
    llm = by_role([], [], [plan(("members",)), plan(("people",))], [])
    final, steps = run_c(cfg, llm)
    assert node_path(steps) == ["planner", "finish", "explainer"]
    assert final["status"] == "failed" and "not in the schema twice" in final["error"]
    assert final["final_answer"] == render("explainer", "failed")
    assert len(final["llm_calls"]) == 2  # both Planner calls logged, nothing else


def test_setup_c_explainer_failure_keeps_the_answered_status(cfg):
    llm = by_role([reply(GOOD)], [approve()], [plan()], ["junk", "more junk"])
    final, _ = run_c(cfg, llm)
    assert final["status"] == "answered" and "invalid output twice" in final["explainer_error"]
    assert final["final_answer"] == render("explainer", "explainer_failed")
