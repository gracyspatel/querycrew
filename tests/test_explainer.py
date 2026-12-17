"""Explainer tests (T4.2): the three status cases, failures, number check. FakeLLM only."""

import json

import pytest

from querycrew.agents.explainer import (
    OUTPUT_SCHEMA, build_prompt, make_explainer, numbers_in, unsupported_numbers,
)
from querycrew.executor import ExecResult, format_preview
from querycrew.llm import FakeLLM, LLMError
from querycrew.prompts import render


def result(rows, columns=("average_spent",)):
    return ExecResult(columns=list(columns), rows=rows, row_count=len(rows),
                      preview=format_preview(list(columns), rows, 20), truncated=False)


def base_state(**extra):
    state = {"question": "What is the average spent per event?", "status": "answered",
             "assumptions": ["Only closed events count."], "exec_result": result([(54.25,)]),
             "sql": "SELECT AVG(spent) FROM budget", "llm_calls": []}
    state.update(extra)
    return state


def reply(answer="The average spent per event is 54.25 dollars, counting only closed events."):
    return json.dumps({"answer": answer})


# --- Prompt -------------------------------------------------------------------------------


def test_answered_prompt_has_question_assumptions_result_but_no_sql():
    system, user = build_prompt(base_state())
    assert "Use only values that appear in the result" in system and "Do not mention SQL" in system
    assert "Question: What is the average spent per event?" in user
    assert "- Only closed events count." in user
    assert "Result (1 row(s) in total):\naverage_spent\n54.25" in user
    assert "checked and accepted" in user and "NOT accepted" not in user
    assert "SELECT" not in user  # the Explainer never sees the SQL (DESIGN §3.4)


def test_gave_up_prompt_asks_for_an_unverified_label():
    _, user = build_prompt(base_state(status="gave_up"))
    assert "NOT accepted" in user and "unverified" in user and "checked and accepted" not in user


def test_no_assumptions_block_when_there_are_none():
    _, user = build_prompt(base_state(assumptions=[]))
    assert "Assumptions made" not in user


def test_schema_is_strict():
    assert OUTPUT_SCHEMA["additionalProperties"] is False
    assert list(OUTPUT_SCHEMA["properties"]) == ["answer"] and "description" not in OUTPUT_SCHEMA


# --- Node ---------------------------------------------------------------------------------


def test_answered_uses_the_llm():
    llm = FakeLLM([reply()])
    update = make_explainer(llm)(base_state())
    assert set(update) == {"final_answer", "llm_calls"}
    assert update["final_answer"].startswith("The average spent per event is 54.25")
    assert llm.calls[0].role == "explainer" and llm.calls[0].schema == OUTPUT_SCHEMA


def test_gave_up_with_a_result_uses_the_llm():
    llm = FakeLLM([reply("No reliable answer was found. The last, unverified attempt returned 54.25.")])
    update = make_explainer(llm)(base_state(status="gave_up"))
    assert "unverified" in update["final_answer"] and len(update["llm_calls"]) == 1


@pytest.mark.parametrize(
    "state_change, block",
    [
        ({"status": "failed"}, "failed"),
        ({"status": "gave_up", "exec_result": ExecResult(exec_error="no such column: x",
                                                         error_kind="sql_error")}, "no_result"),
        ({"status": "gave_up", "exec_result": None}, "no_result"),
    ],
)
def test_fixed_message_without_an_llm_call(state_change, block):
    llm = FakeLLM([])  # any call would fail the test
    update = make_explainer(llm)(base_state(**state_change))
    assert update == {"final_answer": render("explainer", block)} and llm.calls == []


def test_invalid_output_twice_keeps_status_and_records_the_error():
    update = make_explainer(FakeLLM(["nope", '{"answer": " "}']))(base_state())
    assert "status" not in update  # the run's status and score are not touched
    assert update["final_answer"] == render("explainer", "explainer_failed")
    assert "invalid output twice" in update["explainer_error"] and len(update["llm_calls"]) == 2


def test_llm_failure_keeps_status_and_records_the_error():
    class Broken:
        def complete(self, *args, **kwargs):
            raise LLMError("Ollama call failed after retries")

    update = make_explainer(Broken())(base_state())
    assert "status" not in update and update["explainer_error"].startswith("Explainer:")


def test_refuses_to_run_before_finish():
    with pytest.raises(ValueError):
        make_explainer(FakeLLM([]))(base_state(status="running"))


# --- Number check (diagnostic) ------------------------------------------------------------


def test_numbers_in():
    assert numbers_in("Spent 1,234.50 on 3 events in 2019 (avg -2.5); id rec0Q9") == ["1234.50", "3", "2019", "-2.5"]


@pytest.mark.parametrize(
    "answer, unsupported",
    [
        ("The average is 54.25.", []),                       # exact
        ("About 54.3 dollars.", []),                          # rounded half up (round() would give 54.2)
        ("About 54.2 dollars.", []),                          # rounded half to even
        ("About 54.4 dollars.", ["54.4"]),                    # more than half a unit off
        ("90.5% of schools qualify.", []),                    # 0.904907... written as a percentage
        ("The average is 61.7.", ["61.7"]),                   # not in any source
        ("Of the 2 events, 54.25 was spent.", []),            # 2 comes from the question
    ],
)
def test_unsupported_numbers(answer, unsupported):
    sources = ["average_spent\n54.25\n0.904907975", "Which 2 events spent the most?"]
    assert unsupported_numbers(answer, sources) == unsupported
