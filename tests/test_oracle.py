"""The day-grid oracle on hand-built members (no dbt involved)."""

from __future__ import annotations

from datetime import date

import pytest
from helpers import build_fixture

from refill_adherence import oracle

D = date.fromisoformat


@pytest.fixture(scope="module")
def tables():
    return build_fixture().tables()


@pytest.fixture(scope="module")
def results(tables):
    return oracle.member_class_results(tables, 2025)


def test_overlapping_refills_shift_forward(results):
    spans = [(s, e) for _, _, s, e in results[("S1", "statin")].fills]
    assert spans == [
        (D("2025-01-01"), D("2025-01-30")),
        (D("2025-01-31"), D("2025-03-01")),
        (D("2025-03-15"), D("2025-04-13")),
    ]
    assert results[("S1", "statin")].covered_days == 90


def test_different_ingredients_do_not_shift(results):
    r = results[("S2", "statin")]
    assert [(s, e) for _, _, s, e in r.fills] == [
        (D("2025-06-01"), D("2025-06-30")),
        (D("2025-06-21"), D("2025-07-20")),
    ]
    assert (r.covered_days, r.denominator_days) == (50, 214)


def test_reversed_claims_and_other_years_are_excluded(tables):
    paid = oracle.paid_fills(tables, 2025)
    assert len(paid[paid["member_id"] == "E1"]) == 1
    assert len(paid[paid["member_id"] == "E6"]) == 2


def test_inpatient_days_come_out_of_both_counts(results):
    assert (results[("P1", "ras")].covered_days, results[("P1", "ras")].denominator_days) == (
        360,
        360,
    )
    assert (
        results[("P3", "diabetes")].covered_days,
        results[("P3", "diabetes")].denominator_days,
    ) == (
        90,
        360,
    )


def test_naive_days_sum_the_supply(results):
    assert results[("S1", "statin")].naive_days == 90
    assert results[("P0", "ras")].naive_days == 450


def test_gap_results_use_only_fills_up_to_the_as_of_date(tables):
    gaps = oracle.gap_results(tables, 2025, D("2025-09-30"))
    g1 = gaps[("G1", "diabetes")]
    assert (g1.denominator_days, g1.uncovered_days, g1.days_on_hand) == (365, 60, 7)
    g2 = gaps[("G2", "diabetes")]
    assert (g2.uncovered_days, g2.days_on_hand) == (60, 57)
    assert gaps[("G5", "diabetes")].uncovered_days == 74
