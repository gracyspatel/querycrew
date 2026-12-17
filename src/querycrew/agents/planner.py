"""Planner agent (DESIGN.md §3.1, Setup C only): question + schema + hint -> a Plan.

The Planner writes no SQL. Its plan is shown to the SQL Writer and the Reviewer.
The node returns only the fields it changes: `plan`, `assumptions`, `llm_calls`;
or `status = "failed"` and `error`.

Table check (decided 2026-12-17, T4.1): every table in the plan must exist in the
schema. Names are matched ignoring case and quotes, and rewritten to the schema's
spelling. Unknown tables get one re-ask that names them; unknown tables again (or
an unusable reply) fail the run, like any invalid output twice (DESIGN §3).
"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from querycrew.agents.structured import ask_structured, output_schema
from querycrew.llm import LLM, LLMError
from querycrew.prompts import render
from querycrew.schema import schema_names
from querycrew.state import Plan, QueryState

ROLE = "planner"


# What the Planner must return. A separate model from state.Plan on purpose: no class
# docstring (Pydantic would copy it into the JSON schema the model sees) and
# extra="forbid" (Claude's structured outputs need `additionalProperties: false`).
class PlannerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interpretation: str
    tables: list[str] = Field(min_length=1)
    steps: list[str] = Field(min_length=1)
    assumptions: list[str]

    @field_validator("interpretation")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be empty")
        return value

    @field_validator("tables", "steps", "assumptions")
    @classmethod
    def clean_items(cls, values: list[str]) -> list[str]:
        """Strip items and drop empty ones (an empty `assumptions` list is fine)."""
        return [v.strip() for v in values if v.strip()]


OUTPUT_SCHEMA: dict[str, Any] = output_schema(PlannerOutput)


def build_prompt(state: QueryState) -> tuple[str, str]:
    """Return (system, user). The hint block is included only when there is a hint."""
    parts = [render(ROLE, "schema", schema=state["schema_text"])]
    if state.get("hint"):
        parts.append(render(ROLE, "hint", hint=state["hint"]))
    parts.append(render(ROLE, "question", question=state["question"]))
    return render(ROLE, "system"), "\n\n".join(parts)


def match_tables(tables: list[str], schema: str) -> tuple[list[str], list[str]]:
    """Split plan tables into (known, in the schema's spelling, without duplicates; unknown)."""
    real = {name.lower(): name for name in schema_names(schema)}
    known: list[str] = []
    unknown: list[str] = []
    for table in tables:
        name = real.get(table.strip().strip('`"[]').lower())
        if name is None:
            unknown.append(table)
        elif name not in known:
            known.append(name)
    return known, unknown


def make_planner(llm: LLM) -> Callable[[QueryState], dict]:
    """Build the Planner node for a LangGraph graph."""

    def planner(state: QueryState) -> dict:
        system, user = build_prompt(state)

        def ask(prompt: str):
            return ask_structured(
                llm, ROLE, system, prompt, PlannerOutput,
                retry_message=lambda reason: render(ROLE, "retry", error=reason),
            )

        calls: list = []  # every call is logged, even when the run fails part-way
        try:
            output, error, calls = ask(user)
            if output is None:
                return {"status": "failed", "llm_calls": calls,
                        "error": f"Planner returned invalid output twice ({error})."}
            known, unknown = match_tables(output.tables, state["schema_text"])
            if unknown:
                note = render(ROLE, "unknown_tables", unknown=", ".join(unknown),
                              known=", ".join(schema_names(state["schema_text"])))
                output, error, more = ask(user + "\n\n" + note)
                calls += more
                if output is None:
                    return {"status": "failed", "llm_calls": calls,
                            "error": f"Planner returned invalid output twice ({error})."}
                known, unknown = match_tables(output.tables, state["schema_text"])
                if unknown:
                    return {"status": "failed", "llm_calls": calls,
                            "error": f"Planner named tables not in the schema twice: {', '.join(unknown)}."}
        except LLMError as e:
            return {"status": "failed", "error": f"Planner: {e}", "llm_calls": calls}

        plan = Plan(interpretation=output.interpretation, tables=known,
                    steps=output.steps, assumptions=output.assumptions)
        return {"plan": plan, "assumptions": plan.assumptions, "llm_calls": calls}

    return planner
