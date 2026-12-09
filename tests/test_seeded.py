"""The seeded dataset: oracle agreement, planted patterns, and contract-level results."""

from __future__ import annotations

from datetime import date

from refill_adherence import oracle

YEAR = 2025


def test_dbt_build_passes_every_test_offline(seeded):
    assert seeded.build.success, seeded.build.failures()
    assert seeded.build.failures() == []
    assert seeded.build.count("model", "success") == 14
    assert seeded.build.count("test", "pass") == 76


def test_closed_form_and_recursive_cte_agree_on_every_fill(seeded):
    total = seeded.rows("select count(*) from int_fills_shifted")[0][0]
    assert total > 15000
    assert seeded.rows("select count(*) from int_fills_shifted_recursive")[0][0] == total
    mismatches = seeded.rows(
        "select count(*) from int_fills_shifted a join int_fills_shifted_recursive b using"
        " (claim_id) where a.shifted_start <> b.shifted_start or a.shifted_end <> b.shifted_end"
    )[0][0]
    assert mismatches == 0


def test_closed_form_equals_the_day_grid_oracle_on_every_shifted_end(seeded):
    results = oracle.member_class_results(seeded.tables, YEAR)
    expected = {claim: (start, end) for r in results.values() for claim, _, start, end in r.fills}
    rows = seeded.rows("select claim_id, shifted_start, shifted_end from int_fills_shifted")
    assert len(rows) == len(expected)
    assert sum(1 for c, s, e in rows if expected[c] != (s, e)) == 0


def test_covered_and_denominator_days_equal_the_oracle_for_every_member_class(seeded):
    results = oracle.member_class_results(seeded.tables, YEAR)
    rows = seeded.rows(
        "select member_id, measure_class, index_date, covered_days, denominator_days"
        " from fct_member_pdc"
    )
    assert len(rows) == len(results) > 3000
    bad = [
        (m, k)
        for m, k, index, covered, denominator in rows
        if (
            results[(m, k)].index_date,
            results[(m, k)].covered_days,
            results[(m, k)].denominator_days,
        )
        != (index, covered, denominator)
    ]
    assert bad == []


def test_gap_mart_equals_the_oracle_for_every_member_class(seeded):
    results = oracle.gap_results(seeded.tables, YEAR, date(2025, 9, 30))
    rows = seeded.rows(
        "select member_id, measure_class, denominator_days, uncovered_days, days_on_hand"
        " from mart_gap_days"
    )
    assert len(rows) > 2500
    bad = [
        m
        for m, k, d, u, h in rows
        if (
            results[(m, k)].denominator_days,
            results[(m, k)].uncovered_days,
            results[(m, k)].days_on_hand,
        )
        != (d, u, h)
    ]
    assert bad == []


def test_naive_pdc_is_never_below_true_pdc(seeded):
    assert seeded.rows("select count(*) from fct_member_pdc where naive_days < covered_days") == [
        (0,)
    ]
    rows = seeded.rows(
        "select contract_id, measure_class, rate, naive_rate from mart_measure_rates"
    )
    assert len(rows) == 9
    assert all(naive >= rate for _, _, rate, naive in rows)


def test_all_60_catch_up_members_are_misclassified_by_the_naive_rule(seeded):
    ids = seeded.truth["catch_up_members"]
    assert len(ids) == 60
    rows = seeded.rows(
        "select member_id, naive_pdc, pdc, eligible from fct_member_pdc"
        " where naive_adherent and not adherent and measure_class = 'statin'"
    )
    flagged = {r[0] for r in rows}
    assert set(ids) <= flagged
    by_id = {r[0]: r for r in rows}
    for mid in ids:
        _, naive, true, eligible = by_id[mid]
        assert eligible and naive >= 0.80 and true < 0.80


def test_misclassified_counts_equal_the_member_level_list(seeded):
    total = seeded.rows("select sum(misclassified) from mart_measure_rates")[0][0]
    listed = seeded.rows(
        "select count(*) from fct_member_pdc where naive_adherent and not adherent"
    )[0][0]
    assert total == listed > 60


def test_statin_switchers_overlap_without_being_shifted(seeded):
    for mid in seeded.truth["statin_switchers"]:
        ator_end = seeded.rows(
            "select max(shifted_end) from int_fills_shifted"
            " where member_id = ? and ingredient = 'atorvastatin'",
            mid,
        )[0][0]
        first_rosu = seeded.rows(
            "select fill_date, shifted_start from int_fills_shifted"
            " where member_id = ? and ingredient = 'rosuvastatin' order by fill_date limit 1",
            mid,
        )[0]
        assert first_rosu[0] == first_rosu[1]  # not shifted
        assert 10 <= (ator_end - first_rosu[0]).days + 1 <= 20


def test_treating_a_switch_as_one_drug_pushes_supply_out_by_the_overlap(seeded):
    merged = dict(seeded.tables)
    ref = merged["drug_reference"].copy()
    ref["ingredient"] = ref["ingredient"].where(ref["measure_class"] != "statin", "statin")
    merged["drug_reference"] = ref
    one_drug = oracle.member_class_results(merged, YEAR)
    true = oracle.member_class_results(seeded.tables, YEAR)
    for mid in seeded.truth["statin_switchers"]:
        wrong, right = one_drug[(mid, "statin")], true[(mid, "statin")]
        assert wrong.covered_days <= right.covered_days
        push = max(f[3] for f in wrong.fills) - max(f[3] for f in right.fills)
        assert 10 <= push.days <= 20


def test_reversed_second_fill_members_are_left_with_one_paid_fill(seeded):
    ids = seeded.truth["reversed_second_fill_members"]
    assert len(ids) == 15
    for mid in ids:
        assert seeded.rows("select count(*) from int_paid_fills where member_id = ?", mid) == [(1,)]
        row = seeded.rows(
            "select eligible, exclusion_reason from fct_member_pdc where member_id = ?", mid
        )
        assert row == [(False, "fewer_than_two_fills")]


def test_early_refillers_cover_their_whole_denominator(seeded):
    ids = seeded.truth["early_refillers"]
    assert len(ids) == 25
    for mid in ids:
        rows = seeded.rows(
            "select covered_days, denominator_days, adherent, naive_pdc from fct_member_pdc"
            " where member_id = ?",
            mid,
        )
        assert len(rows) == 1
        covered, denominator, adherent, naive = rows[0]
        assert covered == denominator and adherent
        assert naive > 1.0  # early refills counted twice by the naive sum


def test_contract_rates_are_ordered_and_at_least_six_points_apart(seeded):
    rates = {
        (c, k): r
        for c, k, r in seeded.rows(
            "select contract_id, measure_class, rate from mart_measure_rates"
        )
    }
    for klass in ("diabetes", "ras", "statin"):
        high, mid, low = (rates[(c, klass)] for c in ("H1111", "H2222", "H3333"))
        assert high - mid >= 0.06, klass
        assert mid - low >= 0.06, klass


def test_rate_is_adherent_over_eligible(seeded):
    for eligible, adherent, rate in seeded.rows(
        "select eligible, adherent, rate from mart_measure_rates"
    ):
        assert rate == round(adherent / eligible, 4)


def test_exclusions_are_applied_with_reasons(seeded):
    reasons = dict(
        seeded.rows(
            "select exclusion_reason, count(distinct member_id) from fct_member_pdc"
            " where exclusion_reason is not null group by 1"
        )
    )
    assert set(reasons) == {"hospice", "esrd", "disenrolled", "fewer_than_two_fills"}
    flagged = seeded.rows(
        "select count(*) from fct_member_pdc f join stg_members m using (member_id)"
        " where m.hospice_flag and f.eligible"
    )
    assert flagged == [(0,)]


def test_gap_mart_statuses_follow_the_rule(seeded):
    bad = seeded.rows(
        "select count(*) from mart_gap_days where status <> case"
        " when remaining_gap_days < 0 then 'unrecoverable'"
        " when remaining_gap_days <= 14 and days_on_hand <= 7 then 'at_risk'"
        " else 'on_track' end"
    )
    assert bad == [(0,)]
    statuses = {r[0] for r in seeded.rows("select distinct status from mart_gap_days")}
    assert statuses == {"unrecoverable", "at_risk", "on_track"}


def test_class_coverage_is_one_row_per_member_class_and_islands_stay_below_fills(seeded):
    classes = seeded.rows(
        "select count(*) from (select distinct member_id, measure_class from int_paid_fills)"
    )[0][0]
    assert seeded.rows("select count(*) from int_class_coverage")[0][0] == classes
    assert seeded.rows("select count(*) from fct_member_pdc")[0][0] == classes
    islands = seeded.rows("select count(*) from int_coverage_islands")[0][0]
    fills = seeded.rows("select count(*) from int_paid_fills")[0][0]
    # A row per covered day would be about 30 times the fill count; islands merge fills.
    assert classes <= islands <= fills
