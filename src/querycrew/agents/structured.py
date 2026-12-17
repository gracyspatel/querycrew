"""Shared helper: ask an LLM for JSON matching a Pydantic model, re-ask once, then give up.

Used by every agent (DESIGN.md §3: "Invalid output: re-ask once with the
validation error. If it fails again, set status = failed"). The re-ask *wording*
lives in each role's prompt file; this module only runs the loop.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from querycrew.llm import LLM
from querycrew.state import CallLog

MAX_REASKS = 1  # DESIGN §3: re-ask once, then fail

M = TypeVar("M", bound=BaseModel)

# A ```json ... ``` fence around a whole reply (some models add one despite instructions).
_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def strip_fence(text: str) -> str:
    return _FENCE.sub("", text.strip()).strip()


def output_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema sent to the LLM. Models use extra="forbid", which adds
    `additionalProperties: false` (required by Claude's structured outputs).
    Nested models are inlined (no `$defs` / `$ref`), so the schema is plain and
    self-contained for every provider."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def inline(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return inline(defs[node["$ref"].rsplit("/", 1)[-1]])
            return {key: inline(value) for key, value in node.items()}
        if isinstance(node, list):
            return [inline(item) for item in node]
        return node

    return inline(schema)


def parse_json_output(text: str, model: type[M]) -> M:
    """Parse and validate a reply. Raises ValueError with a short, plain reason."""
    try:
        data = json.loads(strip_fence(text))
    except json.JSONDecodeError:
        raise ValueError("the reply was not valid JSON") from None
    try:
        return model.model_validate(data)
    except ValidationError as e:
        reasons = "; ".join(
            f"{'.'.join(map(str, err['loc'])) or 'reply'}: {err['msg']}" for err in e.errors()
        )
        raise ValueError(reasons) from None


def ask_structured(
    llm: LLM,
    role: str,
    system: str,
    user: str,
    model: type[M],
    retry_message: Callable[[str], str],
) -> tuple[M | None, str, list[CallLog]]:
    """Call the LLM; on invalid output, re-ask once with `retry_message(reason)` appended.

    Returns (parsed output or None, last error reason, every CallLog). Every call is
    returned, so it is logged even when the answer was unusable. LLMError (the API
    itself failed) is not caught here; the calling node decides what to do.
    """
    calls: list[CallLog] = []
    prompt, error = user, ""
    for _ in range(MAX_REASKS + 1):
        response = llm.complete(role, system, prompt, schema=output_schema(model))
        calls.append(response.call)
        try:
            return parse_json_output(response.text, model), "", calls
        except ValueError as e:
            error = str(e)
            prompt = user + "\n\n" + retry_message(error)
    return None, error, calls
