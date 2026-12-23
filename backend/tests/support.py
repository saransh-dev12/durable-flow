"""Helpers shared by the engine, API and process tests."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.utils import timezone
from engine.models import Attempt, Event, Run, Task, TaskStatus
from engine.runtime import claim_next
from engine.worker import LeaseKeeper, execute_claim

LEASE_SECONDS = 60.0
PAST = timedelta(hours=1)


def database_url_for_children() -> str:
    """The URL of the test database, for child processes that must reach the same data."""
    from django.db import connection

    db = connection.settings_dict
    return f"postgres://{db['USER']}:{db['PASSWORD']}@{db['HOST']}:{db['PORT']}/{db['NAME']}"


def login(client, username: str, password: str):
    """Sign in through the public endpoint. Returns the response so callers can assert on it."""
    client.get("/api/auth/csrf")
    return client.post(
        "/api/auth/login", {"username": username, "password": password}, format="json"
    )


def new_keeper() -> LeaseKeeper:
    """A keeper that is never started. Tests drive heartbeats explicitly, without threads."""
    return LeaseKeeper(lease_seconds=LEASE_SECONDS, interval_seconds=3600.0)


def work_until_idle(worker_id: str = "test-worker", limit: int = 500) -> list[str]:
    """Claim and execute in this thread until nothing is due. Returns the commit outcomes."""
    keeper = new_keeper()
    outcomes: list[str] = []
    for _ in range(limit):
        claim = claim_next(worker_id, LEASE_SECONDS)
        if claim is None:
            return outcomes
        outcomes.append(execute_claim(claim, keeper))
    raise AssertionError("work did not settle within the limit")


def make_due(run_id: uuid.UUID) -> None:
    """Make the run's ready tasks claimable now. Backoff and timers use real time otherwise."""
    Task.objects.filter(run_id=run_id, status=TaskStatus.READY).update(due_at=timezone.now() - PAST)


def expire_lease(run_id: uuid.UUID) -> None:
    """Simulate a worker that stopped heartbeating: its lease ran out."""
    Task.objects.filter(run_id=run_id, status=TaskStatus.CLAIMED).update(
        due_at=timezone.now() - PAST
    )


def drive(run_id: uuid.UUID, rounds: int = 50) -> Run:
    """Run until the run needs a signal, finishes, or dies. Retry and timer delays are skipped."""
    run = Run.objects.get(pk=run_id)
    for _ in range(rounds):
        make_due(run_id)
        work_until_idle()
        run.refresh_from_db()
        if run.status in ("waiting", "succeeded", "dead_lettered", "cancelled"):
            return run
    return run


def event_types(run_id: uuid.UUID) -> list[str]:
    return list(Event.objects.filter(run_id=run_id).order_by("seq").values_list("type", flat=True))


def attempt_rows(run_id: uuid.UUID) -> list[tuple[int, str]]:
    return list(
        Attempt.objects.filter(run_id=run_id)
        .order_by("task_id", "number")
        .values_list("number", "outcome")
    )


def reload(run_id: uuid.UUID) -> Run:
    return Run.objects.get(pk=run_id)


def application(**overrides: Any) -> dict[str, Any]:
    """A valid application submission. Tests override single fields to make invalid ones."""
    base: dict[str, Any] = {
        "candidate_ref": "cand-0001",
        "university": "Northfield University",
        "role": "backend",
        "graduation_year": 2027,
        "cgpa": 8.4,
        "skills": ["python", "sql", "django", "postgresql", "docker", "linux"],
        "resume": {
            "filename": "cv.pdf",
            "size_bytes": 800_000,
            "pages": 2,
            "sha256": "a" * 64,
        },
    }
    base.update(overrides)
    return base


def fault_plan(**overrides: Any) -> dict[str, Any]:
    """Fault-injection input with zero real delays. Tests override what they exercise."""
    base: dict[str, Any] = {
        "mode": "ok",
        "failing_attempts": 2,
        "hang_attempts": 1,
        "hold_seconds": 0.0,
        "sleep_seconds": 0.0,
    }
    base.update(overrides)
    return base


def run_fault_to_completion(run_id: uuid.UUID) -> Run:
    """Drive a fault_demo run through its retries and timer, then send the "go" signal."""
    from engine.runtime import deliver_signal

    run = drive(run_id)
    if run.status == "waiting":
        deliver_signal(run_id, "go", {"note": "test"}, actor="tester")
        run = drive(run_id)
    return run
