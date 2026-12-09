"""Independent day-grid oracle for the adherence measure.

It shares no code with the SQL. For each member it walks the paid fills in order, keeps a set of
covered dates per measure class and a "next free day" per ingredient, and counts days directly.
The dbt models must reproduce its shifted end dates and its covered and denominator day counts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd


@dataclass
class ClassResult:
    """Oracle figures for one member and measure class."""

    member_id: str
    measure_class: str
    index_date: date
    covered_days: int
    denominator_days: int
    naive_days: int
    n_fill_dates: int
    fills: list[tuple[str, date, date, date]] = field(
        default_factory=list
    )  # claim, fill, start, end


@dataclass
class GapResult:
    """Oracle figures for the as-of outreach measure."""

    member_id: str
    measure_class: str
    index_date: date
    denominator_days: int
    uncovered_days: int
    days_on_hand: int


def paid_fills(tables: dict, year: int) -> pd.DataFrame:
    """Paid fills in the year, minus reversal rows and the claims they reverse."""
    claims = tables["pharmacy_claims"]
    reversed_ids = set(
        claims.loc[claims["claim_status"] == "reversal", "reversal_of_claim_id"].dropna()
    )
    paid = claims[(claims["claim_status"] == "paid") & ~claims["claim_id"].isin(reversed_ids)]
    paid = paid.merge(tables["drug_reference"], on="ndc", how="inner")
    paid = paid[
        (pd.to_datetime(paid["fill_date"]) >= pd.Timestamp(year, 1, 1))
        & (pd.to_datetime(paid["fill_date"]) <= pd.Timestamp(year, 12, 31))
    ]
    return paid.sort_values(["member_id", "fill_date", "claim_id"], kind="stable")


def _inpatient_days(tables: dict) -> dict[str, set[date]]:
    days: dict[str, set[date]] = {}
    for row in tables["inpatient_stays"].itertuples(index=False):
        admit, discharge = _d(row.admit_date), _d(row.discharge_date)
        bucket = days.setdefault(row.member_id, set())
        for k in range((discharge - admit).days + 1):
            bucket.add(admit + timedelta(days=k))
    return days


def _d(value) -> date:
    return value.date() if hasattr(value, "date") else value


def _cover(fills: list[tuple[str, str, date, int]]):
    """Walk fills in order; returns shifted spans and the covered-date set per class."""
    next_free: dict[str, date] = {}
    covered: dict[str, set[date]] = {}
    spans: dict[str, list[tuple[str, date, date, date]]] = {}
    for claim_id, ingredient, fill_date, supply, cls in fills:
        start = max(fill_date, next_free.get(ingredient, fill_date))
        grid = covered.setdefault(cls, set())
        for k in range(supply):
            grid.add(start + timedelta(days=k))
        next_free[ingredient] = start + timedelta(days=supply)
        spans.setdefault(cls, []).append(
            (claim_id, fill_date, start, start + timedelta(days=supply - 1))
        )
    return covered, spans


def _fills_by_member(paid: pd.DataFrame):
    grouped: dict[str, list] = {}
    for row in paid.itertuples(index=False):
        grouped.setdefault(row.member_id, []).append(
            (
                row.claim_id,
                row.ingredient,
                _d(row.fill_date),
                int(row.days_supply),
                row.measure_class,
            )
        )
    return grouped


def member_class_results(tables: dict, year: int) -> dict[tuple[str, str], ClassResult]:
    """Covered and denominator days for every member and measure class."""
    year_end = date(year, 12, 31)
    stays = _inpatient_days(tables)
    results: dict[tuple[str, str], ClassResult] = {}
    for member_id, fills in _fills_by_member(paid_fills(tables, year)).items():
        covered, spans = _cover(fills)
        ip = stays.get(member_id, set())
        for cls, grid in covered.items():
            class_fills = [f for f in fills if f[4] == cls]
            index = min(f[2] for f in class_fills)
            window = [index + timedelta(days=k) for k in range((year_end - index).days + 1)]
            usable = [d for d in window if d not in ip]
            results[(member_id, cls)] = ClassResult(
                member_id=member_id,
                measure_class=cls,
                index_date=index,
                covered_days=sum(1 for d in usable if d in grid),
                denominator_days=len(usable),
                naive_days=sum(f[3] for f in class_fills),
                n_fill_dates=len({f[2] for f in class_fills}),
                fills=spans[cls],
            )
    return results


def gap_results(tables: dict, year: int, as_of: date) -> dict[tuple[str, str], GapResult]:
    """As-of figures built only from fills dated on or before ``as_of``."""
    year_end = date(year, 12, 31)
    stays = _inpatient_days(tables)
    paid = paid_fills(tables, year)
    paid = paid[pd.to_datetime(paid["fill_date"]) <= pd.Timestamp(as_of)]
    out: dict[tuple[str, str], GapResult] = {}
    for member_id, fills in _fills_by_member(paid).items():
        covered, _ = _cover(fills)
        ip = stays.get(member_id, set())
        for cls, grid in covered.items():
            index = min(f[2] for f in fills if f[4] == cls)
            observed = [index + timedelta(days=k) for k in range((as_of - index).days + 1)]
            observed_usable = [d for d in observed if d not in ip]
            ip_observed = len(observed) - len(observed_usable)
            denominator = (year_end - index).days + 1 - ip_observed
            covered_now = sum(1 for d in observed_usable if d in grid)
            on_hand = sum(1 for d in grid if as_of < d <= year_end)
            out[(member_id, cls)] = GapResult(
                member_id=member_id,
                measure_class=cls,
                index_date=index,
                denominator_days=denominator,
                uncovered_days=len(observed_usable) - covered_now,
                days_on_hand=on_hand,
            )
    return out
