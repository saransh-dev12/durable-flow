"""Run a long-lived worker. SIGTERM or SIGINT finishes the current attempt, then exits."""

from __future__ import annotations

import json
import os
import signal
import socket
import threading
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand

from engine.worker import drain


class Command(BaseCommand):
    help = "Claim and execute due workflow tasks until stopped."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--worker-id", default=None)
        parser.add_argument("--lease-seconds", type=float, default=None)
        parser.add_argument("--heartbeat-seconds", type=float, default=None)
        parser.add_argument("--poll-seconds", type=float, default=None)
        parser.add_argument(
            "--until-idle",
            type=float,
            default=None,
            help="Exit after this many seconds without claimable work (benchmarks and tests).",
        )
        parser.add_argument("--max-tasks", type=int, default=None)
        parser.add_argument("--stats-json", type=Path, default=None)

    def handle(self, *args: Any, **options: Any) -> None:
        cfg = settings.DURABLE
        worker_id = options["worker_id"] or f"{socket.gethostname()}:{os.getpid()}"
        stop = threading.Event()

        def request_stop(signum: int, frame: Any) -> None:
            stop.set()

        watched = (signal.SIGTERM, signal.SIGINT)
        previous = {sig: signal.getsignal(sig) for sig in watched}
        for sig in watched:
            signal.signal(sig, request_stop)
        try:
            stats = drain(
                worker_id=worker_id,
                lease_seconds=options["lease_seconds"] or cfg["LEASE_SECONDS"],
                heartbeat_seconds=options["heartbeat_seconds"] or cfg["HEARTBEAT_SECONDS"],
                poll_seconds=options["poll_seconds"] or cfg["POLL_SECONDS"],
                idle_timeout=options["until_idle"],
                max_tasks=options["max_tasks"],
                stop=stop,
            )
        finally:
            # Callers may be other code in the same process (tests, embedding), so put back
            # whatever handlers were there before.
            for sig, handler in previous.items():
                if handler is not None:
                    signal.signal(sig, handler)
        summary = {"worker_id": worker_id, **stats.as_dict()}
        if options["stats_json"]:
            options["stats_json"].write_text(json.dumps(summary))
        self.stdout.write(json.dumps(summary))
