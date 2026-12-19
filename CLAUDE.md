# CLAUDE.md — QueryCrew

Instructions for the coding agent working in this repo. Read this file fully before every task.

## Project in one paragraph

QueryCrew answers plain-English questions about a database by using a crew of LLM agents:
- **Planner:** plans what data is needed.
- **SQL Writer:** writes the query.
- **Executor:** plain code, no AI. Runs the query read-only.
- **Reviewer:** checks that the result really answers the question; it can reject and send feedback back to the SQL Writer, with a retry limit.
- **Explainer:** writes the final answer in plain English.

It is a **workflow** (a fixed pipeline with one Reviewer retry loop), not an autonomous agent. The project also measures whether the crew helps, by comparing:
- Setup A: a single LLM call
- Setup B: Writer + Reviewer loop
- Setup C: the full crew

All three are run on BIRD benchmark questions that come with gold SQL.

## Source of truth

@DECISIONS.md

- If a task conflicts with `DECISIONS.md`, stop and tell Grace. Never change a decision silently; propose the change instead.
- Planned docs (read them when they exist): `docs/DESIGN.md` (state fields, agent inputs/outputs, routing), `docs/EVAL.md` (splits, metrics, comparison rules), `docs/TASKS.md` (stage-by-stage tasks).

## Stack

- Python 3.12, in a virtual environment at `.venv/`, both managed with `uv` (installed in `~/.local/bin`).
- LangGraph for orchestration.
- LLM: a local model via Ollama (`qwen2.5-coder:14b`) for development **and** all reported results (DECISIONS D3–D5, changed 2026-12-17). The Anthropic Claude (Haiku 5.5) provider stays in `llm.py` as future work; don't use it unless Grace asks. Provider and model come from config; within a run, the same model is used for all roles.
- SQLite (BIRD databases), always opened read-only.
- Gradio for the demo UI.
- pytest for tests.

## Repo layout (🟡 proposed — create folders only when a task needs them)

```
CLAUDE.md, DECISIONS.md, README.md, .env.example, .gitignore, requirements.txt
docs/            DESIGN.md, EVAL.md, TASKS.md
data/            raw BIRD files (gitignored), splits/practice.json, splits/test.json
src/querycrew/
  state.py       shared state definition
  llm.py         the ONLY place that calls the Claude API
  executor.py    read-only SQL execution
  agents/        planner.py, sql_writer.py, reviewer.py, explainer.py
  prompts/       one prompt file per role
  graph.py       LangGraph wiring: nodes, edges, routing, stop rules
  setups.py      builds Setup A, B, C
eval/            run_eval.py, compare.py, results/
app/             gradio_app.py
tests/
```

## Hard rules (never break these)

1. **Read-only database.** The Executor must open SQLite in read-only mode (URI `mode=ro`). Enforce this in code, not only in prompts or in this file.
2. **No secrets in code.**
   - Read `ANTHROPIC_API_KEY` from the environment (`.env`, loaded at startup).
   - Never print, log or commit keys.
   - Keep `.env` in `.gitignore`. Commit `.env.example` with placeholder names only.
3. **Protect the test set.**
   - Develop and tune prompts on `practice` only.
   - Never open, sample or print `test` questions or gold SQL during development.
   - Run on `test` only when Grace explicitly says "final run".
   - Never edit gold SQL or the splits.
4. **Control cost.**
   - Unit tests never call the real API; use a fake LLM.
   - Ask before any run that makes more than ~20 real Claude API calls. Local-model (Ollama) calls are free and need no approval.
   - Log tokens, cost and latency for every call.
5. **Ask before:** adding a dependency, changing the folder layout, changing a decision, deleting files, or committing or pushing.
6. **No Claude attribution in git.** Never add Claude (or any AI) as a co-author or contributor. No `Co-Authored-By: Claude ...` trailers in commit messages, and no "Generated with Claude Code" lines in PR descriptions. Grace is the only author.
7. **Stay in scope.** Do only the current task from `docs/TASKS.md`. Items under "Goals for Future Implementation" are out of scope unless Grace asks.

## How to work with Grace

Grace is an MS CS (AI/ML) student. She must understand and be able to defend every line in interviews. Working code alone is not the goal.

- **Before coding:** give a short plan: which files, what changes, and why. For anything non-trivial, wait for her OK.
- **Work in small steps.** One stage or sub-task at a time. Don't start the next stage on your own.
- **After coding, explain:**
  - what changed and why
  - how to run it, and how to check that it works
  - key concepts explained intuition first, then the precise definition
  - any new term defined in one line
- **Label clearly:** what is a verified fact, what is an assumption, and what is your suggestion.
- **If something is unclear or missing, ask.** Don't assume. If she says to proceed anyway, list every assumption you made.
- **Push back** when a request has a flaw or a weak assumption. Explain the problem and the fix.
- **Explain tradeoffs** for important design choices (what was chosen, what else was possible, why).

## Coding conventions

- Prefer simple, readable code over clever code. Small functions, type hints, short docstrings.
- **Shared state:**
  - One typed state object, defined in `state.py`.
  - Nodes read from it and return only the fields they change.
- **Routing:**
  - Routing functions are separate, pure, and unit-tested. Examples: after the Executor, "error vs. result"; after the Reviewer, "approve / retry / give up".
  - The retry limit comes from config, not a hard-coded number.
- **Prompts:**
  - Each prompt lives in its own file in `prompts/`, never inline.
  - Agent outputs that code depends on (plan, verdict) are requested in a structured format and validated.
- **All LLM calls (local and Claude) go through `llm.py`.** It handles the model name, a low-randomness setting, limited retries with backoff on API errors, and logging of tokens, cost and latency.
- **Executor:** has a query timeout, and returns errors as data (never crashes the graph).
- **Traces:** save the full state history of every run as JSON, so any answer can be traced step by step.
- **Errors:** handle them explicitly with clear messages. Never swallow exceptions silently.

## Commands

Run from the repo root. `uv` lives at `~/.local/bin/uv` (not on the default PATH).
- Install (first time): `~/.local/bin/uv venv --python 3.12 .venv && ~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt`
- Install exact pinned versions: `~/.local/bin/uv pip install --python .venv/bin/python -r requirements.lock.txt`
- Re-pin after an approved dependency change: `~/.local/bin/uv pip freeze --python .venv/bin/python > requirements.lock.txt`
- Activate the venv (in a terminal): `source .venv/bin/activate`
- Run tests: `.venv/bin/pytest`
- Build the practice/test splits (already done; reruns are safe and must reproduce the checksums in `docs/EVAL.md` §3): `.venv/bin/python eval/make_splits.py`
- Check that every gold query runs (T1.5; writes `data/gold_check.json`, prints counts and IDs only): `.venv/bin/python eval/check_gold.py`
- Try the SQL Writer alone on the first N practice questions (prints SQL and scores; practice only): `.venv/bin/python eval/try_sql_writer.py --n 3`
- Try the Reviewer alone: it judges gold results (should approve) and T2.6 baseline-wrong results (should reject) on N practice questions: `.venv/bin/python eval/try_reviewer.py --n 5` (`--n 30 --out <file>.json` judges all 25 eligible questions and saves each verdict, to compare Reviewer versions)
- Try the Planner alone on N practice questions (prints each plan and whether it covers the gold SQL's tables): `.venv/bin/python eval/try_planner.py --n 3`
- Try the Explainer alone on N practice questions (gold result as accepted, Setup A's wrong result as unverified; flags unsupported numbers): `.venv/bin/python eval/try_explainer.py --n 3`
- Run evaluation on the practice set (writes `eval/results/<setup>_practice_<time>.jsonl`, a `_summary.json` and traces): `.venv/bin/python eval/run_eval.py --setup A --split practice` (add `--limit N` for a quick check, or `--ids 9,10,16` for specific questions; `--setup B` for the Reviewer loop; prefix `SCHEMA_STYLE=plain` to reproduce runs from before T3.6, or `REVIEWER_SEES_PLAN=false` for the T4.4 Setup C experiment). For long runs, keep the Mac awake: `caffeinate -i <command>`
- Compare two practice result files (A vs B: loop metrics, Reviewer 2×2, paired questions): `.venv/bin/python eval/compare.py --a eval/results/A_practice_<time>.jsonl --b eval/results/B_practice_<time>.jsonl` (test-split files need `--final-run`)
- Final run on the test set: only when Grace says "final run": `.venv/bin/python eval/run_eval.py --setup A --split test --final-run` (refused without the flag)
- Run one question from code: `querycrew.setups.run_question(question, setup, llm, cfg)`
- Launch the demo (local only, http://127.0.0.1:7860; needs Ollama running; each run's trace goes to `eval/results/traces/<setup>-demo-<id>.json`): `.venv/bin/python app/gradio_app.py` (`--port N` to change the port)

## Definition of done (for any task)

- [ ] Code runs, and the tests for it pass (no real API calls in tests).
- [ ] Checked on a few practice questions, if the task involves the pipeline.
- [ ] README or Commands updated if how to run things changed.
- [ ] `DECISIONS.md` updated (with Grace's OK) if a decision changed.
- [ ] A short explanation given to Grace: what changed, why, and how to verify it.
