"""Command line interface: generate data, build the warehouse, read rates and outreach lists."""

from __future__ import annotations

from contextlib import closing
from datetime import date
from pathlib import Path

import duckdb
import typer

from refill_adherence import runner, synth

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    help="Part D adherence (PDC) in dbt-duckdb.",
)

DataOpt = typer.Option(Path("data"), "--data", help="Directory holding the Parquet files.")
WorkOpt = typer.Option(Path("work"), "--work", help="Work directory for dbt and DuckDB.")
YearOpt = typer.Option(runner.DEFAULT_YEAR, "--year", help="Measurement year.")


def _table(headers: list[str], rows: list[list], align: str | None = None) -> str:
    """Fixed-width text table; ``align`` has one of l/r per column (default: text left)."""
    cells = [[str(c) for c in row] for row in rows]
    align = align or "l" * len(headers)
    widths = [
        max(len(h), *(len(r[i]) for r in cells)) if cells else len(h) for i, h in enumerate(headers)
    ]

    def fmt(row: list[str]) -> str:
        parts = [
            c.rjust(w) if a == "r" else c.ljust(w)
            for c, w, a in zip(row, widths, align, strict=True)
        ]
        return "  ".join(parts).rstrip()

    return "\n".join([fmt(headers), "  ".join("-" * w for w in widths)] + [fmt(r) for r in cells])


def _connect(work: Path) -> duckdb.DuckDBPyConnection:
    path = runner.db_path(work)
    if not path.exists():
        typer.echo(f"No warehouse at {path}. Run `refill-adherence build` first.", err=True)
        raise typer.Exit(1)
    return duckdb.connect(str(path))


def _pct(value) -> str:
    return "-" if value is None else f"{100 * value:.1f}%"


def _parse_as_of(text: str, year: int) -> str:
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        raise typer.BadParameter(f"{text!r} is not a date (use YYYY-MM-DD)") from None
    if parsed.year != year:
        raise typer.BadParameter(f"{text} is outside the measurement year {year}")
    if parsed == date(year, 12, 31):
        raise typer.BadParameter("as-of must be before December 31")
    return parsed.isoformat()


@app.command()
def generate(
    out: Path = typer.Option(Path("data"), "--out", help="Output directory."),
    seed: int = typer.Option(2025, help="Random seed."),
    members: int = typer.Option(2500, help="Number of members."),
    year: int = YearOpt,
) -> None:
    """Write the five Parquet source tables and truth.json."""
    if members < 400:
        raise typer.BadParameter("at least 400 members are needed for the planted patterns")
    truth = synth.write_dataset(out, synth.SynthConfig(seed=seed, n_members=members, year=year))
    typer.echo(f"Wrote {members} members to {out}")
    for key in sorted(truth):
        if isinstance(truth[key], list):
            typer.echo(f"  planted {key}: {len(truth[key])}")


@app.command()
def build(
    data: Path = DataOpt,
    work: Path = WorkOpt,
    year: int = YearOpt,
    as_of: str = typer.Option(runner.DEFAULT_AS_OF, "--as-of", help="As-of date for outreach."),
) -> None:
    """Run `dbt build`: every model and every test."""
    if not (data / "pharmacy_claims.parquet").exists():
        typer.echo(f"No data in {data}. Run `refill-adherence generate` first.", err=True)
        raise typer.Exit(1)
    result = runner.build(data, work, year=year, as_of=_parse_as_of(as_of, year))
    models = result.count("model", "success")
    tests = result.count("test", "pass")
    typer.echo(f"models built: {models}")
    typer.echo(f"tests passed: {tests}")
    if not result.success:
        for line in result.failures():
            typer.echo(f"FAILED {line}", err=True)
        if result.error:
            typer.echo(result.error, err=True)
        raise typer.Exit(1)


@app.command()
def rates(
    naive: bool = typer.Option(False, "--naive", help="Add the sum-of-supply rate."),
    work: Path = WorkOpt,
) -> None:
    """Adherence rate per contract and measure class."""
    with closing(_connect(work)) as con:
        rows = con.execute(
            "select contract_id, measure_class, eligible, adherent, rate, naive_rate, misclassified"
            " from mart_measure_rates order by measure_class, contract_id"
        ).fetchall()
    if naive:
        headers = [
            "contract",
            "class",
            "eligible",
            "adherent",
            "rate",
            "naive rate",
            "misclassified",
        ]
        body = [[c, k, e, a, _pct(r), _pct(n), m] for c, k, e, a, r, n, m in rows]
        typer.echo(_table(headers, body, "llrrrrr"))
    else:
        headers = ["contract", "class", "eligible", "adherent", "rate"]
        body = [[c, k, e, a, _pct(r)] for c, k, e, a, r, _, _ in rows]
        typer.echo(_table(headers, body, "llrrr"))


@app.command()
def outreach(
    as_of: str = typer.Option(runner.DEFAULT_AS_OF, "--as-of", help="As-of date (YYYY-MM-DD)."),
    top: int = typer.Option(20, "--top", min=1, help="Rows to show."),
    data: Path | None = typer.Option(
        None, "--data", help="Directory holding the Parquet files (default: the one build used)."
    ),
    work: Path = WorkOpt,
    year: int = YearOpt,
) -> None:
    """Members who can still reach 80% but have little room left, as of a date."""
    as_of = _parse_as_of(as_of, year)
    with closing(_connect(work)) as con:
        try:
            current = con.execute("select max(as_of_date) from mart_gap_days").fetchone()[0]
        except duckdb.Error:
            current = None
    if current is None or current.isoformat() != as_of:
        source = data or runner.recorded_data_dir(work) or Path("data")
        result = runner.rebuild_gap_mart(source, work, as_of, year)  # connection is closed above
        if not result.success:
            typer.echo(result.error or "; ".join(result.failures()), err=True)
            raise typer.Exit(1)
    with closing(_connect(work)) as con:
        counts = dict(
            con.execute("select status, count(*) from mart_gap_days group by status").fetchall()
        )
        rows = con.execute(
            "select member_id, contract_id, measure_class, index_date, uncovered_days,"
            " allowable_gap_days, remaining_gap_days, days_on_hand"
            " from mart_gap_days where status = 'at_risk'"
            " order by remaining_gap_days, member_id, measure_class limit ?",
            [top],
        ).fetchall()
    typer.echo(
        f"as of {as_of}: at_risk {counts.get('at_risk', 0)}, "
        f"on_track {counts.get('on_track', 0)}, "
        f"unrecoverable {counts.get('unrecoverable', 0)}"
    )
    headers = [
        "member",
        "contract",
        "class",
        "index",
        "uncovered",
        "allowed",
        "remaining",
        "on hand",
    ]
    typer.echo(_table(headers, [list(r) for r in rows], "lllrrrrr"))


@app.command()
def member(member_id: str, work: Path = WorkOpt) -> None:
    """One member's paid fills, shifted dates, and covered and denominator days."""
    with closing(_connect(work)) as con:
        fills = con.execute(
            "select measure_class, ingredient, claim_id, fill_date, days_supply, shifted_start,"
            " shifted_end from int_fills_shifted where member_id = ?"
            " order by measure_class, ingredient, fill_date, claim_id",
            [member_id],
        ).fetchall()
        facts = con.execute(
            "select measure_class, index_date, eligible, exclusion_reason, denominator_days,"
            " covered_days, pdc, adherent, naive_pdc from fct_member_pdc where member_id = ?"
            " order by measure_class",
            [member_id],
        ).fetchall()
    if not fills and not facts:
        typer.echo(f"No paid fills for member {member_id}.", err=True)
        raise typer.Exit(1)
    typer.echo(f"member {member_id}: paid fills and shifted dates")
    headers = ["class", "ingredient", "claim", "fill", "days", "shifted start", "shifted end"]
    typer.echo(_table(headers, [list(f) for f in fills], "lllrrll"))
    typer.echo("")
    headers = ["class", "index", "eligible", "reason", "denominator", "covered", "pdc", "naive pdc"]
    body = [
        [k, i, "yes" if e else "no", r or "-", d, c, _pct(p), _pct(n)]
        for k, i, e, r, d, c, p, _, n in facts
    ]
    typer.echo(_table(headers, body, "llllrrrr"))


if __name__ == "__main__":
    app()
