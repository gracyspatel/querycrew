"""Shared state for one QueryCrew run (DESIGN.md §2).

`QueryState` is the single object passed through the LangGraph graph. Each node
reads the fields it needs and returns only the fields it changes. LangGraph then
merges that partial update into the state, using a *reducer* where one is given.
"""

from __future__ import annotations

import operator
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, Field

from querycrew.executor import ExecResult

Setup = Literal["A", "B", "C"]
Verdict = Literal["approve", "reject"]
Status = Literal["running", "answered", "gave_up", "failed"]


class Plan(BaseModel):
    """Planner output (DESIGN §3.1). Validated, because it comes from an LLM."""

    interpretation: str = Field(min_length=1)
    tables: list[str] = Field(min_length=1)
    steps: list[str] = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)


class Attempt(BaseModel):
    """One SQL attempt. Filled in by three nodes, one after another:
    the SQL Writer sets `sql`, the Executor sets `exec_error` / `row_count`,
    and the Reviewer sets `verdict` / `reason` / `feedback`. See `merge_history`.
    """

    attempt: int = Field(ge=1)
    sql: str | None = None
    exec_error: str | None = None
    row_count: int | None = None  # set only when the query ran without error
    verdict: Verdict | None = None
    reason: str | None = None  # the Reviewer's reason, given for approvals too
    feedback: str | None = None


class CallLog(BaseModel):
    """One LLM call, logged by llm.py (T2.1)."""

    role: str
    provider: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    latency_s: float = Field(ge=0)


def merge_history(old: list[Attempt], new: list[Attempt]) -> list[Attempt]:
    """Reducer for `history`: add a new attempt, or fill in fields of the latest one.

    For each incoming Attempt:
      - same number as the latest attempt -> update the latest attempt with the
        fields the node explicitly set (others are kept);
      - the next number (latest + 1, or 1 if empty) -> append it;
      - anything else -> ValueError. Earlier attempts can never be changed.
    """
    merged = list(old)
    for item in new:
        latest = merged[-1].attempt if merged else 0
        if item.attempt == latest and merged:
            merged[-1] = merged[-1].model_copy(update=item.model_dump(exclude_unset=True))
        elif item.attempt == latest + 1:
            merged.append(item)
        else:
            raise ValueError(
                f"Attempt {item.attempt} is invalid: the latest attempt is {latest}. "
                "Only the latest attempt can be updated, or the next one added."
            )
    return merged


class QueryState(TypedDict, total=False):
    """The shared state of one run (field list: DESIGN §2).

    Read-only after start: question, db_id, schema_text, hint, max_attempts.
    `total=False` because nodes return partial updates.
    """

    run_id: str
    setup: Setup
    question: str
    db_id: str
    schema_text: str
    hint: str | None
    plan: Plan | None
    assumptions: list[str]
    sql: str | None
    exec_result: ExecResult | None
    exec_error: str | None
    verdict: Verdict | None
    review_feedback: str | None
    attempt: int
    max_attempts: int
    history: Annotated[list[Attempt], merge_history]
    final_answer: str | None
    status: Status
    error: str | None  # why the run failed, when status == "failed" (DESIGN §6)
    stop_reason: str | None  # "repeated_query": the Writer kept repeating an earlier query (T3.5)
    explainer_error: str | None  # why the Explainer could not write final_answer (T4.2); status is kept
    llm_calls: Annotated[list[CallLog], operator.add]  # append-only
