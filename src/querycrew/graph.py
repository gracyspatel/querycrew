"""LangGraph wiring: the non-LLM nodes, routing functions and graph builders (DESIGN.md §6-7).

Routing functions are pure: they only read the state and return the name of the
next node. Nodes return only the fields they change.
"""

from __future__ import annotations

from typing import Callable, Literal

from langgraph.graph import END, START, StateGraph

from querycrew.agents.explainer import make_explainer
from querycrew.agents.planner import make_planner
from querycrew.agents.reviewer import make_reviewer
from querycrew.agents.sql_writer import make_sql_writer
from querycrew.config import Config
from querycrew.executor import execute
from querycrew.llm import LLM
from querycrew.schema import db_path
from querycrew.state import Attempt, QueryState

# --- Nodes ------------------------------------------------------------------------------


def make_executor_node(cfg: Config) -> Callable[[QueryState], dict]:
    """Executor node (plain code, no AI): run the current SQL read-only (DESIGN §4)."""

    def executor(state: QueryState) -> dict:
        result = execute(
            state["sql"],
            db_path(cfg.data_dir, state["db_id"]),
            timeout_s=cfg.exec_timeout_s,
            preview_rows=cfg.preview_rows,
        )
        # Fill in the current attempt. Both fields are set explicitly, so the
        # history reducer records exactly one outcome for this attempt.
        attempt = Attempt(
            attempt=state["attempt"],
            exec_error=result.exec_error,
            row_count=result.row_count if result.ok else None,
        )
        update = {"exec_result": result, "exec_error": result.exec_error, "history": [attempt]}
        if result.error_kind == "missing_db":
            # A hard failure (DESIGN §6): a new query can't fix a missing database file,
            # so stop instead of retrying. SQL errors and timeouts stay retryable.
            update.update(status="failed", error=f"Executor: {result.exec_error}")
        return update

    return executor


def finish(state: QueryState) -> dict:
    """Set the final status (a routing function can't change the state, so a node does it).

    - failed already (hard failure)   -> keep it
    - last attempt ran and was not rejected by a Reviewer -> answered
    - otherwise (database error, or rejected at the attempt limit) -> gave_up
    """
    if state.get("status") == "failed":
        return {}
    history = state.get("history") or []
    last = history[-1] if history else None
    if last is not None and last.row_count is not None and last.verdict != "reject":
        return {"status": "answered"}
    return {"status": "gave_up"}


# --- Routing ----------------------------------------------------------------------------


def route_after_planner(state: QueryState) -> Literal["sql_writer", "finish"]:
    """Setup C: a Planner hard failure skips straight to finish (and then the Explainer,
    which gives the fixed "failed" message); otherwise the SQL Writer starts."""
    return "finish" if state.get("status") == "failed" else "sql_writer"


def route_after_writer(state: QueryState) -> Literal["executor", "finish"]:
    """A hard failure, or a Writer stuck repeating an earlier query, skips straight to
    the end (DESIGN §6). When stuck, finish() sees the previous (failed or rejected)
    attempt as the last one and sets gave_up."""
    if state.get("status") == "failed" or state.get("stop_reason"):
        return "finish"
    return "executor"


def _retries_left(state: QueryState) -> bool:
    """True if another SQL attempt is allowed. The limit comes from the state
    (set from config at start; DECISIONS D11), never a hard-coded number."""
    return state["attempt"] < state["max_attempts"]


def route_after_executor(state: QueryState) -> Literal["sql_writer", "reviewer", "finish"]:
    """DESIGN §6, "After the Executor".

    failed (hard failure)              -> finish
    database error, attempts left      -> sql_writer (retry)
    database error, no attempts left   -> finish (gave_up)
    no error, Setup A                  -> finish (answered)
    no error, Setup B or C             -> reviewer
    """
    if state.get("status") == "failed":
        return "finish"
    if "exec_error" not in state:
        raise ValueError("route_after_executor: the Executor has not run (no exec_error field).")
    if state["exec_error"]:
        return "sql_writer" if _retries_left(state) else "finish"
    return "finish" if state["setup"] == "A" else "reviewer"


def route_after_reviewer(state: QueryState) -> Literal["sql_writer", "finish"]:
    """DESIGN §6, "After the Reviewer".

    failed (invalid output twice)      -> finish
    approve                            -> finish (answered)
    reject, attempts left              -> sql_writer (with feedback)
    reject, no attempts left           -> finish (gave_up)
    """
    if state.get("status") == "failed":
        return "finish"
    verdict = state.get("verdict")
    if verdict == "approve":
        return "finish"
    if verdict == "reject":
        return "sql_writer" if _retries_left(state) else "finish"
    raise ValueError(f"route_after_reviewer: expected a verdict, got {verdict!r}.")


# --- Graphs -----------------------------------------------------------------------------


def build_setup_a(llm: LLM, cfg: Config):
    """Setup A (DESIGN §7): SQL Writer -> Executor -> finish -> END. One attempt, no review.

    Uses the same route_after_executor as B and C. With max_attempts = 1 and setup "A",
    every path out of the Executor leads to finish, so A never retries or reviews."""
    graph = StateGraph(QueryState)
    graph.add_node("sql_writer", make_sql_writer(llm))
    graph.add_node("executor", make_executor_node(cfg))
    graph.add_node("finish", finish)
    graph.add_edge(START, "sql_writer")
    graph.add_conditional_edges("sql_writer", route_after_writer, ["executor", "finish"])
    graph.add_conditional_edges("executor", route_after_executor, ["sql_writer", "finish"])
    graph.add_edge("finish", END)
    return graph.compile()


def build_setup_b(llm: LLM, cfg: Config):
    """Setup B (DESIGN §7): SQL Writer -> Executor -> Reviewer, with the retry loop.

    Database errors go back to the Writer; Reviewer rejections go back to the Writer
    with feedback; both use up attempts (max_attempts from config, DECISIONS D11).
    The Writer sees every earlier attempt and the latest problem (DESIGN §3.2)."""
    graph = StateGraph(QueryState)
    graph.add_node("sql_writer", make_sql_writer(llm))
    graph.add_node("executor", make_executor_node(cfg))
    graph.add_node("reviewer", make_reviewer(llm))
    graph.add_node("finish", finish)
    graph.add_edge(START, "sql_writer")
    graph.add_conditional_edges("sql_writer", route_after_writer, ["executor", "finish"])
    graph.add_conditional_edges("executor", route_after_executor, ["sql_writer", "reviewer", "finish"])
    graph.add_conditional_edges("reviewer", route_after_reviewer, ["sql_writer", "finish"])
    graph.add_edge("finish", END)
    return graph.compile()


def build_setup_c(llm: LLM, cfg: Config):
    """Setup C (DESIGN §7), the full crew: Planner -> [Setup B's loop] -> finish -> Explainer.

    The SQL Writer / Executor / Reviewer loop and its routing are exactly Setup B's; the
    plan is passed to the Writer and the Reviewer through their `plan` prompt blocks.
    The Explainer runs after finish, so it knows the final status (DESIGN §3.4)."""
    graph = StateGraph(QueryState)
    graph.add_node("planner", make_planner(llm))
    graph.add_node("sql_writer", make_sql_writer(llm))
    graph.add_node("executor", make_executor_node(cfg))
    graph.add_node("reviewer", make_reviewer(llm, include_plan=cfg.reviewer_sees_plan))
    graph.add_node("finish", finish)
    graph.add_node("explainer", make_explainer(llm))
    graph.add_edge(START, "planner")
    graph.add_conditional_edges("planner", route_after_planner, ["sql_writer", "finish"])
    graph.add_conditional_edges("sql_writer", route_after_writer, ["executor", "finish"])
    graph.add_conditional_edges("executor", route_after_executor, ["sql_writer", "reviewer", "finish"])
    graph.add_conditional_edges("reviewer", route_after_reviewer, ["sql_writer", "finish"])
    graph.add_edge("finish", "explainer")
    graph.add_edge("explainer", END)
    return graph.compile()
