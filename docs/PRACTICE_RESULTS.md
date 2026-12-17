# QueryCrew: practice results (before the final test run)

**Status:** development results on the 30 **practice** questions, 2026-12-17. The prompts were tuned on these same questions, so these numbers are likely optimistic. **Final test results (100 held-out questions, 2026-12-17): A 11%, B 12%, C 17%**; see the README and `EVAL.md` §7. The Reviewer loop's large practice gain (10% → 26.7%) did not carry over to test.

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

## Limitations

- 30 practice questions, one run per setup, and the prompts were tuned on these same questions.
- One local 14B model. The numbers are not comparable to published results for frontier models (for reference, BIRD reports 59.6% EX for Claude Haiku 5.5 with its own fixed prompt). A Claude Haiku run is future work.
- BIRD Mini-Dev 2026 is hard (92% of questions are labeled "challenging"), and the subset covers only 3 databases.

## Reproduce

```bash
.venv/bin/python eval/run_eval.py --setup A --split practice   # also --setup B, --setup C
.venv/bin/python eval/compare.py --a eval/results/<A file>.jsonl --b eval/results/<B file>.jsonl
```

Result files: `eval/results/A_practice_20261217-113619.jsonl`, `B_practice_20261217-114138.jsonl`, `C_practice_20261217-142154.jsonl`, `C_practice_20261217-165733.jsonl` (each with a `_summary.json`).
