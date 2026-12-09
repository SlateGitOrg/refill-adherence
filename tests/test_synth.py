"""The generator: determinism, documented properties and planted patterns."""

from __future__ import annotations

import json
from datetime import date

import pytest

from refill_adherence import synth


@pytest.fixture(scope="module")
def data():
    return synth.generate()


def test_generation_is_deterministic_for_a_seed():
    a = synth.generate(synth.SynthConfig(n_members=500))
    b = synth.generate(synth.SynthConfig(n_members=500))
    for name in ("members", "enrollment", "pharmacy_claims", "inpatient_stays"):
        assert a[name].equals(b[name]), name
    assert a["truth"] == b["truth"]
    c = synth.generate(synth.SynthConfig(seed=7, n_members=500))
    assert not a["pharmacy_claims"].equals(c["pharmacy_claims"])


def test_table_sizes_match_the_documented_scale(data):
    assert len(data["members"]) == 2500
    assert data["members"]["contract_id"].nunique() == 3
    claims = data["pharmacy_claims"]
    assert 17000 <= len(claims) <= 19000
    assert len(data["drug_reference"]) == 18
    assert set(claims["days_supply"]) == {30, 90}


def test_claim_ids_are_unique_and_ndcs_are_known(data):
    claims = data["pharmacy_claims"]
    assert claims["claim_id"].is_unique
    assert set(claims["ndc"]) <= set(data["drug_reference"]["ndc"])


def test_about_three_percent_of_paid_claims_are_reversed(data):
    claims = data["pharmacy_claims"]
    paid = claims[claims["claim_status"] == "paid"]
    reversals = claims[claims["claim_status"] == "reversal"]
    assert 0.025 <= len(reversals) / len(paid) <= 0.035
    targets = reversals["reversal_of_claim_id"]
    assert targets.is_unique
    assert set(targets) <= set(paid["claim_id"])
    joined = reversals.merge(paid, left_on="reversal_of_claim_id", right_on="claim_id")
    assert (joined["member_id_x"] == joined["member_id_y"]).all()


def test_flags_and_disenrollment_rates(data):
    members, enrollment = data["members"], data["enrollment"]
    assert members["hospice_flag"].sum() == 50
    assert members["esrd_flag"].sum() == 25
    assert (enrollment["end_date"] < date(2025, 12, 31)).sum() == 100


def test_inpatient_stays_are_three_to_twelve_days(data):
    stays = data["inpatient_stays"]
    lengths = [(r.discharge_date - r.admit_date).days + 1 for r in stays.itertuples()]
    assert min(lengths) >= 3 and max(lengths) <= 12
    assert 110 <= stays["member_id"].nunique() <= 125


def test_no_claims_after_disenrollment(data):
    claims = data["pharmacy_claims"].merge(data["enrollment"], on="member_id")
    paid = claims[claims["claim_status"] == "paid"]
    assert (paid["fill_date"] <= paid["end_date"]).all()


def test_planted_groups_have_the_documented_sizes_and_are_disjoint(data):
    truth = data["truth"]
    groups = [
        truth[k]
        for k in (
            "catch_up_members",
            "statin_switchers",
            "reversed_second_fill_members",
            "early_refillers",
        )
    ]
    assert [len(g) for g in groups] == [60, 40, 15, 25]
    assert len(set().union(*map(set, groups))) == 140


def test_planted_members_carry_no_other_exclusions(data):
    truth = data["truth"]
    planted = {m for k, v in truth.items() if isinstance(v, list) for m in v}
    members = data["members"]
    flagged = members[members["hospice_flag"] | members["esrd_flag"]]["member_id"]
    assert not planted & set(flagged)
    assert not planted & set(data["inpatient_stays"]["member_id"])


def test_planted_patterns_are_recovered_by_the_oracle(data):
    tables = {k: v for k, v in data.items() if k != "truth"}
    assert synth.verify_planted(tables, data["truth"], 2025) == []


def test_write_dataset_writes_parquet_and_truth(tmp_path):
    truth = synth.write_dataset(tmp_path, synth.SynthConfig(n_members=500))
    for name in ("members", "enrollment", "pharmacy_claims", "inpatient_stays", "drug_reference"):
        assert (tmp_path / f"{name}.parquet").stat().st_size > 0
    on_disk = json.loads((tmp_path / "truth.json").read_text())
    assert on_disk == truth
    assert len(on_disk["catch_up_members"]) == 60


@pytest.mark.parametrize(("seed", "members"), [(1, 400), (7, 650), (99, 900)])
def test_generator_recovers_every_planted_group_for_other_seeds_and_sizes(seed, members):
    data = synth.generate(synth.SynthConfig(seed=seed, n_members=members))
    assert synth.verify_planted(data, data["truth"], 2025) == []
