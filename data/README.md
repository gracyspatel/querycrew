# Data

QueryCrew uses **BIRD Mini-Dev (SQLite version)**: questions in plain English, each with a gold SQL query, over real SQLite databases.

- Project: https://github.com/bird-bench/mini_dev
- Questions (canonical, 2026 update): https://huggingface.co/datasets/birdsql/bird_mini_dev
- License: **CC BY-SA 4.0** (https://creativecommons.org/licenses/by-sa/4.0/). Credit: the BIRD team.

Everything under `data/raw/` is gitignored and never committed. Run the download steps below to recreate it.

## Two sources, on purpose

| What | Source | Version |
|---|---|---|
| Questions, hints, gold SQL (`mini_dev_sqlite.jsonl`) | Hugging Face `birdsql/bird_mini_dev`, `data/` folder | **2026 update** (BIRD README: 2026-10-28). Corrected gold SQL, some questions replaced, some hints that gave away the answer removed. |
| SQLite databases | `minidev.zip` on BIRD's server (linked from the GitHub README) | 2024 (zip last modified 2024-06-20). Hugging Face does not host the databases. |

The zip also contains an **older (2024) questions file**. We don't use it, and the download steps below don't extract it.
BIRD's manifest says all 500 SQLite gold queries run without errors. Our own check that they run on these databases is T1.5.

## Download steps

Run from the repo root. You need about 2.3 GB free during the download and 1.4 GB after.

```bash
mkdir -p data/raw/hf && cd data/raw

# 1. Questions file + manifest (2026 version) from Hugging Face
B=https://huggingface.co/datasets/birdsql/bird_mini_dev/resolve/main/data
curl -fL -o hf/manifest.json        $B/manifest.json
curl -fL -o hf/mini_dev_sqlite.jsonl $B/mini_dev_sqlite.jsonl
shasum -a 256 hf/mini_dev_sqlite.jsonl   # must match "sqlite" -> "sha256" in hf/manifest.json

# 2. SQLite databases (801 MB download), keeping only the databases and schema metadata
curl -fL -o minidev.zip https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip
unzip -q minidev.zip 'minidev/MINIDEV/dev_databases/*' 'minidev/MINIDEV/dev_tables.json' -d _extract
mv _extract/minidev/MINIDEV/dev_databases _extract/minidev/MINIDEV/dev_tables.json .
rm -rf _extract minidev.zip
```

If the BIRD server link is down, the same package is on Google Drive (linked from the GitHub README).

## Checksums (verified 2026-12-03)

| File | SHA-256 |
|---|---|
| `hf/mini_dev_sqlite.jsonl` (500 rows) | `926af2a0d1b47e5d0d15a7aa8a34d4721007f4550a881555b6a89496b54a2606`. Matches the official `manifest.json`. |
| `minidev.zip` (800,943,648 bytes) | `cc48ba16838204e4e214512030cb572eeb5f7bcdd999bae4b9b6ff12ec13b92f`. Our own measurement; BIRD publishes none. |

## Layout after download

```
data/raw/
  hf/mini_dev_sqlite.jsonl    500 questions: question_id, db_id, question, evidence, SQL, difficulty
  hf/manifest.json            official checksums and row counts
  dev_tables.json             schema metadata for all 11 databases
  dev_databases/<db>/<db>.sqlite
  dev_databases/<db>/database_description/*.csv   column descriptions
data/splits/                  practice.json, test.json (T1.4, committed; built by eval/make_splits.py, checksums in docs/EVAL.md §3)
data/gold_check.json          T1.5 gold SQL check: status per question; any question not "ok" is excluded
```

QueryCrew uses 3 of the 11 databases: `student_club`, `superhero` and `california_schools` (DECISIONS.md). Always open them read-only (`mode=ro`).
