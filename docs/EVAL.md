# QueryCrew — Evaluation Spec

How we measure whether the crew helps: which data is used, how it's split, how answers are scored, which metrics are reported, and the exact order of the evaluation steps.
Project choices are in `../DECISIONS.md`. Graph and state details are in `DESIGN.md`.

**Last updated:** 2026-12-02 · **Status labels:** ✅ decided · 🟡 proposed (needs Grace's OK) · 🔍 verify when downloading

---

## 1. The question we are answering

> Does adding a Reviewer retry loop (Setup B), and then a Planner and Explainer (Setup C), improve execution accuracy over a single LLM call (Setup A), and at what extra cost?

A result of "no meaningful improvement" is a valid finding if it is measured carefully.

---

## 2. Data

### 2.1 Source 🟡
**BIRD Mini-Dev, SQLite version.** Facts from the BIRD site and the `bird-bench/mini_dev` README, checked 2026-12-02:
- 500 question/SQL pairs over 11 databases.
- Difficulty mix: Simple 30%, Moderate 50%, Challenging 20%.
- Each example has `db_id`, `question`, `evidence` (a hint) and gold `SQL`.
- License: CC BY-SA 4.0. Credit BIRD in the README.
- Links:
  - Data on Hugging Face: https://huggingface.co/datasets/birdsql/bird_mini_dev
  - Code and README: https://github.com/bird-bench/mini_dev

**Why Mini-Dev instead of the full dev set:** it's small, curated, has corrected annotations, and ships in SQLite. That suits the one-week deadline.

🔍 **Verify on download:**
- Is there a per-example difficulty field and a question ID? The README lists only `db_id`, `question`, `evidence` and `SQL`.
- What is the exact file layout of the SQLite databases?
- How long is each schema?

### 2.2 Subset 🟡
Use **3 databases**, all questions from each (counts from the Mini-Dev README):

| Database | Questions | Why |
|---|---|---|
| `student_club` | 48 | Relatable demo domain (club events, budgets, members) |
| `superhero` | 52 | Clear, intuitive schema |
| `california_schools` | 30 | Different domain; adds variety |
| **Total** | **130** | |

🔍 If any of these schemas is too long, or the difficulty mix is very lopsided, swap in another Mini-Dev database with a similar question count. Record the swap in `DECISIONS.md`.

### 2.3 Hints ❓
Whether all setups receive BIRD's `evidence` hint is an open decision (DESIGN §9, Q1). Whatever is chosen applies to **every setup** and is recorded here and in `DECISIONS.md`.

---

## 3. Splits ✅ (rule) / 🟡 (sizes)

| Split | Size 🟡 | Used for |
|---|---|---|
| `practice` | 30 | Development, debugging, prompt tuning: as many runs as needed (within budget) |
| `test` | 100 | **One** final run per setup, after everything is frozen |

**How to split:**
1. Stratify by database and by difficulty, so both splits have the same mix.
2. Use a fixed random seed (🟡 `42`). Record it.
3. Save to `data/splits/practice.json` and `data/splits/test.json`.
4. Record a checksum of `test.json` in this file once created. If the checksum ever changes, the test set was touched.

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
3. **Development loop:** iterate on prompts and code using `practice` only.
4. **Freeze.** Commit, then tag the repo (🟡 `eval-freeze`). This fixes the prompts, config, model name and code. No changes after this point.
5. **Final run:** run A, B and C on `test`, once each, with the frozen tag.
6. **Analysis:** compute the metrics (§6) and do the failure analysis (§8).
7. **Report:** fill in the results tables (§7) and write the findings in the README.

If a bug is found after step 5, fix it, re-tag, and **re-run all three setups**. Report that this happened.

---

## 5. Scoring a single question 🟡

**Which SQL is scored** (DESIGN §7): the last SQL that executed without error. If none executed, the question counts as **incorrect**.

**Execution match:** run the predicted SQL and the gold SQL against the same database, then compare the results:
- **Rows are compared as a set of tuples.** Row order and duplicate rows are ignored.
  - *Exception:* none in v1. Questions like "top 3" are already limited by `LIMIT` in both queries. 🔍 Check that this rule matches BIRD's own `evaluation_ex.py` in the mini_dev repo, and note any difference.
- **Column names are ignored.** Only values count. Column *order* within a row does matter.
- **Numbers:** floats are rounded to 🟡 4 decimal places before comparing. Integers and text are compared exactly.
- **NULL equals NULL** for comparison purposes.
- **Ties:** the BIRD site notes that for `ORDER BY … LIMIT 1` questions with ties, both tie-aware and non-tie-aware queries are considered valid. 🟡 v1 accepts a prediction if it matches the gold result. Tie cases noticed during failure analysis are reviewed by hand and reported.

Each question gets one record:

```
question_id, db_id, difficulty, setup, correct (bool), status, attempts,
final_sql, exec_error, reviewer_verdicts[], n_llm_calls, input_tokens,
output_tokens, cost_usd, latency_s
```

The records are saved to `eval/results/<setup>_<split>_<timestamp>.jsonl`.

---

## 6. Metrics ✅ (list) / 🟡 (definitions)

### 6.1 Primary
- **Execution accuracy (EX):** % of questions scored correct (§5). Reported overall and **by difficulty**.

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

**Table 1: main results (test set)**

| Setup | EX overall | EX simple | EX moderate | EX challenging | Calls/q | Cost/q | Total cost | Latency/q |
|---|---|---|---|---|---|---|---|---|
| A | | | | | | | | |
| B | | | | | | | | |
| C | | | | | | | | |

**Table 2: paired comparison** 🟡 (counts on the same questions)

| Comparison | Only first correct | Only second correct | Both correct | Both wrong |
|---|---|---|---|---|
| A vs B | | | | |
| B vs C | | | | |

*Why paired:* all setups answer the same questions. Counting the questions where only one of the two setups is right shows *where* the difference comes from. It's more informative than comparing two percentages.

**Table 3: loop and Reviewer stats** (§6.3, §6.4) for B and C.

**How to read the numbers 🟡:** with ~100 test questions and one run per setup, a difference of a few questions can be noise. Claim an improvement only when the paired counts clearly favor one setup. Report the small sample size and the single run as limitations.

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
| Hint misuse | Ignored or misapplied the `evidence` hint (if hints are used) |
| Reviewer false approval | Wrong result approved |
| Reviewer false rejection | Correct result rejected, later broken |
| Gold/tie issue | Gold ambiguous, or a tie case (§5) |
| Other | Note it |

The output is a count per category per setup, plus 2–3 short worked examples to use in the README and in interviews.

---

## 9. Budget guard 🟡

- Before the final run, estimate its cost from the practice-set logs: cost per question × 100 × 3 setups.
- If the estimate exceeds the available budget (DECISIONS D5), shrink the test set **before** looking at any results, never after. Record the change.
- Practice runs should use the smallest set that answers the question being debugged.

---

## 10. Open items

| Item | Status |
|---|---|
| Hints in or out (§2.3) | ❓ Grace to decide |
| Confirm the 3 databases after checking schema length (§2.2) | 🔍 Stage 1 |
| Confirm the scoring rule matches BIRD's `evaluation_ex.py` (§5) | 🔍 Stage 1 |
| Record the `test.json` checksum (§3) | After splitting |
