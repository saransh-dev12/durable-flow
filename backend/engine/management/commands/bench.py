"""Benchmark: throughput and claim latency at several worker counts, on the configured database.

``manage.py bench`` runs the measurement. ``--child`` is internal: it is how the measurement
starts its worker processes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand

from engine import bench


class Command(BaseCommand):
    help = "Measure tasks per second and claim latency with several worker processes."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--workers", type=int, nargs="+", default=[1, 4, 8])
        parser.add_argument("--runs", type=int, default=500)
        parser.add_argument("--repeats", type=int, default=3)
        parser.add_argument("--idle-seconds", type=float, default=0.5)
        parser.add_argument("--json", type=Path, default=None)
        parser.add_argument("--markdown", type=Path, default=None)
        # Internal: one worker process of a measurement.
        parser.add_argument("--child", action="store_true")
        parser.add_argument("--worker-id", default="")
        parser.add_argument("--start-at", type=float, default=0.0)
        parser.add_argument("--out", type=Path, default=None)

    def handle(self, *args: Any, **options: Any) -> None:
        if options["child"]:
            bench.run_child(
                worker_id=options["worker_id"],
                start_at=options["start_at"],
                out=options["out"],
                idle_seconds=options["idle_seconds"],
            )
            return
        report = bench.bench(
            worker_counts=options["workers"],
            runs=options["runs"],
            repeats=options["repeats"],
            idle_seconds=options["idle_seconds"],
        )
        if options["json"]:
            options["json"].parent.mkdir(parents=True, exist_ok=True)
            options["json"].write_text(json.dumps(report, indent=2))
        table = bench.markdown_table(report)
        if options["markdown"]:
            options["markdown"].write_text(table)
        self.stdout.write(json.dumps(report["machine"], indent=2))
        self.stdout.write(table)
