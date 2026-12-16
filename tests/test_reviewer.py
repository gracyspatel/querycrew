"""Reviewer tests (T3.1) and the shared structured-output helper. FakeLLM only."""

import json

import pytest

from querycrew.agents.reviewer import OUTPUT_SCHEMA, build_prompt, make_reviewer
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


def reply(verdict, reason="Looks right.", feedback=""):
    return json.dumps({"reason": reason, "verdict": verdict, "feedback": feedback})


# --- Prompt ------------------------------------------------------------------------------


def test_prompt_shows_question_sql_and_result():
    system, user = build_prompt(base_state())
    assert "Never write SQL" in system and "Reject only when you can name a specific problem" in system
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


def test_refuses_a_failed_result():
    failed = ExecResult(exec_error="no such column", error_kind="sql_error")
    with pytest.raises(ValueError):
        build_prompt(base_state(exec_result=failed))


# --- Output --------------------------------------------------------------------------------


def test_schema_is_strict_and_reason_comes_first():
    assert OUTPUT_SCHEMA["additionalProperties"] is False
    assert list(OUTPUT_SCHEMA["properties"]) == ["reason", "verdict", "feedback"]
    assert OUTPUT_SCHEMA["properties"]["verdict"]["enum"] == ["approve", "reject"]
    assert "description" not in OUTPUT_SCHEMA


@pytest.mark.parametrize(
    "text",
    [
        reply("maybe"),                              # not a valid verdict
        reply("reject", feedback=""),                # reject needs feedback
        reply("approve", reason="  "),               # reason always required
        '{"verdict": "approve", "feedback": ""}',   # missing reason
    ],
)
def test_invalid_replies_rejected(text):
    with pytest.raises(ValueError):
        parse_json_output(text, ReviewerOutput)


# --- Node -----------------------------------------------------------------------------------


def test_approve_updates_latest_attempt():
    update = make_reviewer(FakeLLM([reply("approve", "It filters on Ana.")]))(base_state())
    assert set(update) == {"verdict", "review_feedback", "history", "llm_calls"}
    assert update["verdict"] == "approve" and update["review_feedback"] is None
    merged = merge_history(base_state()["history"], update["history"])
    assert merged == [Attempt(attempt=1, sql="SELECT name FROM member WHERE name = 'Ana'",
                              row_count=1, verdict="approve", reason="It filters on Ana.")]


def test_reject_carries_feedback():
    llm = FakeLLM([reply("reject", "Returns all rows.", "Filter to members named Ana.")])
    update = make_reviewer(llm)(base_state(exec_result=result([("Ana",), ("Ben",)])))
    assert update["verdict"] == "reject"
    assert update["review_feedback"] == "Filter to members named Ana."
    assert update["history"][0].feedback == "Filter to members named Ana."
    assert llm.calls[0].role == "reviewer" and llm.calls[0].schema == OUTPUT_SCHEMA


def test_invalid_reply_is_re_asked_once():
    llm = FakeLLM([reply("reject", feedback=""), reply("approve")])
    update = make_reviewer(llm)(base_state())
    assert update["verdict"] == "approve" and len(update["llm_calls"]) == 2
    assert "required when rejecting" in llm.calls[1].prompt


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
