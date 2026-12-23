"""One command for deployments: migrate, seed the accounts, and optionally create demo runs."""

from __future__ import annotations

from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run migrations, seed the accounts, and optionally create demo applications."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--demo-applications",
            type=int,
            default=0,
            help="Create this many synthetic applications (idempotent by key).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        call_command("migrate", interactive=False, verbosity=1)
        call_command("seed")
        count = options["demo_applications"]
        if count:
            from workflows.demo import seed_demo_applications

            created = seed_demo_applications(count)
            self.stdout.write(f"demo applications: {created} new, {count} total requested")
        self.stdout.write("bootstrap complete")
