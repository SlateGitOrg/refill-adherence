"""Hand-computed members run through the real dbt project."""

from __future__ import annotations

from datetime import date

import pytest

from refill_adherence import oracle

D = date.fromisoformat


def fct(fx, member_id: str, measure_class: str):
    rows = fx.rows(
        "select index_date, eligible, exclusion_reason, denominator_days, covered_days, pdc,"
        " adherent, naive_days from fct_member_pdc where member_id = ? and measure_class = ?",
        member_id,
        measure_class,
    )
    assert len(rows) == 1, (member_id, measure_class)
    keys = "index eligible reason denominator covered pdc adherent naive_days".split()
    return dict(zip(keys, rows[0], strict=True))


def test_dbt_build_passes_every_model_and_test(fx):
    assert fx.build.success, fx.build.failures()
    assert fx.build.count("model", "success") == 14
    assert fx.build.count("test", "pass") == 76
    assert fx.build.failures() == []


def test_same_ingredient_fills_shift_end_to_end(fx):
    rows = fx.rows(
        "select fill_date, shifted_start, shifted_end from int_fills_shifted"
        " where member_id = 'S1' order by fill_date"
    )
    assert rows == [
        (D("2025-01-01"), D("2025-01-01"), D("2025-01-30")),
        (D("2025-01-20"), D("2025-01-31"), D("2025-03-01")),
        (D("2025-03-15"), D("2025-03-15"), D("2025-04-13")),
    ]


def test_same_ingredient_member_is_not_adherent(fx):
    r = fct(fx, "S1", "statin")
    assert (r["covered"], r["denominator"]) == (90, 365)
    assert round(r["pdc"], 4) == 0.2466
    assert r["eligible"] and not r["adherent"]


def test_recursive_cte_gives_the_same_shift_for_the_fixture(fx):
    assert fx.rows("select count(*) from int_fills_shifted") == fx.rows(
        "select count(*) from int_fills_shifted_recursive"
    )
    assert (
        fx.rows(
            "select count(*) from int_fills_shifted a join int_fills_shifted_recursive b"
            " using (claim_id) where a.shifted_start <> b.shifted_start"
            " or a.shifted_end <> b.shifted_end"
        )[0][0]
        == 0
    )


def test_two_ingredients_in_one_class_are_not_shifted(fx):
    rows = fx.rows(
        "select ingredient, shifted_start, shifted_end from int_fills_shifted"
        " where member_id = 'S2' order by ingredient"
    )
    assert rows == [
        ("atorvastatin", D("2025-06-01"), D("2025-06-30")),
        ("rosuvastatin", D("2025-06-21"), D("2025-07-20")),
    ]
    islands = fx.rows(
        "select island_start, island_end from int_coverage_islands where member_id = 'S2'"
    )
    assert islands == [(D("2025-06-01"), D("2025-07-20"))]
    r = fct(fx, "S2", "statin")
    assert (r["covered"], r["denominator"]) == (50, 214)


def test_supply_past_december_31_is_discarded(fx):
    islands = fx.rows(
        "select island_start, island_end from int_coverage_islands where member_id = 'S3'"
        " order by island_start"
    )
    assert islands[-1] == (D("2025-12-15"), D("2025-12-31"))
    assert (islands[-1][1] - islands[-1][0]).days + 1 == 17
    assert fct(fx, "S3", "statin")["covered"] == 30 + 17
    # The shifted fill itself still ends in 2026; only the covered interval is clipped.
    end = fx.rows("select max(shifted_end) from int_fills_shifted where member_id = 'S3'")
    assert end == [(D("2026-03-14"),)]


def test_inpatient_stay_inside_coverage_removes_days_from_both(fx):
    base, with_stay = fct(fx, "P0", "ras"), fct(fx, "P1", "ras")
    assert (base["denominator"], base["covered"]) == (365, 365)
    assert (with_stay["denominator"], with_stay["covered"]) == (360, 360)
    assert with_stay["adherent"] and with_stay["pdc"] == 1.0


def test_inpatient_stay_inside_a_gap_only_shrinks_the_denominator(fx):
    base, with_stay = fct(fx, "P2", "diabetes"), fct(fx, "P3", "diabetes")
    assert (base["denominator"], base["covered"]) == (365, 90)
    assert (with_stay["denominator"], with_stay["covered"]) == (360, 90)


def test_inpatient_intervals_are_merged_and_clipped(fx):
    rows = fx.rows("select * from int_inpatient_days order by member_id")
    assert rows == [
        ("P1", D("2025-04-10"), D("2025-04-14")),
        ("P3", D("2025-02-10"), D("2025-02-14")),
    ]


@pytest.mark.parametrize(
    ("member", "klass", "reason"),
    [
        ("E1", "ras", "fewer_than_two_fills"),
        ("E2", "ras", "hospice"),
        ("E3", "ras", "esrd"),
        ("E4", "ras", "disenrolled"),
        ("E5", "diabetes", "fewer_than_two_fills"),
    ],
)
def test_ineligible_members_carry_their_reason(fx, member, klass, reason):
    r = fct(fx, member, klass)
    assert r["eligible"] is False
    assert r["reason"] == reason
    assert r["adherent"] is False


def test_reversed_fill_and_its_reversal_row_are_netted_out(fx):
    claims = fx.rows("select claim_id from int_paid_fills where member_id = 'E1'")
    assert len(claims) == 1
    assert fx.rows("select count(*) from int_paid_fills where claim_id like 'R%'") == [(0,)]


def test_two_fills_on_one_date_are_one_distinct_date(fx):
    assert fx.rows(
        "select n_fill_dates, covered_days from int_class_coverage where member_id = 'E5'"
    ) == [(1, 60)]


def test_fills_outside_the_year_are_dropped(fx):
    dates = fx.rows("select fill_date from int_paid_fills where member_id = 'E6' order by 1")
    assert dates == [(D("2025-02-01"),), (D("2025-03-05"),)]


def test_adherence_is_decided_in_integers_at_the_boundary(fx):
    on, under = fct(fx, "B80", "statin"), fct(fx, "B79", "statin")
    assert (on["covered"], on["denominator"]) == (292, 365)
    assert on["adherent"] is True
    assert (under["covered"], under["denominator"]) == (291, 365)
    assert under["adherent"] is False


def gap(fx, member_id):
    keys = (
        "index_date denominator_days uncovered_days days_on_hand allowable_gap_days"
        " remaining_gap_days status"
    )
    rows = fx.rows(
        f"select {keys.replace(' ', ', ')} from mart_gap_days where member_id = ?", member_id
    )
    assert len(rows) == 1
    return dict(zip(keys.split(), rows[0], strict=True))


def test_gap_days_at_risk_when_days_on_hand_are_low(fx):
    g = gap(fx, "G1")
    assert g["index_date"] == D("2025-01-01")
    assert (g["denominator_days"], g["allowable_gap_days"]) == (365, 73)
    assert (g["uncovered_days"], g["remaining_gap_days"]) == (60, 13)
    assert (g["days_on_hand"], g["status"]) == (7, "at_risk")


def test_gap_days_on_track_when_days_on_hand_are_high(fx):
    g = gap(fx, "G2")
    assert (g["uncovered_days"], g["remaining_gap_days"]) == (60, 13)
    assert (g["days_on_hand"], g["status"]) == (57, "on_track")


def test_gap_days_boundary_between_at_risk_and_unrecoverable(fx):
    assert gap(fx, "G3")["remaining_gap_days"] == -20
    assert gap(fx, "G3")["status"] == "unrecoverable"
    assert (gap(fx, "G4")["remaining_gap_days"], gap(fx, "G4")["status"]) == (0, "at_risk")
    assert (gap(fx, "G5")["remaining_gap_days"], gap(fx, "G5")["status"]) == (
        -1,
        "unrecoverable",
    )


def test_gap_mart_ignores_fills_after_the_as_of_date(fx):
    # G1's 2025-10-15 fill is paid, but dated after the as-of date.
    assert fx.rows("select count(*) from int_paid_fills where member_id = 'G1'") == [(5,)]
    g = gap(fx, "G1")
    assert g["days_on_hand"] == 7  # not 7 + the 30-day October fill


def test_gap_mart_leaves_out_hospice_esrd_and_disenrolled_members(fx):
    ids = {r[0] for r in fx.rows("select member_id from mart_gap_days")}
    assert not ids & {"E2", "E3", "E4"}
    assert {"G1", "G2", "S1"} <= ids


def test_gap_mart_is_ordered_by_remaining_then_member(fx):
    rows = fx.rows(
        "select remaining_gap_days, member_id from mart_gap_days"
        " order by remaining_gap_days, member_id, measure_class"
    )
    assert rows == sorted(rows)


def test_oracle_matches_every_fixture_member_class(fx):
    results = oracle.member_class_results(fx.tables, 2025)
    rows = fx.rows(
        "select member_id, measure_class, covered_days, denominator_days from fct_member_pdc"
    )
    assert len(rows) == len(results) >= 20
    for member, klass, covered, denominator in rows:
        r = results[(member, klass)]
        assert (r.covered_days, r.denominator_days) == (covered, denominator), (member, klass)


def test_oracle_matches_fixture_gap_figures(fx):
    results = oracle.gap_results(fx.tables, 2025, D("2025-09-30"))
    rows = fx.rows(
        "select member_id, measure_class, denominator_days, uncovered_days, days_on_hand"
        " from mart_gap_days"
    )
    assert len(rows) > 10
    for member, klass, denominator, uncovered, on_hand in rows:
        g = results[(member, klass)]
        assert (g.denominator_days, g.uncovered_days, g.days_on_hand) == (
            denominator,
            uncovered,
            on_hand,
        ), member
