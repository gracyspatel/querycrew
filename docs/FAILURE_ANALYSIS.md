# Failure analysis (test set, T6.1–T6.2)

**Date:** 2026-12-18. **Input:** the final test run of 2026-12-17 (`eval/results/A_test_20261217-183457.jsonl`, `B_test_20261217-184749.jsonl`, `C_test_20261217-201125.jsonl`; local `qwen2.5-coder:14b`, `eval-freeze-v2`).
**Labels:** `eval/results/failure_labels_test.json` holds one row per wrong answer, with its category, a one-line note, its status and the Reviewer's outcome.
**Scope:** every wrong answer from all three setups: A 89, B 88, C 83, so 260 in total. EVAL §8 asked for B and C plus a sample from A. A was labelled in full because B's first attempt is identical to A's SQL, so A cost little extra.

This analysis was done **after** the final run, with the config frozen. Nothing here was used to change prompts or settings, and the test numbers in EVAL §7 stand as reported.

---

## 1. Method

- **One main cause per wrong answer**, as EVAL §8 specifies. When a query had several problems, I picked the one that alone would most change the result. For example, a missing filter beats a missing `ROUND`.
- **The categories are the ones in EVAL §8.** The "Other" bucket was large, so I split it into four named sub-types:
  - **Calculation, type or value format:** comparing text with numbers (`'9' > '10'`), a CDS code literal that doesn't match the stored value, integer division, a 0–1 fraction where 0–100 was wanted, a missing round.
  - **Output shape:** the wrong columns or rows for the question, such as two email columns instead of one list.
  - **Top-k / ties:** `LIMIT 1` when the question asks for every tied row.
  - **Invalid SQL (not schema):** syntax errors, ambiguous columns, misuse of an aggregate, circular CTEs. A "no such column" error counts as schema linking instead.
- **The Reviewer gets its own column, not a main category.** For almost every wrong answer in B and C, the Reviewer either approved it or rejected it without the Writer managing a fix. Using "Reviewer false approval" as the main cause would swallow most of the table and hide what was actually wrong with the SQL. So §3 counts the Reviewer outcome separately. "Reviewer false rejection" stays a main category only when a rejection broke a right answer, which happened once (B, Q317).
- **Limitation: one labeller, no second check.** These labels are my judgment, read from the question, the hint, the gold SQL and result, and each setup's SQL, result and Reviewer feedback. About 10% of them are judgment calls between two close categories, usually filter vs. hint misuse or join vs. aggregation. The counts are good for ranking causes. Don't read them more precisely than ±2.
- **Gold/tie issues: none found.** No gold query looked wrong. Two hints are a little ambiguous: Q26 ("K-12 eligible percentage": free vs. FRPM) and Q43 (the precomputed percentage column vs. the formula in the hint). Both were labelled as model errors.

---

## 2. Counts per category

| Category | A | B | C |
|---|---|---|---|
| Missing or wrong filter | **25** | **27** | **27** |
| Schema linking | 14 | 10 | 12 |
| Join error | 11 | 14 | 14 |
| Other: calculation, type or value format | 13 | 12 | 11 |
| Misread question | 10 | 10 | 6 |
| Hint misuse | 4 | 6 | 4 |
| Wrong aggregation | 4 | 5 | 5 |
| Other: invalid SQL (not schema) | 5 | 1 | 2 |
| Other: output shape | 2 | 2 | 1 |
| Other: top-k / ties | 1 | 0 | 1 |
| Reviewer false rejection (broke a right answer) | 0 | 1 | 0 |
| Gold/tie issue | 0 | 0 | 0 |
| **Total wrong** | **89** | **88** | **83** |

**By database** (top causes):

| Database | A | B | C |
|---|---|---|---|
| california_schools (36) | format 10, filter 9, schema 8 | format 11, filter 8, schema 7 | format 10, filter 9, schema 6 |
| student_club (27) | misread 5, schema 5, aggregation 4 | misread 6, aggregation 5, join 4 | join 6, schema 4, filter 3 / misread 3 / hint 3 |
| superhero (37) | filter 14, join 7, misread 4 | filter 17, join 8, misread 3 | filter 15, join 6 |

**What the table says:**
- The setups fail in much the same way. The ranking of causes hardly changes from A to C. The crew fixes a few questions; it doesn't change the kind of mistakes the model makes.
- **Filters are the biggest cause in every setup** (25–27). Most of them are filters the database's conventions require but the question doesn't spell out (§4).
- **Each database has its own trap:**
  - california_schools fails on value formats (text vs. number, CDS codes).
  - superhero fails on "unknown" placeholders and on join duplication.
  - student_club fails on reading multi-part questions.
- **The Planner helps with misreading.** "Misread question" drops from 10 (A, B) to 6 (C), and that is the category a plan step is meant to catch.
- **The Reviewer loop fixes invalid SQL.** Database errors drop from 5 (A) to 1–2 (B, C), because an error goes back to the Writer for another try.

---

## 3. What the Reviewer did with the wrong answers (B and C)

The question each row answers: for a question that ended wrong, what had the loop last done?

| Final state of a wrong answer | B (88) | C (83) |
|---|---|---|
| Reviewer **approved** the wrong result | **69 (78%)** | **64 (77%)** |
| Reviewer rejected it, but the Writer never produced a right query (gave up or ran out of attempts) | 14 | 14 |
| No SQL ever ran (only database errors) | 5 | 5 |

- **About 3 in 4 wrong answers passed review.** This is the per-question view of the false approval rate in EVAL Table 3, which counts per attempt (57–63%).
- **Rejecting isn't enough.** In 14 questions per setup, the Reviewer rightly said no, but the Writer either repeated the same query (`repeated_query` stop) or changed the wrong thing.
- **What it catches vs. what it misses** (from reading the feedback text):
  - **It catches surface problems:** a missing `ROUND`, `LIMIT 1` when ties are requested, 0 rows, a NULL result, a NULL school name.
  - **It misses meaning problems:** a missing filter the data's conventions require, join duplication, a wrong formula, a value that can't be right (Example 2).
  - **The tie check misfires.** It often demands tie handling where nothing ties. That broke a right answer once (Example 1) and made C give up on a right answer once (Q36, still scored correct, because the last executed SQL is scored).
- **Rescues are mostly rounding.** B's 2 rescues (Q337, Q360) were both missing `ROUND` and nothing else. C's 3 rescues were more substantial:
  - Q325: ties plus a count of distinct members
  - Q344: rewrote the logic
  - Q368: rounding
- **Rounding often gets fixed but doesn't matter.** In 10 more questions, B added the missing `ROUND` and the answer still failed because of a deeper error (Q34, 312, 341, 348, 354, 355, 367, 370, 378, 379).

---

## 4. Patterns across categories

These cut across categories and explain most of the misses. Counts are questions out of 100.

| Pattern | Questions | Wrong in A / B / C | What goes wrong |
|---|---|---|---|
| **"Unknown" placeholders** (superhero) | 332, 338, 339, 346, 347, 348, 352, 355, 357, 362, 367, 372, 375, 376, 378, 381 | 12 / 15 / 12 *(as main cause)* | The data marks unknown values as `'-'` (names, race), `'No Colour'`, `weight_kg = 0` or NULL. The model treats only NULL as unknown, or uses `NOT IN` against a list that contains NULL. |
| **Join duplication or dropped rows** | e.g. 304, 306, 316, 341, 359, 368, 370, 379 | 11 / 14 / 14 | Joining through `hero_power` or `expense` repeats a row once per match, so averages and sums get inflated. Or an `INNER JOIN` silently drops rows that have no match, when the question says to "include … even if none". |
| **Text vs. number, and CDS codes** (schools) | 14, 17, 19, 22, 35, 37, 41, 42 | 8 / 8 / 7 | Grade codes are text (`'K'`, `'10'`), so `> '9'` compares strings. CDS codes are stored in a format that a plain `= '1612…'` doesn't match. Gold uses `CAST`. |
| **District-level SAT rows** | 4, 12, 23, 30, 34 | 5 / 5 / 5 | `satscores` mixes school rows and district summary rows (`rtype`). Without `rtype = 'S'` (or `sname IS NOT NULL`), a district row with a NULL school name wins the top spot. |
| **Multi-item expense descriptions** (student_club) | 314, 324, 326, 329, 330 | 5 / 5 / 5 | One expense can list several items ("Post Cards, Posters"). The question or hint says to count items. No setup ever split the text. |
| **Rounding and scale** | many | mostly A | A missing `ROUND` or ×100. The Reviewer fixes this reliably, but it usually isn't the only error. |

**The point for the write-up:** most misses come from **database conventions the model doesn't know**, not from bad SQL skills. No setup ever got the district-SAT or multi-item questions right. The Reviewer can't flag a convention it doesn't know about either, which is why the loop adds so little. A better Reviewer prompt wouldn't fix this. What would help is giving the agents the conventions up front, in the schema notes or the plan. That is a future-work item, not a test-set fix.

---

## 5. Planner effect (C vs. A, paired)

C was right and A wrong on **12** questions (3, 36, 41, 302, 318, 325, 337, 344, 363, 368, 372, 373). A was right and C wrong on **6** (1, 296, 317, 331, 342, 343).

- **Where the plan helped:**
  - It picked the right tables. In Q3 it used `schools` alone; A and B added a needless join to `frpm` that dropped the merged schools.
  - It spelled out a condition the Writer had missed:
    - Q372: unknown weights shouldn't count as "under 70"
    - Q373: only *human* heroes
    - Q318: totals on that date only
- **Where the plan hurt (confirmed in the plan text):**
  - **Q296:** the plan added "only events with status Closed", which the question never says.
  - **Q317:** the plan left out the `expense` table, so the Writer made up `category = 'Chips'`.
- **The other 4 C losses** (Q1, 331, 342, 343) look like the Writer changing its answer under a different, longer prompt, not like plan errors: a wrong column, a wrong literal (`'Political Science'`), or a broken CASE. That's noise from rewording the prompt, and it's part of why C vs. A isn't significant (p = 0.24).

---

## 6. Worked examples (T6.2)

### Example 1: Reviewer false rejection broke a right answer (B, Q317, student_club)

- **Question:** "Among events that spent money on chips, which has the highest single budget line? If several tie, list all."
- **Attempt 1** (the same as A, **correct**): `… WHERE expense_description LIKE '%chips%' ORDER BY amount DESC LIMIT 1`, which returned "October Speaker".
- **Reviewer:** *reject*, because "LIMIT 1 only returns the top result; list all tied events". Nothing actually tied.
- **Attempt 2:** the Writer replaced `LIMIT 1` with a `MAX()` subquery but computed the max over the wrong set of events. It got **0 rows**, was rejected again, and stopped as `repeated_query`.
- **Lesson:** the Reviewer judges the *form* of the SQL ("uses LIMIT 1"), not whether the result is wrong. Forcing a rewrite of a correct query is risky with a 14B model. This is B's only break, and it accounts for one point of the gap between B and A.

### Example 2: Reviewer approved an impossible value (C, Q2, california_schools)

- **Question:** "For the five schools with ownership code 66 and the most K-12 free/reduced-meal counts, give each school's K-12 eligible meal **rate** rounded to six decimals."
- **C's SQL:** `ROUND(Percent (%) Eligible Free (K-12) * Enrollment (K-12), 6)`, which multiplied a rate by an enrollment.
- **Result:** 3927.0, 2700.0, 2722.0, … for a "rate". The gold values are 0.92, 1.00, 0.90, ….
- **Reviewer:** *approve*.
- **Lesson:** the Reviewer checks that each requirement is "covered", meaning there is a column for the rate and 5 rows. It doesn't check that a rate lies between 0 and 1. A simple range check on numbers would catch this whole class of error.

### Example 3: the Planner fixed a join error (C, Q3, california_schools)

- **Question:** "Ratio of merged Unified School District schools in Orange County to merged Elementary School District schools?"
- **A and B:** joined `schools` to `frpm` for no reason. Merged schools have no `frpm` rows, so both counts were 0 and the ratio was **NULL**.
  - B's Reviewer rightly rejected the NULL.
  - The Writer only wrapped the divisor in `NULLIF(…, 0)`, and the result was still NULL, which was then approved.
- **C's plan:** `tables = ['schools']`. The Writer used one table and got **0.5714**, which is correct.
- **Lesson:** choosing tables up front stops the Writer from adding joins "just in case". The B loop shows a weakness: the Reviewer's feedback named the symptom (NULL), not the cause (the join), so the Writer patched the symptom.

### Example 4: a convention nobody knew (all setups, Q30, california_schools)

- **Question:** "Among Closed schools with an SAT writing average, which had the second-highest score?"
- **All three setups** returned one row with **School = NULL** and score 515. That is a district summary row in `satscores`. Gold excludes these with `sname IS NOT NULL` and returns "FAME Public Charter", 505.
- **What the Reviewers did:**
  - B rejected it for a tie reason that didn't apply, then gave up.
  - C approved it.
- **Lesson:** the same district-row trap sank 5 questions in every setup (§4). It is knowledge about the database, not reasoning, and neither agent role can supply it. This is the strongest argument for adding schema notes in future work.

---

## 7. Takeaways

1. **The main bottleneck is knowing the data, not writing SQL.** Four database conventions alone (unknown-value placeholders, text-vs-number and CDS formats, district SAT rows, multi-item descriptions) cause about a third of all misses (29 of C's 83), and many of the other filter errors are similar.
2. **The Reviewer is good at surface checks and bad at meaning checks.** It approves about 3/4 of wrong final answers. Its rescues are mostly rounding, and its tie check misfires.
3. **The Planner helps a little and also adds noise.** It wins 12–6 against A, with 2 losses caused by the plan itself and 4 that look like prompt-variation noise.
4. **Suggested future work** (not test-tuned and not in scope now; listed for the README):
   - add database convention notes to the schema text (placeholders, `rtype`, CAST rules, multi-item descriptions)
   - a numeric sanity check in the Reviewer (rates between 0 and 1, percentages between 0 and 100)
   - feedback that names the cause, not only the symptom
   - tie checks only when the result could actually contain ties

**Reminder:** any such change would have to be developed on **practice** and measured on a fresh split. Re-scoring on this test set after reading it would leak the test set.
