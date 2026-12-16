"""State tests (T2.3): Plan validation, the history reducer, and LangGraph merging."""

import pytest
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from querycrew.state import Attempt, CallLog, Plan, QueryState, merge_history

# --- Plan validation -----------------------------------------------------------------


def test_valid_plan():
    plan = Plan(interpretation="Count members", tables=["member"], steps=["count rows"])
    assert plan.assumptions == []


@pytest.mark.parametrize(
    "data",
    [
        {"tables": ["member"], "steps": ["count"]},  # missing interpretation
        {"interpretation": "x", "tables": [], "steps": ["count"]},  # no tables
        {"interpretation": "x", "tables": ["member"], "steps": "count"},  # wrong type
    ],
)
def test_invalid_plan_rejected(data):
    with pytest.raises(ValidationError):
        Plan(**data)


# --- merge_history reducer ---------------------------------------------------------------


def test_new_attempt_is_appended():
    history = merge_history([], [Attempt(attempt=1, sql="SELECT 1")])
    history = merge_history(history, [Attempt(attempt=2, sql="SELECT 2")])
    assert [a.attempt for a in history] == [1, 2]


def test_latest_attempt_is_filled_in_and_other_fields_kept():
    history = merge_history([], [Attempt(attempt=1, sql="SELECT 1")])
    history = merge_history(history, [Attempt(attempt=1, row_count=5)])
    history = merge_history(history, [Attempt(attempt=1, verdict="reject", feedback="add filter")])
    assert history == [
        Attempt(attempt=1, sql="SELECT 1", row_count=5, verdict="reject", feedback="add filter")
    ]


def test_earlier_attempt_cannot_be_changed():
    history = merge_history([], [Attempt(attempt=1, sql="a"), Attempt(attempt=2, sql="b")])
    with pytest.raises(ValueError):
        merge_history(history, [Attempt(attempt=1, verdict="approve")])


def test_attempt_numbers_cannot_skip():
    with pytest.raises(ValueError):
        merge_history([], [Attempt(attempt=2, sql="a")])


# --- Merging inside a real LangGraph graph (no LLM) -----------------------------------------


def test_graph_merges_history_and_llm_calls():
    def writer(state: QueryState) -> dict:
        n = state.get("attempt", 0) + 1
        call = CallLog(role="writer", provider="fake", model="fake", input_tokens=1,
                       output_tokens=1, cost_usd=0.0, latency_s=0.0)
        return {"attempt": n, "history": [Attempt(attempt=n, sql=f"SELECT {n}")], "llm_calls": [call]}

    def executor(state: QueryState) -> dict:
        return {"history": [Attempt(attempt=state["attempt"], row_count=1)]}

    graph = StateGraph(QueryState)
    graph.add_node("writer", writer)
    graph.add_node("executor", executor)
    graph.add_node("writer2", writer)
    graph.add_edge(START, "writer")
    graph.add_edge("writer", "executor")
    graph.add_edge("executor", "writer2")
    graph.add_edge("writer2", END)

    final = graph.compile().invoke({"question": "q", "attempt": 0, "history": [], "llm_calls": []})

    assert final["history"] == [
        Attempt(attempt=1, sql="SELECT 1", row_count=1),
        Attempt(attempt=2, sql="SELECT 2"),
    ]
    assert len(final["llm_calls"]) == 2  # appended, not replaced
    assert final["question"] == "q"  # untouched fields survive
