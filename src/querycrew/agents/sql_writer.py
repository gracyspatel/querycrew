"""SQL Writer agent (DESIGN.md §3.2): question + schema (+ plan, history, feedback) -> one SQL query.

The node returns only the fields it changes: `sql`, `attempt`, `history` (a new
Attempt), `llm_calls`; or `status = "failed"` and `error` if it cannot get a
usable answer. Invalid output is re-asked once with the problem explained
(DESIGN §3); a second invalid answer fails the run.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from querycrew.llm import LLM, LLMError
from querycrew.prompts import render
from querycrew.state import Attempt, CallLog, Plan, QueryState

ROLE = "sql_writer"
MAX_REASKS = 1  # DESIGN §3: re-ask once, then fail

_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


# What the SQL Writer must return. No class docstring on purpose: Pydantic would copy
# it into the JSON schema sent to the model. extra="forbid" also puts
# `additionalProperties: false` in that schema, which Claude's structured outputs require.
class SQLWriterOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sql: str

    @field_validator("sql")
    @classmethod
    def clean_sql(cls, value: str) -> str:
        """Strip whitespace and a stray ```sql fence; reject an empty query."""
        value = _FENCE.sub("", value.strip()).strip()
        if not value:
            raise ValueError("the 'sql' field is empty")
        return value


OUTPUT_SCHEMA: dict[str, Any] = SQLWriterOutput.model_json_schema()


# --- Prompt -----------------------------------------------------------------------------


def _bullets(items: list[str]) -> str:
    return "\n".join(f"  {i}. {item}" for i, item in enumerate(items, 1))


def _render_plan(plan: Plan) -> str:
    return render(
        ROLE, "plan",
        interpretation=plan.interpretation,
        tables=", ".join(plan.tables),
        steps=_bullets(plan.steps),
        assumptions="; ".join(plan.assumptions) or "none",
    )


def _outcome(attempt: Attempt) -> str:
    """One line describing what happened to an earlier attempt (data, not instructions)."""
    if attempt.exec_error:
        return f"database error: {attempt.exec_error}"
    if attempt.row_count is None:
        return "not executed"
    text = f"ran and returned {attempt.row_count} row(s)"
    if attempt.verdict == "reject":
        text += f"; the reviewer rejected it: {attempt.feedback or 'no reason given'}"
    elif attempt.verdict == "approve":
        text += "; the reviewer approved it"
    return text


def _problem(last: Attempt) -> str | None:
    """What went wrong with the latest attempt: its database error or the Reviewer's feedback.
    Read from history, not from loose state fields, so it always belongs to that attempt."""
    if last.exec_error:
        return f"database error: {last.exec_error}"
    if last.verdict == "reject":
        return last.feedback or "the reviewer rejected the result"
    return None


def _render_history(history: list[Attempt]) -> str:
    attempts = "\n\n".join(
        render(ROLE, "attempt", number=a.attempt, sql=a.sql or "(none)", outcome=_outcome(a))
        for a in history
    )
    return render(ROLE, "history", attempts=attempts)


def build_prompt(state: QueryState) -> tuple[str, str]:
    """Return (system, user) prompts. Same blocks, same order, for every setup;
    optional blocks are included only when the state has data for them."""
    parts = [render(ROLE, "schema", schema=state["schema_text"])]
    if state.get("hint"):
        parts.append(render(ROLE, "hint", hint=state["hint"]))
    parts.append(render(ROLE, "question", question=state["question"]))
    if state.get("plan"):
        parts.append(_render_plan(state["plan"]))
    if state.get("history"):
        parts.append(_render_history(state["history"]))
        problem = _problem(state["history"][-1])
        if problem:
            parts.append(render(ROLE, "fix", problem=problem))
    return render(ROLE, "system"), "\n\n".join(parts)


# --- Output -----------------------------------------------------------------------------


def parse_output(text: str) -> SQLWriterOutput:
    """Parse and validate the model's reply. Raises ValueError with a short, plain reason."""
    try:
        data = json.loads(_FENCE.sub("", text.strip()))
    except json.JSONDecodeError:
        raise ValueError("the reply was not valid JSON") from None
    try:
        return SQLWriterOutput.model_validate(data)
    except ValidationError as e:
        reasons = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'reply'}: {err['msg']}" for err in e.errors())
        raise ValueError(reasons) from None


def _ask(llm: LLM, system: str, user: str) -> tuple[SQLWriterOutput | None, str, list[CallLog]]:
    """Call the LLM, re-asking once on invalid output. Returns (output or None, last error, calls)."""
    calls: list[CallLog] = []
    prompt, error = user, ""
    for _ in range(MAX_REASKS + 1):
        response = llm.complete(ROLE, system, prompt, schema=OUTPUT_SCHEMA)
        calls.append(response.call)
        try:
            return parse_output(response.text), "", calls
        except ValueError as e:
            error = str(e)
            prompt = user + "\n\n" + render(ROLE, "retry", error=error)
    return None, error, calls


# --- Node -------------------------------------------------------------------------------


def make_sql_writer(llm: LLM) -> Callable[[QueryState], dict]:
    """Build the SQL Writer node for a LangGraph graph."""

    def sql_writer(state: QueryState) -> dict:
        system, user = build_prompt(state)
        try:
            output, error, calls = _ask(llm, system, user)
        except LLMError as e:
            return {"status": "failed", "error": f"SQL Writer: {e}"}
        if output is None:
            return {
                "status": "failed",
                "error": f"SQL Writer returned invalid output twice ({error}).",
                "llm_calls": calls,
            }
        number = state.get("attempt", 0) + 1
        return {
            "sql": output.sql,
            "attempt": number,
            "history": [Attempt(attempt=number, sql=output.sql)],
            "llm_calls": calls,
        }

    return sql_writer
