"""Run due workflow tasks for a bounded time, then exit. The same work the POST /api/tick runs."""

from __future__ import annotations

import json
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand

from engine.worker import tick


class Command(BaseCommand):
    help = "Run due tasks for a fixed time budget, then return."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--budget", type=float, default=None)
        parser.add_argument("--max-tasks", type=int, default=None)

    def handle(self, *args: Any, **options: Any) -> None:
        cfg = settings.DURABLE
        stats = tick(
            budget_seconds=options["budget"] or cfg["TICK_BUDGET_SECONDS"],
            max_tasks=options["max_tasks"] or cfg["TICK_MAX_TASKS"],
            worker_id="tick-cli",
        )
        self.stdout.write(json.dumps(stats.as_dict()))
