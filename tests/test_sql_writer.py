"""SQL Writer tests (T2.4). FakeLLM only: no real model, no BIRD data."""

import json

import pytest

from querycrew.agents.sql_writer import OUTPUT_SCHEMA, build_prompt, make_sql_writer, parse_output
from querycrew.llm import FakeLLM, LLMError
from querycrew.state import Attempt, Plan

SCHEMA = "CREATE TABLE member (id INTEGER, name TEXT, spent REAL);"


def base_state(**extra):
    state = {"question": "How many members?", "schema_text": SCHEMA, "hint": None,
             "attempt": 0, "history": [], "llm_calls": []}
    state.update(extra)
    return state


def reply(sql):
    return json.dumps({"sql": sql})


# --- Prompt: one template for every setup -----------------------------------------------


def test_setup_a_prompt_has_only_schema_and_question():
    system, user = build_prompt(base_state())
    assert "single read-only query" in system
    assert SCHEMA in user and "Question: How many members?" in user
    for absent in ("Hint:", "Plan to follow", "Earlier attempts", "last attempt had this problem"):
        assert absent not in user


def test_hint_included_when_present():
    _, user = build_prompt(base_state(hint="spent refers to total spending"))
    assert "Hint: spent refers to total spending" in user
    assert user.index("Hint:") < user.index("Question:")


def test_plan_section_for_setup_c():
    plan = Plan(interpretation="Count all members", tables=["member"],
                steps=["count rows"], assumptions=["every row is a member"])
    _, user = build_prompt(base_state(plan=plan))
    assert "Plan to follow" in user and "1. count rows" in user
    assert "every row is a member" in user


def test_history_and_fix_after_rejection():
    history = [Attempt(attempt=1, sql="SELECT * FROM member", row_count=3,
                       verdict="reject", feedback="Return a count, not rows.")]
    _, user = build_prompt(base_state(attempt=1, history=history))
    assert "Attempt 1:\nSELECT * FROM member" in user
    assert "reviewer rejected it: Return a count, not rows." in user
    assert "last attempt had this problem: Return a count, not rows." in user


def test_fix_uses_latest_attempt_not_stale_state():
    history = [
        Attempt(attempt=1, sql="SELECT x", row_count=1, verdict="reject", feedback="old feedback"),
        Attempt(attempt=2, sql="SELECT bad", exec_error="no such column: bad"),
    ]
    _, user = build_prompt(base_state(attempt=2, history=history, review_feedback="old feedback"))
    assert "last attempt had this problem: database error: no such column: bad" in user


def test_template_is_identical_across_setups():
    # Same data -> same prompt, whichever setup runs it (fairness rule, DESIGN §3.2).
    a = build_prompt(base_state(setup="A"))
    c = build_prompt(base_state(setup="C"))
    assert a == c


# --- Output parsing ---------------------------------------------------------------------


def test_output_schema_is_strict_for_claude():
    assert OUTPUT_SCHEMA["additionalProperties"] is False
    assert OUTPUT_SCHEMA["required"] == ["sql"]
    assert "description" not in OUTPUT_SCHEMA  # no code notes leak into what the model sees


@pytest.mark.parametrize(
    "text, sql",
    [
        ('{"sql": "SELECT 1"}', "SELECT 1"),
        ('{"sql": "  SELECT 1\\n"}', "SELECT 1"),
        ('{"sql": "```sql\\nSELECT 1\\n```"}', "SELECT 1"),
        ('```json\n{"sql": "SELECT 1"}\n```', "SELECT 1"),
    ],
)
def test_parse_cleans_harmless_noise(text, sql):
    assert parse_output(text).sql == sql


@pytest.mark.parametrize("text", ["SELECT 1", '{"query": "SELECT 1"}', '{"sql": "   "}', "[]"])
def test_parse_rejects_unusable_replies(text):
    with pytest.raises(ValueError):
        parse_output(text)


# --- Node ----------------------------------------------------------------------------------


def test_node_returns_only_changed_fields():
    node = make_sql_writer(FakeLLM([reply("SELECT COUNT(*) FROM member")]))
    update = node(base_state())
    assert set(update) == {"sql", "attempt", "history", "llm_calls"}
    assert update["sql"] == "SELECT COUNT(*) FROM member"
    assert update["attempt"] == 1
    assert update["history"] == [Attempt(attempt=1, sql="SELECT COUNT(*) FROM member")]
    assert len(update["llm_calls"]) == 1


def test_node_sends_schema_to_llm():
    llm = FakeLLM([reply("SELECT 1")])
    make_sql_writer(llm)(base_state())
    assert llm.calls[0].role == "sql_writer" and llm.calls[0].schema == OUTPUT_SCHEMA


def test_second_attempt_numbering():
    history = [Attempt(attempt=1, sql="SELECT bad", exec_error="no such column")]
    update = make_sql_writer(FakeLLM([reply("SELECT 2")]))(base_state(attempt=1, history=history))
    assert update["attempt"] == 2 and update["history"][0].attempt == 2


def test_invalid_output_is_re_asked_once_with_the_reason():
    llm = FakeLLM(["not json", reply("SELECT 1")])
    update = make_sql_writer(llm)(base_state())
    assert update["sql"] == "SELECT 1"
    assert len(update["llm_calls"]) == 2  # both calls logged
    assert "could not be used: the reply was not valid JSON" in llm.calls[1].prompt


def test_invalid_output_twice_fails_the_run():
    llm = FakeLLM(["nope", '{"sql": ""}'])
    update = make_sql_writer(llm)(base_state())
    assert update["status"] == "failed"
    assert "invalid output twice" in update["error"]
    assert len(update["llm_calls"]) == 2 and "sql" not in update


def test_llm_failure_fails_the_run():
    class Broken:
        def complete(self, *args, **kwargs):
            raise LLMError("Ollama call failed after 3 tries")

    update = make_sql_writer(Broken())(base_state())
    assert update["status"] == "failed" and "Ollama call failed" in update["error"]


# --- Duplicate-query guard (decided 2026-12-17) ------------------------------------------


from querycrew.agents.sql_writer import find_duplicate, normalize_sql  # noqa: E402


def rejected_history():
    return [Attempt(attempt=1, sql="SELECT name FROM member", row_count=3,
                    verdict="reject", feedback="Count the members.")]


def test_normalize_ignores_layout_and_semicolon_but_not_case():
    assert normalize_sql("SELECT  name\n FROM member ;") == "SELECT name FROM member"
    assert normalize_sql("SELECT 'Ana'") != normalize_sql("SELECT 'ana'")


def test_find_duplicate():
    history = rejected_history()
    assert find_duplicate("select name from member", history) is None  # case differs
    assert find_duplicate("SELECT name\nFROM member;", history).attempt == 1
    assert find_duplicate("SELECT COUNT(*) FROM member", history) is None


def test_fix_block_asks_for_a_different_query():
    _, user = build_prompt(base_state(attempt=1, history=rejected_history()))
    assert "must be different from every earlier attempt" in user


def test_duplicate_is_re_asked_once_and_the_new_query_used():
    llm = FakeLLM([reply("SELECT name FROM member;"), reply("SELECT COUNT(*) FROM member")])
    update = make_sql_writer(llm)(base_state(attempt=1, history=rejected_history()))
    assert update["sql"] == "SELECT COUNT(*) FROM member" and update["attempt"] == 2
    assert len(update["llm_calls"]) == 2  # the guard's call is logged too
    assert "same as attempt 1" in llm.calls[1].prompt
    assert "reviewer rejected it: Count the members." in llm.calls[1].prompt


def test_still_duplicate_after_guard_stops_the_loop():
    # T3.5: no new attempt; route_after_writer then goes to finish (gave_up).
    llm = FakeLLM([reply("SELECT name FROM member")] * 2)
    update = make_sql_writer(llm)(base_state(attempt=1, history=rejected_history()))
    assert update["stop_reason"] == "repeated_query" and len(update["llm_calls"]) == 2
    assert "sql" not in update and "history" not in update and "attempt" not in update


def test_unusable_guard_answer_also_stops_the_loop():
    llm = FakeLLM([reply("SELECT name FROM member"), "junk", "more junk"])
    update = make_sql_writer(llm)(base_state(attempt=1, history=rejected_history()))
    assert update["stop_reason"] == "repeated_query" and len(update["llm_calls"]) == 3
    assert "status" not in update


def test_no_guard_on_first_attempt_or_new_query():
    llm = FakeLLM([reply("SELECT COUNT(*) FROM member")])
    update = make_sql_writer(llm)(base_state(attempt=1, history=rejected_history()))
    assert len(update["llm_calls"]) == 1


# --- Similar-name hint after a missing column or table (T3.5) ----------------------------

TWO_TABLES = ('CREATE TABLE schools (CDSCode TEXT, School TEXT);\n'
              'CREATE TABLE frpm (CDSCode TEXT, "School Type" TEXT, "School Name" TEXT);')


def errored(error):
    return [Attempt(attempt=1, sql="SELECT x FROM schools", exec_error=error)]


def test_fix_names_the_table_that_has_the_missing_column():
    state = base_state(schema_text=TWO_TABLES, attempt=1,
                       history=errored("OperationalError: no such column: School Type"))
    _, user = build_prompt(state)
    assert 'resemble "School Type"' in user and "frpm.School Type" in user


def test_fix_suggests_close_column_names():
    state = base_state(schema_text=TWO_TABLES, attempt=1,
                       history=errored("OperationalError: no such column: T1.SchoolName"))
    _, user = build_prompt(state)
    assert "frpm.School Name" in user


def test_no_similar_names_for_other_errors():
    state = base_state(schema_text=TWO_TABLES, attempt=1,
                       history=errored('OperationalError: near "FORM": syntax error'))
    _, user = build_prompt(state)
    assert "resemble" not in user
