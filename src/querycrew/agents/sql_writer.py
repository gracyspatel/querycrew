"""SQL Writer agent (DESIGN.md §3.2): question + schema (+ plan, history, feedback) -> one SQL query.

The node returns only the fields it changes: `sql`, `attempt`, `history` (a new
Attempt), `llm_calls`; or `status = "failed"` and `error` if it cannot get a
usable answer; or `stop_reason = "repeated_query"` if it keeps repeating an
earlier query (no new attempt). Invalid output is re-asked once with the problem explained
(DESIGN §3); a second invalid answer fails the run.
"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, field_validator

from querycrew.agents.structured import ask_structured, output_schema, parse_json_output, strip_fence
from querycrew.llm import LLM, LLMError
from querycrew.prompts import plan_fields, render
from querycrew.schema import similar_names
from querycrew.state import Attempt, Plan, QueryState

ROLE = "sql_writer"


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
        value = strip_fence(value)
        if not value:
            raise ValueError("the 'sql' field is empty")
        return value


OUTPUT_SCHEMA: dict[str, Any] = output_schema(SQLWriterOutput)


# --- Prompt -----------------------------------------------------------------------------


def _render_plan(plan: Plan) -> str:
    return render(ROLE, "plan", **plan_fields(plan))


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


def _problem(last: Attempt, schema: str) -> str | None:
    """What went wrong with the latest attempt: its database error or the Reviewer's feedback.
    Read from history, not from loose state fields, so it always belongs to that attempt.
    For a missing column or table, the closest real names from the schema are added
    (decided 2026-12-17, T3.5): SQLite's bare error doesn't say what does exist."""
    if last.exec_error:
        problem = f"database error: {last.exec_error}"
        similar = similar_names(last.exec_error, schema)
        if similar:
            missing, names = similar
            problem += "\n" + render(ROLE, "similar", missing=missing, names=", ".join(names))
        return problem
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
        problem = _problem(state["history"][-1], state["schema_text"])
        if problem:
            parts.append(render(ROLE, "fix", problem=problem))
    return render(ROLE, "system"), "\n\n".join(parts)


# --- Output -----------------------------------------------------------------------------


def parse_output(text: str) -> SQLWriterOutput:
    """Parse and validate the model's reply. Raises ValueError with a short, plain reason."""
    return parse_json_output(text, SQLWriterOutput)


def normalize_sql(sql: str) -> str:
    """Compare queries ignoring whitespace layout and a trailing semicolon. Case is kept:
    string values in SQL are case-sensitive, so 'ana' and 'Ana' are different queries."""
    return " ".join(sql.split()).rstrip(";").rstrip()


def find_duplicate(sql: str, history: list[Attempt]) -> Attempt | None:
    """The most recent earlier attempt with the same query, if any."""
    target = normalize_sql(sql)
    return next((a for a in reversed(history) if a.sql and normalize_sql(a.sql) == target), None)


# --- Node -------------------------------------------------------------------------------


def make_sql_writer(llm: LLM) -> Callable[[QueryState], dict]:
    """Build the SQL Writer node for a LangGraph graph."""

    def sql_writer(state: QueryState) -> dict:
        system, user = build_prompt(state)

        def ask(prompt: str):
            return ask_structured(
                llm, ROLE, system, prompt, SQLWriterOutput,
                retry_message=lambda reason: render(ROLE, "retry", error=reason),
            )

        try:
            output, error, calls = ask(user)
        except LLMError as e:
            return {"status": "failed", "error": f"SQL Writer: {e}"}
        if output is None:
            return {
                "status": "failed",
                "error": f"SQL Writer returned invalid output twice ({error}).",
                "llm_calls": calls,
            }

        # Duplicate-query guard (decided 2026-12-17): re-running a query that was already
        # tried can never help, so ask once for a different one before executing.
        history = state.get("history") or []
        duplicate = find_duplicate(output.sql, history)
        if duplicate is not None:
            nudge = render(ROLE, "duplicate", number=duplicate.attempt, outcome=_outcome(duplicate))
            try:
                second, _, more_calls = ask(user + "\n\n" + nudge)
            except LLMError as e:
                return {"status": "failed", "error": f"SQL Writer: {e}", "llm_calls": calls}
            calls += more_calls
            # Stuck-loop stop (T3.5): still a repeat (or unusable) after the re-ask. Running
            # it again would give the same result and, at temperature 0, the same verdict,
            # so stop here. No new attempt is added; finish() then sets gave_up.
            if second is None or find_duplicate(second.sql, history) is not None:
                return {"stop_reason": "repeated_query", "llm_calls": calls}
            output = second

        number = state.get("attempt", 0) + 1
        return {
            "sql": output.sql,
            "attempt": number,
            "history": [Attempt(attempt=number, sql=output.sql)],
            "llm_calls": calls,
        }

    return sql_writer
