"""JSON shapes for the API. Every field here is part of the public contract."""

from __future__ import annotations

from typing import Any

from engine.models import Attempt, Event, OutboxMessage, Run, Signal, Task


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def run_json(run: Run) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "workflow": run.workflow,
        "workflow_version": run.workflow_version,
        "status": run.status,
        "current_step": run.current_step,
        "outcome": run.outcome,
        "labels": run.labels,
        "cancel_requested": run.cancel_requested,
        "last_error": run.last_error,
        "created_by": run.created_by,
        "created_at": _iso(run.created_at),
        "updated_at": _iso(run.updated_at),
        "completed_at": _iso(run.completed_at),
        "idempotency_key": run.idempotency_key,
    }


def run_detail_json(
    run: Run,
    tasks: list[Task],
    attempts: list[Attempt],
    outbox: list[OutboxMessage],
    signals: list[Signal],
) -> dict[str, Any]:
    body = run_json(run)
    body["input"] = run.input
    body["state"] = run.state
    body["event_seq"] = run.event_seq
    body["tasks"] = [task_json(task) for task in tasks]
    body["attempts"] = [attempt_json(attempt) for attempt in attempts]
    body["outbox"] = [outbox_json(message) for message in outbox]
    body["signals"] = [signal_json(signal) for signal in signals]
    return body


def task_json(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "step": task.step,
        "kind": task.kind,
        "status": task.status,
        "attempts": task.attempts,
        "max_attempts": task.max_attempts,
        "fence": task.fence,
        "lease_owner": task.lease_owner,
        "due_at": _iso(task.due_at),
        "last_error": task.last_error,
        "finished_at": _iso(task.finished_at),
    }


def attempt_json(attempt: Attempt) -> dict[str, Any]:
    duration_ms = None
    if attempt.finished_at is not None:
        duration_ms = round((attempt.finished_at - attempt.started_at).total_seconds() * 1000, 1)
    return {
        "id": attempt.id,
        "task_id": attempt.task_id,
        "number": attempt.number,
        "fence": attempt.fence,
        "worker_id": attempt.worker_id,
        "outcome": attempt.outcome,
        "error": attempt.error,
        "started_at": _iso(attempt.started_at),
        "finished_at": _iso(attempt.finished_at),
        "duration_ms": duration_ms,
    }


def event_json(event: Event) -> dict[str, Any]:
    return {
        "seq": event.seq,
        "type": event.type,
        "task_id": event.task_id,
        "data": event.data,
        "created_at": _iso(event.created_at),
    }


def outbox_json(message: OutboxMessage) -> dict[str, Any]:
    return {
        "id": message.id,
        "topic": message.topic,
        "dedupe_key": message.dedupe_key,
        "payload": message.payload,
        "created_at": _iso(message.created_at),
    }


def signal_json(signal: Signal) -> dict[str, Any]:
    return {
        "id": signal.id,
        "name": signal.name,
        "payload": signal.payload,
        "actor": signal.actor,
        "received_at": _iso(signal.received_at),
        "consumed_at": _iso(signal.consumed_at),
    }
