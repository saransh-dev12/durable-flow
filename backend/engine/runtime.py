"""Durable state transitions for runs.

Two rules make the guarantees hold. Both are explained in docs/DESIGN.md.

Locking. A run has at most one live task, the one ``Run.current_task`` points to. Every
transaction that changes a run first locks that task row (``SELECT ... FOR UPDATE``), checks
that the task is still live, and only then writes the run, its attempts, events, signals and
outbox rows. Tasks are always locked before runs, so two transactions can never wait on each
other in opposite orders.

Fencing. Each claim increments ``Task.fence`` and returns the new value to the worker. Commits,
failures and heartbeats must present the fence they were issued. A worker whose lease expired
and was reclaimed holds an old fence, so its writes are refused and recorded as
``commit.rejected_stale`` events.

All timestamps come from the database clock, read once per transaction.
"""

from __future__ import annotations

import hashlib
import json
import random
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, connection, transaction

from . import events as ev
from .codec import CodecError, decode, encode
from .context import OutboxItem
from .definitions import StepDef, StepKind, Workflow
from .errors import (
    EngineError,
    IdempotencyConflict,
    InvalidInput,
    RunNotActive,
    RunNotFound,
    SignalNotExpected,
    UnknownSignal,
)
from .models import (
    ACTIVE_RUN_STATUSES,
    Attempt,
    AttemptOutcome,
    Event,
    OutboxMessage,
    Run,
    RunStatus,
    Signal,
    Task,
    TaskKind,
    TaskStatus,
)
from .registry import get_workflow

TIMER_MAX_ATTEMPTS = 10
MAX_RELOCKS = 5
MAX_CLAIM_SKIPS = 16
MAX_ERROR_CHARS = 2000


class Outcome:
    ADVANCED = "advanced"
    COMPLETED = "completed"
    RETRY_SCHEDULED = "retry_scheduled"
    DEAD_LETTERED = "dead_lettered"
    CANCELLED = "cancelled"
    STALE = "stale"


class SignalResult:
    ACCEPTED = "accepted"
    BUFFERED = "buffered"


@dataclass(frozen=True)
class Claim:
    """Everything a worker needs to run one attempt. ``fence`` must accompany every write."""

    task_id: int
    run_id: uuid.UUID
    workflow: str
    workflow_version: int
    step: str
    kind: str
    attempt: int
    fence: int
    worker_id: str
    input: Any
    run_input: Any
    state: dict[str, Any]
    lease_expires_at: datetime


@dataclass(frozen=True)
class HeartbeatResult:
    alive: bool
    cancel_requested: bool


def _db_now() -> datetime:
    with connection.cursor() as cursor:
        cursor.execute("SELECT CURRENT_TIMESTAMP")
        return cursor.fetchone()[0]


def _truncate(text: str) -> str:
    return text[:MAX_ERROR_CHARS]


def _request_hash(workflow: str, stored_input: Any) -> str:
    canonical = json.dumps(
        {"workflow": workflow, "input": stored_input}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _event(
    run: Run, event_type: str, now: datetime, *, task: Task | None = None, **data: Any
) -> None:
    run.event_seq += 1
    Event.objects.create(
        run=run, seq=run.event_seq, type=event_type, task=task, data=data, created_at=now
    )


def _save_run(run: Run, now: datetime) -> None:
    run.updated_at = now
    run.save()


def _budget_for(definition: StepDef) -> int:
    if definition.kind is StepKind.STEP:
        return definition.retry.max_attempts
    if definition.kind is StepKind.SLEEP:
        return TIMER_MAX_ATTEMPTS
    return 1


def _typed_run_input(run: Run, workflow: Workflow) -> Any:
    return decode(workflow.input_type, run.input)


def _require_run(run_id: uuid.UUID) -> None:
    if not Run.objects.filter(pk=run_id).exists():
        raise RunNotFound(f"run {run_id} does not exist")


def _current_attempt(task: Task) -> Attempt:
    return Attempt.objects.get(task_id=task.id, number=task.attempts)


def _close_attempt(attempt: Attempt, outcome: str, now: datetime, *, error: str = "") -> None:
    attempt.outcome = outcome
    attempt.finished_at = now
    if error:
        attempt.error = _truncate(error)


def _finish_task(task: Task, status: str, now: datetime) -> None:
    task.status = status
    task.due_at = None
    task.lease_owner = ""
    task.finished_at = now


def _finish_cancelled(task: Task, run: Run, now: datetime, *, reason: str) -> None:
    _finish_task(task, TaskStatus.CANCELLED, now)
    run.status = RunStatus.CANCELLED
    run.completed_at = now
    run.current_task = None
    _event(run, ev.CANCELLED, now, task=task, reason=reason)


def _dead_letter(run: Run, task: Task, now: datetime, *, reason: str) -> None:
    # The task stays the live task, so cancel and replay can find it.
    task.status = TaskStatus.DEAD
    task.due_at = None
    task.lease_owner = ""
    run.status = RunStatus.DEAD_LETTERED
    run.last_error = task.last_error or run.last_error
    _event(run, ev.DEAD_LETTERED, now, task=task, reason=reason, attempts=task.attempts)


def _schedule(
    run: Run, workflow: Workflow, definition: StepDef, *, input_json: Any, now: datetime
) -> Task:
    """Make ``definition`` the run's live task. The caller holds the previous task's lock."""
    if definition.kind is StepKind.WAIT:
        status, due, run_status = TaskStatus.WAITING, None, RunStatus.WAITING
    elif definition.kind is StepKind.SLEEP:
        assert definition.duration is not None
        delay = definition.duration(_typed_run_input(run, workflow))
        if delay.total_seconds() < 0:
            raise EngineError(f"timer {definition.name!r} has a negative duration")
        status, due, run_status = TaskStatus.READY, now + delay, RunStatus.SLEEPING
    else:
        status, due, run_status = TaskStatus.READY, now, RunStatus.QUEUED
    task = Task.objects.create(
        run=run,
        step=definition.name,
        kind=definition.kind.value,
        status=status,
        input=input_json,
        due_at=due,
        max_attempts=_budget_for(definition),
        created_at=now,
    )
    run.current_task = task
    run.current_step = definition.name
    run.status = run_status
    _event(
        run,
        ev.STEP_SCHEDULED,
        now,
        task=task,
        step=definition.name,
        kind=definition.kind.value,
        due_at=due.isoformat() if due else None,
    )
    return task


def _complete_run(run: Run, definition: StepDef, value: Any, now: datetime) -> None:
    outcome = str(getattr(value, "outcome", "") or "completed")[:64]
    run.status = RunStatus.SUCCEEDED
    run.outcome = outcome
    run.current_step = definition.name
    run.current_task = None
    run.completed_at = now
    _event(run, ev.RUN_SUCCEEDED, now, outcome=outcome)


def _advance(run: Run, workflow: Workflow, finished: StepDef, output: Any, now: datetime) -> None:
    """Move the run past ``finished``. The caller holds the lock on that step's task.

    Buffered signals are consumed here, so a signal that arrived before its wait step was
    reached is not lost.
    """
    current, value = finished, output
    while True:
        next_name = workflow.next_step(current.name, value)
        if next_name is None:
            _complete_run(run, current, value, now)
            return
        definition = workflow.step(next_name)
        task = _schedule(
            run,
            workflow,
            definition,
            input_json=encode(workflow.input_type_of(next_name), value),
            now=now,
        )
        if definition.kind is not StepKind.WAIT:
            return
        assert definition.signal is not None
        buffered = (
            Signal.objects.filter(run=run, name=definition.signal, consumed_at__isnull=True)
            .order_by("id")
            .first()
        )
        if buffered is None:
            _event(run, ev.SIGNAL_AWAITED, now, task=task, signal=definition.signal)
            return
        value = decode(workflow.signals[definition.signal], buffered.payload)
        buffered.consumed_at = now
        buffered.consumed_by = task
        buffered.save()
        _finish_task(task, TaskStatus.SUCCEEDED, now)
        task.save()
        run.state = {**run.state, definition.name: buffered.payload}
        _event(
            run,
            ev.SIGNAL_RECEIVED,
            now,
            task=task,
            signal=definition.signal,
            actor=buffered.actor,
            buffered=True,
        )
        current = definition


def _insert_outbox(run: Run, task: Task, items: Sequence[OutboxItem], now: datetime) -> None:
    for index, item in enumerate(items):
        key = f"{task.id}:{index}:{item.topic}"
        OutboxMessage.objects.create(
            run=run,
            task=task,
            topic=item.topic,
            dedupe_key=key,
            payload=dict(item.payload),
            created_at=now,
        )
        _event(run, ev.OUTBOX_RECORDED, now, task=task, topic=item.topic, dedupe_key=key)


def _lock_live_task(run_id: uuid.UUID) -> Task | None:
    """Lock the run's live task and confirm it is still live once the lock is held.

    Returns None when the run has no live task (it finished). Commits move the pointer while
    they hold the old task's lock, so the re-check catches a pointer that moved while we waited.
    """
    for _ in range(MAX_RELOCKS):
        pointer = Run.objects.filter(pk=run_id).values_list("current_task_id", flat=True).first()
        if pointer is None:
            return None
        task = Task.objects.select_for_update().get(pk=pointer)
        # The run row is locked as well, so every writer of the run serialises on it.
        run = Run.objects.select_for_update().get(pk=run_id)
        if run.current_task_id == pointer:
            return task
    raise RunNotActive("the run is changing too quickly; retry the request")


def _lock_claim(claim: Claim, now: datetime) -> tuple[Task, Run] | None:
    """Lock the claimed task. Returns None, after recording the rejection, if the fence is stale."""
    task = Task.objects.select_for_update().get(pk=claim.task_id)
    # A stale claim's task is not the run's live task, so the task lock alone does not serialise
    # writers. Locking the run row does, and it is taken after the task lock everywhere.
    run = Run.objects.select_for_update().get(pk=task.run_id)
    if task.status == TaskStatus.CLAIMED and task.fence == claim.fence:
        return task, run
    _event(
        run,
        ev.STALE_COMMIT_REJECTED,
        now,
        task=task,
        worker=claim.worker_id,
        offered_fence=claim.fence,
        current_fence=task.fence,
        current_status=task.status,
    )
    _save_run(run, now)
    return None


def create_run(
    workflow_name: str,
    raw_input: Any,
    *,
    idempotency_key: str | None = None,
    actor: str = "",
) -> tuple[Run, bool]:
    """Create a run. Returns ``(run, replayed)``.

    With an idempotency key, a repeated request with the same body returns the existing run
    (``replayed`` is True). The same key with a different body raises IdempotencyConflict.
    """
    workflow = get_workflow(workflow_name)
    try:
        typed = decode(workflow.input_type, raw_input)
    except CodecError as exc:
        raise InvalidInput(str(exc)) from exc
    stored_input = encode(workflow.input_type, typed)
    request_hash = _request_hash(workflow.name, stored_input)
    labels = workflow.labels_for(typed)
    first = workflow.step(workflow.start)
    try:
        with transaction.atomic():
            now = _db_now()
            run = Run(
                workflow=workflow.name,
                workflow_version=workflow.version,
                status=RunStatus.QUEUED,
                input=stored_input,
                state={},
                labels=labels,
                idempotency_key=idempotency_key or "",
                request_hash=request_hash,
                created_by=actor,
                created_at=now,
                updated_at=now,
            )
            run.save(force_insert=True)
            _event(
                run,
                ev.RUN_CREATED,
                now,
                workflow=workflow.name,
                version=workflow.version,
                actor=actor,
                idempotency_key=idempotency_key,
            )
            _schedule(run, workflow, first, input_json=stored_input, now=now)
            _save_run(run, now)
    except IntegrityError:
        if not idempotency_key:
            raise
        existing = Run.objects.filter(
            workflow=workflow.name, idempotency_key=idempotency_key
        ).first()
        if existing is None:
            raise
        if existing.request_hash != request_hash:
            raise IdempotencyConflict(
                "this idempotency key was already used with a different request body"
            ) from None
        return existing, True
    return run, False


def claim_next(worker_id: str, lease_seconds: float) -> Claim | None:
    """Claim the next due task, or return None when nothing is due.

    The claim takes ``FOR UPDATE SKIP LOCKED`` on the task, so concurrent workers never wait
    on each other and never receive the same task. A claimed task whose lease has expired is
    reclaimed here. Its previous attempt is recorded as ``lease_expired`` and the new claim gets
    a new fence.
    """
    for _ in range(MAX_CLAIM_SKIPS):
        with transaction.atomic():
            now = _db_now()
            task = (
                Task.objects.select_for_update(skip_locked=True)
                .filter(status__in=[TaskStatus.READY, TaskStatus.CLAIMED], due_at__lte=now)
                .order_by("due_at", "id")
                .first()
            )
            if task is None:
                return None
            run = Run.objects.select_for_update().get(pk=task.run_id)
            if task.status == TaskStatus.CLAIMED:
                previous = _current_attempt(task)
                holder = task.lease_owner or "unknown worker"
                _close_attempt(
                    previous,
                    AttemptOutcome.LEASE_EXPIRED,
                    now,
                    error=f"lease held by {holder} expired without a heartbeat",
                )
                previous.save()
                _event(
                    run,
                    ev.LEASE_EXPIRED,
                    now,
                    task=task,
                    worker=task.lease_owner,
                    attempt=previous.number,
                    fence=task.fence,
                )
                if run.cancel_requested:
                    _finish_cancelled(task, run, now, reason="cancel requested while leased")
                    _save_run(run, now)
                    task.save()
                    continue
                if task.attempts >= task.max_attempts:
                    _dead_letter(run, task, now, reason="lease expired on the final attempt")
                    _save_run(run, now)
                    task.save()
                    continue
            lease_seconds_td = timedelta(seconds=lease_seconds)
            task.status = TaskStatus.CLAIMED
            task.attempts += 1
            task.fence += 1
            task.lease_owner = worker_id
            task.heartbeat_at = now
            task.due_at = now + lease_seconds_td
            task.save()
            run.status = RunStatus.RUNNING
            attempt = Attempt.objects.create(
                run=run,
                task=task,
                number=task.attempts,
                fence=task.fence,
                worker_id=worker_id,
                started_at=now,
                outcome=AttemptOutcome.RUNNING,
            )
            _event(
                run,
                ev.ATTEMPT_STARTED,
                now,
                task=task,
                step=task.step,
                attempt=attempt.number,
                fence=task.fence,
                worker=worker_id,
            )
            _save_run(run, now)
            return Claim(
                task_id=task.id,
                run_id=run.id,
                workflow=run.workflow,
                workflow_version=run.workflow_version,
                step=task.step,
                kind=task.kind,
                attempt=attempt.number,
                fence=task.fence,
                worker_id=worker_id,
                input=task.input,
                run_input=run.input,
                state=dict(run.state),
                lease_expires_at=task.due_at,
            )
    return None


def heartbeat(claim: Claim, lease_seconds: float) -> HeartbeatResult:
    """Extend the lease. ``alive`` is False once the fence no longer matches."""
    now = _db_now()
    updated = Task.objects.filter(
        pk=claim.task_id, status=TaskStatus.CLAIMED, fence=claim.fence
    ).update(due_at=now + timedelta(seconds=lease_seconds), heartbeat_at=now)
    if not updated:
        return HeartbeatResult(alive=False, cancel_requested=False)
    cancel = Run.objects.filter(pk=claim.run_id).values_list("cancel_requested", flat=True).first()
    return HeartbeatResult(alive=True, cancel_requested=bool(cancel))


def commit_success(
    claim: Claim,
    *,
    output: Any,
    encoded: Any,
    outbox: Sequence[OutboxItem] = (),
) -> str:
    """Record a successful attempt and advance the run. Refused if the fence is stale."""
    with transaction.atomic():
        now = _db_now()
        locked = _lock_claim(claim, now)
        if locked is None:
            return Outcome.STALE
        task, run = locked
        attempt = _current_attempt(task)
        if run.cancel_requested:
            _close_attempt(attempt, AttemptOutcome.CANCELLED, now, error="cancelled before commit")
            _finish_cancelled(task, run, now, reason="cancel requested during the attempt")
            attempt.save()
            _save_run(run, now)
            task.save()
            return Outcome.CANCELLED
        workflow = get_workflow(run.workflow, run.workflow_version)
        definition = workflow.step(task.step)
        if definition.kind is StepKind.STEP:
            run.state = {**run.state, definition.name: encoded}
            _insert_outbox(run, task, outbox, now)
            _event(
                run, ev.STEP_SUCCEEDED, now, task=task, step=definition.name, attempt=attempt.number
            )
        else:
            _event(run, ev.TIMER_FIRED, now, task=task, step=definition.name)
        _close_attempt(attempt, AttemptOutcome.SUCCEEDED, now)
        _finish_task(task, TaskStatus.SUCCEEDED, now)
        _advance(run, workflow, definition, output, now)
        _save_run(run, now)
        task.save()
        attempt.save()
        return Outcome.COMPLETED if run.status == RunStatus.SUCCEEDED else Outcome.ADVANCED


def commit_failure(claim: Claim, *, error: str, permanent: bool) -> str:
    """Record a failed attempt. Retry with backoff, or dead-letter when the budget is spent."""
    with transaction.atomic():
        now = _db_now()
        locked = _lock_claim(claim, now)
        if locked is None:
            return Outcome.STALE
        task, run = locked
        attempt = _current_attempt(task)
        message = _truncate(error)
        if run.cancel_requested:
            _close_attempt(attempt, AttemptOutcome.CANCELLED, now, error=message)
            _finish_cancelled(task, run, now, reason="cancel requested during the attempt")
            attempt.save()
            _save_run(run, now)
            task.save()
            return Outcome.CANCELLED
        workflow = get_workflow(run.workflow, run.workflow_version)
        definition = workflow.step(task.step)
        task.last_error = message
        run.last_error = message
        _event(
            run,
            ev.STEP_FAILED,
            now,
            task=task,
            step=task.step,
            attempt=attempt.number,
            permanent=permanent,
            error=message,
        )
        if permanent or task.attempts >= task.max_attempts:
            _close_attempt(
                attempt,
                AttemptOutcome.PERMANENT_FAILURE if permanent else AttemptOutcome.FAILED,
                now,
                error=message,
            )
            _dead_letter(
                run,
                task,
                now,
                reason="permanent failure" if permanent else "attempts exhausted",
            )
            outcome = Outcome.DEAD_LETTERED
        else:
            _close_attempt(attempt, AttemptOutcome.FAILED, now, error=message)
            scale = float(settings.DURABLE["BACKOFF_SCALE"])
            delay = definition.retry.delay_seconds(attempt.number, scale, random.random())
            task.status = TaskStatus.READY
            task.due_at = now + timedelta(seconds=delay)
            task.lease_owner = ""
            run.status = RunStatus.QUEUED
            _event(
                run,
                ev.RETRY_SCHEDULED,
                now,
                task=task,
                attempt=attempt.number,
                next_attempt=task.attempts + 1,
                delay_seconds=round(delay, 3),
            )
            outcome = Outcome.RETRY_SCHEDULED
        attempt.save()
        _save_run(run, now)
        task.save()
        return outcome


def cancel_run(run_id: uuid.UUID, *, actor: str) -> str:
    """Cancel a run. A claimed step is asked to stop, and its commit then finishes the cancel."""
    with transaction.atomic():
        now = _db_now()
        _require_run(run_id)
        task = _lock_live_task(run_id)
        run = Run.objects.get(pk=run_id)
        if task is None or (
            run.status not in ACTIVE_RUN_STATUSES and run.status != RunStatus.DEAD_LETTERED
        ):
            raise RunNotActive(f"run is {run.status} and cannot be cancelled")
        if task.status == TaskStatus.CLAIMED:
            if run.cancel_requested:
                return "cancel_requested"
            run.cancel_requested = True
            _event(run, ev.CANCEL_REQUESTED, now, task=task, actor=actor)
            _save_run(run, now)
            return "cancel_requested"
        _finish_cancelled(task, run, now, reason=f"cancelled by {actor or 'system'}")
        _save_run(run, now)
        task.save()
        return "cancelled"


def deliver_signal(run_id: uuid.UUID, name: str, payload: Any, *, actor: str) -> str:
    """Deliver a signal. Returns ``accepted`` (consumed now) or ``buffered`` (kept for later)."""
    with transaction.atomic():
        now = _db_now()
        header = Run.objects.filter(pk=run_id).values("workflow", "workflow_version").first()
        if header is None:
            raise RunNotFound(f"run {run_id} does not exist")
        workflow = get_workflow(header["workflow"], header["workflow_version"])
        if name not in workflow.signals:
            raise UnknownSignal(f"{workflow.name} does not declare a signal named {name!r}")
        payload_type = workflow.signals[name]
        try:
            typed = decode(payload_type, payload)
        except CodecError as exc:
            raise InvalidInput(f"signal {name!r}: {exc}") from exc
        stored = encode(payload_type, typed)
        task = _lock_live_task(run_id)
        run = Run.objects.get(pk=run_id)
        if task is None or run.status not in ACTIVE_RUN_STATUSES or run.cancel_requested:
            raise RunNotActive(f"run is {run.status} and cannot receive signals")
        definition = workflow.step(task.step)
        if (
            task.kind == TaskKind.WAIT
            and task.status == TaskStatus.WAITING
            and definition.signal == name
        ):
            _finish_task(task, TaskStatus.SUCCEEDED, now)
            task.save()
            run.state = {**run.state, definition.name: stored}
            _event(
                run, ev.SIGNAL_RECEIVED, now, task=task, signal=name, actor=actor, buffered=False
            )
            _advance(run, workflow, definition, typed, now)
            _save_run(run, now)
            return SignalResult.ACCEPTED
        if not workflow.can_consume_later(task.step, name):
            raise SignalNotExpected(f"signal {name!r} can no longer be consumed by this run")
        Signal.objects.create(run=run, name=name, payload=stored, actor=actor, received_at=now)
        _event(run, ev.SIGNAL_BUFFERED, now, task=task, signal=name, actor=actor)
        _save_run(run, now)
        return SignalResult.BUFFERED


def replay_run(run_id: uuid.UUID, *, actor: str) -> None:
    """Give a dead-lettered run a fresh retry budget and make its step ready again."""
    with transaction.atomic():
        now = _db_now()
        _require_run(run_id)
        task = _lock_live_task(run_id)
        run = Run.objects.get(pk=run_id)
        if task is None or run.status != RunStatus.DEAD_LETTERED or task.status != TaskStatus.DEAD:
            raise RunNotActive("only dead-lettered runs can be replayed")
        workflow = get_workflow(run.workflow, run.workflow_version)
        definition = workflow.step(task.step)
        attempts_so_far = task.attempts
        task.status = TaskStatus.READY
        task.due_at = now
        task.lease_owner = ""
        task.max_attempts = attempts_so_far + _budget_for(definition)
        run.status = RunStatus.QUEUED
        _event(
            run,
            ev.REPLAYED,
            now,
            task=task,
            actor=actor,
            attempts_so_far=attempts_so_far,
            max_attempts=task.max_attempts,
        )
        _save_run(run, now)
        task.save()
