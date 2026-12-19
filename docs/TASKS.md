# QueryCrew — Build Tasks

Hand these to the coding agent **one task at a time**, in order. Don't start a task until the previous one's "Done when" checks pass and you understand what was built.
Rules: `../CLAUDE.md` · Decisions: `../DECISIONS.md` · Contracts: `DESIGN.md` · Evaluation: `EVAL.md`

**Last updated:** 2026-12-15 · Tick `[x]` as tasks finish.

---

## Schedule for this week 🟡 (proposed, aggressive)

| Day | Stages |
|---|---|
| Wed Dec 2 | Stage 0, Stage 1 |
| Thu Dec 3 | Stage 2 |
| Fri Dec 4 | Stage 3 |
| Sat Dec 5 | Stage 4, freeze, Stage 5 |
| Sun Dec 6 | Stages 6, 7, 8 |

If a day slips, cut from the end in this order: Explainer spot-check (EVAL §6.5) → Gradio polish → A-setup failure analysis. **Never cut the test-set rules.**

---

## How to hand a task to Claude Code

Paste a prompt like this, swapping in the task ID:

> Read CLAUDE.md, DECISIONS.md and docs/DESIGN.md. Do task **T2.2** from docs/TASKS.md and nothing else. First give me a short plan (files, what changes, why) and wait for my OK. After coding, explain what you built, why, and how I can verify it, and list any assumptions you made.

After each task, ask yourself the **"Understand"** question under it. If you can't answer it, ask the agent to explain before moving on.

---

## Stage 0: Finalize decisions

- [x] **T0.1** Settle the budget (D5): USC credits, or a fallback option. Update `DECISIONS.md`. → Local model for development, Haiku for the pre-freeze check and final run. *Changed 2026-12-17: local model only, $0 (D3–D5).*
- [x] **T0.2** Decide hints in or out (DESIGN §9 Q1, EVAL §2.3). Update all three docs. → Included (D13).
- [x] **T0.3** Confirm or adjust the 🟡 proposals: scope cuts (D9), retry limit (D11), split sizes, scoring rules. → All accepted.

**Done when:** no 🔴 items left in `DECISIONS.md`.
**Understand:** Why do hints have to be the same for every setup?

---

## Stage 1: Project setup and data

- [x] **T1.1 Repo setup.**
  - Create the virtual environment and install `requirements.txt`.
  - Create `.env` from `.env.example`.
  - Fill in the **Commands** section of `CLAUDE.md`.
  - **Done when:** `pytest` runs (0 tests is fine) and `.env` is listed by `git status --ignored`, never as a tracked file.
- [x] **T1.1b Local model setup** (DECISIONS D5).
  - Install Ollama, and pick a local model that runs well on this Mac and can write SQL.
  - Pick the Python package for talking to Ollama (new dependency: ask first).
  - Record both choices in `DECISIONS.md` D4.
  - **Done when:** one prompt sent from Python gets an answer from the local model.
- [x] **T1.2 Download BIRD Mini-Dev (SQLite).**
  - Download it into `data/raw/`.
  - Write a short `data/README.md` with the source link, license (CC BY-SA 4.0) and download steps.
  - **Done when:** the 3 chosen database files open, and the questions file loads.
- [x] **T1.3 Inspect and verify the 🔍 items in EVAL.md.**
  - Field names: is there a difficulty label and a question ID?
  - Schema length of each chosen database.
  - Difficulty mix of the subset.
  - The scoring rule in BIRD's `evaluation_ex.py`.
  - Record the findings in `EVAL.md`.
  - **Done when:** every 🔍 item is resolved or explicitly noted.
- [x] **T1.4 Build the splits** (EVAL §3).
  - Stratify by database and difficulty, use seed 42, aim for 30 practice / 100 test.
  - Save to `data/splits/`.
  - Record the checksum of `test.json`.
  - **Done when:** the split files exist, the mix of database and difficulty is similar in both, and the checksum is recorded.
- [x] **T1.5 Gold SQL sanity check** (EVAL §4, step 2). *Done after T2.2 (order swapped 2026-12-15, so the check runs through the real Executor).*
  - Run all gold queries read-only, twice.
  - Log any that error, time out or give different results, and exclude them.
  - **Done when:** the exclusion log exists, and the agent has not printed or opened any test questions.

**Understand:** Why do we split *before* writing any agent code, and why is the test set never looked at?

---

## Stage 2: Scoreboard and baseline (Setup A)

- [x] **T2.1 Config and `llm.py`.**
  - Load settings from `.env`.
  - One function to call the LLM, with retries and backoff on API errors.
  - Two providers, chosen by config: the local model (development) and Claude Haiku (pre-freeze check and final run).
  - Log every call (role, provider, tokens, cost, latency). Local calls cost $0.
  - Include a fake LLM for tests.
  - **Done when:** unit tests pass with the fake, **one** real local call works and is logged, and **one** real Claude call works and is logged (needs the $5 credit).
  - *Status 2026-12-15:* built; unit tests pass and the real Ollama call works and is logged. **Still open: the one real Claude call**, waiting for the $5 credit. Tick this task after it.
  - *Closed 2026-12-18:* ticked without the Claude call. Since D3–D5 changed (2026-12-17), every reported number comes from the local model and no paid API is used, so the one real Claude call moved to "Goals for Future Implementation". The Anthropic provider code and its fake-LLM tests stay in `llm.py`.
- [x] **T2.2 Executor** (DESIGN §4). *Built before T1.5 (2026-12-15).*
  - Read-only connection, single-SELECT check, timeout.
  - Returns an `ExecResult` with full rows plus a preview; errors are returned as data.
  - **Done when:** tests show that a write statement (e.g. `DELETE`) is rejected, a bad query returns an error without crashing, and the timeout works.
- [x] **T2.3 Shared state** (DESIGN §2) **and the scorer** (EVAL §5).
  - Define the typed state.
  - The scorer compares a predicted result against the gold result.
  - **Done when:** scorer tests cover row order, duplicate rows, column names, exact float comparison (plus the near-miss flag) and NULLs.
- [x] **T2.4 SQL Writer.**
  - Prompt file plus node, using the **shared template** (DESIGN §3.2).
  - Structured output, validated.
  - **Done when:** it works on 3 practice questions, run through the fake LLM and then the real one.
  - *Done 2026-12-16:* FakeLLM tests pass; Ollama run on practice questions 0, 9 and 10 works end to end (`eval/try_sql_writer.py`): 0/3 correct (one float near-miss, one value-format mismatch, one INNER vs LEFT JOIN). No tuning yet: that is T4.4.
- [x] **T2.5 Setup A graph and eval runner.**
  - Graph: Writer → Executor → END.
  - `eval/run_eval.py` runs a setup on a split and writes per-question records (EVAL §5).
  - **Done when:** a run on practice produces a results file and a summary.
  - *Done 2026-12-16:* Setup A on 5 practice questions with Ollama gave a results file, a summary and 5 traces (0/5 correct; not tuned). The test split is refused without `--final-run`.
- [x] **T2.6 Baseline run.**
  - Run Setup A on all 30 practice questions, with the local model.
  - Record tokens per question, so the Haiku cost can be estimated (real Haiku cost is measured in T4.4).
  - **Done when:** practice accuracy for Setup A (local model) is recorded.
  - *Done 2026-12-17:* 3/30 = 10.0% EX (Ollama, untuned), ~919 in / 97 out tokens per question. Recorded in EVAL §7.1.

**Understand:** Why must the scorer exist before the crew? What would go wrong if we judged progress by reading a few answers by eye?

---

## Stage 3: Review loop (Setup B)

- [x] **T3.1 Reviewer.**
  - Prompt plus node (DESIGN §3.3).
  - Outputs a verdict, a reason, and feedback when rejecting.
  - **Done when:** on a few practice examples it rejects an obviously wrong result and approves a correct one.
  - *Done 2026-12-17* (`eval/try_reviewer.py --n 5`, Ollama, practice questions 0, 9, 10, 15, 16): gold results 5/5 approved (0 false rejections); baseline-wrong results 3/5 rejected, 2/5 approved (false approvals). The rejections were triggered by empty or NULL results; the feedback was often vague or aimed at the wrong cause. Prompt tuning is T4.4.
- [x] **T3.2 Routing functions** (DESIGN §6).
  - After the Executor and after the Reviewer, with attempt counting and the give-up rule.
  - **Done when:** unit tests cover every row of both routing tables, including the retry limit.
  - *Done 2026-12-17:* `route_after_executor` and `route_after_reviewer` in `graph.py`; 23 new tests (every table row, both sides of the limit, hard failures, no state changes). A missing database now stops the run; Setup A uses the shared routing.
- [x] **T3.3 Setup B graph.**
  - Writer → Executor → Reviewer, with the loop; the SQL Writer sees the history and feedback.
  - **Done when:** a trace shows at least one real retry, and no run goes past 3 attempts.
  - *Done 2026-12-17:* `build_setup_b` in `graph.py`; 7 loop-scenario tests (FakeLLM); `run_eval.py --ids` and an attempt-limit safety check. Real run (Ollama, practice q9, q10, q16, q24): every question retried, all stopped at exactly 3 attempts and gave up (0/4).
  - ⚠️ *Finding:* the local Writer mostly **repeated the same SQL** on retries (1–2 distinct queries across 3 attempts), even with an explicit "no such column" error. The Reviewer's feedback was also often vague or aimed at the wrong cause. The loop works mechanically but rescued nothing here.
  - *Follow-up 2026-12-17 (Grace chose options B + C):* added a duplicate-query guard to the SQL Writer (one re-ask if the SQL repeats an earlier attempt, DESIGN §3.2) and a "must differ" line in the `fix` prompt block. Rerun on the same 4 questions: distinct queries went from 7 to 10 of 12 attempts, but still 0/4 correct, at 5.75 calls/q (was 5.25). Feedback quality is left for T4.4.
- [x] **T3.4 Practice run for B.**
  - Run Setup B on practice; compute the rescue, break and give-up rates and the Reviewer 2×2 table (EVAL §6.3–6.4).
  - **Done when:** the numbers for A vs B on practice are recorded.
  - *Done 2026-12-17:* `eval/compare.py` (loop metrics, Reviewer 2×2, paired A vs B, attempt-1 sanity check) and an aligned `attempt_verdicts` record field. Ollama practice run: A 3/30, B 4/30 (one rescue, no breaks), 53% give-up, ~4.8× the calls. The Reviewer rejects 47 of 57 wrong results, but the Writer rarely fixes them. Numbers in EVAL §7.1.

- [x] **T3.5 Improve the B loop (added 2026-12-17 at Grace's request; brings part of T4.4 forward).**
  - From the T3.4 traces: (1) after `no such column/table`, show the closest real names from the schema; (2) stop when the Writer still repeats a query after the duplicate re-ask; (3) Reviewer feedback rules: no rejections for presentation alone, name the exact fix, explain empty results.
  - *Tried 1+2+3 (2026-12-17, Ollama, practice):* EX 3/30 (was 4/30), 3.77 calls/q (was 4.83), false approvals 14/42 (was 10/57). Cheaper, not more accurate; the Reviewer became more lenient. Details in EVAL §7.1.
  - *Grace's decision:* keep 1 and 2; **revert 3** for now (kept on record to revisit in T4.4).
  - *Kept version (1+2), 2026-12-17:* EX 4/30, the same questions as before T3.5; 4.07 calls/q (was 4.83), same Reviewer counts. Cheaper, answers unchanged.
  - *Checklist Reviewer (2026-12-17, Grace's decision: keep):* the Reviewer lists each requirement with evidence; code decides the verdict and builds the feedback. Judged alone on 25 practice questions: false rejections 7 → 2, false approvals 7 → 9. In Setup B: EX 4/30 (q48 gained, q313 lost), 3.47 calls/q, output tokens +70%, false approvals in the loop 22% → 41%. Details in EVAL §7.1; tie handling and false approvals to revisit in T4.4.
- [x] **T3.6 Richer schema text (all setups).**
  - Add BIRD column descriptions and a few sample values per column to `schema_text`; re-run A and B on practice.
  - *Done 2026-12-17:* `schema.rich_schema_text` and config `SCHEMA_STYLE=plain|rich` (default rich; DESIGN §5). Practice (Ollama): A 3/30 (unchanged), **B 8/30** (was 4/30): 5 rescues, 0 breaks vs A. ~3.3× the input tokens; largest prompt 6,996 tokens. Details in EVAL §7.1.

**Stage 3 results:** summary in EVAL §7.2 (practice, local model): Setup B 8/30 vs Setup A 3/30 with the rich schema (5 rescues, 0 breaks).

**Understand:** What are rescue rate and break rate, and why do you need both?

---

## Stage 4: Full crew (Setup C) and freeze

- [x] **T4.1 Planner.**
  - Prompt plus node (DESIGN §3.1); structured plan with assumptions.
  - **Done when:** plans for 3 practice questions reference only real tables.
  - *Done 2026-12-17:* `agents/planner.py` with a code table check (one re-ask, then fail); 14 FakeLLM tests. `eval/try_planner.py --n 3` (Ollama, rich schema, practice q0, q9, q10): all tables real, and every plan covers the tables the gold SQL uses (3/3); 1 call each, ~5.5K in / ~280 out tokens.
- [x] **T4.2 Explainer.**
  - Prompt plus node (DESIGN §3.4); handles both `answered` and `gave_up`.
  - **Done when:** the answers use only values from the result and state the assumptions.
  - *Done 2026-12-17:* `agents/explainer.py` (fixed messages without an LLM call for `failed` / no result; failures never change status) and the `unsupported_numbers` diagnostic; 20 FakeLLM tests. `eval/try_explainer.py --n 3` (Ollama, practice q0, q10, q15; gold result as accepted, Setup A's wrong result as unverified): 0/6 answers with unsupported numbers; accepted answers state the assumptions; unverified answers start with "No reliable answer was found". Seen once: the answer named a column (copied from the Planner's assumptions) despite the rule; to watch in T4.4.
- [x] **T4.3 Setup C graph** (DESIGN §7).
  - **Done when:** a full run on practice completes, with traces saved.
  - *Done 2026-12-17:* `build_setup_c` (Planner → loop → finish → Explainer); FakeLLM graph tests. Full practice run: 6/30 EX, 5.03 calls/q, traces saved; details in EVAL §7.3.
- [x] **T4.4 Practice tuning.**
  - Improve prompts using **practice only**.
  - Keep a short log of what changed and why.
  - **Checklist Reviewer:** check its false-approval rate (41% inside the loop on the local model) and the "ties" false rejections, after T3.6, on the local model.
  - **Revisit the T3.5 Reviewer feedback rules** (reverted 2026-12-17; wording in DESIGN §3.3 and EVAL §7.1). Problems seen on practice: vague feedback ("check the conditions"), rejections over rounding, invented column names, self-contradicting advice, empty results approved with an excuse. Try a version that keeps "name the exact fix" without making the Reviewer lenient, after T3.6 (richer schema).
  - ~~Haiku practice check~~: dropped 2026-12-17 (DECISIONS D3–D5: reported numbers are local only). Moved to "Goals for Future Implementation".
  - **Done when:** A, B and C have been run on practice with the tuned prompts on the local model and you're satisfied, or the time box (🟡 3 hours) runs out.
  - *Done 2026-12-17 (no runs, by Grace's choice):* adopted only `MAX_OUTPUT_TOKENS` 4,096 (fixes q32's cut-off). Five prompt/design candidates logged as not adopted because unmeasured (EVAL §7.4).
  - *Round 2 (measured, 2026-12-17):* Reviewer rules rejected (37/50 vs 39/50); Explainer wording adopted; hiding the plan from the Reviewer had no effect (same 6/30, same first SQL on 30/30). EVAL §7.4.
- [x] **T4.5 Freeze.**
  - Record the frozen config (local model `qwen2.5-coder:14b`, schema style, retry limit, token cap). Commit everything and tag `eval-freeze`.
  - Estimate the final run's **time** from the practice logs (EVAL §9): seconds per question × 100 × 3 setups. Cost is $0.
  - **Done when:** the tag exists and the time estimate is written down.
  - *Done 2026-12-17:* frozen config and time estimate in EVAL §7.4; tag `eval-freeze`, then `eval-freeze-v2` after round 2 (2.5–4 h awake time, $0).

**Understand:** Why does the same SQL Writer prompt have to be used in A, B and C?

---

## Stage 5: Final comparison

- [x] **T5.1 Final test run.**
  - Run A, B and C on `test` once, at the `eval-freeze-v2` tag, with the Mac kept awake (`caffeinate -i`).
  - **Done when:** 3 results files exist and the test checksum is unchanged.
  - *Done 2026-12-17 (18:34–22:04):* A 11/100, B 12/100, C 17/100; checksum unchanged; EVAL §7.
- [x] **T5.2 Metrics and tables.**
  - Compute all metrics and fill in Tables 1–3 (EVAL §7).
  - **Done when:** the tables are complete and the paired counts are computed.
  - *Done 2026-12-17:* Tables 1–3 filled in EVAL §7 (paired counts and sign tests included).

**Understand:** With 100 questions and one run, how large a difference would you trust, and why?

---

## Stage 6: Failure analysis

- [x] **T6.1** Label every wrong test answer for B and C, plus a sample from A if time allows, using the EVAL §8 categories.
- [x] **T6.2** Pick 2–3 worked examples, e.g. "Reviewer caught a missing date filter" or "Reviewer wrongly rejected a correct query".

**Done when:** a count per category per setup exists, and the examples are written up.

*Done 2026-12-18:* all wrong test answers labelled for A, B and C (260). Counts, patterns and 4 worked examples in `docs/FAILURE_ANALYSIS.md`; labels in `eval/results/failure_labels_test.json`.

---

## Stage 7: Gradio demo

- [ ] **T7.1** Gradio app.
  - A question box and a database picker.
  - Shows the final answer and a **"show my work"** panel: plan, each SQL attempt, Reviewer verdicts, retry count.
  - **Done when:** it works on questions *outside* the test set (write a few new ones yourself) and handles a give-up gracefully.
  - *Built 2026-12-19, not yet ticked:* `app/gradio_app.py` (question, optional hint, database and setup pickers; live step log; answer; result table; "Show my work" with plan, attempts, verdicts, feedback, retries, calls and tokens; a trace per run; local only, telemetry off). `setups.stream_question()` added for the live updates; trace writing moved to `querycrew/trace.py` (shared with `run_eval.py`). 15 FakeLLM tests (answered, give-up, database error, Ollama down, crash, empty input). Real check on practice (Setup C): q333 answered with the correct 201 rows; q309 gave up after 3 rejections and was shown as unverified, matching the frozen practice run. **Still open:** Grace's own questions outside the test set.

---

## Stage 8: Write-up

- [ ] **T8.1** Fill in README → Results.
  - Tables 1–2, key findings, limitations (small test set, single run, one model, Mini-Dev subset).
- [ ] **T8.2** Add a short "Design decisions" section: link to DECISIONS.md, plus 3–4 sentences on workflow vs. agent and why.
- [ ] **T8.3** Update the project description (.tex) with the final stack and the real results.
- [ ] **T8.4** Draft resume bullets **only from the real measured results**.

**Done when:** someone else could read the README, rerun the evaluation, and understand the findings.

---

## Goals for Future Implementation

Out of scope unless Grace asks (CLAUDE.md rule 7).

- **Claude Haiku 5.5 run** (moved here 2026-12-17, DECISIONS D3–D5). The provider code already exists in `llm.py` (thinking off, effort `medium`). Steps: buy the $5 credit; run A, B and C on practice once (~2,000+ calls, so ask first); retune if needed; measure the real cost per question; then a test run with Haiku, reported next to the local numbers. Optionally test thinking on at low effort for the Reviewer (D10).
- **Autonomous-agent comparison** (DECISIONS D1): one LLM with database tools choosing its own steps, compared with the fixed workflow.
