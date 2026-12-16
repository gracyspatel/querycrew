"""Reviewer agent (DESIGN.md §3.3): does the executed result truly answer the question?

The only LLM decision point in the pipeline (DECISIONS D1). It runs only after a
query executed without error; database errors go straight back to the Writer.
The node returns only the fields it changes: `verdict`, `review_feedback`,
`llm_calls`, and `history` (fills in the latest attempt's verdict, reason, feedback);
or `status = "failed"` and `error` after invalid output twice.
"""

from __future__ import annotations

from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from querycrew.agents.structured import ask_structured, output_schema
from querycrew.llm import LLM, LLMError
from querycrew.prompts import plan_fields, render
from querycrew.state import Attempt, QueryState

ROLE = "reviewer"


# What the Reviewer must return. Field order matters: the model writes `reason`
# first, so it explains before it decides. No class docstring on purpose (Pydantic
# would copy it into the JSON schema the model sees).
class ReviewerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str
    verdict: Literal["approve", "reject"]
    feedback: str

    @field_validator("reason", "feedback")
    @classmethod
    def strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def check_required_text(self) -> "ReviewerOutput":
        if not self.reason:
            raise ValueError("'reason' is empty; it is always required")
        if self.verdict == "reject" and not self.feedback:
            raise ValueError("'feedback' is empty; it is required when rejecting")
        return self


OUTPUT_SCHEMA: dict[str, Any] = output_schema(ReviewerOutput)


def build_prompt(state: QueryState) -> tuple[str, str]:
    """Return (system, user). Optional blocks (hint, plan) only when the state has them."""
    result = state.get("exec_result")
    if result is None or not result.ok:
        # Routing must never send a failed or missing result here (DESIGN §6).
        raise ValueError("The Reviewer needs a result that executed without error.")

    parts = [render(ROLE, "schema", schema=state["schema_text"])]
    if state.get("hint"):
        parts.append(render(ROLE, "hint", hint=state["hint"]))
    parts.append(render(ROLE, "question", question=state["question"]))
    if state.get("plan"):
        parts.append(render(ROLE, "plan", **plan_fields(state["plan"])))
    parts.append(render(ROLE, "sql", sql=state["sql"]))
    parts.append(render(ROLE, "result", row_count=result.row_count, preview=result.preview))
    return render(ROLE, "system"), "\n\n".join(parts)


def make_reviewer(llm: LLM) -> Callable[[QueryState], dict]:
    """Build the Reviewer node for a LangGraph graph."""

    def reviewer(state: QueryState) -> dict:
        system, user = build_prompt(state)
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
        feedback = output.feedback if output.verdict == "reject" else None
        return {
            "verdict": output.verdict,
            "review_feedback": feedback,
            "history": [Attempt(attempt=state["attempt"], verdict=output.verdict,
                                reason=output.reason, feedback=feedback)],
            "llm_calls": calls,
        }

    return reviewer
