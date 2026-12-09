"""Runs the dbt project in-process through ``dbtRunner``.

Everything dbt writes (profiles, target directory, logs, the DuckDB file) lives inside a work
directory the caller chooses, so a build never touches the repository checkout. Usage statistics
are off in three places: ``DO_NOT_TRACK``, ``send_anonymous_usage_stats`` in the profile and
``--no-version-check`` on the command line.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_YEAR = 2025
DEFAULT_AS_OF = "2025-09-30"
DB_NAME = "refill_adherence.duckdb"


def warehouse_dir() -> Path:
    """The dbt project directory (``warehouse/`` at the repository root)."""
    override = os.environ.get("REFILL_ADHERENCE_WAREHOUSE")
    if override:
        return Path(override)
    packaged = Path(__file__).resolve().parent / "warehouse"
    if packaged.is_dir():  # installed from a wheel
        return packaged
    return Path(__file__).resolve().parents[2] / "warehouse"  # source checkout


@dataclass
class BuildResult:
    success: bool
    results: list[tuple[str, str, str]] = field(default_factory=list)  # (resource, name, status)
    error: str | None = None

    def count(self, resource: str, status: str) -> int:
        return sum(1 for r, _, s in self.results if r == resource and s == status)

    def failures(self) -> list[str]:
        bad = {"error", "fail", "runtime error"}
        return [f"{r} {n}: {s}" for r, n, s in self.results if s in bad]


def db_path(work_dir: Path) -> Path:
    return work_dir / DB_NAME


def write_profile(work_dir: Path) -> Path:
    """Write ``profiles.yml`` into the work directory and return its directory."""
    work_dir.mkdir(parents=True, exist_ok=True)
    profile = (
        "refill_adherence:\n"
        "  target: local\n"
        "  outputs:\n"
        "    local:\n"
        "      type: duckdb\n"
        f"      path: {json.dumps(str(db_path(work_dir)))}\n"
        "      threads: 4\n"
        "config:\n"
        "  send_anonymous_usage_stats: false\n"
    )
    (work_dir / "profiles.yml").write_text(profile)
    return work_dir


def _close_dbt_log_handlers() -> None:
    """dbt drops its log handlers without closing them; close dbt.log so reruns leak nothing."""
    for name in ("file_log", "stdout_log"):
        log = logging.getLogger(name)
        for handler in list(log.handlers):
            handler.close()
            log.removeHandler(handler)


def run_dbt(
    command: str,
    data_dir: Path,
    work_dir: Path,
    *,
    year: int = DEFAULT_YEAR,
    as_of: str = DEFAULT_AS_OF,
    select: list[str] | None = None,
) -> BuildResult:
    """Run ``dbt build`` or ``dbt run`` with every path pinned inside ``work_dir``."""
    from dbt.cli.main import dbtRunner  # imported late: dbt is slow to import

    os.environ["DO_NOT_TRACK"] = "1"
    work_dir = Path(work_dir).resolve()
    data_dir = Path(data_dir).resolve()
    profiles = write_profile(work_dir)
    variables = {"measurement_year": year, "as_of_date": as_of, "data_dir": str(data_dir)}
    args = [
        "--no-version-check",
        "--quiet",
        "--log-path",
        str(work_dir / "logs"),
        command,
        "--project-dir",
        str(warehouse_dir()),
        "--profiles-dir",
        str(profiles),
        "--target-path",
        str(work_dir / "target"),
        "--vars",
        json.dumps(variables),
    ]
    if select:
        args += ["--select", *select]
    try:
        outcome = dbtRunner().invoke(args)
    finally:
        _close_dbt_log_handlers()
    results: list[tuple[str, str, str]] = []
    result = outcome.result
    for item in getattr(result, "results", None) or []:
        node = item.node
        results.append((node.resource_type.value, node.name, str(item.status.value)))
    error = str(outcome.exception) if outcome.exception else None
    return BuildResult(success=bool(outcome.success), results=results, error=error)


DATA_POINTER = "data_dir.txt"


def recorded_data_dir(work_dir: Path) -> Path | None:
    """The data directory the last ``build`` in ``work_dir`` read from, if it was recorded."""
    pointer = Path(work_dir) / DATA_POINTER
    return Path(pointer.read_text().strip()) if pointer.exists() else None


def build(data_dir: Path, work_dir: Path, **kwargs) -> BuildResult:
    """``dbt build``: seeds nothing, runs every model and every test."""
    result = run_dbt("build", data_dir, work_dir, **kwargs)
    (Path(work_dir) / DATA_POINTER).write_text(str(Path(data_dir).resolve()) + "\n")
    return result


def rebuild_gap_mart(data_dir: Path, work_dir: Path, as_of: str, year: int) -> BuildResult:
    """Re-run only the as-of outreach mart for another as-of date."""
    return run_dbt("run", data_dir, work_dir, year=year, as_of=as_of, select=["mart_gap_days"])
