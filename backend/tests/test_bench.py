"""The benchmark's arithmetic, and one real measurement with child worker processes."""

import math

import pytest
from django.db import connection  # noqa: F401 - ensures the test database is set up
from engine import bench

from tests.support import database_url_for_children


def test_percentiles_use_the_nearest_rank():
    values = [float(value) for value in range(1, 101)]
    assert bench.percentile(values, 50) == 50.0
    assert bench.percentile(values, 95) == 95.0
    assert bench.percentile(values, 99) == 99.0
    assert bench.percentile(values, 100) == 100.0
    assert math.isnan(bench.percentile([], 50))


def test_latency_summary_reports_the_sample_count_and_tail():
    summary = bench.latency_summary([1.0, 2.0, 3.0, 4.0])
    assert summary["samples"] == 4
    assert summary["p50"] == 2.0
    assert summary["max"] == 4.0


def test_markdown_table_marks_a_failed_check():
    report = {
        "runs_per_measurement": 10,
        "summary": [
            {
                "workers": 1,
                "median_tasks_per_second": 100.0,
                "median_claim_p50_ms": 1.0,
                "median_claim_p95_ms": 2.0,
                "median_claim_p99_ms": 3.0,
                "all_checks_passed": True,
            },
            {
                "workers": 4,
                "median_tasks_per_second": 300.0,
                "median_claim_p50_ms": 1.5,
                "median_claim_p95_ms": 2.5,
                "median_claim_p99_ms": 3.5,
                "all_checks_passed": False,
            },
        ],
    }
    table = bench.markdown_table(report)
    assert "| 1 | 10 | 30 | 100.0 | 1.0 | 2.0 | 3.0 | all passed |" in table
    assert table.rstrip().endswith("| FAILED |")


@pytest.mark.django_db(transaction=True)
def test_measurement_checks_its_own_results(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", database_url_for_children())
    result = bench.measure_once(workers=2, runs=6, repeat=1, idle_seconds=0.3)
    assert result["ok"] is True
    assert result["tasks"] == 18
    assert result["verified"] == {
        "runs_succeeded": 6,
        "claims_equal_attempts": True,
        "tasks_with_retries": 0,
        "stale_commits": 0,
    }
    assert result["claim_latency_ms"]["samples"] == 18
