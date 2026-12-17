"""compare.py tests (T3.4): loop metrics, Reviewer 2x2, paired A vs B. Hand-made records only."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
from compare import loop_metrics, main, paired, reviewer_matrix  # noqa: E402


def rec(qid, correct, attempt_correct, verdicts=None, status="answered", sqls=None):
    return {"question_id": qid, "correct": correct, "attempt_correct": attempt_correct,
            "attempt_verdicts": verdicts, "attempts": len(attempt_correct), "status": status,
            "attempt_sqls": sqls or [f"SELECT {qid}"] * len(attempt_correct),
            "n_llm_calls": 1, "input_tokens": 100}


# A small Setup B run covering every case.
B = [
    rec(1, True, [True], ["approve"]),                                    # right first time
    rec(2, True, [False, True], ["reject", "approve"]),                   # rescued
    rec(3, True, [None, True], [None, "approve"]),                        # db error, then rescued
    rec(4, False, [True, False, False], ["reject", "reject", "approve"]), # broken
    rec(5, False, [False, False, False], ["reject"] * 3, status="gave_up"),
]


def test_loop_metrics():
    m = loop_metrics(B)
    assert m == {"n": 5, "retried": 4, "rescued": 2, "broken": 1, "gave_up": 1,
                 "first_wrong": 3, "first_right": 2}


def test_attempt_that_did_not_execute_counts_as_wrong_first():
    m = loop_metrics([rec(3, True, [None, True], [None, "approve"])])
    assert m["first_wrong"] == 1 and m["rescued"] == 1


def test_reviewer_matrix_counts_each_reviewed_attempt():
    rv = reviewer_matrix(B)
    # approvals: q1 right, q2 #2 right, q3 #2 right, q4 #3 wrong
    # rejections: q2 #1 wrong, q4 #1 right, q4 #2 wrong, q5 x3 wrong; q3 #1 not reviewed
    assert (rv["correct_approval"], rv["false_approval"]) == (3, 1)
    assert (rv["false_rejection"], rv["correct_rejection"]) == (1, 5)
    assert rv["false_approval_rate"] == pytest.approx(1 / 6)
    assert rv["false_rejection_rate"] == pytest.approx(1 / 4)


def test_reviewer_matrix_skips_records_without_aligned_verdicts():
    rv = reviewer_matrix([rec(1, True, [True], None)])
    assert rv["correct_approval"] == 0 and rv["false_approval_rate"] is None


def test_paired_and_same_first_sql():
    a = [rec(1, True, [True], sqls=["SELECT 1;"]), rec(2, False, [False]), rec(4, True, [True]),
         rec(5, False, [False], sqls=["SELECT other"]), rec(9, True, [True])]
    p = paired(a, B)
    assert p["n"] == 4  # q9 is not in B
    assert p["both"] == [1] and p["only_a"] == [4] and p["only_b"] == [2] and p["neither"] == 1
    assert p["same_first_sql"] == 3  # q1 ("SELECT 1;" normalizes), q2, q4; not q5


def test_test_split_files_refused_without_final_run(tmp_path):
    path = tmp_path / "A_test_20260101.jsonl"
    path.write_text("")
    with pytest.raises(SystemExit, match="final-run"):
        main(["--a", str(path), "--b", str(path)])
