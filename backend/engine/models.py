"""Persistence for runs, tasks, attempts, events, signals and outbox messages.

Lock protocol (see docs/DESIGN.md): a run has at most one live task, ``Run.current_task``.
Transactions lock that task row first and the run row second. The ``Task`` rows are the
claimable queue, and ``SELECT ... FOR UPDATE SKIP LOCKED`` is how workers take them.
"""

from __future__ import annotations

import uuid

from django.db import models
from django.db.models import Q
from django.db.models.functions import Now


class RunStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    SLEEPING = "sleeping", "Sleeping on a timer"
    WAITING = "waiting", "Waiting for a signal"
    SUCCEEDED = "succeeded", "Succeeded"
    DEAD_LETTERED = "dead_lettered", "Dead-lettered"
    CANCELLED = "cancelled", "Cancelled"


ACTIVE_RUN_STATUSES = (
    RunStatus.QUEUED,
    RunStatus.RUNNING,
    RunStatus.SLEEPING,
    RunStatus.WAITING,
)


class TaskKind(models.TextChoices):
    STEP = "step", "Handler step"
    SLEEP = "sleep", "Timer"
    WAIT = "wait", "Signal wait"


class TaskStatus(models.TextChoices):
    READY = "ready", "Ready"
    CLAIMED = "claimed", "Claimed"
    WAITING = "waiting", "Waiting for signal"
    SUCCEEDED = "succeeded", "Succeeded"
    DEAD = "dead", "Dead-lettered"
    CANCELLED = "cancelled", "Cancelled"


class AttemptOutcome(models.TextChoices):
    RUNNING = "running", "Running"
    SUCCEEDED = "succeeded", "Succeeded"
    FAILED = "failed", "Failed (will retry or dead-letter)"
    PERMANENT_FAILURE = "permanent_failure", "Permanent failure"
    LEASE_EXPIRED = "lease_expired", "Lease expired"
    CANCELLED = "cancelled", "Cancelled"


class Run(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workflow = models.CharField(max_length=64)
    workflow_version = models.PositiveIntegerField()
    status = models.CharField(max_length=24, choices=RunStatus.choices, default=RunStatus.QUEUED)
    current_step = models.CharField(max_length=64, blank=True, default="")
    current_task = models.ForeignKey(
        "Task", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    input = models.JSONField()
    state = models.JSONField(default=dict)
    labels = models.JSONField(default=dict)
    idempotency_key = models.CharField(max_length=200, blank=True, default="")
    request_hash = models.CharField(max_length=64, blank=True, default="")
    cancel_requested = models.BooleanField(default=False)
    event_seq = models.PositiveIntegerField(default=0)
    outcome = models.CharField(max_length=64, blank=True, default="")
    last_error = models.TextField(blank=True, default="")
    created_by = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "-created_at"], name="run_status_created_idx"),
            models.Index(fields=["workflow", "-created_at"], name="run_workflow_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["workflow", "idempotency_key"],
                condition=~Q(idempotency_key=""),
                name="run_idempotency_key_uniq",
            ),
        ]

    def __str__(self) -> str:
        return f"Run {self.id} ({self.workflow} v{self.workflow_version}, {self.status})"


class Task(models.Model):
    """One step visit. Retries reuse the row, and each claim bumps ``fence``."""

    id = models.BigAutoField(primary_key=True)
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="tasks")
    step = models.CharField(max_length=64)
    kind = models.CharField(max_length=16, choices=TaskKind.choices)
    status = models.CharField(max_length=16, choices=TaskStatus.choices)
    input = models.JSONField(null=True)
    # READY: earliest time it may be claimed. CLAIMED: lease expiry. Null otherwise.
    due_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=1)
    fence = models.PositiveBigIntegerField(default=0)
    lease_owner = models.CharField(max_length=128, blank=True, default="")
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(db_default=Now())
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["due_at", "id"],
                condition=Q(status__in=["ready", "claimed"]),
                name="task_claimable_idx",
            ),
            models.Index(fields=["run", "id"], name="task_run_idx"),
        ]

    def __str__(self) -> str:
        return f"Task {self.id} {self.step} ({self.status})"


class Attempt(models.Model):
    """One claim of a task. The history of attempts is kept, never overwritten."""

    id = models.BigAutoField(primary_key=True)
    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="attempt_rows")
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="attempts")
    number = models.PositiveIntegerField()
    fence = models.PositiveBigIntegerField()
    worker_id = models.CharField(max_length=128)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(
        max_length=24, choices=AttemptOutcome.choices, default=AttemptOutcome.RUNNING
    )
    error = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "number"], name="attempt_task_number_uniq"),
        ]
        indexes = [models.Index(fields=["run", "id"], name="attempt_run_idx")]

    def __str__(self) -> str:
        return f"Attempt {self.number} of task {self.task_id}"


class Event(models.Model):
    """Append-only run history. A database trigger rejects UPDATE and DELETE."""

    id = models.BigAutoField(primary_key=True)
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="events")
    seq = models.PositiveIntegerField()
    type = models.CharField(max_length=48)
    task = models.ForeignKey(
        Task, on_delete=models.PROTECT, null=True, blank=True, related_name="events"
    )
    data = models.JSONField(default=dict)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "seq"], name="event_run_seq_uniq"),
        ]

    def __str__(self) -> str:
        return f"Event {self.seq} of run {self.run_id}: {self.type}"


class Signal(models.Model):
    """A signal delivered to a run. Signals that arrive early wait here until consumed."""

    id = models.BigAutoField(primary_key=True)
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="signals")
    name = models.CharField(max_length=64)
    payload = models.JSONField()
    actor = models.CharField(max_length=150, blank=True, default="")
    received_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    consumed_by = models.ForeignKey(
        Task, on_delete=models.PROTECT, null=True, blank=True, related_name="consumed_signals"
    )

    class Meta:
        indexes = [models.Index(fields=["run", "name", "consumed_at"], name="signal_pending_idx")]

    def __str__(self) -> str:
        return f"Signal {self.name} for run {self.run_id}"


class OutboxMessage(models.Model):
    """Messages recorded by committed steps. Nothing here sends email; a dispatcher would."""

    id = models.BigAutoField(primary_key=True)
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="outbox")
    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="outbox")
    topic = models.CharField(max_length=64)
    dedupe_key = models.CharField(max_length=200, unique=True)
    payload = models.JSONField()
    created_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"Outbox {self.topic} ({self.dedupe_key})"
