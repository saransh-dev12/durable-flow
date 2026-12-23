"""What a step handler can see and do. Handlers receive a StepContext and nothing else."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .codec import CodecError, decode
from .definitions import Workflow
from .errors import EngineError

MAX_OUTBOX_MESSAGES = 20
MAX_TOPIC_CHARS = 64


@dataclass
class LeaseState:
    """Live view of a claim, updated by the lease keeper's heartbeats."""

    cancel_requested: bool = False
    lost: bool = False


@dataclass(frozen=True)
class OutboxItem:
    topic: str
    payload: Mapping[str, Any]


@dataclass
class StepContext:
    run_id: uuid.UUID
    workflow: Workflow
    step: str
    task_id: int
    attempt: int
    input: Any
    results: Mapping[str, Any]
    lease: LeaseState
    outbox: list[OutboxItem] = field(default_factory=list)

    @property
    def idempotency_key(self) -> str:
        """Stable across every attempt of this step visit. Pass it to external systems."""
        return f"{self.run_id}:{self.task_id}"

    @property
    def cancel_requested(self) -> bool:
        return self.lease.cancel_requested

    @property
    def lease_lost(self) -> bool:
        """True once a heartbeat was rejected. The commit will be refused as stale."""
        return self.lease.lost

    def result(self, step_name: str) -> Any:
        """Decoded output of an earlier step in this run."""
        if step_name not in self.results:
            raise EngineError(f"step {step_name!r} has no recorded result")
        try:
            return decode(self.workflow.output_type_of(step_name), self.results[step_name])
        except CodecError as exc:
            raise EngineError(f"stored result of {step_name!r} is corrupt: {exc}") from exc

    def emit(self, topic: str, payload: Mapping[str, Any]) -> None:
        """Record an outbox message. It is written in the same transaction as the step's result.

        If the attempt does not commit (crash, stale lease, failure), nothing is recorded. Each
        step visit commits once, so each message is recorded at most once.
        """
        if not topic or len(topic) > MAX_TOPIC_CHARS:
            raise ValueError("outbox topic must be 1-64 characters")
        if len(self.outbox) >= MAX_OUTBOX_MESSAGES:
            raise ValueError(f"a step may emit at most {MAX_OUTBOX_MESSAGES} messages")
        try:
            json.dumps(payload)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"outbox payload is not JSON-serializable: {exc}") from exc
        self.outbox.append(OutboxItem(topic=topic, payload=dict(payload)))
