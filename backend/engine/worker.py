"""Worker loop: claim a task, run its handler under a heartbeat, then commit or fail it.

Guarantees, stated precisely:

* Execution is at least once. A handler may run more than once if its worker dies or stalls
  after its lease expires. Handlers must be idempotent. ``ctx.idempotency_key`` is stable across
  attempts of the same step visit, for passing to external systems.
* State transitions are exactly once. Only the attempt holding the current fence can commit.
  A stalled worker that wakes up after its lease was reclaimed has its commit refused and
  recorded as ``commit.rejected_stale``.

The same drain loop serves two callers. ``manage.py worker`` runs it until stopped. ``tick`` runs
it for a fixed time budget and returns, which suits serverless hosts with no always-on process.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.db import DatabaseError, InterfaceError, OperationalError, connection

from .codec import CodecError, decode, encode
from .context import LeaseState, StepContext
from .definitions import StepKind
from .errors import EngineError, PermanentError, RoutingError
from .registry import get_workflow
from .runtime import Claim, claim_next, commit_failure, commit_success, heartbeat

logger = logging.getLogger("engine.worker")

# Claim latencies kept per drain. A long-running worker must not grow without bound, so only the
# most recent samples are kept. Benchmarks run far fewer claims than this per process.
LATENCY_SAMPLES = 100_000


class LeaseKeeper(threading.Thread):
    """One background thread per process renews every lease the process currently holds.

    The thread opens its own database connection. If the process dies, the heartbeats stop
    and the leases expire, which is the signal other workers use to take over.
    """

    def __init__(self, *, lease_seconds: float, interval_seconds: float) -> None:
        super().__init__(name="lease-keeper", daemon=True)
        self._lease_seconds = lease_seconds
        self._interval = interval_seconds
        self._leases: dict[int, tuple[Claim, LeaseState]] = {}
        self._guard = threading.Lock()
        self._stop_event = threading.Event()

    def track(self, claim: Claim) -> LeaseState:
        state = LeaseState()
        with self._guard:
            self._leases[claim.task_id] = (claim, state)
        return state

    def untrack(self, task_id: int) -> None:
        with self._guard:
            self._leases.pop(task_id, None)

    def run(self) -> None:
        try:
            while not self._stop_event.wait(self._interval):
                with self._guard:
                    snapshot = list(self._leases.values())
                for claim, state in snapshot:
                    if state.lost:
                        continue
                    try:
                        result = heartbeat(claim, self._lease_seconds)
                    except DatabaseError:
                        logger.warning("heartbeat for task %s failed; retrying", claim.task_id)
                        continue
                    state.cancel_requested = result.cancel_requested
                    if not result.alive:
                        state.lost = True
                        logger.warning(
                            "lease for task %s (fence %s) was reclaimed by another worker",
                            claim.task_id,
                            claim.fence,
                        )
        finally:
            connection.close()

    def stop(self) -> None:
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=max(5.0, self._interval * 2))


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def execute_claim(claim: Claim, keeper: LeaseKeeper) -> str:
    """Run one claimed attempt to completion and return its commit outcome."""
    lease = keeper.track(claim)
    try:
        return _execute(claim, lease)
    finally:
        keeper.untrack(claim.task_id)


def _execute(claim: Claim, lease: LeaseState) -> str:
    try:
        workflow = get_workflow(claim.workflow, claim.workflow_version)
        definition = workflow.step(claim.step)
    except EngineError as exc:
        return commit_failure(claim, error=_describe(exc), permanent=True)
    try:
        value = decode(workflow.input_type_of(claim.step), claim.input)
        run_input = decode(workflow.input_type, claim.run_input)
    except CodecError as exc:
        return commit_failure(claim, error=f"stored value is not decodable: {exc}", permanent=True)

    if definition.kind is StepKind.SLEEP:
        return _commit(claim, output=value, encoded=None, outbox=())

    if definition.kind is not StepKind.STEP or definition.handler is None:
        return commit_failure(claim, error="task does not map to a handler step", permanent=True)

    ctx = StepContext(
        run_id=claim.run_id,
        workflow=workflow,
        step=claim.step,
        task_id=claim.task_id,
        attempt=claim.attempt,
        input=run_input,
        results=claim.state,
        lease=lease,
    )
    try:
        output = definition.handler(ctx, value)
    except PermanentError as exc:
        return commit_failure(claim, error=_describe(exc), permanent=True)
    except Exception as exc:  # any other handler failure is a retryable attempt failure
        logger.info("step %s attempt %s failed: %s", claim.step, claim.attempt, _describe(exc))
        return commit_failure(claim, error=_describe(exc), permanent=False)
    try:
        encoded = encode(workflow.output_type_of(claim.step), output)
    except CodecError as exc:
        return commit_failure(
            claim, error=f"handler returned a value of the wrong type: {exc}", permanent=True
        )
    return _commit(claim, output=output, encoded=encoded, outbox=ctx.outbox)


def _commit(claim: Claim, *, output: Any, encoded: Any, outbox: Any) -> str:
    try:
        return commit_success(claim, output=output, encoded=encoded, outbox=outbox)
    except RoutingError as exc:
        return commit_failure(claim, error=str(exc), permanent=True)
    except (OperationalError, InterfaceError):
        raise  # the database is unreachable: let the lease expire and another attempt commit
    except Exception as exc:
        # The handler already ran. Re-running it cannot change a bad timer value or an
        # unstorable result, so record the failure once.
        logger.warning("commit of step %s failed: %s", claim.step, _describe(exc))
        return commit_failure(claim, error=f"commit failed: {_describe(exc)}", permanent=True)


@dataclass
class DrainStats:
    claimed: int = 0
    errors: int = 0
    outcomes: Counter = field(default_factory=Counter)
    claim_latency_ms: deque[float] = field(default_factory=lambda: deque(maxlen=LATENCY_SAMPLES))

    def as_dict(self) -> dict[str, Any]:
        return {
            "claimed": self.claimed,
            "errors": self.errors,
            "outcomes": dict(self.outcomes),
            "claim_latency_ms": [round(value, 3) for value in self.claim_latency_ms],
        }


def drain(
    *,
    worker_id: str,
    lease_seconds: float,
    heartbeat_seconds: float,
    poll_seconds: float | None = None,
    deadline: float | None = None,
    max_tasks: int | None = None,
    idle_timeout: float | None = None,
    stop: threading.Event | None = None,
) -> DrainStats:
    """Claim and execute tasks until a stop condition holds.

    ``poll_seconds=None`` means bounded mode: return as soon as nothing is due. Otherwise the
    loop polls, which is how the long-lived worker behaves. Database errors raise in bounded
    mode and are logged and retried in polling mode.
    """
    stats = DrainStats()
    stop_event = stop or threading.Event()
    keeper = LeaseKeeper(lease_seconds=lease_seconds, interval_seconds=heartbeat_seconds)
    keeper.start()
    idle_since = time.monotonic()
    try:
        while not stop_event.is_set():
            if deadline is not None and time.monotonic() >= deadline:
                break
            if max_tasks is not None and stats.claimed >= max_tasks:
                break
            started = time.perf_counter()
            try:
                claim = claim_next(worker_id, lease_seconds)
            except DatabaseError:
                if poll_seconds is None:
                    raise
                stats.errors += 1
                logger.exception("claim failed; retrying")
                stop_event.wait(poll_seconds)
                continue
            if claim is None:
                if poll_seconds is None:
                    break
                if idle_timeout is not None and time.monotonic() - idle_since >= idle_timeout:
                    break
                stop_event.wait(poll_seconds * random.uniform(0.5, 1.5))
                continue
            stats.claim_latency_ms.append((time.perf_counter() - started) * 1000)
            idle_since = time.monotonic()
            stats.claimed += 1
            try:
                outcome = execute_claim(claim, keeper)
            except Exception:
                stats.errors += 1
                logger.exception(
                    "engine error while running task %s; its lease will expire and be reclaimed",
                    claim.task_id,
                )
                outcome = "error"
            stats.outcomes[outcome] += 1
    finally:
        keeper.stop()
    return stats


def tick(*, budget_seconds: float, max_tasks: int, worker_id: str = "tick") -> DrainStats:
    """Run due work for at most ``budget_seconds``. A handler already running is not interrupted."""
    cfg = settings.DURABLE
    return drain(
        worker_id=worker_id,
        lease_seconds=cfg["LEASE_SECONDS"],
        heartbeat_seconds=cfg["HEARTBEAT_SECONDS"],
        poll_seconds=None,
        deadline=time.monotonic() + budget_seconds,
        max_tasks=max_tasks,
    )
