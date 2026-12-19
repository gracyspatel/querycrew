"""QueryCrew demo UI (task T7.1, DECISIONS D8).

    .venv/bin/python app/gradio_app.py            # then open http://127.0.0.1:7860

Ask a question about one of the three BIRD databases, pick a setup (A, B or C),
and watch the crew work: the page updates after every graph node. It shows the
final answer, the result table and a "show my work" panel (plan, every SQL attempt,
Reviewer verdicts, retries, LLM calls). Every run is saved as a trace under
eval/results/traces/ (gitignored), like evaluation runs.

Local only: no public share link. Uses the same config (.env) and model as the
evaluation. Questions are typed by the user; nothing here reads the test split.

Layout of this file: pure functions that turn a QueryState into display text and
a table (unit-tested in tests/test_gradio_app.py), then `make_handler` (runs one
question and yields page updates), then the Gradio page itself.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Any, Callable, Iterator

REPO_ROOT = Path(__file__).resolve().parent.parent
# Local-only demo: no usage telemetry or version checks sent out by Gradio.
# Must be set before gradio is imported (it reads this at import time).
os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
sys.path.insert(0, str(REPO_ROOT / "src"))

from querycrew.config import Config, load_config  # noqa: E402
from querycrew.llm import LLM, make_llm  # noqa: E402
from querycrew.setups import build_graph, stream_question  # noqa: E402
from querycrew.state import QueryState, Setup  # noqa: E402
from querycrew.trace import write_trace  # noqa: E402

logger = logging.getLogger("querycrew.app")

DATABASES = ("california_schools", "student_club", "superhero")  # DECISIONS D6
SETUP_CHOICES: list[tuple[str, Setup]] = [
    ("C: full crew (Planner → Writer ⇄ Reviewer → Explainer)", "C"),
    ("B: SQL Writer ⇄ Reviewer loop", "B"),
    ("A: single LLM call", "A"),
]
NODE_NAMES = {"planner": "Planner", "sql_writer": "SQL Writer", "executor": "Executor",
              "reviewer": "Reviewer", "finish": "Finish", "explainer": "Explainer"}
STATUS_TEXT = {"answered": "✅ Answered", "gave_up": "⚠️ Gave up: no reliable answer",
               "failed": "❌ Failed", "running": "⏳ Running"}
TRACES_DIR = REPO_ROOT / "eval/results/traces"
EMPTY_TABLE: tuple[list[str], list[list[Any]]] = ([], [])


class InputError(ValueError):
    """The user's input can't be run (empty question, unknown database or setup)."""


# --- Pure display functions ----------------------------------------------------------------


def make_question(question: str, db_id: str, hint: str) -> dict[str, Any]:
    """A question record in the shape run_question expects (as in data/splits/*.json)."""
    question = (question or "").strip()
    if not question:
        raise InputError("Type a question first.")
    if db_id not in DATABASES:
        raise InputError(f"Pick a database: one of {', '.join(DATABASES)}.")
    return {"question_id": "demo", "db_id": db_id, "question": question,
            "evidence": (hint or "").strip()}


def check_setup(setup: str) -> Setup:
    if setup not in ("A", "B", "C"):
        raise InputError(f"Unknown setup {setup!r}; pick A, B or C.")
    return setup  # type: ignore[return-value]


def shorten(text: str | None, limit: int = 160) -> str:
    """One line, at most `limit` characters."""
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def step_line(update: dict[str, Any], state: QueryState) -> str:
    """One progress line for a node that just finished, e.g. 'Executor: query ran, 12 rows'."""
    node = next(iter(update))
    name = NODE_NAMES.get(node, node)
    if state.get("status") == "failed" and node in ("planner", "sql_writer", "reviewer"):
        return f"{name}: failed ({shorten(state.get('error'))})"
    history = state.get("history") or []
    last = history[-1] if history else None
    if node == "planner":
        plan = state.get("plan")
        return f"{name}: plan ready (tables: {', '.join(plan.tables)})" if plan else f"{name}: done"
    if node == "sql_writer":
        if state.get("stop_reason") == "repeated_query":
            return f"{name}: repeated an earlier query, so the loop stops"
        return f"{name}: wrote attempt {state.get('attempt')}"
    if node == "executor" and last is not None:
        if last.exec_error:
            return f"{name}: database error ({shorten(last.exec_error)})"
        return f"{name}: query ran, {last.row_count} row(s)"
    if node == "reviewer" and last is not None and last.verdict:
        if last.verdict == "approve":
            return f"{name}: approved"
        first = (last.feedback or last.reason or "").strip().splitlines()[:1]  # first unmet requirement
        return f"{name}: rejected ({shorten(first[0].removeprefix('- ') if first else '')})"
    if node == "finish":
        return f"{name}: {STATUS_TEXT.get(state.get('status', ''), state.get('status'))}"
    if node == "explainer":
        return f"{name}: answer written"
    return f"{name}: done"


def progress_markdown(lines: list[str], running: bool) -> str:
    """The numbered step log, with a 'working' line while the run is going."""
    body = "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1))
    tail = "\n\n⏳ *Working… (a full-crew run takes about a minute on the local model)*" if running else ""
    return (body or "*Starting…*") + tail


def answer_markdown(state: QueryState) -> str:
    """The headline: status plus the final answer (Setup C) or what to look at (A, B)."""
    status = state.get("status", "running")
    head = f"### {STATUS_TEXT.get(status, status)}"
    if status == "failed":
        return f"{head}\n\n{state.get('error') or 'Unknown error.'}"
    if state.get("final_answer"):  # Setup C: the Explainer always writes one
        return f"{head}\n\n{state['final_answer']}"
    setup = state.get("setup")
    if status == "answered":
        reviewed = " and was approved by the Reviewer" if setup == "B" else ""
        return (f"{head}\n\nSetup {setup} has no Explainer: the answer is the result table below. "
                f"The query ran{reviewed}.")
    return (f"{head}\n\nSetup {setup} could not produce an accepted result. "
            "Any table below is from the last query that ran and is **unverified**; "
            "see “Show my work” for why.")


def result_table(state: QueryState, max_rows: int) -> tuple[list[str], list[list[Any]], str]:
    """(headers, first rows, caption) of the latest query result; empty if it didn't run."""
    result = state.get("exec_result")
    if result is None or not result.ok:
        return [], [], "No result table: the last query did not run."
    headers = _unique(result.columns)
    rows = [[_cell(v) for v in row] for row in result.rows[:max_rows]]
    shown = f"first {len(rows)} of {result.row_count}" if result.row_count > len(rows) else str(result.row_count)
    return headers, rows, f"Result of the last query: {shown} row(s)."


def _unique(columns: list[str]) -> list[str]:
    """Make column names unique (SQL allows duplicates, a table widget may not)."""
    seen: dict[str, int] = {}
    out = []
    for col in columns:
        seen[col] = seen.get(col, 0) + 1
        out.append(col if seen[col] == 1 else f"{col} ({seen[col]})")
    return out


def _cell(value: Any) -> Any:
    return f"<{len(value)} bytes>" if isinstance(value, bytes) else value


def work_markdown(state: QueryState) -> str:
    """The "show my work" panel: plan, every attempt, and run statistics."""
    parts: list[str] = []
    plan = state.get("plan")
    if plan is not None:
        parts.append("#### Plan (Planner)")
        parts.append(f"**Interpretation:** {plan.interpretation}")
        parts.append(f"**Tables:** {', '.join(f'`{t}`' for t in plan.tables)}")
        parts.append("**Steps:**\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(plan.steps, 1)))
        if plan.assumptions:
            parts.append("**Assumptions:**\n" + "\n".join(f"- {a}" for a in plan.assumptions))

    history = state.get("history") or []
    max_attempts = state.get("max_attempts", len(history))
    for a in history:
        parts.append(f"#### Attempt {a.attempt} of {max_attempts}")
        parts.append(f"```sql\n{(a.sql or '').strip()}\n```")
        if a.exec_error:
            parts.append(f"**Executor:** database error: `{shorten(a.exec_error, 300)}`")
        elif a.row_count is not None:
            parts.append(f"**Executor:** ran, {a.row_count} row(s)")
        if a.verdict == "approve":
            parts.append(f"**Reviewer:** ✅ approved. {a.reason or ''}".rstrip())
        elif a.verdict == "reject":
            parts.append(f"**Reviewer:** ❌ rejected. {a.reason or ''}".rstrip())
            if a.feedback:
                parts.append(f"**Feedback to the Writer:**\n\n{a.feedback}")  # a bullet list, one per unmet requirement
    if not history:
        parts.append("*No SQL was written.*")

    parts.append("#### Run")
    parts.append(stats_markdown(state))
    return "\n\n".join(parts)


def stop_reason(state: QueryState) -> str:
    """Why the loop ended, in words."""
    status = state.get("status")
    history = state.get("history") or []
    last = history[-1] if history else None
    if status == "failed":
        return "a step failed"
    if state.get("stop_reason") == "repeated_query":
        return "the Writer repeated an earlier query"
    if status == "answered":
        return "the Reviewer approved" if last and last.verdict == "approve" else "the query ran (no Reviewer)"
    if len(history) >= state.get("max_attempts", 0):
        return "attempt limit reached"
    return "stopped"


def stats_markdown(state: QueryState) -> str:
    history = state.get("history") or []
    calls = state.get("llm_calls") or []
    tokens_in = sum(c.input_tokens for c in calls)
    tokens_out = sum(c.output_tokens for c in calls)
    seconds = sum(c.latency_s for c in calls)
    retries = max(len(history) - 1, 0)
    lines = [
        f"- **Setup:** {state.get('setup')} · **Database:** `{state.get('db_id')}`",
        f"- **Attempts:** {len(history)} of {state.get('max_attempts')} ({retries} retr{'y' if retries == 1 else 'ies'}) · "
        f"**Stopped because:** {stop_reason(state)}",
        f"- **LLM calls:** {len(calls)} · **Tokens:** {tokens_in:,} in / {tokens_out:,} out · "
        f"**LLM time:** {seconds:.1f} s · **Cost:** $0 (local model)",
    ]
    if state.get("explainer_error"):
        lines.append(f"- **Explainer problem:** {state['explainer_error']}")
    if state.get("run_id"):
        lines.append(f"- **Trace:** `eval/results/traces/{state['run_id']}.json`")
    return "\n".join(lines)


# --- Running one question ------------------------------------------------------------------

# What the handler yields for each page update: (progress, answer, (headers, rows), caption, work)
PageUpdate = tuple[str, str, tuple[list[str], list[list[Any]]], str, str]


def make_handler(llm: LLM, cfg: Config, traces_dir: Path = TRACES_DIR) -> Callable[..., Iterator[PageUpdate]]:
    """Return run(question, db_id, hint, setup), a generator of page updates.

    The graph for each setup is built once and reused. The trace is written when
    the run ends. Unexpected exceptions are logged with their traceback and shown
    on the page, never hidden.
    """
    graphs: dict[str, Any] = {}

    def run(question: str, db_id: str, hint: str, setup: str) -> Iterator[PageUpdate]:
        try:
            record = make_question(question, db_id, hint)
            setup_ = check_setup(setup)
        except InputError as e:
            yield "", f"### ✋ {e}", EMPTY_TABLE, "", ""
            return

        graph = graphs.get(setup_) or graphs.setdefault(setup_, build_graph(setup_, llm, cfg))
        lines: list[str] = []
        steps: list[dict[str, Any]] = []
        state: QueryState | None = None
        yield progress_markdown(lines, True), f"### {STATUS_TEXT['running']}", EMPTY_TABLE, "", ""
        try:
            for update, state in stream_question(record, setup_, llm, cfg, graph):
                steps.append(update)
                lines.append(step_line(update, state))
                yield progress_markdown(lines, True), f"### {STATUS_TEXT['running']}", EMPTY_TABLE, "", work_markdown(state)
        except Exception as e:  # shown to the user and logged; the app keeps running
            logger.exception("Demo run failed")
            yield progress_markdown(lines, False), f"### ❌ Error\n\n{type(e).__name__}: {e}", EMPTY_TABLE, "", ""
            return
        if state is None:
            yield progress_markdown(lines, False), "### ❌ Error\n\nThe graph produced no state.", EMPTY_TABLE, "", ""
            return

        write_trace(traces_dir / f"{state['run_id']}.json", state, steps, cfg.preview_rows)
        headers, rows, caption = result_table(state, cfg.preview_rows)
        yield progress_markdown(lines, False), answer_markdown(state), (headers, rows), caption, work_markdown(state)

    return run


# --- The page ------------------------------------------------------------------------------


def build_app(llm: LLM, cfg: Config):
    """The Gradio page (gr.Blocks: the layout API, needed for the panel and live updates)."""
    import gradio as gr
    import pandas as pd

    handler = make_handler(llm, cfg)

    def on_run(question: str, db_id: str, hint: str, setup: str):
        for progress, answer, (headers, rows), caption, work in handler(question, db_id, hint, setup):
            yield progress, answer, pd.DataFrame(rows, columns=headers), caption, work

    with gr.Blocks(title="QueryCrew") as app:
        gr.Markdown(
            "# QueryCrew\nAsk a question in plain English about one of three BIRD databases. "
            f"A crew of LLM agents (local `{llm.model}`) plans it, writes SQL, runs it read-only, "
            "checks the result, and explains it."
        )
        with gr.Row():
            with gr.Column(scale=3):
                question = gr.Textbox(label="Question", lines=2,
                                      placeholder="e.g. How many members does the club have?")
                hint = gr.Textbox(label="Hint (optional)", lines=1,
                                  placeholder="Domain knowledge, like BIRD's evidence: "
                                              "e.g. 'eligible rate = eligible count / enrollment'")
            with gr.Column(scale=2):
                db_id = gr.Dropdown(choices=list(DATABASES), value=DATABASES[1], label="Database")
                setup = gr.Radio(choices=SETUP_CHOICES, value="C", label="Setup")
                run_button = gr.Button("Ask the crew", variant="primary")

        answer = gr.Markdown()
        table = gr.Dataframe(label="Result", interactive=False, wrap=True)
        caption = gr.Markdown()
        with gr.Row():
            with gr.Column(scale=1):
                gr.Markdown("### Progress")
                progress = gr.Markdown()
            with gr.Column(scale=2):
                with gr.Accordion("Show my work", open=True):
                    work = gr.Markdown()

        inputs = [question, db_id, hint, setup]
        outputs = [progress, answer, table, caption, work]
        run_button.click(on_run, inputs, outputs)
        question.submit(on_run, inputs, outputs)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Launch the QueryCrew demo (local only).")
    parser.add_argument("--port", type=int, default=7860)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    cfg = load_config()
    llm = make_llm(cfg)
    print(f"QueryCrew demo: LLM {llm.provider}/{llm.model}, schema {cfg.schema_style}, "
          f"max {cfg.max_attempts} attempts")
    # 127.0.0.1 and no share link: the page is reachable from this computer only.
    build_app(llm, cfg).launch(server_name="127.0.0.1", server_port=args.port, share=False)


if __name__ == "__main__":
    main()
