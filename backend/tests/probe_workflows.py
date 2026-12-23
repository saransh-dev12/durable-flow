"""Workflows that exist only for tests. Each isolates one engine behaviour."""

from __future__ import annotations

from dataclasses import dataclass

from engine.context import StepContext
from engine.definitions import RetryPolicy, Workflow, step
from engine.errors import PermanentError
from engine.registry import register


@dataclass(frozen=True)
class Probe:
    fail_attempts: int = 0
    permanent: bool = False
    wrong_type: bool = False


@dataclass(frozen=True)
class ProbeOut:
    attempt: int


def probe(ctx: StepContext, value: Probe) -> ProbeOut:
    if value.permanent:
        raise PermanentError("permanent probe failure")
    if ctx.attempt <= value.fail_attempts:
        raise RuntimeError(f"probe failure on attempt {ctx.attempt}")
    if value.wrong_type:
        return "not a ProbeOut"  # type: ignore[return-value]
    return ProbeOut(attempt=ctx.attempt)


def tail(ctx: StepContext, out: ProbeOut) -> ProbeOut:
    return out


RETRY_PROBE = register(
    Workflow(
        name="test_retry_probe",
        version=1,
        input_type=Probe,
        start="probe",
        steps=(
            step(
                "probe",
                probe,
                next="tail",
                retry=RetryPolicy(max_attempts=3, initial_backoff_seconds=1.0),
            ),
            step("tail", tail, next=None),
        ),
    )
)
