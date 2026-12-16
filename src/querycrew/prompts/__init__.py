"""Load prompt files (one per role) and fill in their placeholders.

A prompt file is split into named blocks by marker lines of the form
`<!-- block: name -->`. Each block is a `string.Template`: placeholders look like
`$name`. `string.Template` is used instead of `str.format` because SQL and JSON
contain `{` and `}`, which `str.format` would treat as placeholders.
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from string import Template

PROMPTS_DIR = Path(__file__).resolve().parent
_MARKER = re.compile(r"^<!-- block: ([a-z_]+) -->[ \t]*$", re.MULTILINE)


@cache
def load_blocks(role: str) -> dict[str, Template]:
    """Read prompts/<role>.md and return its blocks by name."""
    text = (PROMPTS_DIR / f"{role}.md").read_text(encoding="utf-8")
    parts = _MARKER.split(text)  # [preamble, name1, body1, name2, body2, ...]
    blocks = {name: Template(body.strip()) for name, body in zip(parts[1::2], parts[2::2])}
    if not blocks:
        raise ValueError(f"Prompt file {role}.md has no '<!-- block: name -->' markers.")
    return blocks


def render(role: str, block: str, **values: object) -> str:
    """Fill in one block. A missing placeholder value raises KeyError (never silently blank)."""
    return load_blocks(role)[block].substitute(**{k: str(v) for k, v in values.items()})


def plan_fields(plan) -> dict[str, str]:
    """A Plan as the placeholder values every role's `plan` block uses (same text everywhere)."""
    return {
        "interpretation": plan.interpretation,
        "tables": ", ".join(plan.tables),
        "steps": "\n".join(f"  {i}. {step}" for i, step in enumerate(plan.steps, 1)),
        "assumptions": "; ".join(plan.assumptions) or "none",
    }
