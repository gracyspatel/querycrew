"""Run configuration, loaded once from the environment / `.env` (DESIGN.md §8).

Every tunable number lives here, never inside node logic. Bad values fail at
startup with a clear message. The Anthropic API key is *not* stored here: the
Anthropic SDK reads ANTHROPIC_API_KEY from the environment itself. This module
only checks that it is set, and never prints it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping, get_args

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]

Provider = Literal["ollama", "anthropic", "fake"]
# Thinking can be turned off on Haiku 5.5 only at effort "high" or below (DECISIONS D10).
Effort = Literal["low", "medium", "high"]
SchemaStyle = Literal["plain", "rich"]  # DESIGN §5; rich adds descriptions and examples (T3.6)

PLACEHOLDER_KEY = "your-api-key-here"  # the value in .env.example


class ConfigError(ValueError):
    """A setting is missing or invalid."""


@dataclass(frozen=True)
class Config:
    llm_provider: Provider = "ollama"
    ollama_model: str = "qwen2.5-coder:14b"  # DECISIONS D4 (development)
    claude_model: str = "claude-haiku-5-5"  # DECISIONS D4 (reported results)
    claude_effort: Effort = "medium"  # DECISIONS D10: fixed in config, thinking off
    ollama_host: str = "http://localhost:11434"
    ollama_num_ctx: int = 16_384  # DECISIONS D4: Ollama's 4,096 default silently cuts prompts
    llm_max_retries: int = 2  # retries after the first try, on API / connection errors
    max_output_tokens: int = 4_096  # raised from 2,048 in T4.4 (q32's Reviewer checklist was cut off)
    max_attempts: int = 3  # DECISIONS D11
    exec_timeout_s: float = 10.0  # DECISIONS D10, agent queries
    gold_timeout_s: float = 30.0  # DECISIONS D10, gold queries in the scorer
    preview_rows: int = 20
    schema_style: SchemaStyle = "rich"
    reviewer_sees_plan: bool = True  # Setup C only; False is the T4.4 experiment (EVAL §7.3)
    data_dir: Path = REPO_ROOT / "data/raw"

    @property
    def model(self) -> str:
        """The single model used for every role in this run (DECISIONS D3)."""
        return {"ollama": self.ollama_model, "anthropic": self.claude_model, "fake": "fake"}[
            self.llm_provider
        ]


def _choice(env: Mapping[str, str], name: str, allowed: tuple[str, ...], default: str) -> str:
    value = env.get(name, default).strip()
    if value not in allowed:
        raise ConfigError(f"{name}={value!r} is invalid; use one of {', '.join(allowed)}.")
    return value


def _number(env: Mapping[str, str], name: str, default: float, kind: type, minimum: float) -> float:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = kind(raw)
    except ValueError:
        raise ConfigError(f"{name}={raw!r} is not a valid {kind.__name__}.") from None
    if value < minimum:
        raise ConfigError(f"{name}={value} must be at least {minimum}.")
    return value


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name, "").strip().lower()
    if raw == "":
        return default
    if raw in ("true", "1", "yes"):
        return True
    if raw in ("false", "0", "no"):
        return False
    raise ConfigError(f"{name}={raw!r} is invalid; use true or false.")


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Build the Config from `env` (for tests) or from the process environment plus `.env`."""
    if env is None:
        load_dotenv(REPO_ROOT / ".env", override=False)  # real env vars win over .env
        env = os.environ

    d = Config()  # defaults
    provider = _choice(env, "LLM_PROVIDER", get_args(Provider), d.llm_provider)
    if provider == "anthropic":
        key = env.get("ANTHROPIC_API_KEY", "").strip()
        if not key or key == PLACEHOLDER_KEY:
            raise ConfigError("LLM_PROVIDER=anthropic needs ANTHROPIC_API_KEY set in .env.")

    data_dir = Path(env.get("DATA_DIR", "") or d.data_dir)
    return Config(
        llm_provider=provider,  # type: ignore[arg-type]
        ollama_model=env.get("OLLAMA_MODEL", "").strip() or d.ollama_model,
        claude_model=env.get("CLAUDE_MODEL", "").strip() or d.claude_model,
        claude_effort=_choice(env, "CLAUDE_EFFORT", get_args(Effort), d.claude_effort),  # type: ignore[arg-type]
        ollama_host=env.get("OLLAMA_HOST", "").strip() or d.ollama_host,
        ollama_num_ctx=int(_number(env, "OLLAMA_NUM_CTX", d.ollama_num_ctx, int, 4_096)),
        llm_max_retries=int(_number(env, "LLM_MAX_RETRIES", d.llm_max_retries, int, 0)),
        max_output_tokens=int(_number(env, "MAX_OUTPUT_TOKENS", d.max_output_tokens, int, 1)),
        max_attempts=int(_number(env, "MAX_ATTEMPTS", d.max_attempts, int, 1)),
        exec_timeout_s=_number(env, "EXEC_TIMEOUT_S", d.exec_timeout_s, float, 0.1),
        gold_timeout_s=_number(env, "GOLD_TIMEOUT_S", d.gold_timeout_s, float, 0.1),
        preview_rows=int(_number(env, "PREVIEW_ROWS", d.preview_rows, int, 1)),
        schema_style=_choice(env, "SCHEMA_STYLE", get_args(SchemaStyle), d.schema_style),  # type: ignore[arg-type]
        reviewer_sees_plan=_flag(env, "REVIEWER_SEES_PLAN", d.reviewer_sees_plan),
        data_dir=data_dir if data_dir.is_absolute() else REPO_ROOT / data_dir,
    )
