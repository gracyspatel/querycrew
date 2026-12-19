"""Save the step-by-step history of one run as JSON (CLAUDE.md "Traces").

Used by the eval runner (eval/run_eval.py) and the Gradio demo (app/gradio_app.py),
so every run, evaluated or not, can be traced node by node.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from querycrew.executor import ExecResult
from querycrew.state import QueryState


def to_jsonable(value: Any, max_rows: int) -> Any:
    """Make a state / node update JSON-safe. Result rows are capped at `max_rows`
    (plus the full row_count) so traces stay small; the scorer never reads traces."""
    if isinstance(value, BaseModel):
        return value.model_dump()
    if isinstance(value, ExecResult):
        data = dataclasses.asdict(value)
        data["rows"] = [list(r) for r in value.rows[:max_rows]]
        data["rows_in_trace"] = len(data["rows"])
        return to_jsonable(data, max_rows)
    if isinstance(value, dict):
        return {str(k): to_jsonable(v, max_rows) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v, max_rows) for v in value]
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return value


def write_trace(path: Path, final: QueryState, steps: list[dict], max_rows: int) -> None:
    """Write {"steps": every node's update in order, "final_state": ...} to `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    trace = {"steps": to_jsonable(steps, max_rows), "final_state": to_jsonable(dict(final), max_rows)}
    path.write_text(json.dumps(trace, indent=2, default=str) + "\n")
