"""Reviewer agent (DESIGN.md §3.3): does the executed result truly answer the question?

The only LLM decision point in the pipeline (DECISIONS D1). It runs only after a
query executed without error; database errors go straight back to the Writer.
The node returns only the fields it changes: `verdict`, `review_feedback`,
`llm_calls`, and `history` (fills in the latest attempt's verdict, reason, feedback);
or `status = "failed"` and `error` after invalid output twice.

Checklist design (decided 2026-12-17): the model lists every requirement of the
question and hint and says whether each is met. The code, not the model, turns the
checklist into the verdict (any unmet requirement -> reject) and the feedback (the
unmet requirements with their evidence). So feedback is specific by construction,
and the model can't list a problem and then approve anyway.
"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from querycrew.agents.structured import ask_structured, output_schema
from querycrew.llm import LLM, LLMError
from querycrew.prompts import plan_fields, render
from querycrew.state import Attempt, QueryState

ROLE = "reviewer"


# What the Reviewer must return. No class docstrings on purpose (Pydantic would
# copy them into the JSON schema the model sees). Field order matters: in each check
# the model writes the requirement and the evidence before it decides `met`.
class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement: str
    evidence: str
    met: bool

    @field_validator("requirement", "evidence")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be empty")
        return value


class ReviewerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checks: list[Check] = Field(min_length=1)


def verdict_from_checks(checks: list[Check]) -> tuple[str, str, str | None]:
    """(verdict, reason, feedback) decided by code: any unmet requirement -> reject."""
    unmet = [c for c in checks if not c.met]
    if not unmet:
        return "approve", f"All {len(checks)} requirements met.", None
    reason = f"{len(unmet)} of {len(checks)} requirements not met."
    feedback = "\n".join(f"- {c.requirement}: {c.evidence}" for c in unmet)
    return "reject", reason, feedback


OUTPUT_SCHEMA: dict[str, Any] = output_schema(ReviewerOutput)


def build_prompt(state: QueryState, include_plan: bool = True) -> tuple[str, str]:
    """Return (system, user). Optional blocks (hint, plan) only when the state has them.

    `include_plan=False` hides the Planner's plan even in Setup C (config REVIEWER_SEES_PLAN)."""
    result = state.get("exec_result")
    if result is None or not result.ok:
        # Routing must never send a failed or missing result here (DESIGN §6).
        raise ValueError("The Reviewer needs a result that executed without error.")

    parts = [render(ROLE, "schema", schema=state["schema_text"])]
    if state.get("hint"):
        parts.append(render(ROLE, "hint", hint=state["hint"]))
    parts.append(render(ROLE, "question", question=state["question"]))
    if include_plan and state.get("plan"):
        parts.append(render(ROLE, "plan", **plan_fields(state["plan"])))
    parts.append(render(ROLE, "sql", sql=state["sql"]))
    parts.append(render(ROLE, "result", row_count=result.row_count, preview=result.preview))
    return render(ROLE, "system"), "\n\n".join(parts)


def make_reviewer(llm: LLM, include_plan: bool = True) -> Callable[[QueryState], dict]:
    """Build the Reviewer node for a LangGraph graph."""

    def reviewer(state: QueryState) -> dict:
        system, user = build_prompt(state, include_plan)
        try:
            output, error, calls = ask_structured(
                llm, ROLE, system, user, ReviewerOutput,
                retry_message=lambda reason: render(ROLE, "retry", error=reason),
            )
        except LLMError as e:
            return {"status": "failed", "error": f"Reviewer: {e}"}
        if output is None:
            return {
                "status": "failed",
                "error": f"Reviewer returned invalid output twice ({error}).",
                "llm_calls": calls,
            }
        verdict, reason, feedback = verdict_from_checks(output.checks)
        return {
            "verdict": verdict,
            "review_feedback": feedback,
            "history": [Attempt(attempt=state["attempt"], verdict=verdict,
                                reason=reason, feedback=feedback)],
            "llm_calls": calls,
        }

    return reviewer
