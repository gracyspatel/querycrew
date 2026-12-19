# QueryCrew

Multi-agent text-to-SQL system that answers plain-English questions about a database. Planner, SQL Writer, Reviewer and Explainer agents work with a SQL executor and a capped fix-and-retry loop. The system is evaluated against a single agent and a smaller team on questions with known answers.

> **Status:** 🚧 In progress (December 2026). No results yet. The results section will be filled in from the final evaluation run.

---

## The problem

Getting answers out of a database takes two skills: writing SQL and knowing the schema. Many people with questions have neither.
LLMs can translate questions into SQL, but a single model call can produce SQL that **runs fine and still answers the wrong question** (e.g. all-time totals when you asked about last month).

QueryCrew aims to answer correctly, check its own work before answering, and say so honestly when it can't find a reliable answer.

## How it works

A fixed workflow, built with LangGraph, with one review-and-retry loop:

```mermaid
flowchart LR
    Q([Question]) --> P[Planner] --> W[SQL Writer] --> X[Executor]
    X -- error --> W
    X -- ok --> R[Reviewer]
    R -- reject + feedback --> W
    R -- approve --> E[Explainer] --> A([Answer])
```

| Role | Type | Job |
|---|---|---|
| Planner | LLM | Turns the question into a precise plan; records assumptions |
| SQL Writer | LLM | Writes the SQLite query; fixes it using errors or feedback |
| Executor | Code (no AI) | Runs the query **read-only** and returns the result or the error |
| Reviewer | LLM | Checks whether the result really answers the question |
| Explainer | LLM | Writes the final answer in plain English |

The retry loop is capped (3 attempts). If the crew can't produce an answer it trusts, it says so instead of guessing.

## Does the crew actually help?

Three setups are compared on the same held-out questions from **BIRD Mini-Dev**, each with gold SQL:

| Setup | What runs |
|---|---|
| A. Single agent | One LLM call: question → SQL |
| B. Smaller team | SQL Writer + Executor + Reviewer loop |
| C. Full crew | Planner + SQL Writer + Executor + Reviewer + Explainer |

- **Primary metric:** execution accuracy.
- **Also reported:** cost, latency, how often retries fix or break answers, and Reviewer errors.

Full protocol: [`docs/EVAL.md`](docs/EVAL.md).

## Results

Final run on the **100 held-out test questions** (BIRD Mini-Dev 2026; 90% "challenging"), strict execution accuracy, local `qwen2.5-coder:14b`, $0. Full tables: [docs/EVAL.md §7](docs/EVAL.md).

| Setup | Accuracy | LLM calls / q | Time / q |
|---|---|---|---|
| A: single LLM call | 11% | 1.0 | 8 s |
| B: SQL Writer + Reviewer retry loop | 12% | 3.1 | 50 s |
| C: full crew (Planner + loop + Explainer) | **17%** | 4.7 | 68 s |

- The full crew is best: on the questions where they differ, C beats A 12 to 6 and B 11 to 6. With 100 questions and one run this is **not statistically significant** (sign test p = 0.24 and 0.33).
- The Planner helps the first attempt (14 vs 11 right); the retry loop adds a few more (3 rescues, 0 breaks in C).
- The Reviewer is the bottleneck: it approves about 60% of wrong results.
- The Reviewer loop alone helped a lot on practice (+5 of 30) but barely on test (+1 of 100): prompts tuned on 30 questions did not generalize.

**Is it the model?** A side experiment on the 30 practice questions (not a reported result) swapped in a bigger local model, `devstral-small-2:24b`, with everything else unchanged:

| Setup | Qwen 14B | Devstral 24B |
|---|---|---|
| A | 10% | 26.7% |
| B | 26.7% | 33.3% |
| C | 20% | 30% |

- The bigger model alone (Setup A) gained as much as Qwen's whole Reviewer loop.
- The crew added less on top of it (+2 and +1 questions, against +5 and +3 for Qwen).
- With 30 questions none of these gaps is statistically significant, and the prompts were tuned on Qwen, so treat this as a direction, not a measurement. Details: [docs/PRACTICE_RESULTS.md](docs/PRACTICE_RESULTS.md#model-comparison-devstral-small-224b-2026-12-19).

Practice results and development history: [docs/PRACTICE_RESULTS.md](docs/PRACTICE_RESULTS.md).

## Tech stack

Python · LangGraph · Ollama (`qwen2.5-coder:14b`, local) · SQLite · Gradio · pytest

All reported numbers come from the local model. A Claude API provider exists in the code but is future work (see `DECISIONS.md` D3).

## Setup

Requires Python 3.12. These steps use [uv](https://docs.astral.sh/uv/), which can also install Python 3.12 for you.

```bash
git clone https://github.com/gracyspatel/querycrew.git && cd querycrew
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -r requirements.lock.txt   # exact versions used for the results
cp .env.example .env   # then add your own API key to .env (never commit it)
pytest                 # run the tests
```

Without uv: `python3.12 -m venv .venv && source .venv/bin/activate && pip install -r requirements.lock.txt`.

## Try the demo

With Ollama running and the model pulled (`ollama pull qwen2.5-coder:14b`) and the BIRD databases in `data/raw/` (see [`data/README.md`](data/README.md)):

```bash
python app/gradio_app.py   # then open http://127.0.0.1:7860
```

Type a question, pick a database and a setup (A, B or C), and watch each step run. The page shows the answer, the result table and a **"Show my work"** panel: the plan, every SQL attempt, the Reviewer's verdicts and feedback, and the number of retries. A full-crew question takes about a minute on a 24 GB Mac. The page is local only (no public link, Gradio telemetry off), and every run is saved as a trace in `eval/results/traces/`.

## Project docs

| File | What's in it |
|---|---|
| [`DECISIONS.md`](DECISIONS.md) | Every project decision, with reasons and alternatives |
| [`docs/DESIGN.md`](docs/DESIGN.md) | Shared state, agent contracts, routing and stopping rules |
| [`docs/EVAL.md`](docs/EVAL.md) | Data, splits, scoring rules, metrics, report format |
| [`docs/TASKS.md`](docs/TASKS.md) | Stage-by-stage build tasks |
| [`CLAUDE.md`](CLAUDE.md) | Instructions for the coding agent |

## Data and credit

Questions, gold SQL and databases come from **BIRD Mini-Dev** (https://github.com/bird-bench/mini_dev), licensed **CC BY-SA 4.0**.
Raw data is not stored in this repo. See Stage 1 in `docs/TASKS.md` for how to download it.

## License

_To be decided._

## Author

Grace Patel, MS Computer Science (AI/ML), University of Southern California
