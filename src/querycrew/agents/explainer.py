"""Explainer agent (DESIGN.md §3.4, Setup C only): result -> a plain-English answer.

Runs after `finish` has set the final status. Inputs: question, assumptions, the
last result (preview), status. It never sees the SQL. The node returns
`final_answer` and `llm_calls`, plus `explainer_error` if it could not write one.

Cases (decided 2026-12-17, T4.2):
- answered                    -> LLM explains the accepted result
- gave_up, last result ran    -> LLM says no reliable answer was found and labels
                                 the last result as unverified
- gave_up with no usable result, or failed -> a fixed message, no LLM call
The Explainer never changes `status` and never affects scoring (EX uses the SQL):
if it fails, `final_answer` gets a fixed message and `explainer_error` says why.

`unsupported_numbers` is a diagnostic for the faithfulness spot check (EVAL §6.5):
numbers in the answer that don't match any number in the result, question or
assumptions. It is computed by the eval runner and never changes the answer.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, field_validator

from querycrew.agents.structured import ask_structured, output_schema
from querycrew.llm import LLM, LLMError
from querycrew.prompts import render
from querycrew.state import QueryState

ROLE = "explainer"


# What the Explainer must return. No class docstring on purpose (it would be copied
# into the JSON schema the model sees).
class ExplainerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str

    @field_validator("answer")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("the 'answer' field is empty")
        return value


OUTPUT_SCHEMA: dict[str, Any] = output_schema(ExplainerOutput)


def build_prompt(state: QueryState) -> tuple[str, str]:
    """Return (system, user) for a status of answered or gave_up with a result that ran."""
    result = state["exec_result"]
    parts = [render(ROLE, "question", question=state["question"])]
    if state.get("assumptions"):
        listed = "\n".join(f"- {a}" for a in state["assumptions"])
        parts.append(render(ROLE, "assumptions", assumptions=listed))
    parts.append(render(ROLE, "result", row_count=result.row_count, preview=result.preview))
    parts.append(render(ROLE, "answered" if state["status"] == "answered" else "unverified"))
    return render(ROLE, "system"), "\n\n".join(parts)


def make_explainer(llm: LLM) -> Callable[[QueryState], dict]:
    """Build the Explainer node for a LangGraph graph."""

    def explainer(state: QueryState) -> dict:
        status = state.get("status")
        if status not in ("answered", "gave_up", "failed"):
            raise ValueError(f"The Explainer runs after finish; got status {status!r}.")
        if status == "failed":
            return {"final_answer": render(ROLE, "failed")}
        result = state.get("exec_result")
        if result is None or not result.ok:
            return {"final_answer": render(ROLE, "no_result")}

        system, user = build_prompt(state)
        try:
            output, error, calls = ask_structured(
                llm, ROLE, system, user, ExplainerOutput,
                retry_message=lambda reason: render(ROLE, "retry", error=reason),
            )
        except LLMError as e:
            return {"final_answer": render(ROLE, "explainer_failed"), "explainer_error": f"Explainer: {e}"}
        if output is None:
            return {"final_answer": render(ROLE, "explainer_failed"), "llm_calls": calls,
                    "explainer_error": f"Explainer returned invalid output twice ({error})."}
        return {"final_answer": output.answer, "llm_calls": calls}

    return explainer


# --- Faithfulness diagnostic (EVAL §6.5) -----------------------------------------------

_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[str]:
    """Numbers as written in the text, thousands separators removed ("1,234.5" -> "1234.5")."""
    found = []
    for match in _NUMBER.findall(text):
        cleaned = match.replace(",", "")
        try:
            float(cleaned)
        except ValueError:
            continue
        found.append(cleaned)
    return found


def _matches(value: float, decimals: int, source: float) -> bool:
    """Same number, possibly rounded to the answer's decimals, or written as a percentage.
    Rounding is checked as "within half a unit of the last decimal" (plus a little slack),
    not with round(): round(54.25, 1) gives 54.2 (floats and half-to-even), while a
    person writes 54.3. Both are accepted."""
    tolerance = 0.5 * 10 ** -decimals + 1e-9
    return any(abs(candidate - value) <= tolerance for candidate in (source, source * 100))


def unsupported_numbers(answer: str, sources: list[str]) -> list[str]:
    """Numbers in `answer` that match no number in `sources` (result, question, assumptions)."""
    known = [float(n) for text in sources for n in numbers_in(text)]
    unsupported = []
    for text in numbers_in(answer):
        value = float(text)
        decimals = len(text.split(".")[1]) if "." in text else 0
        if not any(_matches(value, decimals, s) for s in known) and text not in unsupported:
            unsupported.append(text)
    return unsupported
