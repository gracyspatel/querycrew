"""Reviewer tests (T3.1) and the shared structured-output helper. FakeLLM only."""

import json

import pytest

from querycrew.agents.reviewer import OUTPUT_SCHEMA, Check, build_prompt, make_reviewer, verdict_from_checks
from querycrew.agents.structured import parse_json_output
from querycrew.agents.reviewer import ReviewerOutput
from querycrew.executor import ExecResult, format_preview
from querycrew.llm import FakeLLM, LLMError
from querycrew.state import Attempt, Plan, merge_history

SCHEMA = "CREATE TABLE member (id INTEGER, name TEXT);"


def result(rows, columns=("name",)):
    return ExecResult(columns=list(columns), rows=rows, row_count=len(rows),
                      preview=format_preview(list(columns), rows, 20))


def base_state(**extra):
    state = {"question": "Which members are called Ana?", "schema_text": SCHEMA, "hint": None,
             "sql": "SELECT name FROM member WHERE name = 'Ana'",
             "exec_result": result([("Ana",)]), "attempt": 1,
             "history": [Attempt(attempt=1, sql="SELECT name FROM member WHERE name = 'Ana'", row_count=1)],
             "llm_calls": []}
    state.update(extra)
    return state


def check(requirement="Only members named Ana", evidence="WHERE name = 'Ana'", met=True):
    return {"requirement": requirement, "evidence": evidence, "met": met}


def reply(*checks):
    return json.dumps({"checks": list(checks) or [check()]})


# --- Prompt ------------------------------------------------------------------------------


def test_prompt_shows_question_sql_and_result():
    system, user = build_prompt(base_state())
    assert "Never write SQL" in system and "list every requirement" in system
    assert "Mark a requirement as not met only when you can say exactly what is wrong" in system
    assert "Question: Which members are called Ana?" in user
    assert "SELECT name FROM member WHERE name = 'Ana'" in user
    assert "Result (1 row(s) in total):\nname\nAna" in user
    assert "Plan the query" not in user and "Hint:" not in user


def test_prompt_marks_empty_and_truncated_results():
    _, user = build_prompt(base_state(exec_result=result([])))
    assert "Result (0 row(s) in total)" in user and "(0 rows)" in user
    many = ExecResult(columns=["n"], rows=[(i,) for i in range(30)], row_count=30,
                      preview=format_preview(["n"], [(i,) for i in range(30)], 20), truncated=True)
    _, user = build_prompt(base_state(exec_result=many))
    assert "30 row(s) in total" in user and "showing 20 of 30 rows" in user


def test_plan_and_hint_blocks_when_present():
    plan = Plan(interpretation="Members named Ana", tables=["member"], steps=["filter by name"])
    _, user = build_prompt(base_state(plan=plan, hint="name is the first name"))
    assert "Plan the query was meant to follow" in user and "1. filter by name" in user
    assert "Hint: name is the first name" in user


def test_plan_block_can_be_hidden():
    plan = Plan(interpretation="Members named Ana", tables=["member"], steps=["filter by name"])
    _, user = build_prompt(base_state(plan=plan), include_plan=False)
    assert "Plan the query was meant to follow" not in user and "Question:" in user


def test_refuses_a_failed_result():
    failed = ExecResult(exec_error="no such column", error_kind="sql_error")
    with pytest.raises(ValueError):
        build_prompt(base_state(exec_result=failed))


# --- Output --------------------------------------------------------------------------------


def test_schema_is_strict_inlined_and_evidence_before_met():
    assert OUTPUT_SCHEMA["additionalProperties"] is False
    assert list(OUTPUT_SCHEMA["properties"]) == ["checks"]
    item = OUTPUT_SCHEMA["properties"]["checks"]["items"]
    assert "$ref" not in json.dumps(OUTPUT_SCHEMA) and "$defs" not in OUTPUT_SCHEMA  # inlined
    assert item["additionalProperties"] is False
    assert list(item["properties"]) == ["requirement", "evidence", "met"]  # explain, then decide
    assert "description" not in OUTPUT_SCHEMA and "description" not in item


@pytest.mark.parametrize(
    "text",
    [
        '{"checks": []}',                                         # at least one check
        reply(check(evidence="  ")),                              # evidence required
        reply(check(requirement="")),                             # requirement required
        '{"checks": [{"requirement": "x", "evidence": "y"}]}',    # met missing
        '{"verdict": "approve"}',                                 # old format
    ],
)
def test_invalid_replies_rejected(text):
    with pytest.raises(ValueError):
        parse_json_output(text, ReviewerOutput)


def test_verdict_comes_from_the_checks():
    ok, wrong = Check(**check()), Check(**check("One number", "Lists rows; count them instead", False))
    assert verdict_from_checks([ok, ok]) == ("approve", "All 2 requirements met.", None)
    verdict, reason, feedback = verdict_from_checks([ok, wrong])
    assert verdict == "reject" and reason == "1 of 2 requirements not met."
    assert feedback == "- One number: Lists rows; count them instead"


# --- Node -----------------------------------------------------------------------------------


def test_approve_updates_latest_attempt():
    update = make_reviewer(FakeLLM([reply(check())]))(base_state())
    assert set(update) == {"verdict", "review_feedback", "history", "llm_calls"}
    assert update["verdict"] == "approve" and update["review_feedback"] is None
    merged = merge_history(base_state()["history"], update["history"])
    assert merged == [Attempt(attempt=1, sql="SELECT name FROM member WHERE name = 'Ana'",
                              row_count=1, verdict="approve", reason="All 1 requirements met.")]


def test_reject_carries_feedback():
    llm = FakeLLM([reply(check(), check("Only members named Ana", "Returns Ben too; filter on name = Ana", False))])
    update = make_reviewer(llm)(base_state(exec_result=result([("Ana",), ("Ben",)])))
    assert update["verdict"] == "reject"
    expected = "- Only members named Ana: Returns Ben too; filter on name = Ana"
    assert update["review_feedback"] == expected and update["history"][0].feedback == expected
    assert llm.calls[0].role == "reviewer" and llm.calls[0].schema == OUTPUT_SCHEMA


def test_invalid_reply_is_re_asked_once():
    llm = FakeLLM(['{"checks": []}', reply(check())])
    update = make_reviewer(llm)(base_state())
    assert update["verdict"] == "approve" and len(update["llm_calls"]) == 2
    assert "checks" in llm.calls[1].prompt  # the problem is explained in the re-ask


def test_invalid_twice_fails_the_run():
    update = make_reviewer(FakeLLM(["nope", "still nope"]))(base_state())
    assert update["status"] == "failed" and "Reviewer returned invalid output twice" in update["error"]
    assert len(update["llm_calls"]) == 2


def test_llm_failure_fails_the_run():
    class Broken:
        def complete(self, *args, **kwargs):
            raise LLMError("Claude call failed after retries")

    update = make_reviewer(Broken())(base_state())
    assert update["status"] == "failed" and update["error"].startswith("Reviewer:")
