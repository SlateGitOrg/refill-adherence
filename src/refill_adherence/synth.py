"""Seeded generator for the five source tables, with planted patterns listed in ``truth.json``.

Everything is synthetic. Members, contracts, drugs and claims are fictional; the realistic
properties (30- and 90-day fills, early and late refills, contract-level adherence differences,
claim reversals, inpatient stays, hospice, ESRD and disenrollment) come from the parameters below.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from refill_adherence import oracle

CONTRACTS = ("H1111", "H2222", "H3333")
# Mean adherence propensity per contract: high, middle, low.
CONTRACT_PROPENSITY = {"H1111": 0.97, "H2222": 0.84, "H3333": 0.68}

# (ingredient, measure_class, ndcs)
DRUGS = (
    ("metformin", "diabetes", ("00093-1048-01", "00093-1049-10")),
    ("glipizide", "diabetes", ("00093-0834-01", "00093-0835-05")),
    ("pioglitazone", "diabetes", ("00093-2145-98", "00093-2146-98")),
    ("lisinopril", "ras", ("00093-1110-01", "00093-1111-05")),
    ("losartan", "ras", ("00093-7364-56", "00093-7365-56")),
    ("valsartan", "ras", ("00093-7347-56", "00093-7348-56")),
    ("atorvastatin", "statin", ("00093-5057-98", "00093-5058-98")),
    ("rosuvastatin", "statin", ("00093-7202-98", "00093-7203-98")),
    ("simvastatin", "statin", ("00093-7152-98", "00093-7153-98")),
)
CLASSES = ("diabetes", "ras", "statin")

N_CATCH_UP = 60
N_SWITCHERS = 40
N_REVERSED_SECOND = 15
N_EARLY_REFILLERS = 25


@dataclass(frozen=True)
class SynthConfig:
    seed: int = 2025
    n_members: int = 2500
    year: int = 2025


def _ingredients_of(measure_class: str) -> list[str]:
    return [d[0] for d in DRUGS if d[1] == measure_class]


def _ndcs_of(ingredient: str) -> tuple[str, ...]:
    return next(d[2] for d in DRUGS if d[0] == ingredient)


class _Claims:
    """Collects paid fills per member before claim ids are assigned."""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, member_id: str, fill_date: date, ingredient: str, days: int, rng) -> None:
        ndcs = _ndcs_of(ingredient)
        ndc = ndcs[int(rng.integers(len(ndcs)))]
        self.rows.append(
            {"member_id": member_id, "fill_date": fill_date, "ndc": ndc, "days_supply": days}
        )


def _random_class_history(rng, claims: _Claims, member_id, measure_class, propensity, year):
    """A refill history whose timing follows the member's adherence propensity."""
    ingredients = _ingredients_of(measure_class)
    ingredient = ingredients[int(rng.integers(len(ingredients)))]
    days = 90 if rng.random() < 0.65 else 30
    year_end = date(year, 12, 31)
    if rng.random() < 0.55:
        current = date(year, 1, 1) + timedelta(days=int(rng.integers(0, 45)))
    else:
        current = date(year, 1, 1) + timedelta(days=int(rng.integers(45, 290)))
    switch_at = int(rng.integers(2, 5)) if rng.random() < 0.06 else None
    n = 0
    while current <= year_end:
        claims.add(member_id, current, ingredient, days, rng)
        n += 1
        if rng.random() < (1.0 - propensity) * 0.12:
            break
        if switch_at is not None and n == switch_at:
            others = [i for i in ingredients if i != ingredient]
            ingredient = others[int(rng.integers(len(others)))]
        if rng.random() < propensity:
            delta = int(rng.integers(-5, 4))
        else:
            delta = 4 + int(rng.exponential(28.0))
        current = current + timedelta(days=max(1, days + delta))


def _catch_up(rng, claims: _Claims, member_id: str, year: int) -> None:
    """Q1-Q3 gaps, then 90-day fills in Oct-Dec: naive PDC >= 0.80, true PDC < 0.80."""
    first = date(year, 1, 1) + timedelta(days=int(rng.integers(0, 20)))
    dates = [first]
    for _ in range(int(rng.integers(3, 5))):
        dates.append(dates[-1] + timedelta(days=int(rng.integers(45, 70))))
    dates = [d for d in dates if d < date(year, 8, 1)]
    q4 = date(year, 10, 1) + timedelta(days=int(rng.integers(0, 8)))
    for _ in range(3):
        dates.append(q4)
        q4 = q4 + timedelta(days=int(rng.integers(24, 36)))
    for d in dates:
        days = 90 if d >= date(year, 10, 1) else 30
        claims.add(member_id, d, "atorvastatin", days, rng)


def _switcher(rng, claims: _Claims, member_id: str, year: int) -> None:
    """Atorvastatin then rosuvastatin, the first rosuvastatin fill 10-20 days early."""
    overlap = int(rng.integers(10, 21))
    current = date(year, 1, 1) + timedelta(days=int(rng.integers(0, 30)))
    for _ in range(int(rng.integers(3, 6))):
        claims.add(member_id, current, "atorvastatin", 30, rng)
        last = current
        current = current + timedelta(days=30)
    switch = last + timedelta(days=30 - overlap)
    while switch <= date(year, 12, 31):
        claims.add(member_id, switch, "rosuvastatin", 30, rng)
        switch = switch + timedelta(days=30)


def _early_refiller(rng, claims: _Claims, member_id: str, year: int, measure_class: str) -> None:
    """30-day fills every 23-25 days, so supply always stays ahead of the calendar."""
    ingredient = _ingredients_of(measure_class)[int(rng.integers(3))]
    current = date(year, 1, 1) + timedelta(days=int(rng.integers(0, 25)))
    while current <= date(year, 12, 31):
        claims.add(member_id, current, ingredient, 30, rng)
        current = current + timedelta(days=int(rng.integers(23, 26)))


def _reversed_second(rng, claims: _Claims, member_id: str, year: int) -> tuple[date, int]:
    """Two diabetes fills; the second is reversed later, leaving one paid fill."""
    first = date(year, 1, 1) + timedelta(days=int(rng.integers(10, 200)))
    ingredient = _ingredients_of("diabetes")[int(rng.integers(3))]
    claims.add(member_id, first, ingredient, 30, rng)
    second = first + timedelta(days=int(rng.integers(26, 34)))
    claims.add(member_id, second, ingredient, 30, rng)
    return second, len(claims.rows) - 1


def generate(config: SynthConfig | None = None) -> dict[str, pd.DataFrame | dict]:
    """Return the five tables as DataFrames plus the planted-pattern truth."""
    cfg = config or SynthConfig()
    rng = np.random.default_rng(cfg.seed)
    year = cfg.year
    year_start, year_end = date(year, 1, 1), date(year, 12, 31)
    n = cfg.n_members
    member_ids = [f"M{i:05d}" for i in range(1, n + 1)]

    contract = rng.choice(len(CONTRACTS), size=n, p=[0.36, 0.34, 0.30])
    order = [int(i) for i in rng.permutation(n)]
    n_planted = N_CATCH_UP + N_SWITCHERS + N_REVERSED_SECOND + N_EARLY_REFILLERS
    planted = order[:n_planted]
    cuts = np.cumsum([N_CATCH_UP, N_SWITCHERS, N_REVERSED_SECOND, N_EARLY_REFILLERS])
    groups = {
        "catch_up_members": planted[: cuts[0]],
        "statin_switchers": planted[cuts[0] : cuts[1]],
        "reversed_second_fill_members": planted[cuts[1] : cuts[2]],
        "early_refillers": planted[cuts[2] : cuts[3]],
    }
    planted_set = set(planted)
    random_members = [i for i in range(n) if i not in planted_set]

    hospice = set(rng.choice(random_members, size=round(0.02 * n), replace=False).tolist())
    esrd = set(rng.choice(random_members, size=round(0.01 * n), replace=False).tolist())
    disenroll = set(rng.choice(random_members, size=round(0.04 * n), replace=False).tolist())
    inpatient_members = set(
        rng.choice(random_members, size=round(0.05 * n), replace=False).tolist()
    )

    claims = _Claims()
    forced_reversals: list[int] = []
    for i in range(n):
        mid = member_ids[i]
        if i in planted_set:
            if i in groups["catch_up_members"]:
                _catch_up(rng, claims, mid, year)
            elif i in groups["statin_switchers"]:
                _switcher(rng, claims, mid, year)
            elif i in groups["reversed_second_fill_members"]:
                _, idx = _reversed_second(rng, claims, mid, year)
                forced_reversals.append(idx)
            else:
                _early_refiller(rng, claims, mid, year, CLASSES[int(rng.integers(3))])
            continue
        mean = CONTRACT_PROPENSITY[CONTRACTS[contract[i]]]
        base = float(np.clip(rng.normal(mean, 0.07), 0.2, 0.995))
        n_classes = int(rng.choice([1, 2, 3], p=[0.65, 0.28, 0.07]))
        for measure_class in rng.permutation(list(CLASSES))[:n_classes]:
            propensity = float(np.clip(base + rng.normal(0, 0.03), 0.2, 0.995))
            _random_class_history(rng, claims, mid, str(measure_class), propensity, year)

    # Enrollment and truncation of claims at disenrollment.
    enroll_end: dict[int, date] = {}
    for i in range(n):
        enroll_end[i] = year_end
    for i in sorted(disenroll):
        enroll_end[i] = date(year, 4, 1) + timedelta(days=int(rng.integers(0, 240)))
    claim_df = pd.DataFrame(claims.rows)
    claim_df["mi"] = claim_df["member_id"].str[1:].astype(int) - 1
    claim_df["_forced"] = False
    for idx in forced_reversals:
        claim_df.loc[idx, "_forced"] = True
    keep = claim_df.apply(lambda r: r["fill_date"] <= enroll_end[r["mi"]], axis=1)
    claim_df = claim_df[keep].reset_index(drop=True)
    claim_df = claim_df.sort_values(["member_id", "fill_date", "ndc"], kind="stable").reset_index(
        drop=True
    )
    claim_df["claim_id"] = [f"C{k:07d}" for k in range(1, len(claim_df) + 1)]
    claim_df["claim_status"] = "paid"
    claim_df["reversal_of_claim_id"] = None

    # Reversals: the planted second fills plus 3% of the other paid claims.
    forced = claim_df[claim_df["_forced"]]
    eligible_pool = claim_df[~claim_df["mi"].isin(planted_set)]
    n_random = round(0.03 * len(eligible_pool))
    picked = eligible_pool.iloc[rng.choice(len(eligible_pool), size=n_random, replace=False)]
    reversed_rows = pd.concat([forced, picked]).sort_values("claim_id")
    reversals = []
    for k, (_, row) in enumerate(reversed_rows.iterrows(), start=1):
        reversals.append(
            {
                "claim_id": f"R{k:07d}",
                "member_id": row["member_id"],
                "fill_date": row["fill_date"] + timedelta(days=int(rng.integers(0, 6))),
                "ndc": row["ndc"],
                "days_supply": row["days_supply"],
                "claim_status": "reversal",
                "reversal_of_claim_id": row["claim_id"],
                "mi": row["mi"],
            }
        )
    cols = [
        "claim_id",
        "member_id",
        "fill_date",
        "ndc",
        "days_supply",
        "claim_status",
        "reversal_of_claim_id",
    ]
    pharmacy_claims = pd.concat([claim_df, pd.DataFrame(reversals)], ignore_index=True)[cols]

    members = pd.DataFrame(
        {
            "member_id": member_ids,
            "contract_id": [CONTRACTS[c] for c in contract],
            "hospice_flag": [i in hospice for i in range(n)],
            "esrd_flag": [i in esrd for i in range(n)],
        }
    )
    enrollment = pd.DataFrame(
        {
            "member_id": member_ids,
            "start_date": [date(year - 1, 1, 1)] * n,
            "end_date": [enroll_end[i] for i in range(n)],
        }
    )
    stays = []
    for i in sorted(inpatient_members):
        cursor = year_start + timedelta(days=int(rng.integers(10, 150)))
        for _ in range(int(rng.integers(1, 3))):
            length = int(rng.integers(3, 13))
            admit = cursor
            discharge = admit + timedelta(days=length - 1)
            if discharge > year_end:
                break
            stays.append(
                {"member_id": member_ids[i], "admit_date": admit, "discharge_date": discharge}
            )
            cursor = discharge + timedelta(days=int(rng.integers(20, 120)))
    inpatient_stays = pd.DataFrame(stays, columns=["member_id", "admit_date", "discharge_date"])
    drug_reference = pd.DataFrame(
        [
            {"ndc": ndc, "ingredient": ing, "measure_class": cls}
            for ing, cls, ndcs in DRUGS
            for ndc in ndcs
        ]
    )

    tables = {
        "members": members,
        "enrollment": enrollment,
        "pharmacy_claims": pharmacy_claims,
        "inpatient_stays": inpatient_stays,
        "drug_reference": drug_reference,
    }
    truth = _truth(cfg, tables, groups, member_ids)
    return {**tables, "truth": truth}


def _truth(cfg: SynthConfig, tables, groups, member_ids) -> dict:
    """Planted members as ids, with the facts the analysis must recover."""
    truth: dict = {
        "seed": cfg.seed,
        "measurement_year": cfg.year,
        "n_members": cfg.n_members,
    }
    for name, idxs in groups.items():
        truth[name] = sorted(member_ids[i] for i in idxs)
    return truth


def verify_planted(tables: dict, truth: dict, year: int) -> list[str]:
    """Check the planted patterns with the day-grid oracle; returns a list of problems."""
    problems: list[str] = []
    result = oracle.member_class_results(tables, year)
    for mid in truth["catch_up_members"]:
        r = result[(mid, "statin")]
        if not (100 * r.naive_days >= 80 * r.denominator_days):
            problems.append(f"{mid}: naive PDC below 0.80")
        if not (100 * r.covered_days < 80 * r.denominator_days):
            problems.append(f"{mid}: true PDC not below 0.80")
    for mid in truth["early_refillers"]:
        rs = [r for (m, _), r in result.items() if m == mid]
        if len(rs) != 1 or rs[0].covered_days != rs[0].denominator_days:
            problems.append(f"{mid}: covered days differ from denominator")
    ingredient_of_ndc = dict(
        zip(tables["drug_reference"]["ndc"], tables["drug_reference"]["ingredient"], strict=True)
    )
    ingredient_of = {
        cid: ingredient_of_ndc[ndc]
        for cid, ndc in zip(
            tables["pharmacy_claims"]["claim_id"], tables["pharmacy_claims"]["ndc"], strict=True
        )
    }
    for mid in truth["statin_switchers"]:
        fills = result[(mid, "statin")].fills
        ator_end = max(f[3] for f in fills if ingredient_of[f[0]] == "atorvastatin")
        first_rosu = min(
            (f for f in fills if ingredient_of[f[0]] == "rosuvastatin"), key=lambda f: f[1]
        )
        if first_rosu[1] != first_rosu[2]:
            problems.append(f"{mid}: rosuvastatin fill was shifted")
        elif not 10 <= (ator_end - first_rosu[1]).days + 1 <= 20:
            problems.append(f"{mid}: atorvastatin and rosuvastatin do not overlap by 10-20 days")
    for mid in truth["reversed_second_fill_members"]:
        rs = [r for (m, _), r in result.items() if m == mid]
        if len(rs) != 1 or len(rs[0].fills) != 1:
            problems.append(f"{mid}: not left with exactly one paid fill")
    return problems


def write_dataset(out_dir: Path, config: SynthConfig | None = None) -> dict:
    """Write the five Parquet files and ``truth.json`` into ``out_dir``; returns the truth."""
    cfg = config or SynthConfig()
    data = generate(cfg)
    truth = data.pop("truth")
    problems = verify_planted(data, truth, cfg.year)
    if problems:
        raise RuntimeError("planted patterns not recovered: " + "; ".join(problems[:5]))
    out_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    for name, frame in data.items():
        con.register("frame", frame)
        con.execute(
            f"COPY (SELECT * FROM frame) TO '{out_dir / (name + '.parquet')}' (FORMAT PARQUET)"
        )
        con.unregister("frame")
    con.close()
    (out_dir / "truth.json").write_text(json.dumps(truth, indent=2, sort_keys=True) + "\n")
    return truth
