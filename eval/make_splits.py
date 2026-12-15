"""Build the practice / test splits for QueryCrew (task T1.4, EVAL.md §3).

Splits BIRD Mini-Dev questions from our 3 databases into 30 practice and
100 test questions, stratified by (database, difficulty), with a fixed seed.
The remaining questions are not used.

Run from the repo root:
    .venv/bin/python eval/make_splits.py

It prints only counts and checksums, never test questions or gold SQL.
If data/splits/test.json already exists with different content, it stops
instead of overwriting it: the test set must never change silently.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
QUESTIONS_PATH = REPO_ROOT / "data/raw/hf/mini_dev_sqlite.jsonl"
MANIFEST_PATH = REPO_ROOT / "data/raw/hf/manifest.json"
SPLITS_DIR = REPO_ROOT / "data/splits"

DATABASES = ("student_club", "superhero", "california_schools")
EXPECTED_QUESTIONS = 136  # counted in T1.3 (EVAL.md §2.2)
PRACTICE_SIZE = 30
TEST_SIZE = 100
SEED = 42

Stratum = tuple[str, str]  # (db_id, difficulty)


def allocate(sizes: dict[Stratum, int], total: int) -> dict[Stratum, int]:
    """Split `total` slots across strata in proportion to their sizes.

    Uses the largest-remainder method: each stratum first gets the whole-number
    part of its fair share (size * total / N), then the leftover slots go to the
    strata with the largest fractional parts. Ties are broken by stratum key, so
    the result is deterministic. Integer arithmetic only (no float rounding).
    """
    grand = sum(sizes.values())
    if not 0 <= total <= grand:
        raise ValueError(f"total={total} must be between 0 and {grand}")

    # Fair share of stratum k is sizes[k] * total / grand = floor + rem / grand.
    floors = {k: n * total // grand for k, n in sizes.items()}
    remainders = {k: n * total % grand for k, n in sizes.items()}

    leftover = total - sum(floors.values())
    by_remainder = sorted(sizes, key=lambda k: (-remainders[k], k))
    result = dict(floors)
    for k in by_remainder[:leftover]:
        result[k] += 1
    return result


def sha256_bytes(data: bytes) -> str:
    """Return the SHA-256 hex digest of `data`."""
    return hashlib.sha256(data).hexdigest()


def load_questions() -> list[dict]:
    """Load the 2026 questions file after checking it against the official manifest."""
    raw = QUESTIONS_PATH.read_bytes()
    manifest = json.loads(MANIFEST_PATH.read_text())
    expected = manifest["files"]["sqlite"]["sha256"]
    if sha256_bytes(raw) != expected:
        raise SystemExit(f"Checksum mismatch for {QUESTIONS_PATH}: it differs from manifest.json.")
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


def split(questions: list[dict]) -> tuple[list[dict], list[dict], dict[Stratum, tuple[int, int, int]]]:
    """Stratified split. Returns (practice, test, per-stratum counts (practice, test, unused))."""
    strata: dict[Stratum, list[dict]] = defaultdict(list)
    for q in questions:
        strata[(q["db_id"], q["difficulty"])].append(q)

    sizes = {k: len(v) for k, v in strata.items()}
    n_unused = sum(sizes.values()) - PRACTICE_SIZE - TEST_SIZE
    practice_quota = allocate(sizes, PRACTICE_SIZE)
    unused_quota = allocate(sizes, n_unused)

    rng = random.Random(SEED)
    practice, test, counts = [], [], {}
    for key in sorted(strata):  # fixed order, so the RNG is consumed the same way every run
        group = sorted(strata[key], key=lambda q: q["question_id"])  # independent of file order
        rng.shuffle(group)
        n_p, n_u = practice_quota[key], unused_quota[key]
        n_t = len(group) - n_p - n_u
        if n_t < 0:
            raise ValueError(f"Stratum {key}: practice + unused quotas exceed its size {len(group)}")
        practice += group[:n_p]
        test += group[n_p : n_p + n_t]
        counts[key] = (n_p, n_t, n_u)

    if len(practice) != PRACTICE_SIZE or len(test) != TEST_SIZE:
        raise ValueError(f"Got {len(practice)} practice / {len(test)} test questions")
    practice.sort(key=lambda q: q["question_id"])
    test.sort(key=lambda q: q["question_id"])
    return practice, test, counts


def to_json_bytes(records: list[dict]) -> bytes:
    """Serialise with fixed formatting so the same split always gives the same bytes."""
    return (json.dumps(records, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def write_split(path: Path, data: bytes, protect: bool) -> None:
    """Write a split file. If `protect`, refuse to overwrite different existing content."""
    if path.exists() and path.read_bytes() != data:
        if protect:
            raise SystemExit(
                f"{path.name} already exists with different content. Refusing to overwrite the "
                "test set. If this is intended, Grace must delete it by hand first."
            )
        print(f"Note: {path.name} existed with different content and was overwritten.")
    path.write_bytes(data)


def main() -> None:
    questions = [q for q in load_questions() if q["db_id"] in DATABASES]
    if len(questions) != EXPECTED_QUESTIONS:
        raise SystemExit(f"Expected {EXPECTED_QUESTIONS} questions, found {len(questions)}")

    practice, test, counts = split(questions)
    if {q["question_id"] for q in practice} & {q["question_id"] for q in test}:
        raise SystemExit("Overlap between practice and test")

    SPLITS_DIR.mkdir(parents=True, exist_ok=True)
    practice_bytes, test_bytes = to_json_bytes(practice), to_json_bytes(test)
    write_split(SPLITS_DIR / "practice.json", practice_bytes, protect=False)
    write_split(SPLITS_DIR / "test.json", test_bytes, protect=True)

    # Counts and checksums only: no test questions or gold SQL are printed.
    print(f"Seed {SEED}. Counts per stratum (practice / test / unused):")
    for (db, diff), (n_p, n_t, n_u) in sorted(counts.items()):
        print(f"  {db:<20} {diff:<12} {n_p:>3} {n_t:>4} {n_u:>3}")
    print(f"  {'TOTAL':<33} {len(practice):>3} {len(test):>4} {sum(c[2] for c in counts.values()):>3}")
    print(f"practice.json sha256: {sha256_bytes(practice_bytes)}")
    print(f"test.json     sha256: {sha256_bytes(test_bytes)}")


if __name__ == "__main__":
    sys.exit(main())
