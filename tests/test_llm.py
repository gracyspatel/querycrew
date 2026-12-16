"""llm.py tests (T2.1). No real API, no Ollama: providers get stub clients."""

import logging
from types import SimpleNamespace

import anthropic
import httpx2
import ollama
import pytest

from querycrew.config import load_config
from querycrew.llm import (
    AnthropicLLM,
    FakeLLM,
    LLMError,
    OllamaLLM,
    claude_cost_usd,
    make_llm,
)

# --- Cost ------------------------------------------------------------------------------


def test_haiku_cost():
    # 4,000 input tokens * $0.10/M + 400 output * $0.50/M = $0.0004 + $0.0002
    assert claude_cost_usd("claude-haiku-5-5", 4_000, 400) == pytest.approx(0.0006)


def test_unknown_model_price_is_an_error():
    with pytest.raises(LLMError):
        claude_cost_usd("claude-unknown", 1, 1)


# --- FakeLLM -----------------------------------------------------------------------------


def test_fake_returns_answers_in_order_and_records_calls():
    llm = FakeLLM(["SELECT 1", "SELECT 2"])
    assert llm.complete("writer", "sys", "q1").text == "SELECT 1"
    assert llm.complete("writer", "sys", "q2", schema={"type": "object"}).text == "SELECT 2"
    assert [c.prompt for c in llm.calls] == ["q1", "q2"]
    assert llm.calls[1].schema == {"type": "object"}


def test_fake_runs_out_loudly():
    with pytest.raises(LLMError):
        FakeLLM([]).complete("writer", "sys", "q")


def test_fake_accepts_a_function():
    llm = FakeLLM(lambda role, system, prompt: f"{role}:{prompt}")
    assert llm.complete("reviewer", "s", "x").text == "reviewer:x"


# --- Ollama ------------------------------------------------------------------------------


def ollama_reply(text="SELECT 1", done_reason="stop"):
    return SimpleNamespace(message=SimpleNamespace(content=text), prompt_eval_count=120,
                           eval_count=8, done_reason=done_reason)


class StubOllama:
    """Raises the given errors in order, then answers."""

    def __init__(self, errors=(), reply=None):
        self.errors = list(errors)
        self.reply = reply or ollama_reply()
        self.kwargs = []

    def chat(self, **kwargs):
        self.kwargs.append(kwargs)
        if self.errors:
            raise self.errors.pop(0)
        return self.reply


def make_ollama(client, max_retries=2):
    waits = []
    llm = OllamaLLM("qwen2.5-coder:14b", 16_384, max_retries, 512, client=client, sleep=waits.append)
    return llm, waits


def test_ollama_request_and_call_log():
    client = StubOllama()
    llm, _ = make_ollama(client)
    result = llm.complete("writer", "You write SQL.", "How many?", schema={"type": "object"})
    sent = client.kwargs[0]
    assert sent["options"] == {"temperature": 0, "num_ctx": 16_384, "num_predict": 512}
    assert sent["format"] == {"type": "object"}
    assert sent["messages"][0] == {"role": "system", "content": "You write SQL."}
    assert result.text == "SELECT 1"
    assert (result.call.input_tokens, result.call.output_tokens, result.call.cost_usd) == (120, 8, 0.0)


def test_ollama_retries_with_backoff_then_succeeds():
    client = StubOllama(errors=[ConnectionError("down"), ollama.ResponseError("busy", 503)])
    llm, waits = make_ollama(client)
    assert llm.complete("writer", "s", "p").text == "SELECT 1"
    assert waits == [1.0, 2.0]  # exponential backoff
    assert len(client.kwargs) == 3


def test_ollama_gives_up_after_max_retries():
    client = StubOllama(errors=[ConnectionError("down")] * 3)
    llm, waits = make_ollama(client)
    with pytest.raises(LLMError, match="3 tries"):
        llm.complete("writer", "s", "p")
    assert len(waits) == 2


def test_ollama_client_error_not_retried():
    client = StubOllama(errors=[ollama.ResponseError("model not found", 404)])
    llm, waits = make_ollama(client)
    with pytest.raises(LLMError, match="404"):
        llm.complete("writer", "s", "p")
    assert waits == [] and len(client.kwargs) == 1


def test_ollama_cut_off_answer_is_an_error():
    llm, _ = make_ollama(StubOllama(reply=ollama_reply(done_reason="length")))
    with pytest.raises(LLMError, match="cut off"):
        llm.complete("writer", "s", "p")


# --- Anthropic ---------------------------------------------------------------------------


def claude_reply(text="SELECT 1", stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=4_000, output_tokens=400),
    )


class StubAnthropic:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.kwargs = reply or claude_reply(), error, []
        self.messages = self

    def create(self, **kwargs):
        self.kwargs.append(kwargs)
        if self.error:
            raise self.error
        return self.reply


def make_claude(client):
    return AnthropicLLM("claude-haiku-5-5", "medium", 2, 512, client=client)


def test_claude_request_follows_d10():
    client = StubAnthropic()
    make_claude(client).complete("writer", "You write SQL.", "How many?")
    sent = client.kwargs[0]
    assert sent["thinking"] == {"type": "disabled"}
    assert sent["output_config"] == {"effort": "medium"}
    assert "temperature" not in sent and "top_p" not in sent and "top_k" not in sent
    assert sent["system"] == "You write SQL." and sent["max_tokens"] == 512


def test_claude_schema_becomes_structured_output():
    client = StubAnthropic()
    make_claude(client).complete("reviewer", "s", "p", schema={"type": "object"})
    assert client.kwargs[0]["output_config"]["format"] == {
        "type": "json_schema", "schema": {"type": "object"}
    }


def test_claude_call_log_has_tokens_and_cost():
    result = make_claude(StubAnthropic()).complete("writer", "s", "p")
    assert result.text == "SELECT 1"
    assert (result.call.input_tokens, result.call.output_tokens) == (4_000, 400)
    assert result.call.cost_usd == pytest.approx(0.0006)


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_claude_unusable_answers_raise(stop_reason):
    with pytest.raises(LLMError, match=stop_reason.replace("max_tokens", "cut off")):
        make_claude(StubAnthropic(reply=claude_reply(stop_reason=stop_reason))).complete("w", "s", "p")


def test_claude_api_error_becomes_llm_error():
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com"))
    with pytest.raises(LLMError, match="APIConnectionError"):
        make_claude(StubAnthropic(error=error)).complete("writer", "s", "p")


def test_logs_have_no_prompt_text(caplog):
    with caplog.at_level(logging.INFO, logger="querycrew.llm"):
        make_claude(StubAnthropic(reply=claude_reply(text="SECRET ANSWER"))).complete(
            "writer", "SECRET SYSTEM", "SECRET QUESTION"
        )
    assert "llm_call" in caplog.text and "SECRET" not in caplog.text


# --- make_llm ---------------------------------------------------------------------------


def test_make_llm_picks_provider():
    assert isinstance(make_llm(load_config({"LLM_PROVIDER": "fake"})), FakeLLM)
    llm = make_llm(load_config({}))
    assert isinstance(llm, OllamaLLM) and llm.model == "qwen2.5-coder:14b"
