# QueryCrew: practice results (before the final test run)

**Status:** development results on the 30 **practice** questions, 2026-12-17. The prompts were tuned on these same questions, so these numbers are likely optimistic. **Final test results (100 held-out questions, 2026-12-17): A 11%, B 12%, C 17%**; see the README and `EVAL.md` §7. The Reviewer loop's large practice gain (10% → 26.7%) did not carry over to test.

**Added 2026-12-19:** a model comparison on practice with a bigger local model, `devstral-small-2:24b` ([below](#model-comparison-devstral-small-224b-2026-12-19)). It is a side experiment; reported numbers still come from Qwen only (DECISIONS D4).

**Setup:** BIRD Mini-Dev 2026 (SQLite), 3 databases (`california_schools`, `student_club`, `superhero`), with BIRD's hints. Every setup uses the same local model, `qwen2.5-coder:14b` via Ollama (temperature 0), and the same schema text (with column descriptions and example values). Scoring uses BIRD's strict execution accuracy (EX): the result rows must equal the gold SQL's rows exactly. Cost: $0.

| Setup | What it is |
|---|---|
| **A** | One LLM call: question + schema → SQL |
| **B** | SQL Writer → Executor → Reviewer, with up to 3 attempts (the Reviewer can reject and send feedback) |
| **C** | Full crew: Planner → B's loop → Explainer (plain-English answer) |

Details: [`DESIGN.md`](DESIGN.md) (architecture), [`EVAL.md`](EVAL.md) §7 (all runs and the tuning log), [`../DECISIONS.md`](../DECISIONS.md) (why each choice was made).

## Main results

| Setup | EX | california_schools (11) | student_club (8) | superhero (11) | LLM calls / q | Input tokens / q | Time / q |
|---|---|---|---|---|---|---|---|
| A | **3/30 (10%)** | 1 | 1 | 1 | 1.0 | 3,480 | 10 s |
| B | **8/30 (26.7%)** | 2 | 2 | 4 | 3.6 | 14,392 | 31 s |
| C | **6/30 (20%)** | 1 | 0 | 5 | 5.0 | ~17,000 | 45–103 s |

C was run twice (once with the plan hidden from the Reviewer); both runs got the same 6 questions right.

## How the loop behaves

| | A | B | C |
|---|---|---|---|
| Right on the first attempt | 3 | 3 | **6** |
| Wrong → fixed by a retry ("rescue") | – | **5** | 0 |
| Right → broken by a retry | – | 0 | 0 |
| Gave up (no approved answer) | – | 7 | 7–9 |
| Reviewer approved a wrong result | – | 38.5% | ~52% |
| Reviewer rejected a right result | – | 0% | 0% |

Paired by question: B fixed 5 questions A got wrong and lost none (one-sided sign test p ≈ 0.06). C vs B: 4 questions only B got right and 2 only C got right, which is within noise.

## Findings

1. **The Reviewer loop helps.** B is the best setup: retries fixed 5 wrong answers and broke none.
2. **The Planner doubles first-attempt accuracy (3 → 6), but it overlaps with the loop.** 3 of B's 5 rescues are already right on C's first attempt. The questions C still misses are ones the loop could not fix in B either, so C ends slightly below B.
3. **The Reviewer is the bottleneck.** It almost never rejects a right answer, but it approves 38–52% of wrong ones, so most wrong answers never get a retry. Hiding the plan from it changed nothing (same 6/30, and the same first SQL on 30/30 questions).
4. **Better schema text was the biggest single gain.** Adding column descriptions and example values took B from 4/30 to 8/30; agent and prompt changes before that left it at 4/30.
5. **More agents cost more.** C uses about 5× the calls of A and is 4–10× slower per question.

## How B improved during development

| Change | B EX |
|---|---|
| First working loop | 4/30 |
| Duplicate-query guard + "similar column names" hint after errors | 4/30 |
| Checklist Reviewer (one check per requirement; code decides the verdict) | 4/30, with fewer calls (4.07 → 3.47 per question) |
| Rich schema (column descriptions + example values) | **8/30** |

## Final tuning round (measured, then frozen)

| Change tested | Result | Decision |
|---|---|---|
| Stricter Reviewer rules (ties, suspicious empty results, at most 8 requirements) | Reviewer alone: 37/50 right vs 39/50 for the current one | Rejected |
| Hide the Planner's plan from the Reviewer | No change at all | Not adopted |
| Explainer: never copy column names into the answer | Small improvement, no harm | Adopted |
| Output-token cap 2,048 → 4,096 | Fixed one crash (a cut-off Reviewer reply) | Adopted |

## Other checks

- **Explainer:** 0 errors; 1–2 of 28 answers flagged by an automatic "number not in the result" check (one flag was a threshold restated from the question).
- **Repeatability:** two Setup C runs wrote the same first SQL on all 30 questions.
- **Prompt size:** the largest prompt was about 7,100 tokens, under the 16,384-token context set for the model.

## Model comparison: devstral-small-2:24b (2026-12-19)

**Question:** how much of the low accuracy is due to the model? Same 30 practice questions, same frozen prompts, schema text and settings (`eval-freeze-v2` config); only the model changed (`OLLAMA_MODEL=devstral-small-2:24b`, the backup model in DECISIONS D4). Practice only, not a reported result.

| Setup | Qwen 14B | Devstral 24B | Model effect |
|---|---|---|---|
| A: single call | 3/30 (10%) | **8/30 (26.7%)** | +5 |
| B: Writer + Reviewer loop | 8/30 (26.7%) | **10/30 (33.3%)** | +2 |
| C: full crew | 6/30 (20%) | **9/30 (30%)** | +3 |
| *Crew gain over A* | *B +5, C +3* | *B +2, C +1* | |

**Devstral by database:**

| Setup | california_schools (11) | student_club (8) | superhero (11) |
|---|---|---|---|
| A | 0 | 3 | 5 |
| B | 2 | 3 | 5 |
| C | 2 | 1 | 6 |

**Loop and cost:**

| | Qwen B | Devstral B | Qwen C | Devstral C |
|---|---|---|---|---|
| Rescues (wrong → right) | 5 | 2 | 0 | 3 |
| Breaks (right → wrong) | 0 | 0 | 0 | 0 |
| Gave up | 7 | 4 | 9 | 5 |
| Reviewer approved a wrong result | 38.5% (15/39) | 53.3% (16/30) | 51.7% (15/29) | 47.1% (16/34) |
| Reviewer rejected a right result | 0% | 0% | 0% | 0% |
| LLM calls / q | 3.6 | 3.0 | 5.0 | 5.1 |
| Input tokens / q | 14,392 | 11,779 | ~17,000 | 17,489 |
| Time / q (mean) | 31 s | 96 s | 45–103 s | 154 s |

Devstral A: 1.0 call, 3,533 input tokens and 16 s per question.

**Paired (devstral):** A vs B: both right 8, only B 2 (q10, q48), only A 0. A vs C: both right 4, only A 4 (307, 309, 313, 351), only C 5 (10, 31, 295, 356, 358).

**Findings:**
1. **The model is the biggest lever measured so far.** Changing the model in Setup A (+5) gained as much as Qwen's whole Reviewer loop, and devstral's B (33.3%) is the best practice result of the project.
2. **The crew adds less with the stronger model** (B +2, C +1, against +5 and +3 for Qwen). Devstral already gets more right on the first attempt, and the errors left are the ones its own Reviewer can't see.
3. **A bigger model does not make a better Reviewer here.** Devstral's Reviewer approved 47–53% of wrong results, no better than Qwen's 38–52%. The checklist prompt was tuned on Qwen's answers, which may play a part (not tested).
4. **The Planner reshuffles rather than adds.** Devstral's C wrote a different first query from A on 26 of 30 questions; it won 5 and lost 4 against A.
5. **`california_schools` stays the weak spot** (0–2 of 11 for every model and setup). This matches the test failure analysis: its errors come from database conventions, not reasoning ([`FAILURE_ANALYSIS.md`](FAILURE_ANALYSIS.md) §4).
6. **Cost:** devstral is about 2–3× slower per call. At 17 GB it does not fully fit on the GPU of a 24 GB Mac (Ollama ran it 92% GPU / 8% CPU).

**Caveats:**
- **None of these gaps is statistically significant** with 30 questions (e.g. devstral A vs B is 2 to 0, p = 0.5).
- **The comparison favours Qwen's crew.** The loop prompts were tuned on Qwen's practice answers, and Qwen's B gain fell from +5 on practice to +1 on test. So "the crew helps less with devstral" may partly reflect inflated Qwen practice numbers.
- **Devstral is bigger and a different model family,** so this does not say whether size or training made the difference.
- **Slightly less repeatable:** devstral's B attempt 1 matched its A query on 29 of 30 questions (Qwen: 30 of 30). The one difference (q0) was wrong in both, so no score changed. A likely cause (assumption) is the part of the model running on the CPU.

## Limitations

- 30 practice questions, one run per setup, and the prompts were tuned on these same questions.
- One local 14B model for the main results (a 24B comparison is above). The numbers are not comparable to published results for frontier models (for reference, BIRD reports 59.6% EX for Claude Haiku 5.5 with its own fixed prompt). A Claude Haiku run is future work.
- BIRD Mini-Dev 2026 is hard (92% of questions are labeled "challenging"), and the subset covers only 3 databases.

## Reproduce

```bash
.venv/bin/python eval/run_eval.py --setup A --split practice   # also --setup B, --setup C
.venv/bin/python eval/compare.py --a eval/results/<A file>.jsonl --b eval/results/<B file>.jsonl
```

Result files: `eval/results/A_practice_20261217-113619.jsonl`, `B_practice_20261217-114138.jsonl`, `C_practice_20261217-142154.jsonl`, `C_practice_20261217-165733.jsonl` (each with a `_summary.json`).

Devstral comparison (each with a `_summary.json`): `eval/results/A_practice_20261219-183127.jsonl`, `B_practice_20261219-184410.jsonl`, `C_practice_20261219-193225.jsonl`. To rerun one: `OLLAMA_MODEL=devstral-small-2:24b .venv/bin/python eval/run_eval.py --setup A --split practice` (needs `ollama pull devstral-small-2:24b`).
