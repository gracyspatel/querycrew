"""Config tests (T2.1). They pass a dict, so the real .env is never read."""

import pytest

from querycrew.config import REPO_ROOT, ConfigError, load_config


def test_defaults_match_decisions():
    cfg = load_config({})
    assert cfg.llm_provider == "ollama" and cfg.model == "qwen2.5-coder:14b"
    assert cfg.claude_effort == "medium"
    assert cfg.ollama_num_ctx == 16_384
    assert cfg.max_attempts == 3
    assert (cfg.exec_timeout_s, cfg.gold_timeout_s) == (10.0, 30.0)
    assert cfg.data_dir == REPO_ROOT / "data/raw"
    assert cfg.schema_style == "rich"  # T3.6
    assert cfg.max_output_tokens == 4_096  # T4.4
    assert cfg.reviewer_sees_plan is True
    assert load_config({"REVIEWER_SEES_PLAN": "false"}).reviewer_sees_plan is False


def test_reviewer_sees_plan_rejects_bad_values():
    with pytest.raises(ConfigError, match="REVIEWER_SEES_PLAN"):
        load_config({"REVIEWER_SEES_PLAN": "maybe"})
    assert load_config({"SCHEMA_STYLE": "plain"}).schema_style == "plain"


def test_anthropic_provider_uses_claude_model():
    cfg = load_config({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-test"})
    assert cfg.model == "claude-haiku-5-5"


@pytest.mark.parametrize("key", [None, "", "your-api-key-here"])
def test_anthropic_requires_a_real_key(key):
    env = {"LLM_PROVIDER": "anthropic"}
    if key is not None:
        env["ANTHROPIC_API_KEY"] = key
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        load_config(env)


def test_key_error_message_never_contains_the_key():
    with pytest.raises(ConfigError) as info:
        load_config({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "your-api-key-here"})
    assert "your-api-key-here" not in str(info.value)


@pytest.mark.parametrize(
    "env",
    [
        {"LLM_PROVIDER": "olama"},
        {"CLAUDE_EFFORT": "xhigh"},  # thinking can't be off above "high" (D10)
        {"MAX_ATTEMPTS": "three"},
        {"MAX_ATTEMPTS": "0"},
        {"OLLAMA_NUM_CTX": "2048"},  # below Ollama's default would cut prompts
        {"EXEC_TIMEOUT_S": "-1"},
        {"SCHEMA_STYLE": "fancy"},
    ],
)
def test_bad_values_fail_clearly(env):
    with pytest.raises(ConfigError, match=next(iter(env))):
        load_config(env)


def test_numbers_parsed():
    cfg = load_config({"MAX_ATTEMPTS": "2", "EXEC_TIMEOUT_S": "5.5", "PREVIEW_ROWS": ""})
    assert cfg.max_attempts == 2 and cfg.exec_timeout_s == 5.5 and cfg.preview_rows == 20


def test_config_is_read_only():
    cfg = load_config({})
    with pytest.raises(AttributeError):
        cfg.max_attempts = 5
