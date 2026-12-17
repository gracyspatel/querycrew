# QueryCrew — Decisions

This file records every project-level decision: what was chosen, why, what else was considered, and what is still open.
It is the source of truth for the coding agent. If code and this file disagree, this file wins until it is updated.

**Last updated:** 2026-12-17
**Owner:** Grace Patel

**Status labels**
- ✅ **Decided**: chosen by Grace; build on it.
- 🟡 **Proposed**: suggested default; needs Grace's confirmation before it is relied on.
- 🔴 **Blocked**: cannot proceed until the open question is answered.

---

## Summary

| # | Decision | Choice | Status |
|---|----------|--------|--------|
| D1 | Architecture | Workflow (fixed pipeline) + one Reviewer retry loop | ✅ Decided |
| D2 | Agent framework | LangGraph | ✅ Decided |
| D3 | LLM provider | Local model (Ollama) for development **and** reported results; Claude API kept in code as future work | ✅ Decided (changed 2026-12-17) |
| D4 | LLM model | `qwen2.5-coder:14b` (Ollama) for everything; Claude Haiku 5.5 is future work | ✅ Decided (changed 2026-12-17) |
| D5 | Budget | $0: local model only; no paid API calls | ✅ Decided (changed 2026-12-17) |
| D6 | Dataset | BIRD Mini-Dev (2026) subset: 3 databases (136 questions), 30 practice / 100 test | ✅ Decided (verified T1.3) |
| D7 | Database engine | SQLite, read-only connection | ✅ Decided (verified T1.3) |
| D8 | User interface | Gradio | ✅ Decided |
| D9 | Deadline | This week (by Sunday, 2026-12-06), with scope cuts | ✅ Decided |
| D10 | Evaluation design | Setups A / B / C, execution accuracy | ✅ Decided |
| D11 | Retry limit | 3 attempts | ✅ Decided |
| D12 | Safety rules | Read-only DB, secrets in `.env` only | ✅ Decided |
| D13 | BIRD hints ("evidence") | Included, for every setup | ✅ Decided |

---

## D1. Architecture: workflow with one retry loop ✅

**Choice:** A fixed pipeline (Planner → SQL Writer → Executor → Reviewer → Explainer). The Reviewer is the only LLM decision point: approve, or reject and send feedback back to the SQL Writer.

**Why:** Text-to-SQL has a predictable structure. A fixed pipeline gives predictable cost, makes failures easy to locate by step, and is easy to evaluate.

**Considered:** A fully autonomous agent (one LLM with database tools choosing its own steps). Rejected for v1 because it is less predictable and harder to evaluate. Kept as a future comparison.

**Tradeoff accepted:** less flexibility on unusual questions.

---

## D2. Agent framework: LangGraph ✅

**Choice:** LangGraph, for all setups.

**Why:** QueryCrew is a graph of steps with a shared state and conditional branches (after the Executor, after the Reviewer). LangGraph models workflows as stateful graphs, which matches this design directly.

**Considered:**
- **CrewAI:** fits the "crew" story but gives less direct control over the loop. A LangGraph-vs-CrewAI comparison was considered and **dropped** for scope and deadline (D9).
- **OpenAI Agents SDK:** OpenAI-first; control flow lives inside the agents.
- **Plain Python:** best for learning fundamentals; possible as a small warm-up, not the main build.

**Requirement:** Grace must understand the LangGraph code underneath (state, nodes, edges, conditional routing), not just use it.

---

## D3. LLM provider: local model for reported results ✅ (changed 2026-12-17)

**Now (decided by Grace, 2026-12-17):** every reported number (practice and the final test run) comes from the **local model via Ollama** (D4). No paid API is used. The Anthropic provider in `llm.py` (and its tests and config) stays in the code, unused, so a Claude Haiku run can be added later as future work (`docs/TASKS.md`, "Goals for Future Implementation").

**Why the change:** Grace chose to do no paid work for now. Free hosted tiers were checked as a stand-in (Groq, Gemini Flash-Lite, Cerebras, OpenRouter) and dropped: their daily limits are too small or too uncertain for ~2,000–3,000 calls with ~5–30K input tokens per question, and splitting a run across several accounts to get around limits is not acceptable.

**Consequence (limitation to report):** results come from a 14B open model, not a frontier API model, so absolute accuracy is lower than BIRD's published Claude numbers and is not directly comparable to them. The setup comparison (A vs B vs C) is still fair: same model, settings and questions for every setup.

*The original choice is kept below for the record.*

**Was:** Claude via the Anthropic API for every **reported** result (the pre-freeze check and the final test run). The same model is used for every role (Planner, SQL Writer, Reviewer, Explainer) so the setup comparison is fair.

**Development exception (see D5):** day-to-day development and debugging use a free local model through Ollama. Within any single run, every role still uses the same model. `llm.py` supports both providers, chosen by config.

**Facts (from Anthropic's official pricing page, checked 2026-12-02):**
- The Claude API has **no free tier and no free credits** for new accounts.
- The **minimum credit purchase is $5**.
- **Claude Haiku 5.5:** $0.10 per million input tokens, $0.50 per million output tokens (for prompts up to 100K tokens).
- The **Batch API** gives 50% off input and output tokens.

Source: https://platform.claude.com/docs/en/about-claude/pricing

---

## D4. LLM model: `qwen2.5-coder:14b` (local) ✅ (changed 2026-12-17)

**Now:** `qwen2.5-coder:14b` via Ollama, temperature 0, `num_ctx` 16,384, for **all** runs, including the final test run (see D3). Details on the model are below under "Development model". Claude Haiku 5.5 is future work; the cost estimate below applies only if that run is ever done.

**Was:** Claude Haiku 5.5 (API model string `claude-haiku-5-5`) for all reported results. It's the cheapest current model, which matters with a near-zero budget.

**Development model ✅:** `qwen2.5-coder:14b` via Ollama (9.0 GB download), called from Python with the official `ollama` package.
- **Why:** fits comfortably in 24 GB of shared memory. The alternatives were 15–19 GB, leaving little room for long schema prompts, and the larger one (`devstral-small-2:24b`) kept stalling during download. In a quick smoke test (3 toy SQL questions on a made-up database, not BIRD) it got 3/3 correct at about 1.2 s per question, running 100% on the GPU.
- **Context window ✅ (confirmed 2026-12-03, T1.3):** Ollama defaults to 4,096 tokens and **silently cuts off** longer prompts, so `llm.py` must set `num_ctx` explicitly: **16,384** (uses ~11 GB; 32,768 uses ~15 GB and still fits).
  - *Why it's enough:* the largest schema among our 3 databases is ~2,200 tokens even in BIRD's richer format (~3,800 for the largest of all 11). With the plan, three attempts and result previews, prompts should stay under ~8K, so 16K leaves headroom. This is an estimate; `llm.py` logs the real token counts, so check them in T2.6.
- **Backup model (kept installed):** `devstral-small-2:24b` (Mistral, 15 GB). Same toy test at a 16K window: also 3/3 correct, but about 2× slower (2.1 s vs 1.1 s per question), and it uses 17 GB, so it doesn't fully fit on the GPU (91% GPU / 9% CPU). Use it only if Qwen struggles on real BIRD practice questions, and compare the two on a few of them.
- **Considered:** `qwen3-coder:30b` and `qwen3.8:27b` (18–19 GB, too tight). Not used: `:cloud` models, which run on Ollama's servers instead of locally.

**Rough cost estimate. These are assumptions, not measurements:**
- ~400 questions (practice + test)
- 3 setups
- up to 3 runs each
- ~2.7 LLM calls per question on average
- ~4K input and ~400 output tokens per call

That gives roughly **$5–$15 in total**, including development.

Since development now runs on a local model (D5), the Haiku spend is much smaller. By the same assumptions, one call costs about $0.0006, so:
- the pre-freeze practice check (30 q × 3 setups) is about **$0.15–$1**;
- the final test run (100 q × 3 setups) is about **$0.50**.

These estimates assume Haiku's thinking is **off** (D10, Randomness). With thinking on, its reasoning tokens are billed as output and the cost would be higher.

**Action:** Replace these estimates with the real Haiku cost per question, measured in the pre-freeze practice check (T4.4), before the final run.

---

## D5. Budget ✅ (changed 2026-12-17)

**Now:** option 3 below: local model only, **$0**. No paid API calls. (D3 changed to match.) The "pre-freeze Haiku check" safeguard no longer applies, because prompts are now tuned and reported on the same model.

**Was:** option 2 below. Develop on a free local model via Ollama, and use Claude Haiku 5.5 only for the pre-freeze practice check and the final test run. Buy the **$5 minimum** credit (D3 requires it).

**Why:** keeps API spend minimal while the reported results still use Claude.

**Tradeoffs accepted:**
- Not strictly $0: the $5 minimum is still needed for the Haiku runs.
- Prompts are developed on a different model from the one reported. A prompt that works on the local model may not work as well on Haiku.
- Extra setup: install Ollama and a local model, add a Python dependency to talk to it (ask before adding), and `llm.py` must support two providers.

**Safeguard (required):** before the freeze, run all three setups on the **practice** set with Haiku once. Retune prompts on those results, and measure the real Haiku cost per question (T4.4).

**Options considered:**
1. Haiku for everything: simpler, and prompts are tuned on the reported model. The estimated savings from local dev are small (a few dollars). Not chosen.
2. **Local model for development, Haiku for the final run: chosen.**
3. Local model only, truly $0: would change D3, so the results would not use Claude. Not chosen at first; **chosen 2026-12-17**.

If USC credits arrive, they reduce the out-of-pocket cost but don't change this plan.

---

## D6. Dataset: BIRD subset ✅

**Choice:** Questions, gold SQL and databases from the BIRD text-to-SQL benchmark (https://bird-bench.github.io/).

**Why:** Realistic, harder questions with verified gold SQL, so a difference between single agent and crew is more likely to show.

**Subset (for the one-week deadline):**
- **Source:** BIRD **Mini-Dev** (SQLite version): 500 curated examples over 11 databases. See `docs/EVAL.md` §2.
- **Version:** the 2026 update (questions from Hugging Face). It is essentially a new, much harder question set than the 2024/2025 releases: 92% of questions are labelled "challenging". Details: `docs/EVAL.md` §2.1.
- **Databases:** `student_club` (37), `superhero` (50), `california_schools` (49): **136 questions** in total. Schemas are short (~550–980 tokens as plain `CREATE TABLE`).
  - *Note (2026-12-17, T3.6):* the agents now see a richer schema by default (column descriptions and example values, DESIGN §5): about 1.6K–4.5K tokens per database.
- **Practice set:** ~30 questions, used for prompt tuning and debugging.
- **Test set:** ~100 questions, used once for the final comparison.
- **Results are reported by database, not by difficulty (changed 2026-12-03):** our subset has only 2 simple and 11 moderate questions, too few for a per-difficulty score to mean anything.

**Split rule:** stratified by database and difficulty, random seed 42.

**Verified in T1.3 (2026-12-03):** SQLite files, CC BY-SA 4.0, all schemas short. The difficulty mix is lopsided, but it is the same in every Mini-Dev database, so no swap was made.

Hints: see D13.

---

## D7. Database engine: SQLite, read-only ✅

**Choice:** SQLite, opened in **read-only mode**.

**Why:** No server to set up. A single file per database is easy to version and share.

**To confirm:** that the BIRD databases can be used directly as SQLite files (check during Stage 1).

---

## D8. User interface: Gradio ✅

**Choice:** Gradio.

**Scope:** a question box, the final answer, and a "show my work" panel (plan, SQL, Reviewer verdicts, number of retries).

**Why:** pure Python, quick to build.

---

## D9. Deadline: this week ✅

**Choice:** finish by **Sunday, 2026-12-06**.

**Scope cuts (accepted, so the deadline is realistic):**
- LangGraph only (CrewAI comparison dropped, see D2).
- Small test set (~100 questions, see D6).
- 1 run per setup, with a 2nd run only if time and budget allow. Report this limitation honestly.
- Minimal Gradio UI, built last.
- Everything in "Goals for Future Implementation" stays out of scope.

**Risk:** local-model setup (D5) adds work to Stage 1. If it slips, cut from the end in the order given in `docs/TASKS.md`.

---

## D10. Evaluation design ✅

**Decided:**
- **Setup A:** single agent (one LLM call, question + schema → SQL, no review or retry).
- **Setup B:** SQL Writer + Executor + Reviewer with the retry loop.
- **Setup C:** the full crew (adds the Planner and Explainer).
- **Primary metric:** execution accuracy (the system's SQL returns the same result as the gold SQL).
- Same model, questions, schema information and database for every setup.
- Prompts are tuned only on the practice set; the test set is used once.

**Details (accepted):**
- Secondary metrics: LLM calls and tokens per question, seconds per question, retry statistics, Reviewer errors (approved a wrong result / rejected a right one).
- Result comparison (changed 2026-12-03): **BIRD's strict EX rule**, matching `evaluation_ex.py`: rows compared as a set (row order and duplicates ignored), column names ignored, values compared exactly (**no float rounding**), NULL equals NULL. *Why:* our numbers then mean the same as BIRD's published ones, and the 2026 dataset card asks for strict EX. A "float near-miss" (would match if rounded to 4 decimals) is logged as a diagnostic only, never as a score.
- Which SQL is scored: the last SQL that executed without error; none executed = incorrect.
- Randomness settings (changed 2026-12-03, see "Randomness" below).
- Executor limits: 10-second query timeout, 20-row preview for the LLM agents.
- **Gold query timeout (added 2026-12-15):** when the scorer runs **gold** SQL, it uses a longer timeout of **30 s** (BIRD's value). Agent queries keep 10 s. *Why:* in T1.5, one test gold query took ~7.6 s, so under load a 10 s limit could make the reference answer itself fail. *Considered:* 10 s for everything (risky for that query), or 30 s for everything (slower runaway agent queries).

**Randomness ✅ (changed 2026-12-03; since 2026-12-17 only the local-model rule applies to reported runs, see D3):**
- **Was:** temperature 0 for all LLM calls.
- **Problem (fact, from Anthropic's API reference, checked 2026-12-03):** Claude Haiku 5.5 rejects non-default `temperature` values with an error, and the current API version rejects `temperature`, `top_p` and `top_k` on every Claude model. So temperature 0 is impossible for the reported runs.
- **Now:**
  - **Local models (development):** temperature 0, so runs repeat exactly while debugging.
  - **Claude Haiku 5.5 (pre-freeze check and final run):** default sampling (the only option), with **thinking turned off** and the **effort level fixed in config**. The same settings are used for every role and every setup.
  - **Effort level ✅ (decided 2026-12-15, T2.1): `medium`**, Haiku 5.5's own default. Set as `CLAUDE_EFFORT` in config. T4.4 may revisit it, together with thinking, on practice only.
- **Why thinking off:** Haiku 5.5 thinks by default (effort `medium`), and thinking tokens are billed as output, which the cost estimate in D4 does not include. Turning it off keeps cost predictable and behaviour closer across runs. The API allows thinking off only at effort `high` or below.
- **Consequence (limitation to report):** a single Haiku run is not fully repeatable, so the same question can get different SQL on a rerun. This adds noise to a one-run comparison. Do the optional second run (D9) if time and budget allow, and state this limitation in the README.
- **To test in T4.4 (practice only):** whether thinking **on** at low effort improves accuracy, especially for the Reviewer, enough to justify the extra cost. If it is adopted, it must apply to every role and setup, and the cost estimate must be updated.

---

## D11. Retry limit: 3 ✅

**Choice:** at most **3 SQL attempts** per question (the first try plus 2 retries). Database errors and Reviewer rejections both count.

**Why:** It bounds cost and time while still allowing a fix.

**Revisit:** if Stage 3 shows that retries rarely help after the 2nd attempt, lower the limit. If they often help on the 3rd, raise it.

---

## D12. Safety rules ✅

- The database is opened **read-only**, so generated SQL can never modify or delete data.
- API keys live only in a local `.env` file. `.env` is listed in `.gitignore`. A `.env.example` with placeholder names is committed instead.
- No credentials in source code, notebooks, logs or commit history.

---

## D13. BIRD hints ("evidence"): included ✅

**Choice:** every setup (A, B and C) receives BIRD's `evidence` hint for each question.

**Why:** this is how BIRD results are usually reported, so the numbers can be compared with published ones.

**Considered:** excluding hints. It's harder and closer to real use, and might show off the Planner more, but the numbers wouldn't be comparable, and low overall accuracy could hide differences between setups.

**Rule:** the hint is passed the same way to every setup. A, B and C use the same prompt template (DESIGN §3.2).

---

## Open items

| Item | Owner | Needed by |
|------|-------|-----------|
| None open. (The $5 Anthropic credit is no longer needed: D5 changed 2026-12-17.) | | |

---

## Decision log

| Date | Change |
|------|--------|
| 2026-12-17 | D3, D4, D5 changed (Grace): reported numbers come from the local model `qwen2.5-coder:14b` only; no paid API calls ($0). Claude Haiku 5.5 moved to future work; the Anthropic provider code stays, unused. Free hosted APIs (Groq, Gemini, Cerebras, OpenRouter) were considered and dropped (limits too small or uncertain). Limitation: numbers are not comparable to published Claude results. |
| 2026-12-17 | D6 note: the default schema text now includes BIRD column descriptions and example values (T3.6; DESIGN §5), about 1.6K–4.5K tokens per database. Same for every setup, so D10 is unchanged. |
| 2026-12-15 | D10: Claude effort level set to `medium` (thinking off), as `CLAUDE_EFFORT` in config (T2.1). |
| 2026-12-15 | D10: the scorer runs gold SQL with a 30 s timeout; agent queries keep 10 s (one gold query takes ~7.6 s, found in T1.5). T2.2 (Executor) was built before T1.5, so the gold check uses the real Executor. |
| 2026-12-03 | T1.3 findings. D6: the 2026 Mini-Dev release is used; the 3 databases are kept (136 questions); results are reported by database instead of by difficulty, since 92% of questions are "challenging". D10: the scoring rule now matches BIRD's strict EX (no float rounding; float near-misses logged as a diagnostic). D4: `num_ctx` 16,384 confirmed. D7 verified. |
| 2026-12-03 | D10 changed: "temperature 0 for all calls" replaced. Haiku 5.5 rejects temperature settings, so local models use temperature 0, and Haiku uses default sampling with thinking off and a fixed effort level. Non-repeatability of a single Haiku run added as a limitation. D4 cost estimate now notes it assumes thinking off. |
| 2026-12-03 | D4: local development model set to `qwen2.5-coder:14b` via the `ollama` Python package; `devstral-small-2:24b` kept as a backup; `num_ctx` 16,384 proposed. |
| 2026-12-02 | Stage 0 done. D5 decided: local model (Ollama) for development, Haiku 5.5 for the pre-freeze check and final run, $5 minimum credit. D3 and D4 updated to match. D13 added: hints included for all setups. D6, D7, D9, D10 and D11 proposals accepted. |
| 2026-12-02 | D6 refined (🟡): BIRD Mini-Dev, 3 databases, 30 practice / 100 test. |
| 2026-12-02 | Initial decisions recorded: LangGraph, Claude API, BIRD subset, Gradio, deadline this week. CrewAI comparison dropped. Budget conflict found (Claude API has no free tier); blocked pending USC credits. |
