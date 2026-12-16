"""LangGraph wiring: the non-LLM nodes, routing functions and graph builders (DESIGN.md §6-7).

Routing functions are pure: they only read the state and return the name of the
next node. Nodes return only the fields they change.
"""

from __future__ import annotations

from typing import Callable, Literal

from langgraph.graph import END, START, StateGraph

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
        return {"exec_result": result, "exec_error": result.exec_error, "history": [attempt]}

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


def route_after_writer(state: QueryState) -> Literal["executor", "finish"]:
    """A hard failure in the SQL Writer skips straight to the end (DESIGN §6)."""
    return "finish" if state.get("status") == "failed" else "executor"


# --- Graphs -----------------------------------------------------------------------------


def build_setup_a(llm: LLM, cfg: Config):
    """Setup A (DESIGN §7): SQL Writer -> Executor -> finish -> END. One attempt, no review."""
    graph = StateGraph(QueryState)
    graph.add_node("sql_writer", make_sql_writer(llm))
    graph.add_node("executor", make_executor_node(cfg))
    graph.add_node("finish", finish)
    graph.add_edge(START, "sql_writer")
    graph.add_conditional_edges("sql_writer", route_after_writer, ["executor", "finish"])
    graph.add_edge("executor", "finish")
    graph.add_edge("finish", END)
    return graph.compile()
