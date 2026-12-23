"""Measure throughput and claim latency with real worker processes on the configured database.

Each measurement creates ``runs`` three-step chains tagged with a unique id, starts ``workers``
processes that drain them together, and reads the result back from the database. Throughput uses
the span from the first attempt's start to the last attempt's finish, read from the database, so
interpreter start-up is not counted. Claim latency is the time each claim transaction took,
measured inside the worker.

The measurement also checks its own work: every run must succeed, every task must have exactly
one attempt, and no commit may be rejected as stale. A failed check is reported in the output.
"""

from __future__ import annotations

import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import django
from django.conf import settings
from django.db import connection
from django.db.models import Count, Max, Min

from engine import events as ev
from engine.models import Attempt, Event, Run, RunStatus
from engine.runtime import create_run
from engine.worker import drain

BACKEND_DIR = Path(__file__).resolve().parents[1]
TASKS_PER_RUN = 3  # bench_chain has three steps


def percentile(sorted_values: list[float], pct: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    if not sorted_values:
        return float("nan")
    rank = max(1, math.ceil(pct / 100 * len(sorted_values)))
    return sorted_values[rank - 1]


def latency_summary(samples: list[float]) -> dict[str, float | int]:
    ordered = sorted(samples)
    return {
        "samples": len(ordered),
        "mean": round(statistics.fmean(ordered), 3) if ordered else float("nan"),
        "p50": round(percentile(ordered, 50), 3),
        "p95": round(percentile(ordered, 95), 3),
        "p99": round(percentile(ordered, 99), 3),
        "max": round(ordered[-1], 3) if ordered else float("nan"),
    }


def run_child(*, worker_id: str, start_at: float, out: Path, idle_seconds: float) -> None:
    """Body of one benchmark worker process: wait for the shared start, drain, write stats."""
    delay = start_at - time.time()
    if delay > 0:
        time.sleep(delay)
    cfg = settings.DURABLE
    stats = drain(
        worker_id=worker_id,
        lease_seconds=cfg["LEASE_SECONDS"],
        heartbeat_seconds=cfg["HEARTBEAT_SECONDS"],
        poll_seconds=0.002,
        idle_timeout=idle_seconds,
    )
    out.write_text(json.dumps(stats.as_dict()))


def measure_once(*, workers: int, runs: int, repeat: int, idle_seconds: float) -> dict[str, Any]:
    tag = f"bench-{uuid.uuid4().hex[:12]}"
    for _ in range(runs):
        create_run("bench_chain", {"tag": tag}, actor="bench")

    import tempfile

    with tempfile.TemporaryDirectory(prefix="durable-bench-") as scratch:
        start_at = time.time() + 3.0  # room for every child to finish importing Django
        outputs = [Path(scratch) / f"worker-{index}.json" for index in range(workers)]
        children = [
            subprocess.Popen(
                [
                    sys.executable,
                    str(BACKEND_DIR / "manage.py"),
                    "bench",
                    "--child",
                    "--worker-id",
                    f"{tag}-w{index}",
                    "--start-at",
                    repr(start_at),
                    "--out",
                    str(output),
                    "--idle-seconds",
                    repr(idle_seconds),
                ],
                cwd=BACKEND_DIR,
                env=os.environ.copy(),
                stdout=subprocess.DEVNULL,
            )
            for index, output in enumerate(outputs)
        ]
        exit_codes = [child.wait(timeout=600) for child in children]
        if any(code != 0 for code in exit_codes):
            raise RuntimeError(f"benchmark worker exited with {exit_codes}")
        results = [json.loads(path.read_text()) for path in outputs]

    samples: list[float] = []
    outcomes: Counter[str] = Counter()
    claims = 0
    for result in results:
        samples.extend(result["claim_latency_ms"])
        outcomes.update(result["outcomes"])
        claims += result["claimed"]

    attempts = Attempt.objects.filter(run__input__tag=tag)
    span = attempts.aggregate(first=Min("started_at"), last=Max("finished_at"))
    elapsed = (span["last"] - span["first"]).total_seconds()
    succeeded_tasks = attempts.filter(outcome="succeeded").count()
    tasks_with_retries = attempts.values("task_id").annotate(n=Count("id")).filter(n__gt=1).count()
    verified = {
        "runs_succeeded": Run.objects.filter(input__tag=tag, status=RunStatus.SUCCEEDED).count(),
        "claims_equal_attempts": claims == attempts.count(),
        "tasks_with_retries": tasks_with_retries,
        "stale_commits": Event.objects.filter(
            run__input__tag=tag, type=ev.STALE_COMMIT_REJECTED
        ).count(),
    }
    return {
        "workers": workers,
        "repeat": repeat,
        "runs": runs,
        "tasks": succeeded_tasks,
        "elapsed_seconds": round(elapsed, 3),
        "tasks_per_second": round(succeeded_tasks / elapsed, 1),
        "claim_latency_ms": latency_summary(samples),
        "outcomes": dict(outcomes),
        "verified": verified,
        "ok": (
            verified["runs_succeeded"] == runs
            and verified["claims_equal_attempts"]
            and verified["tasks_with_retries"] == 0
            and verified["stale_commits"] == 0
            and succeeded_tasks == runs * TASKS_PER_RUN
        ),
    }


def machine_info() -> dict[str, Any]:
    def sysctl(name: str) -> str | None:
        try:
            done = subprocess.run(
                ["sysctl", "-n", name], capture_output=True, text=True, check=True
            )
        except (OSError, subprocess.CalledProcessError):
            return None
        return done.stdout.strip() or None

    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version")
        postgres = cursor.fetchone()[0]
    memory = sysctl("hw.memsize")
    db = connection.settings_dict
    return {
        "cpu": sysctl("machdep.cpu.brand_string") or platform.processor() or "unknown",
        "logical_cpus": os.cpu_count(),
        "memory_gb": round(int(memory) / 2**30, 1) if memory else None,
        "os": platform.platform(),
        "python": platform.python_version(),
        "django": django.get_version(),
        "postgres": postgres,
        "database_host": f"{db['HOST'] or 'local socket'}:{db['PORT'] or 'default'}",
        "measured_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def bench(*, worker_counts: list[int], runs: int, repeats: int, idle_seconds: float) -> dict:
    results = []
    for workers in worker_counts:
        for repeat in range(1, repeats + 1):
            results.append(
                measure_once(workers=workers, runs=runs, repeat=repeat, idle_seconds=idle_seconds)
            )
    summary = []
    for workers in worker_counts:
        rows = [row for row in results if row["workers"] == workers]
        summary.append(
            {
                "workers": workers,
                "repeats": len(rows),
                "median_tasks_per_second": round(
                    statistics.median(row["tasks_per_second"] for row in rows), 1
                ),
                "median_claim_p50_ms": round(
                    statistics.median(row["claim_latency_ms"]["p50"] for row in rows), 3
                ),
                "median_claim_p95_ms": round(
                    statistics.median(row["claim_latency_ms"]["p95"] for row in rows), 3
                ),
                "median_claim_p99_ms": round(
                    statistics.median(row["claim_latency_ms"]["p99"] for row in rows), 3
                ),
                "all_checks_passed": all(row["ok"] for row in rows),
            }
        )
    return {
        "machine": machine_info(),
        "runs_per_measurement": runs,
        "summary": summary,
        "measurements": results,
    }


def markdown_table(report: dict) -> str:
    lines = [
        "| Workers | Runs | Tasks per measurement | Tasks/s (median) | Claim p50 ms (median) "
        "| Claim p95 ms (median) | Claim p99 ms (median) | Checks |",
        "|---:|---:|---:|---:|---:|---:|---:|:---|",
    ]
    for row in report["summary"]:
        tasks = report["runs_per_measurement"] * TASKS_PER_RUN
        lines.append(
            f"| {row['workers']} | {report['runs_per_measurement']} | {tasks} "
            f"| {row['median_tasks_per_second']} | {row['median_claim_p50_ms']} "
            f"| {row['median_claim_p95_ms']} | {row['median_claim_p99_ms']} "
            f"| {'all passed' if row['all_checks_passed'] else 'FAILED'} |"
        )
    return "\n".join(lines) + "\n"
