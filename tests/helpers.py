"""Hand-built members whose answers are worked out by hand."""

from __future__ import annotations

from datetime import date

import pandas as pd

from refill_adherence import synth


class FixtureBuilder:
    """Builds the five tables for a handful of members whose answers are worked out by hand."""

    def __init__(self) -> None:
        self.members: list[dict] = []
        self.enrollment: list[dict] = []
        self.claims: list[dict] = []
        self.stays: list[dict] = []
        self._n = 0

    def member(self, member_id, *, contract="H1111", hospice=False, esrd=False, end=None):
        self.members.append(
            {
                "member_id": member_id,
                "contract_id": contract,
                "hospice_flag": hospice,
                "esrd_flag": esrd,
            }
        )
        self.enrollment.append(
            {
                "member_id": member_id,
                "start_date": date(2024, 1, 1),
                "end_date": end or date(2025, 12, 31),
            }
        )

    def fill(self, member_id, when: str, ingredient: str, days: int, alt_ndc: bool = False) -> str:
        self._n += 1
        claim_id = f"C{self._n:05d}"
        ndcs = next(d[2] for d in synth.DRUGS if d[0] == ingredient)
        self.claims.append(
            {
                "claim_id": claim_id,
                "member_id": member_id,
                "fill_date": date.fromisoformat(when),
                "ndc": ndcs[1 if alt_ndc else 0],
                "days_supply": days,
                "claim_status": "paid",
                "reversal_of_claim_id": None,
            }
        )
        return claim_id

    def reverse(self, claim_id: str) -> None:
        original = next(c for c in self.claims if c["claim_id"] == claim_id)
        self._n += 1
        self.claims.append(
            {
                **original,
                "claim_id": f"R{self._n:05d}",
                "claim_status": "reversal",
                "reversal_of_claim_id": claim_id,
            }
        )

    def stay(self, member_id, admit: str, discharge: str) -> None:
        self.stays.append(
            {
                "member_id": member_id,
                "admit_date": date.fromisoformat(admit),
                "discharge_date": date.fromisoformat(discharge),
            }
        )

    def tables(self) -> dict:
        reference = pd.DataFrame(
            [
                {"ndc": ndc, "ingredient": ing, "measure_class": cls}
                for ing, cls, ndcs in synth.DRUGS
                for ndc in ndcs
            ]
        )
        return {
            "members": pd.DataFrame(self.members),
            "enrollment": pd.DataFrame(self.enrollment),
            "pharmacy_claims": pd.DataFrame(self.claims),
            "inpatient_stays": pd.DataFrame(
                self.stays, columns=["member_id", "admit_date", "discharge_date"]
            ),
            "drug_reference": reference,
        }


def build_fixture() -> FixtureBuilder:
    b = FixtureBuilder()
    # Same ingredient, overlapping refills: 01-01, 01-20, 03-15, 30 days each.
    b.member("S1")
    for d in ("2025-01-01", "2025-01-20", "2025-03-15"):
        b.fill("S1", d, "atorvastatin", 30)
    # Two ingredients in one class overlap without shifting.
    b.member("S2")
    b.fill("S2", "2025-06-01", "atorvastatin", 30)
    b.fill("S2", "2025-06-21", "rosuvastatin", 30)
    # Supply past December 31 is discarded: a 90-day fill on 12-15 adds 17 days.
    b.member("S3")
    b.fill("S3", "2025-01-01", "atorvastatin", 30)
    b.fill("S3", "2025-12-15", "atorvastatin", 90)
    # Inpatient stay 04-10..04-14 on continuous coverage, in a gap, and the twin without a stay.
    for mid, stay in (("P0", None), ("P1", ("2025-04-10", "2025-04-14"))):
        b.member(mid)
        for d in ("2025-01-01", "2025-03-31", "2025-06-29", "2025-09-27", "2025-12-26"):
            b.fill(mid, d, "losartan", 90)
        if stay:
            b.stay(mid, *stay)
    for mid, stay in (("P2", None), ("P3", ("2025-02-10", "2025-02-14"))):
        b.member(mid)
        for d in ("2025-01-01", "2025-03-01", "2025-05-01"):
            b.fill(mid, d, "metformin", 30)
        if stay:
            b.stay(mid, *stay)
    # Eligibility. One paid fill plus one reversed fill; two fills on one date.
    b.member("E1")
    b.fill("E1", "2025-02-01", "lisinopril", 30)
    b.reverse(b.fill("E1", "2025-03-01", "lisinopril", 30))
    b.member("E2", hospice=True)
    b.member("E3", esrd=True)
    for mid in ("E2", "E3"):
        b.fill(mid, "2025-02-01", "valsartan", 30)
        b.fill(mid, "2025-03-05", "valsartan", 30)
    b.member("E4", end=date(2025, 8, 31))
    b.fill("E4", "2025-02-01", "valsartan", 30)
    b.fill("E4", "2025-03-05", "valsartan", 30)
    b.member("E5")
    b.fill("E5", "2025-02-01", "glipizide", 30)
    b.fill("E5", "2025-02-01", "glipizide", 30, alt_ndc=True)
    # Fills outside the measurement year never count.
    b.member("E6")
    b.fill("E6", "2024-12-20", "glipizide", 30)
    b.fill("E6", "2025-02-01", "glipizide", 30)
    b.fill("E6", "2025-03-05", "glipizide", 30)
    b.fill("E6", "2026-01-05", "glipizide", 30)
    # Exactly 80% and one day short of it, with denominator 365.
    b.member("B80")
    b.fill("B80", "2025-01-01", "simvastatin", 200)
    b.fill("B80", "2025-07-20", "simvastatin", 92)
    b.member("B79")
    b.fill("B79", "2025-01-01", "simvastatin", 200)
    b.fill("B79", "2025-07-20", "simvastatin", 91)
    # Gap days as of 2025-09-30: index 01-01, denominator 365, allowable 73.
    b.member("G1")  # 60 uncovered, 7 days on hand: at risk; the 10-15 fill is after the as-of
    for d, n in (("2025-01-01", 90), ("2025-05-31", 90), ("2025-08-29", 30), ("2025-09-28", 10)):
        b.fill("G1", d, "pioglitazone", n)
    b.fill("G1", "2025-10-15", "pioglitazone", 30)
    b.member("G2")  # 60 uncovered, 57 days on hand: on track
    for d in ("2025-01-01", "2025-05-31", "2025-08-29"):
        b.fill("G2", d, "pioglitazone", 90)
    b.member("G3")  # 93 uncovered: unrecoverable
    b.fill("G3", "2025-01-01", "pioglitazone", 90)
    b.fill("G3", "2025-07-01", "pioglitazone", 90)
    b.member("G4")  # 73 uncovered: remaining 0, at risk
    b.fill("G4", "2025-01-01", "pioglitazone", 100)
    b.fill("G4", "2025-04-11", "pioglitazone", 100)
    b.member("G5")  # 74 uncovered: remaining -1
    b.fill("G5", "2025-01-01", "pioglitazone", 100)
    b.fill("G5", "2025-04-11", "pioglitazone", 99)
    return b
