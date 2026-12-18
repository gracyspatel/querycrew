# QueryCrew — Evaluation Spec

How we measure whether the crew helps: which data is used, how it's split, how answers are scored, which metrics are reported, and the exact order of the evaluation steps.
Project choices are in `../DECISIONS.md`. Graph and state details are in `DESIGN.md`.

**Last updated:** 2026-12-15 · **Status labels:** ✅ decided · 🟡 proposed (needs Grace's OK) · 🔍 verify when downloading

---

## 1. The question we are answering

> Does adding a Reviewer retry loop (Setup B), and then a Planner and Explainer (Setup C), improve execution accuracy over a single LLM call (Setup A), and at what extra cost?

A result of "no meaningful improvement" is a valid finding if it is measured carefully.

---

## 2. Data

### 2.1 Source ✅
**BIRD Mini-Dev, SQLite version, 2026 update** (released 2026-10-28). Verified on download, 2026-12-03 (T1.3):
- 500 question/SQL pairs over 11 databases. `question_id` runs 0–499.
- Fields per example: `question_id`, `db_id`, `question`, `evidence` (a hint, sometimes empty), gold `SQL`, `difficulty`.
- **Difficulty mix (all 500):** simple 8, moderate 32, challenging 460 (92%).
  - The GitHub README still says 30 / 50 / 20%. That describes the **older** release.
  - Comparing the 2025 archive with the 2026 file (question text only): just **13 of 500** questions kept the same wording, and those kept their old labels. So the 2026 release is essentially a **new, much harder question set**, not a relabelling.
- **File layout and download steps:** `data/README.md`. Questions come from Hugging Face (SHA-256 checked against the official manifest); the databases come from BIRD's `minidev.zip`.
- License: CC BY-SA 4.0. Credit BIRD in the README.
- Links:
  - Data on Hugging Face: https://huggingface.co/datasets/birdsql/bird_mini_dev
  - Code and README: https://github.com/bird-bench/mini_dev

**Why Mini-Dev instead of the full dev set:** it's small, curated, has corrected annotations, and ships in SQLite. That suits the one-week deadline.

**Reference point (not directly comparable):** BIRD's own fixed-prompt baseline scores Claude Haiku 5.5 at **59.6% EX** on the SQLite version (Hugging Face dataset card). That covers all 500 questions and 11 databases, uses BIRD's prompt (schema with column descriptions and example values), and does no review or retry. It's a sanity check for our Setup A, not a target.

### 2.2 Subset ✅
Use **3 databases**, all questions from each (counted from the 2026 file, 2026-12-03):

| Database | Questions | Simple / moderate / challenging | No hint | Tables / columns | Schema size (~tokens) | Why |
|---|---|---|---|---|---|---|
| `student_club` | 37 | 1 / 3 / 33 | 13 | 8 / 48 | ~550 | Relatable demo domain (club events, budgets, members) |
| `superhero` | 50 | 0 / 3 / 47 | 20 | 10 / 31 | ~560 | Clear, intuitive schema |
| `california_schools` | 49 | 1 / 5 / 43 | 9 | 3 / 89 | ~980 | Different domain; adds variety |
| **Total** | **136** | **2 / 11 / 123** | **42** | | | |

- **Schema size** is the plain `CREATE TABLE` text, at ~4 characters per token. BIRD's richer schema text (with column descriptions and example values) is ~1,650 / ~920 / ~2,170 tokens. The largest of all 11 databases is ~3,800. Every schema fits easily (see DECISIONS D4, `num_ctx`).
- **Kept, not swapped:** the difficulty mix is lopsided, but every Mini-Dev database is about 90% "challenging", so swapping would not fix it.
- **No hint:** 42 of 136 questions have empty `evidence`. They get no hint in any setup, the same way (D13).

### 2.3 Hints ✅
Every setup (A, B and C) receives BIRD's `evidence` hint for each question, passed the same way through the shared prompt template (DECISIONS D13).

---

## 3. Splits ✅

| Split | Size | Used for |
|---|---|---|
| `practice` | 30 | Development, debugging, prompt tuning: as many runs as needed (within budget) |
| `test` | 100 | **One** final run per setup, after everything is frozen |

**How to split:**
1. Stratify by database and by difficulty, so both splits have the same mix. With 123 of 136 questions "challenging", this mostly balances the databases.
2. Use a fixed random seed (`42`). Record it.
3. The 6 questions left over (136 − 130) are not used.
4. Save to `data/splits/practice.json` and `data/splits/test.json`.
5. Record a checksum of `test.json` in this file once created. If the checksum ever changes, the test set was touched.

**Built 2026-12-15 (T1.4)** with `eval/make_splits.py`, seed `42`:
- **Method:** group questions by (database, difficulty). Practice slots (30) and unused slots (6) are allocated to each group in proportion to its size, using the largest-remainder method. Test gets the rest of each group. Within each group, questions are sorted by `question_id`, then shuffled with the seed.
- Both files hold full records (`question_id`, `db_id`, `question`, `evidence`, `SQL`, `difficulty`), sorted by `question_id`. The script refuses to overwrite a different `test.json`.

| Database | Difficulty | Practice | Test | Unused |
|---|---|---|---|---|
| `california_schools` | challenging | 10 | 31 | 2 |
| `california_schools` | moderate | 1 | 4 | 0 |
| `california_schools` | simple | 0 | 1 | 0 |
| `student_club` | challenging | 7 | 24 | 2 |
| `student_club` | moderate | 1 | 2 | 0 |
| `student_club` | simple | 0 | 1 | 0 |
| `superhero` | challenging | 10 | 35 | 2 |
| `superhero` | moderate | 1 | 2 | 0 |
| **Total** | | **30** | **100** | **6** |

- Both simple questions fall in `test`, so `practice` has none. This is acceptable because results are reported by database (DECISIONS D6).

| File | SHA-256 |
|---|---|
| `data/splits/test.json` | `d4f1922e8a3741cf486d8a3ac0e7d708fbc68ec122bf0fe5f586e6b9a71e109e` |
| `data/splits/practice.json` | `48b0bffb992ebbc8e6e33bb5f0fe7853db2fe49d967a202e777b2e2d0c6527eb` |

Check: `shasum -a 256 data/splits/test.json` must print the value above.

**Rules (also in CLAUDE.md):**
- During development, nobody looks at test questions or gold SQL, including the coding agent.
- Gold SQL and splits are never edited.
- If a gold query turns out to be broken (§4, step 2), **exclude** it and log the exclusion. Never "fix" it.

---

## 4. Evaluation protocol (order of steps) ✅

1. **Build the splits** (§3).
2. **Sanity-check the gold SQL.**
   - Run every gold query in `practice` and `test` through the Executor (read-only).
   - Log any that error, time out, or return different results on two runs. These get excluded.
   - This check only *runs* gold SQL; nobody reads the test questions.
   - **Done 2026-12-15 (T1.5)** with `eval/check_gold.py`, using the T2.2 Executor (10 s timeout, 2 runs each). The results are in `data/gold_check.json`: IDs, statuses, error types, row counts and timings only.
     - **All 130 OK, 0 excluded.** Practice 30/30, test 100/100. No gold query returned 0 rows.
     - Results were compared between runs as a set of rows (the scorer's rule).
     - ⚠️ **Slow gold query:** question 40 (test, `california_schools`) takes ~7.6 s in every run (6 timings, 7.5–7.8 s), which is 76% of the 10 s timeout. All others take ≤ 0.22 s. Resolved: the scorer runs gold queries with a 30 s timeout (DECISIONS D10).
3. **Development loop:** iterate on prompts and code using `practice` only.
4. **Freeze.** Commit, then tag the repo (🟡 `eval-freeze`). This fixes the prompts, config, model name and code. No changes after this point.
5. **Final run:** run A, B and C on `test`, once each, with the frozen tag.
   - *Enforced in code (T2.5):* `eval/run_eval.py --split test` refuses to run without `--final-run`, and on `test` it prints only the summary, never per-question content.
6. **Analysis:** compute the metrics (§6) and do the failure analysis (§8).
7. **Report:** fill in the results tables (§7) and write the findings in the README.

If a bug is found after step 5, fix it, re-tag, and **re-run all three setups**. Report that this happened.

---

## 5. Scoring a single question ✅

**Which SQL is scored** (DESIGN §7): the last SQL that executed without error. If none executed, the question counts as **incorrect**.

**Execution match:** run the predicted SQL and the gold SQL against the same database, then compare the results. This is **BIRD's strict EX rule**, matching `evaluation/evaluation_ex.py` in the mini_dev repo (checked 2026-12-03): `set(predicted_rows) == set(gold_rows)`. The 2026 dataset card asks for this "original strict EX metric".
- **Rows are compared as a set of tuples.** Row order and duplicate rows are ignored. Questions like "top 3" are already limited by `LIMIT` in both queries.
- **Column names are ignored.** Only values count. Column *order* within a row does matter.
- **Values are compared exactly, as SQLite returns them.** No float rounding: `0.3333` ≠ `0.33333333`, and `1` (integer) = `1.0` (float), as in Python.
  - *Diagnostic only:* the scorer also flags a **float near-miss**, i.e. results that would match if floats were rounded to 4 decimal places. The count is reported, but it never changes a score.
- **NULL equals NULL** (Python `None == None`), as in BIRD.
- **Ties:** the BIRD site notes that for `ORDER BY … LIMIT 1` questions with ties, both tie-aware and non-tie-aware queries are considered valid. v1 accepts a prediction if it matches the gold result. Tie cases noticed during failure analysis are reviewed by hand and reported.
- **Timeouts:** BIRD allows 30 seconds per query. Our agent queries get 10 s (DESIGN §4), but the scorer runs **gold** queries with 30 s (DECISIONS D10, 2026-12-15), because one gold query takes ~7.6 s (§4, step 2). Any gold query that failed in T1.5 would be excluded; none did.
- **Gold query fails during scoring (decided 2026-12-15, T2.3):** the scorer raises `GoldQueryError` and the run stops. It is never counted as a wrong answer, because after T1.5 that can only mean something is broken (e.g. a wrong database path). The error message has no SQL or SQLite error text, so test content is never printed.

Each question gets one record:

```
question_id, db_id, difficulty, setup, split, run_id, provider, model, correct (bool),
status, attempts, final_sql, exec_error, error, float_near_miss, reviewer_verdicts[],
attempt_sqls[], attempt_correct[], n_llm_calls, input_tokens, output_tokens, cost_usd, latency_s
```

- **Added in T2.5 (2026-12-16):** `attempt_sqls` and `attempt_correct` (each executed attempt scored against the gold result; `null` = did not execute). §6.3–6.4 (rescue/break rates, the Reviewer 2×2 table) need per-attempt correctness, not just the final answer. Also `split`, `run_id`, `provider`, `model` and `error` (why a run failed).
- Records never contain the question text. `latency_s` is the pipeline's time only, without scoring.
- The gold query runs **once per question**, and every attempt is scored against that result.

The records are saved to `eval/results/<setup>_<split>_<timestamp>.jsonl`, appended as each question finishes. A summary (§6.1–6.2) is saved next to it as `<same name>_summary.json`. Only result files that are reported (T2.6, the pre-freeze check, the final run) are committed; scratch runs are not.

---

## 6. Metrics ✅ (list) / 🟡 (definitions)

### 6.1 Primary
- **Execution accuracy (EX):** % of questions scored correct (§5). Reported overall and **by database** (~30–37 test questions each).
  - Not reported by difficulty: the test set will hold only ~1 simple and ~8 moderate questions, where a single question swings the score by 10–100 points. The difficulty counts are listed as a note under Table 1 instead.

### 6.2 Cost and speed
- LLM calls per question (mean)
- Input and output tokens per question (mean)
- Cost per question and total cost (USD, from `llm.py` logs)
- Latency per question (mean and median, in seconds)

### 6.3 Loop behavior (Setups B, C)
- **Retry rate:** % of questions that used more than 1 attempt.
- **Rescue rate:** % of questions where attempt 1 was wrong but the final scored SQL was correct. This is the direct measure of what the loop adds.
- **Break rate:** % of questions where attempt 1 was correct but the final scored SQL was wrong. This catches the loop making things worse.
- **Give-up rate:** % of questions ending with `status = gave_up`.

### 6.4 Reviewer quality (Setups B, C)
Every Reviewer verdict is compared against whether that attempt's result actually matched gold:

| | Result actually correct | Result actually wrong |
|---|---|---|
| **Reviewer approved** | ✅ correct approval | ❌ **false approval** (missed error) |
| **Reviewer rejected** | ❌ **false rejection** (wasted retry, possible break) | ✅ correct rejection |

Report the counts, plus:
- **false approval rate** = false approvals / all wrong results reviewed
- **false rejection rate** = false rejections / all correct results reviewed

### 6.5 Explainer check (Setup C, light) 🟡
Hand-check 🟡 15 random test answers. Do the numbers in `final_answer` appear in the result? Are the assumptions stated? Report it as "x / 15 faithful". This is a spot check, not a full metric.

---

## 7. Results tables (report format) ✅

**Final run: 2026-12-17, 18:34–22:04, local `qwen2.5-coder:14b`, code at `eval-freeze-v2` (later commits changed docs only), `test.json` checksum unchanged (`d4f1922e…`), Mac kept awake with `caffeinate -i`. Cost $0.** Files: `eval/results/A_test_20261217-183457.jsonl`, `B_test_20261217-184749.jsonl`, `C_test_20261217-201125.jsonl` (+ `_summary.json`, traces).

**Table 1: main results (test set)**

| Setup | EX overall | EX student_club (27) | EX superhero (37) | EX california_schools (36) | Calls/q | Input tok/q | Cost | Latency/q (mean / median) |
|---|---|---|---|---|---|---|---|---|
| A | **11/100 (11%)** | 5 | 4 | 2 | 1.00 | 3,454 | $0 | 7.6 s / 5.8 s |
| B | **12/100 (12%)** | 4 | 6 | 2 | 3.14 | 11,556 | $0 | 50.0 s / 40.0 s |
| C | **17/100 (17%)** | 5 | 8 | 4 | 4.74 | 15,269 | $0 | 67.7 s / 58.5 s |

*Note under Table 1:* test questions per database: superhero 37, california_schools 36, student_club 27; per difficulty: 90 challenging, 8 moderate, 2 simple. Float near-misses: A 1, B 1, C 0. Largest single prompt 7,135 tokens (C), under `num_ctx` 16,384. No run `failed`; give-ups A 15 (no SQL executed), B 19, C 20.

**Table 2: paired comparison** (counts on the same 100 questions)

| Comparison | Only first correct | Only second correct | Both correct | Both wrong | Sign test (two-sided) |
|---|---|---|---|---|---|
| A vs B | 1 | 2 | 10 | 87 | p = 1.0 |
| A vs C | 6 | 12 | 5 | 77 | p = 0.24 |
| B vs C | 6 | 11 | 6 | 77 | p = 0.33 |

*Why paired:* all setups answer the same questions. Counting the questions where only one of the two setups is right shows *where* the difference comes from. It's more informative than comparing two percentages.

**Table 3: loop and Reviewer stats** (§6.3, §6.4)

| | A | B | C |
|---|---|---|---|
| Right on attempt 1 | 11 | 11 | 14 |
| Retry rate | – | 37% | 21% |
| Rescues (wrong → right) | – | 2 | 3 |
| Breaks (right → wrong) | – | 1 | 0 |
| Stuck-loop stops (`repeated_query`) | – | 12 | 14 |
| Reviewer false approval rate | – | 57.5% (69 of 120 wrong results) | 62.7% (64 of 102) |
| Reviewer false rejection rate | – | 7.7% (1 of 13) | 5.9% (1 of 17) |

B's first attempt was identical to A's SQL on 100/100 questions (temperature 0), so every A/B difference comes from the loop.

**Findings (test set):**
- **C is best (17%), but the evidence is weak.** C beats A by 12 to 6 and B by 11 to 6 on the questions where they differ; neither is significant at this sample size (p = 0.24 and 0.33).
- **The Reviewer loop alone barely helps on test:** B is +1 over A (2 rescues, 1 break). On practice it was +5; that gain did not carry over, which is the expected cost of tuning on 30 questions.
- **C's gain comes from two places:** the Planner (14 right on attempt 1 vs 11) and the loop (3 rescues, 0 breaks). C also gets *different* questions right: only 5 of its 17 are among A's 11.
- **The Reviewer is still the bottleneck:** it approves 57–63% of wrong results, and it now also rejects a few right ones (1 each in B and C).
- **Cost of the crew:** C uses 4.7× A's calls, 4.4× its input tokens, and ~9× its latency for +6 points.
- **Explainer:** 0 errors; 4 of 95 answers flagged by the number check (not yet read; some flags are thresholds from the question).

**Practice vs test:**

| | Practice (30) | Test (100) |
|---|---|---|
| A | 10% | 11% |
| B | 26.7% | 12% |
| C | 20% | 17% |

A is stable; B dropped most, consistent with the loop's prompts (Reviewer feedback, checklist) having been tuned on practice; C held up best.

**How to read the numbers 🟡:** with ~100 test questions and one run per setup, a difference of a few questions can be noise. Claim an improvement only when the paired counts clearly favor one setup. Report the small sample size and the single run as limitations.

### 7.1 Development baselines (practice set, local model; NOT reported results)

These track progress during development. They use the same local model as the reported numbers (DECISIONS D3, changed 2026-12-17), but they are practice numbers, so they are not the reported results. (The "estimated Haiku cost" lines below are old assumptions, kept for the record; Haiku is now future work.)

**Setup A, `qwen2.5-coder:14b`, untuned prompt (T2.6, 2026-12-17).** File: `eval/results/A_practice_20261217-045808.jsonl` (+ `_summary.json`).

| | EX | california_schools | student_club | superhero |
|---|---|---|---|---|
| Setup A (Ollama) | **3/30 = 10.0%** | 0/11 | 1/8 | 2/11 |

- **Status:** 28 answered, 2 gave up (database errors: a column that doesn't exist, and a wrong alias). 1 float near-miss.
- **Of the 28 that ran:** 6 returned 0 rows, and 12 returned a different number of rows than gold. So many errors are visible from the result alone, which is what the Reviewer (Setup B) is meant to catch.
- **Cost and speed:** 1 call per question, ~919 input / ~97 output tokens (max 1,431 / 357), latency mean 7.0 s, median 6.0 s, $0.
- **Estimated Haiku cost for Setup A (assumption, not a measurement):** ~$0.00014 per question (≈ 919 × $0.10/M + 97 × $0.50/M), so ~$0.004 for 30 practice questions and ~$0.014 for 100 test questions. The tokens were counted by Qwen's tokenizer; Claude's will differ somewhat. The real Haiku cost is measured in T4.4.
- **Context check (DECISIONS D4):** the largest prompt was 1,431 tokens, far below `num_ctx` = 16,384.
- **Context for the number:** BIRD's own Haiku 5.5 baseline is 59.6% EX on all 500 questions, with a richer schema prompt (column descriptions and sample values) and a much stronger model. It's a sanity reference, not a comparable number (§2.1).

**Setup B, `qwen2.5-coder:14b`, untuned prompts, with the duplicate-query guard (T3.4, 2026-12-17).** File: `eval/results/B_practice_20261217-054651.jsonl` (+ `_summary.json`). Compared with `eval/compare.py`.

| | EX | california_schools | student_club | superhero | calls/q | input tokens/q | latency mean |
|---|---|---|---|---|---|---|---|
| Setup A (Ollama) | 3/30 = 10.0% | 0/11 | 1/8 | 2/11 | 1.00 | 919 | 7.0 s |
| Setup B (Ollama) | **4/30 = 13.3%** | 0/11 | 2/8 | 2/11 | 4.83 | 5,705 | 34.9 s |

- **Paired:** both right 3 (q307, q333, q351); only B 1 (q313); only A 0; neither 26. **The difference is one question**, which is noise-level on 30 questions, not evidence that B is better.
- **Sanity check:** B's attempt 1 was the same SQL as A's on 30/30 questions, so the local model is repeatable at temperature 0 and the pairing is fair.
- **Loop behavior (§6.3):** retry rate 20/30 (66.7%); rescue 1/30 (1 of the 27 wrong first attempts, q313); break 0/30; give-up 16/30 (53.3%).
- **Reviewer 2×2 (§6.4), 62 reviewed attempts:**

  | | result right | result wrong |
  |---|---|---|
  | approved | 4 | 10 (false approvals) |
  | rejected | 1 (false rejection) | 47 |

  False approval rate 10/57 = 17.5%; false rejection rate 1/5 = 20.0% (very few right results to judge).
- **Reading:** the Reviewer catches most wrong results (47/57), but the Writer almost never turns a rejection into a correct query (1 rescue in 27 tries). The bottleneck is the fix, not the detection. On q313 the Reviewer also rejected a correct attempt 2 before approving the same correct result at attempt 3.
- **Cost:** ~4.8× the calls and ~6.2× the input tokens of A, ~5× the latency. Estimated Haiku cost (assumption): ~$0.0008 per question.

**Setup B after T3.5 loop fixes, 2026-12-17.** Changes: (1) similar-name hint, (2) stuck-loop stop, (3) stricter Reviewer feedback rules. Files: 1+2+3 `eval/results/B_practice_20261217-091454.jsonl`; 1+2 (kept) `eval/results/B_practice_20261217-093401.jsonl` (+ `_summary.json`).

| | EX | calls/q | input tokens/q | latency mean | retry | rescue | give-up | false approval | false rejection |
|---|---|---|---|---|---|---|---|---|---|
| B before T3.5 | 4/30 | 4.83 | 5,705 | 34.9 s | 20/30 | 1 | 16/30 | 10/57 = 17.5% | 1/5 |
| B with 1+2+3 (tried) | 3/30 | 3.77 | 4,512 | 28.8 s | 15/30 | 0 | 13/30 | 14/42 = 33.3% | 0/3 |
| **B with 1+2 (kept)** | **4/30** | **4.07** | **4,838** | 32.2 s | 15/30 | 1 | 16/30 | 10/45 = 22.2% | 1/5 |

- **With 1+2+3, accuracy:** same as Setup A (3/30, the same three questions). q313, the earlier rescue, was lost: this time the Reviewer approved a wrong attempt. One question either way is noise.
- **Cost:** ~22% fewer calls and ~21% fewer input tokens than B before. The stuck-loop stop fired on 6 questions.
- **Reviewer:** more concrete feedback, but more lenient: wrong results approved went from 10 to 14, and it approved an empty result with an excuse (q16). It also sometimes names columns that don't exist (q31) or reverses its own advice (q10).
- **Kept version (1+2, change 3 reverted):** the same 4 correct questions as before T3.5 (q313 rescued again), the same Reviewer counts (10 false approvals, 1 false rejection), with ~16% fewer calls and ~15% fewer input tokens; the stuck-loop stop fired on 8 questions. So change 3 is what lost q313 and made the Reviewer more lenient; 1+2 save cost without changing any answer here.
- **Similar-name hint:** reached the Writer (e.g. q24: "`School Type` is in `frpm`"), but the local model didn't always act on it.

**Checklist Reviewer (2026-12-17, kept).** The Reviewer lists each requirement of the question with evidence and `met`; code turns unmet requirements into the verdict and feedback (DESIGN §3.3). Setup B file: `eval/results/B_practice_20261217-104525.jsonl` (+ `_summary.json`).

*Reviewer alone* (`eval/try_reviewer.py --n 30`, the same 25 practice questions: gold result should be approved, Setup A's wrong result rejected):

| | right approved | right rejected | wrong rejected | wrong approved | correct calls |
|---|---|---|---|---|---|
| Old Reviewer (T3.1) | 18/25 | **7** | 18/25 | 7 | 36/50 |
| Checklist Reviewer | 23/25 | **2** | 16/25 | 9 | 39/50 |

*Inside Setup B* (practice, local model):

| | EX | rescues | give-up | calls/q | input tok/q | output tok/q | latency mean | false approvals | false rejections |
|---|---|---|---|---|---|---|---|---|---|
| Old Reviewer (T3.5 kept) | 4/30 | 1 (q313) | 16/30 | 4.07 | 4,838 | 420 | 32.2 s | 10/45 = 22% | 1/5 |
| Checklist Reviewer | 4/30 | 1 (q48) | 10/30 | 3.47 | 4,312 | 712 | 51.7 s | 16/39 = 41% | 0/4 |

- Accuracy is a draw (q48 gained, q313 lost). q48 is the first `california_schools` question solved by any setup: the checklist named a specific unmet requirement and the Writer fixed it.
- The checklist protects correct answers much better (7 → 2 false rejections when judged alone) and gives concrete feedback, but approves more wrong results inside the loop, so it gives up less and makes fewer calls.
- Output is ~70% longer. Estimated Haiku cost (assumption): ~$0.00079/q vs ~$0.00069/q.
- Both remaining false rejections when judged alone were about ties ("list all tied rows" when the result has no tie). To revisit in T4.4, with the false-approval rate.

**Rich schema (T3.6, 2026-12-17, default).** Column descriptions and example values in the schema text, for every setup (DESIGN §5). Files: A `eval/results/A_practice_20261217-113619.jsonl`, B `eval/results/B_practice_20261217-114138.jsonl` (+ `_summary.json`). Setup B uses the checklist Reviewer.

| | EX | california_schools | student_club | superhero | calls/q | input tok/q | output tok/q | latency mean | largest prompt |
|---|---|---|---|---|---|---|---|---|---|
| A, plain | 3/30 | 0/11 | 1/8 | 2/11 | 1.00 | 919 | 97 | 7.0 s | 1,431 |
| **A, rich** | **3/30** | 1/11 | 1/8 | 1/11 | 1.00 | 3,480 | 95 | 10.4 s | 5,597 |
| B, plain (checklist) | 4/30 | 1/11 | 1/8 | 2/11 | 3.47 | 4,312 | 712 | 51.7 s | |
| **B, rich (checklist)** | **8/30 = 26.7%** | 2/11 | 2/8 | 4/11 | 3.60 | 14,392 | 730 | 30.9 s | 6,996 |

- **A:** the rich schema doesn't change the score (gained q31, lost q351).
- **B vs A, both rich (paired):** both right 3; only B 5 (q48, q299, q340, q356, q371); only A 0. **5 rescues, 0 breaks.** The first clear loop effect so far, but 5-vs-0 on 30 practice questions is still weak evidence (exact two-sided sign test p ≈ 0.06), and these prompts were developed on practice.
- **B loop:** retry 16/30, rescue 5/30, break 0/30, give-up 7/30. Reviewer: 0 false rejections (0/8), false approvals 15/39 = 38.5%.
- **Reading:** with real value spellings and column meanings in view, the Writer can act on the Reviewer's feedback (e.g. q299 failed every time on `'closed'` vs `'Closed'` before). The schema alone doesn't help a single call; the loop plus the schema does.
- **Cost:** ~3.3× B's input tokens. Estimated Haiku cost (assumption): ~$0.0018/q for B, ~$0.0004/q for A. Largest prompt 6,996 tokens, well under `num_ctx` 16,384 (DECISIONS D4).

### 7.2 Stage 3 results summary (practice set, local model; 2026-12-17)

**Scope.** All numbers: the 30 practice questions, local development model `qwen2.5-coder:14b` (temperature 0), strict BIRD EX. They are development results, not reported results: prompts were developed on these same questions, and the reported numbers come from the one-time test run (Stage 5) with the same local model.

**What Stage 3 built.**
- **Reviewer (T3.1, checklist version since 2026-12-17):** lists each requirement of the question and hint with evidence; code turns unmet requirements into the verdict and feedback.
- **Routing (T3.2) and the Setup B graph (T3.3):** Writer → Executor → Reviewer with at most 3 attempts (DECISIONS D11).
- **Loop fixes (T3.5):** duplicate-query guard, similar-name hint after a missing column or table, and a stop when the Writer keeps repeating itself.
- **Measurement (T3.4):** `eval/compare.py` for rescue / break / give-up rates, the Reviewer 2×2 table and paired A-vs-B comparison; `eval/try_reviewer.py --out` to compare Reviewer versions.
- **Rich schema (T3.6):** column descriptions and example values for every setup (DESIGN §5).

**Progression (EX on 30 practice questions).**

| Step | Setup A | Setup B | B calls/q | B input tok/q | B rescues / breaks vs A |
|---|---|---|---|---|---|
| Baseline (T2.6, T3.4) | 3/30 | 4/30 | 4.83 | 5,705 | 1 / 0 |
| Loop fixes kept (T3.5) | 3/30 | 4/30 | 4.07 | 4,838 | 1 / 0 |
| Checklist Reviewer | 3/30 | 4/30 | 3.47 | 4,312 | 1 / 0 |
| **Rich schema (T3.6)** | **3/30** | **8/30 = 26.7%** | 3.60 | 14,392 | **5 / 0** |

Tried and reverted: stricter Reviewer feedback rules (T3.5 change 3): B 3/30, more lenient Reviewer.

**Reviewer quality.**
- Judged alone (25 practice questions, gold result vs Setup A's wrong result): old Reviewer 36/50 correct calls (7 false rejections, 7 false approvals); checklist Reviewer 39/50 (2 false rejections, 9 false approvals).
- Inside Setup B with the rich schema: 0/8 false rejections, 15/39 false approvals (38.5%).

**Main findings.**
1. **The loop only helps when the Writer can act on the feedback.** With the plain schema, the Reviewer caught most wrong results but the Writer fixed about 1 in 27. With real value spellings and column meanings in the schema, B fixed 5 questions and broke none (e.g. q299: `'closed'` vs `'Closed'`).
2. **The rich schema alone does not help a single call** (A stayed at 3/30).
3. **Cheap wins:** the duplicate guard and stuck-loop stop cut calls ~16% without changing any answer.
4. **Reviewer trade-off:** the checklist almost never rejects a correct result (important once accuracy rises), but lets ~40% of wrong results through inside the loop.

**Limitations (to state in the write-up).**
- 30 questions: one question = 3.3 points. B vs A with the rich schema is 5 rescues vs 0 breaks (exact two-sided sign test p ≈ 0.06): suggestive, not conclusive.
- Prompts and design choices were made on these same 30 questions, so these numbers are optimistic.
- Local 14B model (also the reported model since 2026-12-17). Whether the findings carry over to a stronger model such as Claude Haiku is future work.
- `california_schools` stays hardest (2/11 at best).

**Cost.** $0: everything runs on the local model (DECISIONS D5, changed 2026-12-17). *Old estimate for Haiku, kept for future work (assumption):* A ≈ $0.0004/q, B ≈ $0.0018/q with the rich schema.

**Open for Stage 4 / T4.4.** Checklist false approvals and "ties" false rejections; the reverted feedback rules. (Haiku with thinking is now future work.)

### 7.3 Setup C, first full run (T4.3, 2026-12-17)

Practice, local `qwen2.5-coder:14b`, rich schema, committed prompts (the T4.4 prompt edits were made after the run had loaded its prompts). File: `eval/results/C_practice_20261217-142154.jsonl`.

| Setup | EX | Attempt 1 right | Rescues | Calls/q | Input tok/q | Latency mean |
|---|---|---|---|---|---|---|
| A (rich) | 3/30 (10%) | 3 | – | 1.0 | 3,480 | 10.4 s |
| B (rich) | 8/30 (26.7%) | 3 | 5 | 3.60 | 14,392 | 30.9 s |
| C (rich) | **6/30 (20%)** | **6** | **0** | 5.03 | 17,619 | 102.6 s |

By database (C): `superhero` 5/11, `california_schools` 1/11, `student_club` 0/8. Status: 22 answered, 7 gave up, 1 failed. C is about 3× slower than B per question (median 78 s vs 25 s). Largest single prompt 7,093 tokens (under `num_ctx` 16,384).

**Findings (facts from the run):**
- **The Planner helps the first attempt:** 6/30 right on attempt 1, versus 3/30 for B and A.
- **The loop stops rescuing:** 0 rescues in C, versus 5 in B. The retry rate fell from 53% (B) to 33% (C).
- **The Reviewer approves more wrong results in C:** false approval rate 51.6% (16 of 31 wrong results approved), versus 38.5% in B. False rejections stay at 0 in both.
- **Paired with B:** both right 4 (q333, q340, q356, q371); only B 4 (q31, q48, q299, q307); only C 2 (q10, q351). Paired with A: only C 5, only A 2.
- **One failure (q32):** the Reviewer's checklist was cut off at the 2,048-token output cap. Fixed in T4.4 by raising `MAX_OUTPUT_TOKENS` to 4,096 (§7.4).
- **Explainer:** 0 errors. 28 answers checked; 2 flagged by the number check (q0: "1500", q39: "0"). Not yet read; "1500" may be a threshold restated from the question, which the check counts as unsupported.

**Hypothesis (tested and refuted in §7.4):** in C the Reviewer also sees the plan. If the plan's interpretation is wrong, the Reviewer checks the result against the plan rather than the question and approves it, so the loop does not get a chance to fix it. Test in T4.4 by running the Reviewer without the plan block on the C questions.

**Not significant:** C vs B is 6 vs 8 on 30 questions (4 vs 2 discordant pairs); this is noise-level. The pattern (better first attempt, weaker loop) is the useful result, not the score.

### 7.4 Stage 4 tuning log and freeze (T4.4, T4.5, 2026-12-17)

**Rule used:** nothing goes into the frozen config unless it was measured on practice, or cannot change any answer that was not already broken.

**Round 1 (no runs, first freeze `eval-freeze`):** only `MAX_OUTPUT_TOKENS` 2,048 → 4,096 was adopted. *Why it is safe without a run:* with temperature 0, an answer that fit under 2,048 tokens is unchanged; only answers that were cut off (q32's Reviewer checklist, which made the question `failed`) get room to finish. Five candidates were set aside as unmeasured.

**Round 2 (measured on practice, local model, 2026-12-17; second freeze `eval-freeze-v2`):**

| # | Candidate | How measured | Result | Decision |
|---|---|---|---|---|
| b, c, d | Reviewer: ties rule, suspicious-results rule, "at most 8 requirements" | `try_reviewer --n 30` (50 verdicts) vs the checklist Reviewer | **37/50** vs 39/50; false approvals 11 vs 9 (q16, q48, q315 newly approved); false rejections 2 vs 2. Most checklists now had exactly 8 requirements: the cap reads as a target. | **Rejected** |
| a | Explainer: "everyday words"; never copy a column or table name | `try_explainer --n 3` + the 28 answers of the step-5 run | q0 no longer copies `NumGE1500` ("students scoring 1500 or above"); q15 still names `DOCType`. Unsupported-number flags 1/28 (q340, "100") vs 2/28 before. No column names found in either C run's answers. EX not affected (the Explainer does not change the scored SQL). | **Adopted** (small, no harm seen) |
| e | Setup C: hide the plan from the Reviewer (`REVIEWER_SEES_PLAN=false`) | Setup C on practice, `eval/results/C_practice_20261217-165733.jsonl` | **6/30, the same 6 questions**; the first SQL was identical on 30/30; false approval 51.7% vs 51.6%; rescues 0 vs 0; give-ups 9 vs 7. q32 now `gave_up` instead of `failed` (the token-cap fix works). | **Not adopted**: no effect. Default stays `true`; the switch stays in code for documentation. |
| – | Setup B with new Reviewer rules | skipped | No Reviewer change survived, so B is unchanged from the frozen run. | – |

**What this teaches (facts from the runs):**
- The §7.3 hypothesis is **refuted**: the plan is not what makes the Reviewer approve wrong results in C.
- Why C rescues nothing while B rescued 5: 3 of B's 5 rescues (q340, q356, q371) are already right on C's **first** attempt, thanks to the plan. The questions C still gets wrong are ones the loop could not fix in B either. In this model, the Planner and the retry loop fix the **same** easy mistakes; they do not add up.
- Same first SQL on 30/30 across two C runs: with temperature 0, the local model is repeatable, so differences between runs come from the changes, not noise.

**Known limitations carried into the final run:** Reviewer false approvals are high (38.5% in B, ~52% in C on practice); `student_club` and `california_schools` are hard for this model.

**Frozen config (T4.5, tag `eval-freeze-v2`; supersedes `eval-freeze`):**

| Setting | Value |
|---|---|
| Provider / model | Ollama, `qwen2.5-coder:14b`, temperature 0 |
| `OLLAMA_NUM_CTX` | 16,384 |
| `MAX_OUTPUT_TOKENS` | 4,096 |
| `MAX_ATTEMPTS` | 3 |
| `EXEC_TIMEOUT_S` / `GOLD_TIMEOUT_S` | 10 / 30 |
| `LLM_MAX_RETRIES` | 2 |
| `SCHEMA_STYLE` | `rich` |
| `REVIEWER_SEES_PLAN` | `true` |
| Prompts | the files in `src/querycrew/prompts/` at the tag (checklist Reviewer; T4.1 Planner; T4.2 Explainer + round-2 wording) |
| Hints | included (DECISIONS D13) |

The config is read from `.env`, so before the final run check that `.env` matches this table (in particular `MAX_OUTPUT_TOKENS=4096`). Every result record stores provider, model, schema style and `reviewer_sees_plan`, so a mismatch shows up in the results.

**Final run time estimate (practice logs; assumes test questions behave like practice):** mean seconds per question A 10.4 + B 30.9 + C 45–103 (the two C runs differ; the slower one ran while the Mac kept sleeping and overheating) = 86–144 s, so 100 questions × 3 setups ≈ **2.5–4 hours of awake time**. Cost $0. **Keep the Mac awake** (lid open, plugged in, and run under `caffeinate -i`): on 2026-12-17 sleep stretched a 30-question run to more than 90 minutes.

---

## 8. Failure analysis ✅

For every **wrong** test answer in B and C (and a sample from A if time allows), assign one main category:

| Category | Example |
|---|---|
| Schema linking | Wrong table or column chosen |
| Missing or wrong filter | Date range or condition missing or incorrect |
| Wrong aggregation | COUNT vs SUM, missing GROUP BY |
| Join error | Duplicate rows, wrong join key |
| Misread question | Answered a different question |
| Hint misuse | Ignored or misapplied the `evidence` hint |
| Reviewer false approval | Wrong result approved |
| Reviewer false rejection | Correct result rejected, later broken |
| Gold/tie issue | Gold ambiguous, or a tie case (§5) |
| Other | Note it |

The output is a count per category per setup, plus 2–3 short worked examples to use in the README and in interviews.

**Results (2026-12-18):** `docs/FAILURE_ANALYSIS.md`. "Other" was split into four named sub-types there, and the Reviewer outcome is counted as a separate column instead of a main category, so it doesn't swamp the SQL causes.

---

## 9. Budget guard 🟡

- The final run uses the local model, so its cost is $0 (DECISIONS D5, changed 2026-12-17). The guard is now on **time**: before the final run, estimate it from the tuned practice logs (T4.4): seconds per question × 100 × 3 setups. *Estimate (T4.5):* ≈ 2.5–4 hours of awake time, see §7.4.
- If the estimate is too long, shrink the test set **before** looking at any results, never after. Record the change. (If a paid model is ever used, estimate its cost the same way from a practice run on that model.)
- Practice runs should use the smallest set that answers the question being debugged.

---

## 10. Open items

| Item | Status |
|---|---|
| Hints in or out (§2.3) | ✅ Included (D13) |
| Confirm the 3 databases after checking schema length (§2.2) | ✅ Kept (T1.3) |
| Confirm the scoring rule matches BIRD's `evaluation_ex.py` (§5) | ✅ Strict BIRD rule adopted (T1.3) |
| Record the `test.json` checksum (§3) | After splitting |
