"""The ONLY place that calls a language model (CLAUDE.md).

Every agent calls `llm.complete(role, system, prompt, schema=None)` and gets back
an `LLMResponse`: the text plus a `CallLog` (tokens, cost, latency) for the state.

Three providers share that interface, chosen by config:
  - OllamaLLM    local model for development, temperature 0, cost $0
  - AnthropicLLM Claude Haiku 5.5 for reported runs: no temperature (Haiku 5.5
                 rejects it), thinking off, fixed effort (DECISIONS D10)
  - FakeLLM      scripted answers for tests; never touches a network

Prompt and response text are never logged, only metadata: prompts contain
test questions during the final run.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import anthropic
import ollama

from querycrew.config import Config
from querycrew.state import CallLog

logger = logging.getLogger("querycrew.llm")

# USD per million tokens (input, output). Anthropic pricing page, checked 2026-12-02
# (DECISIONS D3). Haiku 5.5 rates apply to prompts up to 100K tokens.
CLAUDE_PRICES: dict[str, tuple[float, float]] = {"claude-haiku-5-5": (0.10, 0.50)}

OLLAMA_BACKOFF_S = 1.0  # waits 1 s, then 2 s, then 4 s ... between retries


class LLMError(Exception):
    """An LLM call failed for good (after retries), or returned an unusable answer."""


@dataclass
class LLMResponse:
    text: str
    call: CallLog


class LLM(Protocol):
    provider: str
    model: str

    def complete(
        self, role: str, system: str, prompt: str, schema: dict[str, Any] | None = None
    ) -> LLMResponse: ...


def claude_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Cost of one Claude call. Unknown model -> error, so a wrong cost is never logged."""
    if model not in CLAUDE_PRICES:
        raise LLMError(f"No price known for {model!r}; add it to CLAUDE_PRICES.")
    price_in, price_out = CLAUDE_PRICES[model]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


def _log(call: CallLog) -> CallLog:
    logger.info(
        "llm_call role=%s provider=%s model=%s in=%d out=%d cost_usd=%.6f latency_s=%.2f",
        call.role, call.provider, call.model, call.input_tokens,
        call.output_tokens, call.cost_usd, call.latency_s,
    )
    return call


# --- Ollama (development) ---------------------------------------------------------------


class OllamaLLM:
    provider = "ollama"

    def __init__(
        self,
        model: str,
        num_ctx: int,
        max_retries: int,
        max_output_tokens: int,
        host: str | None = None,
        client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model
        self.num_ctx = num_ctx
        self.max_retries = max_retries
        self.max_output_tokens = max_output_tokens
        self.client = client or ollama.Client(host=host)
        self._sleep = sleep

    def complete(
        self, role: str, system: str, prompt: str, schema: dict[str, Any] | None = None
    ) -> LLMResponse:
        start = time.perf_counter()
        response = self._chat_with_retries(system, prompt, schema)
        if response.done_reason == "length":
            raise LLMError(f"Ollama answer for {role} was cut off at {self.max_output_tokens} tokens.")
        call = CallLog(
            role=role, provider=self.provider, model=self.model,
            input_tokens=response.prompt_eval_count or 0,
            output_tokens=response.eval_count or 0,
            cost_usd=0.0, latency_s=time.perf_counter() - start,
        )
        return LLMResponse(text=response.message.content or "", call=_log(call))

    def _chat_with_retries(self, system: str, prompt: str, schema: dict[str, Any] | None) -> Any:
        for attempt in range(self.max_retries + 1):
            try:
                return self.client.chat(
                    model=self.model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    format=schema,
                    # temperature 0: repeatable runs while debugging (DECISIONS D10).
                    options={"temperature": 0, "num_ctx": self.num_ctx, "num_predict": self.max_output_tokens},
                )
            except ollama.ResponseError as e:
                if e.status_code < 500:  # e.g. 404 model not pulled: retrying cannot help
                    raise LLMError(f"Ollama rejected the request ({e.status_code}): {e.error}") from e
                error: Exception = e
            except ConnectionError as e:  # Ollama not running / connection dropped
                error = e
            if attempt < self.max_retries:
                wait = OLLAMA_BACKOFF_S * 2**attempt
                logger.warning("Ollama call failed (%s); retry %d in %.0f s",
                               type(error).__name__, attempt + 1, wait)
                self._sleep(wait)
        raise LLMError(
            f"Ollama call failed after {self.max_retries + 1} tries: {type(error).__name__}. "
            "Is Ollama running (`ollama serve`)?"
        ) from error


# --- Claude (pre-freeze check and final run) --------------------------------------------


class AnthropicLLM:
    provider = "anthropic"

    def __init__(
        self, model: str, effort: str, max_retries: int, max_output_tokens: int, client: Any = None
    ) -> None:
        self.model = model
        self.effort = effort
        self.max_output_tokens = max_output_tokens
        # The SDK retries connection errors, 408/409/429 and 5xx with exponential
        # backoff by itself; we only set how many times. The key comes from the env.
        self.client = client or anthropic.Anthropic(max_retries=max_retries)
        claude_cost_usd(model, 0, 0)  # fail now, not after a paid call, if the price is unknown

    def complete(
        self, role: str, system: str, prompt: str, schema: dict[str, Any] | None = None
    ) -> LLMResponse:
        output_config: dict[str, Any] = {"effort": self.effort}
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}

        start = time.perf_counter()
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_output_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                thinking={"type": "disabled"},  # DECISIONS D10; no temperature (rejected)
                output_config=output_config,
            )
        except anthropic.APIError as e:
            status = getattr(e, "status_code", None)
            raise LLMError(
                f"Claude call for {role} failed after retries: {type(e).__name__}"
                + (f" (HTTP {status})" if status else "")
            ) from e
        latency = time.perf_counter() - start

        usage = response.usage
        call = _log(CallLog(
            role=role, provider=self.provider, model=self.model,
            input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
            cost_usd=claude_cost_usd(self.model, usage.input_tokens, usage.output_tokens),
            latency_s=latency,
        ))
        # The call is logged (and paid for) even when the answer is unusable.
        if response.stop_reason == "refusal":
            raise LLMError(f"Claude declined the {role} request (stop_reason=refusal).")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"Claude answer for {role} was cut off at {self.max_output_tokens} tokens.")
        text = "".join(block.text for block in response.content if block.type == "text")
        return LLMResponse(text=text, call=call)


# --- Fake (tests) -------------------------------------------------------------------------


@dataclass
class FakeCall:
    role: str
    system: str
    prompt: str
    schema: dict[str, Any] | None


@dataclass
class FakeLLM:
    """Returns scripted answers in order and records what it was asked.

    `responses` is a list of strings, or a function (role, system, prompt) -> str.
    """

    responses: list[str] | Callable[[str, str, str], str] = field(default_factory=list)
    calls: list[FakeCall] = field(default_factory=list)
    provider: str = "fake"
    model: str = "fake"

    def complete(
        self, role: str, system: str, prompt: str, schema: dict[str, Any] | None = None
    ) -> LLMResponse:
        self.calls.append(FakeCall(role, system, prompt, schema))
        if callable(self.responses):
            text = self.responses(role, system, prompt)
        elif len(self.calls) <= len(self.responses):
            text = self.responses[len(self.calls) - 1]
        else:
            raise LLMError(f"FakeLLM has no scripted answer for call {len(self.calls)} ({role}).")
        call = CallLog(role=role, provider=self.provider, model=self.model,
                       input_tokens=0, output_tokens=0, cost_usd=0.0, latency_s=0.0)
        return LLMResponse(text=text, call=call)


def make_llm(config: Config) -> LLM:
    """Build the one LLM used for every role in this run (DECISIONS D3)."""
    if config.llm_provider == "ollama":
        return OllamaLLM(config.ollama_model, config.ollama_num_ctx, config.llm_max_retries,
                         config.max_output_tokens, host=config.ollama_host)
    if config.llm_provider == "anthropic":
        return AnthropicLLM(config.claude_model, config.claude_effort, config.llm_max_retries,
                            config.max_output_tokens)
    return FakeLLM()
