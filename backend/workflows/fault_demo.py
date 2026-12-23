"""Fault-injection workflow. Its failures are chosen per run, so retries and recovery are visible.

Modes:
  ok         the flaky step succeeds on the first attempt.
  transient  the flaky step raises on attempts 1..failing_attempts, then succeeds (retried).
  permanent  the flaky step raises PermanentError and the run is dead-lettered at once.
  hang       the flaky step blocks on attempts 1..hang_attempts for hold_seconds, checking
             for cancellation. Killing that worker shows lease-expiry recovery.

    prepare -> cool_down (timer) -> flaky -> await_go (signal "go") -> finish
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from engine.context import StepContext
from engine.definitions import RetryPolicy, Workflow, sleep, step, wait_for_signal
from engine.errors import PermanentError
from engine.registry import register

MODES = ("ok", "transient", "permanent", "hang")


class InjectedFault(RuntimeError):
    """A deliberate, retryable failure."""


@dataclass(frozen=True)
class FaultPlan:
    mode: str = "ok"
    failing_attempts: int = 2
    hang_attempts: int = 1
    hold_seconds: float = 30.0
    sleep_seconds: float = 1.0

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        if not 0 <= self.failing_attempts <= 10:
            raise ValueError("failing_attempts must be between 0 and 10")
        if not 0 <= self.hang_attempts <= 10:
            raise ValueError("hang_attempts must be between 0 and 10")
        if not 0 <= self.hold_seconds <= 600:
            raise ValueError("hold_seconds must be between 0 and 600")
        if not 0 <= self.sleep_seconds <= 600:
            raise ValueError("sleep_seconds must be between 0 and 600")


@dataclass(frozen=True)
class Prepared:
    note: str


@dataclass(frozen=True)
class Flaky:
    survived_attempt: int


@dataclass(frozen=True)
class GoSignal:
    note: str = ""


@dataclass(frozen=True)
class FaultResult:
    mode: str
    attempts_used: int
    outcome: str


def prepare(ctx: StepContext, plan: FaultPlan) -> Prepared:
    return Prepared(note=f"mode={plan.mode}")


def flaky(ctx: StepContext, prepared: Prepared) -> Flaky:
    plan = ctx.input
    if plan.mode == "permanent":
        raise PermanentError("permanent fault injected")
    if plan.mode == "transient" and ctx.attempt <= plan.failing_attempts:
        raise InjectedFault(f"transient fault injected on attempt {ctx.attempt}")
    if plan.mode == "hang" and ctx.attempt <= plan.hang_attempts:
        hold = min(plan.hold_seconds, settings.DURABLE["MAX_HOLD_SECONDS"])
        deadline = time.monotonic() + hold
        while time.monotonic() < deadline and not ctx.cancel_requested:
            time.sleep(0.1)
    return Flaky(survived_attempt=ctx.attempt)


def finish(ctx: StepContext, go: GoSignal) -> FaultResult:
    flaky_result = ctx.result("flaky")
    return FaultResult(
        mode=ctx.input.mode,
        attempts_used=flaky_result.survived_attempt,
        outcome="completed",
    )


FAULT_DEMO = register(
    Workflow(
        name="fault_demo",
        version=1,
        description="Fault injection for retries, dead-letter replay, timers and recovery.",
        input_type=FaultPlan,
        start="prepare",
        steps=(
            step("prepare", prepare, next="cool_down"),
            sleep(
                "cool_down",
                duration=lambda plan: timedelta(seconds=plan.sleep_seconds),
                next="flaky",
            ),
            step(
                "flaky",
                flaky,
                next="await_go",
                retry=RetryPolicy(max_attempts=3, initial_backoff_seconds=2.0),
            ),
            wait_for_signal("await_go", "go", next="finish"),
            step("finish", finish, next=None),
        ),
        signals={"go": GoSignal},
        labels=lambda plan: {"mode": plan.mode},
    )
)
