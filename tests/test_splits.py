"""Tests for the split allocation (T1.4). Synthetic data only: no real questions are read."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
from make_splits import allocate  # noqa: E402


def test_totals_add_up():
    sizes = {("a", "x"): 33, ("b", "x"): 47, ("c", "x"): 43, ("a", "y"): 3}
    assert sum(allocate(sizes, 30).values()) == 30


def test_proportional_when_exact():
    sizes = {("a", "x"): 10, ("b", "x"): 30}
    assert allocate(sizes, 20) == {("a", "x"): 5, ("b", "x"): 15}


def test_largest_remainder_gets_extra_slot():
    # Fair shares: 1.5, 1.5, 0.75, 0.25 -> floors 1, 1, 0, 0 (sum 2), so 2 slots left over.
    # Largest remainder (0.75, "c") gets one; "a" and "b" tie at 0.5 and "a" wins by key.
    sizes = {("a", "x"): 6, ("b", "x"): 6, ("c", "x"): 3, ("d", "x"): 1}
    assert allocate(sizes, 4) == {("a", "x"): 2, ("b", "x"): 1, ("c", "x"): 1, ("d", "x"): 0}


def test_ties_broken_by_key_deterministically():
    sizes = {("b", "x"): 1, ("a", "x"): 1, ("c", "x"): 1}
    result = allocate(sizes, 1)
    assert result == {("a", "x"): 1, ("b", "x"): 0, ("c", "x"): 0}
    assert allocate(sizes, 1) == result


def test_size_one_strata_never_over_allocated():
    sizes = {("a", "s"): 1, ("a", "c"): 33, ("b", "s"): 1}
    result = allocate(sizes, 7)
    assert all(result[k] <= n for k, n in sizes.items())


def test_zero_and_full_totals():
    sizes = {("a", "x"): 4, ("b", "x"): 2}
    assert allocate(sizes, 0) == {("a", "x"): 0, ("b", "x"): 0}
    assert allocate(sizes, 6) == sizes


def test_rejects_total_larger_than_population():
    with pytest.raises(ValueError):
        allocate({("a", "x"): 2}, 3)
