# QueryCrew — Design Spec

This is the contract every piece of code follows: what the shared state holds, what each agent receives and returns, and how the graph routes and stops.
Project-level choices live in `../DECISIONS.md`. This file defines *how* they are built.

**Last updated:** 2026-12-02 · **Status labels:** ✅ decided · 🟡 proposed (needs Grace's OK) · ❓ open

---

## 1. Overview

```mermaid
flowchart LR
    Q([Question]) --> P[Planner]
    P --> W[SQL Writer]
    W --> X[Executor]
    X -- error, attempts left --> W
    X -- ok --> R[Reviewer]
    R -- reject, attempts left --> W
    R -- approve --> E[Explainer]
    X -- error, no attempts left --> E
    R -- reject, no attempts left --> E
    E --> END([Final answer])
```

- **LLM agents:** Planner, SQL Writer, Reviewer, Explainer. All use the same Claude model (DECISIONS D3/D4).
- **Tool:** the Executor is plain Python and contains no AI.
- **Communication:** agents never call each other. They read and write one shared state, and the graph decides who runs next.

---

## 2. Shared state ✅ (field list) / 🟡 (exact types)

One typed object per run, defined in `src/querycrew/state.py`. Each node returns **only the fields it changes**.

| Field | Type (🟡) | Written by | Read by | Meaning |
|---|---|---|---|---|
| `run_id` | str | start | all (logging) | Unique ID for this run/trace |
| `setup` | `"A" \| "B" \| "C"` | start | graph | Which experimental setup is running |
| `question` | str | start | Planner, Writer, Reviewer, Explainer | User's question, unchanged |
| `db_id` | str | start | Executor | Which BIRD database |
| `schema_text` | str | start | Planner, Writer, Reviewer | Schema shown to the LLM (§5) |
| `hint` | str \| None | start | Planner, Writer, Reviewer | BIRD "evidence" hint, given to every setup (DECISIONS D13) |
| `plan` | Plan \| None | Planner | Writer, Reviewer | Structured plan (§3.1) |
| `assumptions` | list[str] | Planner | Explainer | Interpretations the Planner chose |
| `sql` | str \| None | Writer | Executor, Reviewer | Current SQL attempt |
| `exec_result` | ExecResult \| None | Executor | Reviewer, Explainer, scorer | Result of current SQL (§4) |
| `exec_error` | str \| None | Executor | Writer, routing | Database error message, if any |
| `verdict` | `"approve" \| "reject"` \| None | Reviewer | routing | Reviewer decision |
| `review_feedback` | str \| None | Reviewer | Writer | What to fix, if rejected |
| `attempt` | int | Writer | routing | SQL attempts so far (starts at 0) |
| `max_attempts` | int | start (config) | routing | Retry limit (DECISIONS D11: 3) |
| `history` | list[Attempt] | Writer, Executor, Reviewer | Writer, trace | Every attempt: SQL, error or result summary, verdict, Reviewer's reason (added T3.1), feedback |
| `final_answer` | str \| None | Explainer | UI, trace | Plain-English answer |
| `explainer_error` | str \| None | Explainer | trace, eval | Why the Explainer could not write `final_answer`; `status` is unchanged. Added 2026-12-17 (T4.2). |
| `status` | `"running" \| "answered" \| "gave_up" \| "failed"` | graph / Explainer | UI, scorer | How the run ended |
| `error` | str \| None | any node on a hard failure | UI, trace, eval | Why the run failed, when `status = "failed"` (§6). Added 2026-12-16 (T2.4). |
| `stop_reason` | str \| None | SQL Writer | routing, trace, eval | `"repeated_query"` when the Writer keeps repeating an earlier query, so the loop stops early (§3.2, §6). Added 2026-12-17 (T3.5). |
| `llm_calls` | list[CallLog] | `llm.py` | eval | Per call: role, model, input/output tokens, cost, latency |

**Rules**
- `question`, `db_id`, `schema_text`, `hint` and `max_attempts` are **read-only after start**.
- `history` is **append-only**. The SQL Writer always sees previous attempts, so it does not repeat a rejected query.
  - *Implementation (T2.3):* one `Attempt` record per attempt, filled in by three nodes (Writer: `sql`; Executor: `exec_error` / `row_count`; Reviewer: `verdict` / `feedback`). The `merge_history` reducer lets a node add the next attempt or fill in fields of the **latest** one. Changing an earlier attempt, or skipping a number, raises an error.
  - `llm_calls` uses a plain append reducer (`operator.add`).
- The full state is saved to a JSON trace after the run (§8).

---

## 3. Agent contracts

Every LLM agent:
- receives **only** the state fields listed for it;
- returns a **structured output** that code validates;
- has its prompt in its own file, `src/querycrew/prompts/<role>.md`.

**Invalid output (🟡):** re-ask once with the validation error. If it fails again, set `status = "failed"` and stop.
- *Implementation (T3.1):* one shared helper, `agents/structured.py` (`ask_structured`), runs this loop for every agent. The re-ask wording stays in each role's prompt file (`retry` block). Every call is logged, including unusable ones.

### 3.1 Planner (Setup C only)
- **Purpose:** turn the question into a precise, checkable plan. Writes **no SQL**.
- **Inputs:** `question`, `schema_text`, `hint`.
- **Output (`Plan`):**
  - `interpretation`: the question restated precisely, e.g. "last month" → exact dates
  - `tables`: list of tables needed
  - `steps`: ordered list of operations, e.g. filter → join → group → sort → limit
  - `assumptions`: list of choices made where the question was ambiguous
- **Rules:**
  - Use only tables and columns that exist in `schema_text`.
  - Record every ambiguity resolution as an assumption.
- **Implementation (T4.1, decided 2026-12-17; `agents/planner.py`, `prompts/planner.md`):**
  - Output via `ask_structured` with a separate `PlannerOutput` model (no docstring, `extra="forbid"`), converted to `state.Plan`. The node returns `plan`, `assumptions` and `llm_calls`.
  - Steps are written in plain words naming exact columns and values; the prompt asks the Planner to spell out conditions, rounding, output columns and tie handling, and to write values as the schema's examples show them.
  - **Table check (code):** plan tables are matched to `schema_names(schema_text)` ignoring case and quotes, rewritten to the schema's spelling, and de-duplicated. Unknown tables → one re-ask naming them and listing the real tables; unknown again or an unusable reply → `status = "failed"` (same rule as invalid output twice). Column names in steps are not checked by code.
  - A Planner failure ends the run (routing in T4.3); every call made is still logged.

### 3.2 SQL Writer (Setups A, B, C)
- **Purpose:** produce one SQLite query that answers the question.
- **Inputs:** `question`, `schema_text`, `hint`, `plan` (C only), `history` (B, C), `exec_error` / `review_feedback` of the last attempt (B, C).
- **Output:** `sql`, a single read-only statement (`SELECT` or `WITH … SELECT`).
- **Side effects (in the node code, not the LLM):** increment `attempt`; append to `history`.
- **Fairness rule ✅:** Setups A, B and C use the **same prompt template**. The plan, history and feedback sections are simply empty when not available.
- **Duplicate-query guard (added 2026-12-17, after T3.3):** if the new SQL is the same as an earlier attempt (compared after collapsing whitespace and dropping a trailing `;`), the node asks the Writer **once** more, with a `duplicate` prompt block naming that attempt and its outcome. The extra call is logged in `llm_calls`.
  - **Stuck-loop stop (changed 2026-12-17, T3.5):** if the second answer is still a duplicate, or unusable, the node sets `stop_reason = "repeated_query"` and adds no new attempt; routing goes to `finish`, which sets `gave_up`. *Was:* the duplicate ran anyway. *Why:* at temperature 0, re-running and re-reviewing the same query gives the same result and verdict, so those calls were wasted (3 of 30 practice questions spent 8 calls this way). Scoring is unchanged: the scored SQL is still the last one that executed. It can only fire when there is history, so it never affects Setup A. The `fix` block also says the new query must differ from every earlier attempt.
- **Similar-name hint (added 2026-12-17, T3.5):** after a `no such column` or `no such table` error, the `fix` block adds the closest real names from the schema (`schema.similar_names`, Python's `difflib`), written as `table.column`. If the column exists under that exact name in another table, that table is named. *Why:* SQLite's error doesn't say what does exist, and the Writer repeated the same wrong name (practice q24, q44). Names come from `schema_text` loaded into an in-memory database, so the hint uses only information the Writer already has.

### 3.3 Reviewer (Setups B, C)
- **Purpose:** decide whether the executed result truly answers the question. It **judges meaning, not syntax**.
- **Inputs:** `question`, `schema_text`, `hint`, `plan` (C only), `sql`, `exec_result` (preview, §4).
- **Output (checklist, changed 2026-12-17; was `reason` / `verdict` / `feedback` from the model):**
  - The model returns only `checks`: a list of `{requirement, evidence, met}`, one per requirement the question and hint place on the answer (filters and definitions, what is aggregated, the columns / rows / explicit format the answer needs, and whether the result is plausible). `evidence` comes before `met`, so it explains before it decides.
  - **The code decides** (`verdict_from_checks`): any unmet requirement → `verdict = "reject"`, `feedback` = the unmet requirements with their evidence, one per line; otherwise `approve`. `reason` is a count, e.g. "2 of 6 requirements not met".
  - *Why:* feedback is specific by construction (each line names a requirement and what is wrong), and the model can't list a problem and then approve anyway. *Risk:* a small model may mark fine things unmet (more false rejections); measured with `eval/try_reviewer.py` and a Setup B run.
- **Checks it should make:**
  - filters and date ranges match the question/plan
  - the aggregation is correct (count vs. sum vs. average)
  - joins don't duplicate rows
  - the result has the expected shape (e.g. "top 3" gives 3 rows)
  - empty or suspicious results
- **Feedback rules: tried and reverted (T3.5, 2026-12-17).** A version with stricter rules (no rejection for presentation alone such as rounding; feedback must name the exact column, value or clause; explain empty results) made feedback more concrete but the Reviewer more lenient (false approvals 10 → 14 on practice). Reverted to the T3.1 prompt; to revisit in T4.4 (see TASKS).
- **Rule:** the Reviewer **never writes SQL**. It describes the problem; the SQL Writer fixes it.
- **Implementation (T3.1, decided 2026-12-17):**
  - (T3.1 version, replaced by the checklist above:) output field order `reason` → `verdict` → `feedback`, so the model explained before it decided.
  - The output schema is inlined (no `$defs`/`$ref`) by `structured.output_schema`, so nested models work the same for Ollama and Claude.
  - **Strictness:** "Reject only when you can name a specific problem … If it looks right, approve." This guards against false rejections, which can break a correct answer. Tunable in T4.4 (practice only).
  - The Reviewer sees the result preview plus the total row count. It refuses (raises) if given a failed result, which routing must never send it.

### 3.4 Explainer (Setup C only)
- **Purpose:** write the final answer for a non-technical reader.
- **Inputs:** `question`, `assumptions`, `exec_result` (preview), `status`.
- **Output:** `final_answer` (plain text).
- **Rules:**
  - Use only values that appear in `exec_result`. Never invent numbers.
  - State the assumptions in plain words.
  - If `status = "gave_up"`, say clearly that no reliable answer was found. Show the last attempt only if it is labeled as unverified.
- **Implementation (T4.2, decided 2026-12-17; `agents/explainer.py`, `prompts/explainer.md`):**
  - Runs after `finish`, so it knows the final status. It never sees the SQL. Output `{"answer": ...}` via `ask_structured`.
  - **Cases:** `answered` → LLM explains the accepted result; `gave_up` and the last query ran → LLM says no reliable answer was found and labels the last result as unverified; `gave_up` with no usable result, or `failed` → a fixed message from the prompt file, **no LLM call**.
  - **Failure never changes the run:** if the Explainer errors or returns invalid output twice, `status` and the score stay as they are (EX scores the SQL), `final_answer` gets a fixed message, and `explainer_error` (new state field) says why.
  - **Number check (diagnostic, EVAL §6.5):** `unsupported_numbers` lists numbers in the answer that match nothing in the result preview, question or assumptions, allowing rounding (within half a unit of the answer's last decimal, so 54.25 → "54.3" or "54.2") and percentages (0.905 → "90.5%"). The eval runner stores it as `answer_unsupported_numbers`; it never changes the answer.

---

## 4. Executor contract (tool, no AI) ✅ / 🟡 (limits)

- **Opens** the database read-only: SQLite URI `file:<path>?mode=ro`.
- **Defense in depth:** rejects anything that is not a single `SELECT`/`WITH` statement *before* running it, and returns an error instead.
- **Timeout 🟡:** 10 seconds per query. On timeout it returns an error, never hangs.
- **Returns `ExecResult`:**
  - `columns`
  - `rows` (full)
  - `row_count`
  - `preview`: the first 🟡 20 rows, formatted for the LLM
  - `truncated`: true or false
  - Added in T2.2: `exec_error` (text, or None), `error_kind` (`rejected` / `timeout` / `sql_error` / `missing_db`, so code can branch without parsing text) and `elapsed_s`.
- **Implementation (T2.2, `src/querycrew/executor.py`):** three independent safety layers: the SELECT/WITH keyword check (ignores leading comments), `mode=ro`, and `PRAGMA query_only = ON`. Python's `sqlite3` also refuses a second statement in one call. The timeout uses SQLite's progress handler, which checks the clock every 1,000 VM steps and aborts the query. Preview cells longer than 100 characters are cut in the preview only.
- **Full rows vs. preview:** the scorer uses the full `rows`, while the LLM agents only see `preview`. This keeps prompts small.
- **Errors:** caught and returned as text in `exec_error`. The Executor never crashes the graph.

---

## 5. What the LLM sees about the database ✅

- **`schema_text`:** one text describing the database, in the style set by `SCHEMA_STYLE` (config). It is identical for every setup in a run.
- **`rich` (default, decided 2026-12-17, T3.6):** each table's `CREATE TABLE` statement, unchanged, followed by SQL comment lines, one per column:
  - BIRD's column description (`database_description/<table>.csv`), left out when it only repeats the column name;
  - BIRD's value notes, on one line, with the "commonsense evidence:" label removed, cut to 200 characters;
  - the column's 3 most frequent non-NULL values (ties broken by value, so the text is stable), each cut to 40 characters.

  Example: `--   "event_status": the status of the event. Closed / Open/ Planning ... Examples: 'Open', 'Closed', 'Planning'`
  - *Why:* many failures were about the data, not SQL: exact value spellings (`'Closed'`, not `'closed'`), placeholder values (`'-'`), code formats, and which table holds a column. BIRD's own baselines give the model column descriptions.
  - *Kept valid SQL:* the additions are comments, so `schema.schema_names` (used by the similar-name hint, §3.2) still parses the text.
  - *Size:* about 1.6K (`superhero`), 2.4K (`student_club`) and 4.5K (`california_schools`) tokens, vs. 0.6–1K plain. The largest single prompt is logged per run (`max_call_input_tokens`) to check it stays under `num_ctx` (DECISIONS D4).
  - *Considered:* descriptions only, without example values. Examples were kept: they show value spellings and formats that descriptions often don't. They are generic frequent values from the database, not answers.
- **`plain`:** the database's own `CREATE TABLE` statements from `sqlite_master`, unchanged, in stored order (T2.4). Reproduces the results recorded before T3.6.
- Both are read through a read-only connection; internal `sqlite_*` tables and indexes are left out. The rich text is computed once per database and cached.
- **Long schemas:** if a schema is very long, prefer BIRD databases with smaller schemas (DECISIONS D6) rather than trimming schemas differently per setup.

---

## 6. Routing and stopping rules ✅

Routing functions are pure, meaning they only look at the state, and each one is unit-tested.

**After the Planner (Setup C):** a hard failure (`status = "failed"`) → `finish` (then the Explainer's fixed "failed" message); otherwise → SQL Writer.

**After the SQL Writer:** a hard failure (`status = "failed"`) or `stop_reason` set (stuck repeating a query, §3.2) → `finish`; otherwise → Executor.

**After the Executor:**

| Condition | Next |
|---|---|
| `exec_error` and `attempt < max_attempts` | SQL Writer |
| `exec_error` and `attempt >= max_attempts` | stop with `status = "gave_up"` → Explainer (C) or END (A, B) |
| no error, Setup A | END |
| no error, Setup B or C | Reviewer |

**After the Reviewer:**

| Condition | Next |
|---|---|
| `verdict = approve` | `status = "answered"` → Explainer (C) or END (B) |
| `verdict = reject` and `attempt < max_attempts` | SQL Writer (with feedback) |
| `verdict = reject` and `attempt >= max_attempts` | `status = "gave_up"` → Explainer (C) or END (B) |

**Hard failures**, such as a missing database file, the API still failing after its retries, or invalid output twice: set `status = "failed"` and go to END with a clear error message.

**Counting attempts:**
- Each SQL Writer call is one attempt.
- Database errors and Reviewer rejections both use up attempts.
- With `max_attempts = 3`, a question gets at most 3 SQL queries.

**Implementation (T3.2, `graph.py`, decided 2026-12-17):**
- `route_after_executor` and `route_after_reviewer` implement the two tables above. They are pure, and every row is unit-tested. "Stop with status …" means "go to the `finish` node", which sets `status` (§7). In Setup C the Explainer will come after `finish`.
- The limit is read from `state["max_attempts"]` (set from config at start; 1 for Setup A), never hard-coded.
- **A missing database file is a hard failure:** the Executor node sets `status = "failed"` instead of letting the Writer retry. SQL errors and timeouts stay retryable.
- **Setup A uses the same `route_after_executor`** as B and C. With `max_attempts = 1`, every path out of A's Executor leads to `finish`.
- An impossible state (e.g. no verdict after the Reviewer) raises `ValueError`. It can only be a wiring bug, so it is never silently routed.
- Routing reads the fields the previous node just wrote (`exec_error`, `verdict`), which are always fresh at that point.

---

## 7. The three setups as graphs ✅

| Setup | Graph | Retries? | Final output |
|---|---|---|---|
| A. Single agent | Writer → Executor → END | No (1 attempt) | The SQL and its result |
| B. Smaller team | Writer → Executor → Reviewer, retry loop → END | Yes | The SQL and its result after approval or give-up |
| C. Full crew | Planner → Writer → Executor → Reviewer, retry loop → Explainer → END | Yes | The SQL, its result and `final_answer` |

- Setups are built by one function in `setups.py`. Nodes are shared, and only the wiring differs.
- **Implementation (T2.5):** every graph ends in a shared **`finish`** node, which sets `status`. LangGraph routing functions can only pick the next node, so a node has to write the status. Rules: keep `failed`; the last attempt ran and was not rejected → `answered`; otherwise → `gave_up`.
  - `route_after_writer` sends a Writer hard failure straight to `finish`, so the Executor never gets a missing query.
  - Setup A today: `sql_writer → executor → finish → END`, with `max_attempts = 1`.
  - Setup B (T3.3): `sql_writer → executor → reviewer → finish → END`, with `route_after_executor` (database error → Writer) and `route_after_reviewer` (reject → Writer) forming the loop; `max_attempts` from config (3).
  - Setup C (T4.3): `planner → sql_writer → executor → reviewer → finish → explainer → END`. The Writer / Executor / Reviewer loop and its routing are exactly Setup B's; `route_after_planner` sends a Planner failure to `finish`. The Explainer runs after `finish` so it knows the final status. The plan reaches the Writer and the Reviewer through their `plan` prompt blocks; nothing else differs from B, so C vs B measures the Planner (and the Explainer's cost).
  - `run_question()` in `setups.py` runs one question and returns the final state plus every node's update in order. The eval runner and the Gradio app both use it.
- The LLM, prompts, `schema_text`, `hint` and config are identical across setups.

**Which SQL gets scored (🟡):** the **last SQL that executed without error**. If no attempt executed, the question counts as incorrect. A Reviewer approval is *not* required for scoring. This lets the evaluation measure Reviewer mistakes separately.

---

## 8. Config, logging, traces 🟡

**Config** (built in T2.1: `src/querycrew/config.py` loads `.env` into a read-only `Config`; never hard-coded in node logic; invalid values fail at startup):

| Setting (env var) | Value |
|---|---|
| `LLM_PROVIDER` | `ollama` (development and reported runs), `fake` (tests) or `anthropic` (kept for future work; unused since 2026-12-17, DECISIONS D3) |
| `OLLAMA_MODEL` / `CLAUDE_MODEL` | `qwen2.5-coder:14b` / `claude-haiku-5-5` (DECISIONS D4). The provider picks one; every role uses it. |
| `CLAUDE_EFFORT` | `medium`, with thinking off (DECISIONS D10). Allowed: `low`, `medium`, `high`. |
| Randomness | Not a setting: Ollama always uses temperature 0; Claude gets no temperature (Haiku 5.5 rejects it, D10) |
| `OLLAMA_NUM_CTX` | 16,384 (D4) |
| `LLM_MAX_RETRIES` | 2 |
| `MAX_OUTPUT_TOKENS` | 4,096 (raised from 2,048 in T4.4, after a Reviewer checklist was cut off; one value for all roles) |
| `REVIEWER_SEES_PLAN` | `true`: in Setup C the Reviewer gets the plan block. `false` hides it (the Writer still gets it); T4.4 experiment, EVAL §7.4 |
| `MAX_ATTEMPTS` | 3 |
| `EXEC_TIMEOUT_S` / `GOLD_TIMEOUT_S` | 10 / 30 (D10) |
| `PREVIEW_ROWS` | 20 |

- **`llm.py`** is the single wrapper for every LLM call (built in T2.1). `complete(role, system, prompt, schema=None)` returns the text plus a `CallLog` (role, provider, model, tokens, cost, latency), which nodes append to `llm_calls`.
  - **Retries:** for Claude, the Anthropic SDK's own retry with exponential backoff (`max_retries`); for Ollama, a small loop (1 s, 2 s, …) on connection and 5xx errors. Afterwards it raises `LLMError`, which the graph turns into `status = "failed"` (§6).
  - **Unusable answers raise `LLMError`:** a Claude `refusal`, or an answer cut off at the token limit. The call is still logged, because it was paid for.
  - **`schema`:** asks for JSON matching a JSON schema (Ollama `format`; Claude structured outputs). Agents still validate the result with Pydantic.
  - **Logging:** metadata only. Prompt and answer text are never logged.
- **Traces:** each run saves `eval/results/traces/<run_id>.json` with the full final state and the history.
  - *Implementation (T2.5):* `{"steps": [{node: update}, ...], "final_state": {...}}`. Result rows are capped at the preview size (20), plus the full `row_count`, to keep traces small; the scorer never reads traces. The folder is gitignored.

---

## 9. Open questions ❓

1. ~~**BIRD hints ("evidence"):** give them to all setups or none?~~ **Resolved 2026-12-02:** included for every setup (DECISIONS D13).
2. **Preview size:** is 20 rows enough for the Reviewer to judge results? Check on the practice set.
3. **Planner output check:** should code validate that the plan's tables exist in the schema before the SQL Writer runs? This adds safety but also complexity.
