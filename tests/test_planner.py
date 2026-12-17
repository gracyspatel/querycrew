"""Planner tests (T4.1): prompt, output validation, table check, node. FakeLLM only."""

import json

import pytest

from querycrew.agents.planner import OUTPUT_SCHEMA, PlannerOutput, build_prompt, make_planner, match_tables
from querycrew.agents.structured import parse_json_output
from querycrew.llm import FakeLLM, LLMError
from querycrew.state import Plan

SCHEMA = 'CREATE TABLE member (id INTEGER, name TEXT);\nCREATE TABLE "Event" (id INTEGER, status TEXT);'


def base_state(**extra):
    state = {"question": "How many members are there?", "hint": None, "schema_text": SCHEMA,
             "attempt": 0, "history": [], "llm_calls": []}
    state.update(extra)
    return state


def reply(tables=("member",), assumptions=()):
    return json.dumps({"interpretation": "Count all rows of member.", "tables": list(tables),
                       "steps": ["count rows of member"], "assumptions": list(assumptions)})


# --- Prompt -------------------------------------------------------------------------------


def test_prompt_has_schema_question_and_optional_hint():
    system, user = build_prompt(base_state())
    assert "You do not write SQL" in system and "Do not write SQL anywhere" in system
    assert SCHEMA in user and "Question: How many members are there?" in user
    assert "Hint:" not in user
    _, user = build_prompt(base_state(hint="members are rows of member"))
    assert "Hint: members are rows of member" in user


# --- Output -------------------------------------------------------------------------------


def test_schema_is_strict_and_in_plan_order():
    assert OUTPUT_SCHEMA["additionalProperties"] is False
    assert list(OUTPUT_SCHEMA["properties"]) == ["interpretation", "tables", "steps", "assumptions"]
    assert "description" not in OUTPUT_SCHEMA  # no docstring leaking into the schema


@pytest.mark.parametrize(
    "text",
    [
        json.dumps({"interpretation": " ", "tables": ["member"], "steps": ["x"], "assumptions": []}),
        json.dumps({"interpretation": "x", "tables": [], "steps": ["x"], "assumptions": []}),
        json.dumps({"interpretation": "x", "tables": ["member"], "steps": [], "assumptions": []}),
        json.dumps({"interpretation": "x", "tables": ["member"], "steps": ["x"]}),  # missing field
        json.dumps({"interpretation": "x", "tables": ["member"], "steps": ["x"], "assumptions": [],
                    "sql": "SELECT 1"}),  # extra field
    ],
)
def test_invalid_plans_rejected(text):
    with pytest.raises(ValueError):
        parse_json_output(text, PlannerOutput)


def test_blank_items_dropped():
    out = parse_json_output(reply(tables=("member", " "), assumptions=("", "none needed")), PlannerOutput)
    assert out.tables == ["member"] and out.assumptions == ["none needed"]


def test_match_tables_fixes_case_and_quotes_and_drops_duplicates():
    assert match_tables(["MEMBER", "`event`", "member"], SCHEMA) == (["member", "Event"], [])
    assert match_tables(["member", "members"], SCHEMA) == (["member"], ["members"])


# --- Node ---------------------------------------------------------------------------------


def test_node_returns_plan_and_assumptions():
    llm = FakeLLM([reply(tables=("Member",), assumptions=("count every row",))])
    update = make_planner(llm)(base_state())
    assert set(update) == {"plan", "assumptions", "llm_calls"}
    assert update["plan"] == Plan(interpretation="Count all rows of member.", tables=["member"],
                                  steps=["count rows of member"], assumptions=["count every row"])
    assert update["assumptions"] == ["count every row"]
    assert llm.calls[0].role == "planner" and llm.calls[0].schema == OUTPUT_SCHEMA


def test_unknown_table_is_re_asked_once_with_the_names():
    llm = FakeLLM([reply(tables=("members",)), reply(tables=("member",))])
    update = make_planner(llm)(base_state())
    assert update["plan"].tables == ["member"] and len(update["llm_calls"]) == 2
    assert "not in the schema: members" in llm.calls[1].prompt
    assert "The tables in the schema are: member, Event" in llm.calls[1].prompt


def test_unknown_table_twice_fails_the_run():
    llm = FakeLLM([reply(tables=("members",)), reply(tables=("people",))])
    update = make_planner(llm)(base_state())
    assert update["status"] == "failed" and "not in the schema twice: people" in update["error"]
    assert len(update["llm_calls"]) == 2 and "plan" not in update


def test_invalid_output_twice_fails_the_run():
    update = make_planner(FakeLLM(["nope", "still nope"]))(base_state())
    assert update["status"] == "failed" and "invalid output twice" in update["error"]
    assert len(update["llm_calls"]) == 2


def test_llm_failure_fails_the_run_and_keeps_logged_calls():
    script = iter([reply(tables=("members",))])

    def answer(role, system, prompt):
        try:
            return next(script)
        except StopIteration:
            raise LLMError("Ollama call failed after retries") from None

    update = make_planner(FakeLLM(answer))(base_state())
    assert update["status"] == "failed" and update["error"].startswith("Planner:")
    assert len(update["llm_calls"]) == 1  # the first call is still logged
