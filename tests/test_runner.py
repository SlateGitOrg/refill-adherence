"""The dbt runner keeps everything inside the work directory."""

from __future__ import annotations

import os
from pathlib import Path

from refill_adherence import runner


def test_profile_points_inside_the_work_dir_and_disables_stats(tmp_path):
    runner.write_profile(tmp_path)
    text = (tmp_path / "profiles.yml").read_text()
    assert str(tmp_path / "refill_adherence.duckdb") in text
    assert "send_anonymous_usage_stats: false" in text
    assert "type: duckdb" in text


def test_build_outputs_land_in_the_work_dir_not_the_project(seeded):
    assert (seeded.work_dir / "refill_adherence.duckdb").exists()
    assert (seeded.work_dir / "target").is_dir()
    assert (seeded.work_dir / "logs").is_dir()
    project = runner.warehouse_dir()
    assert not (project / "target").exists()
    assert not (project / "logs").exists()
    assert os.environ["DO_NOT_TRACK"] == "1"


def test_warehouse_dir_can_be_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv("REFILL_ADHERENCE_WAREHOUSE", str(tmp_path))
    assert runner.warehouse_dir() == Path(tmp_path)


def test_build_result_counts_and_failures():
    result = runner.BuildResult(
        success=False,
        results=[("model", "a", "success"), ("test", "t1", "pass"), ("test", "t2", "fail")],
    )
    assert result.count("test", "pass") == 1
    assert result.failures() == ["test t2: fail"]
