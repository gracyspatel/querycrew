"""Build Setups A, B, C and run one question through a setup (DESIGN.md §7).

The LLM, prompts, schema text, hint and config are identical across setups;
only the graph wiring (and Setup A's single attempt) differs.
"""

from __future__ import annotations

import uuid
from typing import Any, Iterator

from querycrew.config import Config
from querycrew.graph import build_setup_a, build_setup_b, build_setup_c
from querycrew.llm import LLM
from querycrew.schema import db_path, schema_for
from querycrew.state import QueryState, Setup

SETUPS: tuple[Setup, ...] = ("A", "B", "C")


def build_graph(setup: Setup, llm: LLM, cfg: Config):
    """Return the compiled LangGraph graph for a setup."""
    if setup == "A":
        return build_setup_a(llm, cfg)
    if setup == "B":
        return build_setup_b(llm, cfg)
    if setup == "C":
        return build_setup_c(llm, cfg)
    raise ValueError(f"Unknown setup {setup!r}; use one of {SETUPS}.")


def initial_state(question: dict[str, Any], setup: Setup, cfg: Config) -> QueryState:
    """Starting state for one question record (fields as in data/splits/*.json)."""
    return QueryState(
        run_id=f"{setup}-{question['question_id']}-{uuid.uuid4().hex[:8]}",
        setup=setup,
        question=question["question"],
        db_id=question["db_id"],
        schema_text=schema_for(db_path(cfg.data_dir, question["db_id"]), cfg.schema_style),
        hint=question.get("evidence") or None,  # empty hint -> no hint block (D13)
        attempt=0,
        max_attempts=1 if setup == "A" else cfg.max_attempts,  # A never retries (DESIGN §7)
        history=[],
        llm_calls=[],
        status="running",
        error=None,
    )


def stream_question(
    question: dict[str, Any], setup: Setup, llm: LLM, cfg: Config, graph: Any = None
) -> Iterator[tuple[dict[str, Any], QueryState]]:
    """Run one question step by step. After each node, yield (update, state so far):
    `update` is {node_name: fields it changed}, and `state` is the merged state.
    Lets a caller (the Gradio demo) show progress while the run is going."""
    graph = graph or build_graph(setup, llm, cfg)
    state: QueryState | None = None
    pending: dict[str, Any] | None = None  # an update still waiting for its merged state
    # With both stream modes, LangGraph sends each node's "updates" chunk, then the
    # merged "values" chunk after it (plus one "values" chunk for the start state).
    # Exception: a node that changes nothing (e.g. `finish` returning {}) gets an
    # update {node: None} and NO "values" chunk, so its state is the previous one.
    for mode, chunk in graph.stream(initial_state(question, setup, cfg), stream_mode=["updates", "values"]):
        if mode == "values":
            state = chunk
            if pending is not None:
                yield pending, state
                pending = None
        else:
            if pending is not None:  # the previous node changed nothing
                yield pending, state
            pending = chunk
    if pending is not None:
        yield pending, state


def run_question(
    question: dict[str, Any], setup: Setup, llm: LLM, cfg: Config, graph: Any = None
) -> tuple[QueryState, list[dict[str, Any]]]:
    """Run one question. Returns (final state, steps), where steps is every node's
    update in order: [{node_name: update}, ...], the step-by-step trace."""
    steps: list[dict[str, Any]] = []
    final: QueryState | None = None
    for update, state in stream_question(question, setup, llm, cfg, graph):
        steps.append(update)
        final = state
    if final is None:
        raise RuntimeError(f"Setup {setup}: the graph produced no state.")
    return final, steps
