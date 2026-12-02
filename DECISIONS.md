# QueryCrew — Decisions

This file records every project-level decision: what was chosen, why, what else was considered, and what is still open.
It is the source of truth for the coding agent. If code and this file disagree, this file wins until it is updated.

**Last updated:** 2026-12-02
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
| D3 | LLM provider | Anthropic Claude API | ✅ Decided (provider) |
| D4 | LLM model | Claude Haiku 5.5 (candidate) | 🔴 Blocked on D5 |
| D5 | Budget | $0 out of pocket; checking USC for API credits | 🔴 Blocked |
| D6 | Dataset | BIRD benchmark, subset | ✅ Decided (size 🟡) |
| D7 | Database engine | SQLite, read-only connection | 🟡 Proposed |
| D8 | User interface | Gradio | ✅ Decided |
| D9 | Deadline | This week (by Sunday, 2026-12-06) | ✅ Decided |
| D10 | Evaluation design | Setups A / B / C, execution accuracy | ✅ Decided (details 🟡) |
| D11 | Retry limit | 3 attempts | 🟡 Proposed |
| D12 | Safety rules | Read-only DB, secrets in `.env` only | ✅ Decided |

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

## D3. LLM provider: Anthropic Claude API ✅

**Choice:** Claude via the Anthropic API. The same model is used for every role (Planner, SQL Writer, Reviewer, Explainer) so the setup comparison is fair.

**Facts (from Anthropic's official pricing page, checked 2026-12-02):**
- The Claude API has **no free tier and no free credits** for new accounts.
- The **minimum credit purchase is $5**.
- **Claude Haiku 5.5:** $0.10 per million input tokens, $0.50 per million output tokens (for prompts up to 100K tokens).
- The **Batch API** gives 50% off input and output tokens.

Source: https://platform.claude.com/docs/en/about-claude/pricing

---

## D4. LLM model: Claude Haiku 5.5 (candidate) 🔴

**Candidate:** Claude Haiku 5.5 (API model string `claude-haiku-5-5`). It's the cheapest current model, which matters with a near-zero budget.

**Rough cost estimate. These are assumptions, not measurements:**
- ~400 questions (practice + test)
- 3 setups
- up to 3 runs each
- ~2.7 LLM calls per question on average
- ~4K input and ~400 output tokens per call

That gives roughly **$5–$15 in total**, including development.

**Action:** Replace this estimate with the real cost measured at Stage 2 (baseline run) before scaling up.

**Blocked because:** it depends on D5 (budget/credits).

---

## D5. Budget 🔴

**Current:** $0 out of pocket. Grace is checking whether USC or her department offers Anthropic API credits.

**Conflict:** The Claude API (D3) requires at least a $5 purchase, so D3 and a strict $0 budget cannot both hold.

**Fallback options if no credits arrive in time:**
1. Spend the $5 minimum on Haiku 5.5, and top up only if the measured Stage 2 cost requires it.
2. Develop on a free local model (e.g. via Ollama), then run only the final comparison on Haiku 5.5.
3. Local model only. This means changing D3, and results would not use Claude.

**Decision deadline:** 🟡 Proposed: **Thursday 2026-12-03, end of day**. With a one-week deadline (D9), waiting longer risks the whole schedule.

---

## D6. Dataset: BIRD subset ✅ (size 🟡)

**Choice:** Questions, gold SQL and databases from the BIRD text-to-SQL benchmark (https://bird-bench.github.io/).

**Why:** Realistic, harder questions with verified gold SQL, so a difference between single agent and crew is more likely to show.

**Proposed subset (for the one-week deadline):**
- **Source:** BIRD **Mini-Dev** (SQLite version): 500 curated examples over 11 databases. See `docs/EVAL.md` §2.
- **Databases:** `student_club`, `superhero`, `california_schools` (130 questions in total), to keep schemas manageable.
- **Practice set:** ~30 questions, used for prompt tuning and debugging.
- **Test set:** ~100 questions, used once for the final comparison.
- Keep BIRD's difficulty labels, so results can be reported by difficulty.

**To verify when downloading:** the file format of BIRD's databases, its license terms, and whether its questions include the extra "evidence" hints. If they do, decide whether the crew gets those hints, and apply the same rule to all setups.

---

## D7. Database engine: SQLite, read-only 🟡

**Proposed:** SQLite, opened in **read-only mode**.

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

**Implications (🟡 proposed scope cuts so the deadline is realistic):**
- LangGraph only (CrewAI comparison dropped, see D2).
- Small test set (~100 questions, see D6).
- 1 run per setup, with a 2nd run only if time and budget allow. Report this limitation honestly.
- Minimal Gradio UI, built last.
- Everything in "Goals for Future Implementation" stays out of scope.

**Risk:** the budget decision (D5) is on the critical path. Every day it stays open shortens the build time.

---

## D10. Evaluation design ✅ (details 🟡)

**Decided:**
- **Setup A:** single agent (one LLM call, question + schema → SQL, no review or retry).
- **Setup B:** SQL Writer + Executor + Reviewer with the retry loop.
- **Setup C:** the full crew (adds the Planner and Explainer).
- **Primary metric:** execution accuracy (the system's SQL returns the same result as the gold SQL).
- Same model, questions, schema information and database for every setup.
- Prompts are tuned only on the practice set; the test set is used once.

**Proposed details:**
- Secondary metrics: LLM calls and tokens per question, seconds per question, retry statistics, Reviewer errors (approved a wrong result / rejected a right one).
- Result comparison: treat results as sets of rows (ignore row order unless the question asks for an order), ignore column names, and compare values only.
- Low randomness setting for all LLM calls (exact setting to be fixed in the design spec).

---

## D11. Retry limit: 3 🟡

**Proposed:** at most **3 SQL attempts** per question (the first try plus 2 retries). Database errors and Reviewer rejections both count.

**Why:** It bounds cost and time while still allowing a fix.

**Revisit:** if Stage 3 shows that retries rarely help after the 2nd attempt, lower the limit. If they often help on the 3rd, raise it.

---

## D12. Safety rules ✅

- The database is opened **read-only**, so generated SQL can never modify or delete data.
- API keys live only in a local `.env` file. `.env` is listed in `.gitignore`. A `.env.example` with placeholder names is committed instead.
- No credentials in source code, notebooks, logs or commit history.

---

## Open items

| Item | Owner | Needed by |
|------|-------|-----------|
| Confirm whether USC/department API credits are available (D5) | Grace | Thu 2026-12-03 |
| Pick a fallback if no credits (D5 options 1–3) | Grace | Thu 2026-12-03 |
| Confirm proposed scope cuts for the deadline (D9) | Grace | Before Stage 1 |
| Confirm subset size and which BIRD databases (D6) | Grace | Stage 1 |
| Confirm retry limit (D11) | Grace | Stage 3 |

---

## Decision log

| Date | Change |
|------|--------|
| 2026-12-02 | D6 refined (🟡): BIRD Mini-Dev, 3 databases, 30 practice / 100 test. |
| 2026-12-02 | Initial decisions recorded: LangGraph, Claude API, BIRD subset, Gradio, deadline this week. CrewAI comparison dropped. Budget conflict found (Claude API has no free tier); blocked pending USC credits. |
