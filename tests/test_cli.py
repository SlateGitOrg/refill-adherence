"""The Typer CLI against the seeded warehouse."""

from __future__ import annotations

import re
import shutil
from datetime import date

import duckdb
from typer.testing import CliRunner

from refill_adherence.cli import app

runner = CliRunner()


def clean(text: str) -> str:
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())


def run(*args):
    result = runner.invoke(app, list(args), color=False)
    return result.exit_code, clean(result.output)


def test_rates_lists_nine_contract_class_rows(seeded):
    code, out = run("rates", "--work", str(seeded.work_dir))
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "contract class eligible adherent rate"
    assert len(lines) == 2 + 9
    assert lines[2].startswith("H1111 diabetes")


def test_rates_naive_adds_the_naive_rate_and_misclassified_count(seeded):
    code, out = run("rates", "--naive", "--work", str(seeded.work_dir))
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "contract class eligible adherent rate naive rate misclassified"
    row = seeded.rows(
        "select eligible, adherent, rate, naive_rate, misclassified from mart_measure_rates"
        " where contract_id = 'H3333' and measure_class = 'statin'"
    )[0]
    expected = f"H3333 statin {row[0]} {row[1]} {100 * row[2]:.1f}% {100 * row[3]:.1f}% {row[4]}"
    assert expected in lines


def test_outreach_shows_at_risk_members_in_remaining_order(seeded):
    code, out = run(
        "outreach", "--as-of", "2025-09-30", "--top", "10",
        "--data", str(seeded.data_dir), "--work", str(seeded.work_dir),
    )  # fmt: skip
    assert code == 0
    lines = out.splitlines()
    counts = dict(seeded.rows("select status, count(*) from mart_gap_days group by 1"))
    assert lines[0] == (
        f"as of 2025-09-30: at_risk {counts['at_risk']}, on_track {counts['on_track']}, "
        f"unrecoverable {counts['unrecoverable']}"
    )
    body = lines[3:]
    assert len(body) == 10
    remaining = [int(line.split()[-2]) for line in body]
    assert remaining == sorted(remaining)
    assert all(0 <= r <= 14 for r in remaining)


def test_outreach_for_another_date_rebuilds_the_mart(seeded, tmp_path):
    work = tmp_path / "work"
    shutil.copytree(seeded.work_dir, work, ignore=shutil.ignore_patterns("target", "logs"))
    code, out = run(
        "outreach", "--as-of", "2025-06-30", "--top", "3",
        "--data", str(seeded.data_dir), "--work", str(work),
    )  # fmt: skip
    assert code == 0
    assert out.splitlines()[0].startswith("as of 2025-06-30:")
    con = duckdb.connect(str(work / "refill_adherence.duckdb"))
    assert con.execute("select distinct as_of_date from mart_gap_days").fetchall() == [
        (date(2025, 6, 30),)
    ]


def test_outreach_rebuild_reads_the_data_directory_the_build_used(seeded, tmp_path, monkeypatch):
    work = tmp_path / "work"
    shutil.copytree(seeded.work_dir, work, ignore=shutil.ignore_patterns("target", "logs"))
    monkeypatch.chdir(tmp_path)  # no ./data here, so the default would find nothing
    code, out = run("outreach", "--as-of", "2025-07-31", "--top", "2", "--work", str(work))
    assert code == 0
    assert out.splitlines()[0].startswith("as of 2025-07-31:")


def test_outreach_rejects_bad_dates(seeded):
    for bad in ("2026-01-15", "not-a-date", "2025-12-31"):
        code, _ = run("outreach", "--as-of", bad, "--work", str(seeded.work_dir))
        assert code == 2, bad


def test_member_prints_fills_with_shifted_dates_and_totals(seeded):
    code, out = run("member", "M00001", "--work", str(seeded.work_dir))
    assert code == 0
    assert "shifted start shifted end" in out
    covered, denominator = seeded.rows(
        "select covered_days, denominator_days from fct_member_pdc where member_id = 'M00001'"
    )[0]
    assert re.search(rf"\b{denominator} {covered}\b", out)


def test_member_unknown_id_fails(seeded):
    code, out = run("member", "M99999", "--work", str(seeded.work_dir))
    assert code == 1
    assert "No paid fills" in out


def test_commands_without_a_warehouse_say_to_build_first(tmp_path):
    code, out = run("rates", "--work", str(tmp_path / "nothing"))
    assert code == 1
    assert "refill-adherence build" in out


def test_build_without_data_says_to_generate_first(tmp_path):
    code, out = run("build", "--data", str(tmp_path / "nodata"), "--work", str(tmp_path / "w"))
    assert code == 1
    assert "refill-adherence generate" in out


def test_generate_writes_data_and_reports_planted_counts(tmp_path):
    code, out = run("generate", "--out", str(tmp_path / "d"), "--members", "600")
    assert code == 0
    assert "Wrote 600 members" in out
    assert "planted catch_up_members: 60" in out
    assert (tmp_path / "d" / "truth.json").exists()


def test_generate_rejects_too_few_members(tmp_path):
    code, _ = run("generate", "--out", str(tmp_path / "d"), "--members", "100")
    assert code == 2
