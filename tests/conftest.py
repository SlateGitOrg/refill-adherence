"""Shared fixtures: one dbt build on the seeded dataset and one on hand-built members."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb
import pytest
from helpers import build_fixture

from refill_adherence import runner, synth

TABLES = ["members", "enrollment", "pharmacy_claims", "inpatient_stays", "drug_reference"]
AS_OF = "2025-09-30"


@dataclass
class Env:
    """A built warehouse: its data, work directory, dbt result and a DuckDB connection."""

    data_dir: Path
    work_dir: Path
    build: runner.BuildResult
    tables: dict
    con: duckdb.DuckDBPyConnection
    truth: dict | None = None

    def rows(self, sql: str, *params):
        return self.con.execute(sql, list(params)).fetchall()


def load_tables(data_dir: Path) -> dict:
    con = duckdb.connect()
    tables = {
        name: con.execute(f"select * from read_parquet('{data_dir / (name + '.parquet')}')").df()
        for name in TABLES
    }
    con.close()
    return tables


def write_tables(tables: dict, data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    for name, frame in tables.items():
        con.register("frame", frame)
        con.execute(
            f"COPY (SELECT * FROM frame) TO '{data_dir / (name + '.parquet')}' (FORMAT PARQUET)"
        )
        con.unregister("frame")
    con.close()


@pytest.fixture(scope="session")
def seeded(tmp_path_factory) -> Env:
    """Seed-2025 data and one `dbt build` over it, shared by every seeded-data test."""
    root = tmp_path_factory.mktemp("seeded")
    data_dir, work_dir = root / "data", root / "work"
    truth = synth.write_dataset(data_dir)
    build = runner.build(data_dir, work_dir, as_of=AS_OF)
    con = duckdb.connect(str(runner.db_path(work_dir)))
    return Env(data_dir, work_dir, build, load_tables(data_dir), con, truth)


@pytest.fixture(scope="session")
def fx(tmp_path_factory) -> Env:
    root = tmp_path_factory.mktemp("fixture")
    data_dir, work_dir = root / "data", root / "work"
    tables = build_fixture().tables()
    write_tables(tables, data_dir)
    build = runner.build(data_dir, work_dir, as_of=AS_OF)
    con = duckdb.connect(str(runner.db_path(work_dir)))
    return Env(data_dir, work_dir, build, tables, con)
