"""Workflow definitions: a graph of typed steps, validated when the module is imported.

A workflow is a directed graph with one start step. Each step is one of:

* ``step``: a handler ``(ctx, value) -> output``. The handler's annotated parameter type is the
  type it accepts, and its return annotation is the type it produces.
* ``sleep``: a durable timer. It passes its input through unchanged and fires after a delay.
* ``wait_for_signal``: blocks until a named signal arrives. The signal's payload type is the
  step's output type.

Edges are typed. Every step receives exactly one incoming type, and every edge must agree with
it. The start step receives the workflow input type. Validation rejects unknown targets,
unreachable steps, conflicting incoming types and handlers whose annotation does not accept
what the graph feeds them. This happens at import, so a broken graph never reaches a worker.
"""

from __future__ import annotations

import enum
import inspect
import types
import typing
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Union

from .codec import type_name
from .errors import RoutingError, UnknownStep, WorkflowDefinitionError

_NONE = type(None)
MAX_STEP_NAME = 64


class StepKind(enum.Enum):
    STEP = "step"
    SLEEP = "sleep"
    WAIT = "wait"


@dataclass(frozen=True)
class RetryPolicy:
    """Retry budget and exponential backoff for one step.

    Retry ``n`` (1-based) waits ``initial * multiplier ** (n - 1)`` seconds, capped at
    ``max_backoff_seconds``. Jitter then removes up to ``jitter`` of that delay at random, so
    runs that failed together do not retry together. The engine's BACKOFF_SCALE multiplies all
    delays.
    """

    max_attempts: int = 3
    initial_backoff_seconds: float = 1.0
    max_backoff_seconds: float = 60.0
    multiplier: float = 2.0
    jitter: float = 0.5

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise WorkflowDefinitionError("RetryPolicy.max_attempts must be at least 1")
        if self.initial_backoff_seconds <= 0:
            raise WorkflowDefinitionError("RetryPolicy.initial_backoff_seconds must be positive")
        if self.max_backoff_seconds < self.initial_backoff_seconds:
            raise WorkflowDefinitionError(
                "RetryPolicy.max_backoff_seconds is below the initial delay"
            )
        if self.multiplier < 1:
            raise WorkflowDefinitionError("RetryPolicy.multiplier must be at least 1")
        if not 0 <= self.jitter <= 1:
            raise WorkflowDefinitionError("RetryPolicy.jitter must be between 0 and 1")

    def delay_seconds(self, failed_attempt: int, scale: float, random_fraction: float) -> float:
        """Delay before the attempt that follows ``failed_attempt``.

        ``random_fraction`` is a uniform value in [0, 1). It is a parameter so the function is
        deterministic under test.
        """
        base = min(
            self.max_backoff_seconds,
            self.initial_backoff_seconds * self.multiplier ** (failed_attempt - 1),
        )
        return scale * base * (1 - self.jitter + self.jitter * random_fraction)


@dataclass(frozen=True)
class Branch:
    """Choose the next step from the output. ``cases`` maps a label to a step name or ``None``."""

    choose: Callable[[Any], str]
    cases: Mapping[str, str | None]

    def __post_init__(self) -> None:
        if not self.cases:
            raise WorkflowDefinitionError("a Branch needs at least one case")


Route = str | Branch | None


@dataclass(frozen=True)
class StepDef:
    name: str
    kind: StepKind
    next: Route
    handler: Callable[[Any, Any], Any] | None = None
    input_type: Any = None
    output_type: Any = None
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    signal: str | None = None
    duration: Callable[[Any], timedelta] | None = None


def step(
    name: str,
    handler: Callable[[Any, Any], Any],
    *,
    next: Route,  # noqa: A002 - reads naturally at call sites
    retry: RetryPolicy | None = None,
) -> StepDef:
    """Build a handler step. Types come from the handler's annotations."""
    params = list(inspect.signature(handler).parameters)
    if len(params) != 2:
        raise WorkflowDefinitionError(f"step {name!r}: handler must take (ctx, value)")
    hints = typing.get_type_hints(handler)
    if params[1] not in hints or "return" not in hints:
        raise WorkflowDefinitionError(
            f"step {name!r}: handler needs a value annotation and a return annotation"
        )
    return StepDef(
        name=name,
        kind=StepKind.STEP,
        next=next,
        handler=handler,
        input_type=hints[params[1]],
        output_type=hints["return"],
        retry=retry or RetryPolicy(),
    )


def sleep(name: str, duration: Callable[[Any], timedelta], *, next: Route) -> StepDef:  # noqa: A002
    """A durable timer. ``duration`` receives the decoded run input."""
    return StepDef(name=name, kind=StepKind.SLEEP, next=next, duration=duration)


def wait_for_signal(name: str, signal: str, *, next: Route) -> StepDef:  # noqa: A002
    """Block until ``signal`` is delivered. Signals sent earlier are buffered and consumed."""
    return StepDef(name=name, kind=StepKind.WAIT, next=next, signal=signal)


def _successors(definition: StepDef) -> list[str]:
    route = definition.next
    if route is None:
        return []
    if isinstance(route, str):
        return [route]
    return [target for target in route.cases.values() if target is not None]


def _accepts(declared: Any, actual: Any) -> bool:
    if declared is Any or actual is Any or declared == actual:
        return True
    if declared is float and actual is int:
        return True
    members = _union(declared)
    if members is not None:
        return any(_accepts(member, actual) for member in members)
    return False


def _union(tp: Any) -> tuple[Any, ...] | None:
    origin = typing.get_origin(tp)
    if origin is Union or origin is types.UnionType:
        return typing.get_args(tp)
    return None


@dataclass(frozen=True)
class Workflow:
    name: str
    version: int
    input_type: Any
    start: str
    steps: tuple[StepDef, ...]
    signals: Mapping[str, Any] = field(default_factory=dict)
    labels: Callable[[Any], Mapping[str, str]] | None = None
    description: str = ""
    _by_name: dict[str, StepDef] = field(
        init=False, repr=False, compare=False, default_factory=dict
    )
    _in_types: dict[str, Any] = field(init=False, repr=False, compare=False, default_factory=dict)
    _out_types: dict[str, Any] = field(init=False, repr=False, compare=False, default_factory=dict)
    _reach: dict[str, frozenset[str]] = field(
        init=False, repr=False, compare=False, default_factory=dict
    )

    def __post_init__(self) -> None:
        if not self.name or len(self.name) > 64:
            raise WorkflowDefinitionError("workflow name must be 1-64 characters")
        if self.version < 1:
            raise WorkflowDefinitionError("workflow version starts at 1")
        index: dict[str, StepDef] = {}
        for definition in self.steps:
            if not definition.name or len(definition.name) > MAX_STEP_NAME:
                raise WorkflowDefinitionError(f"{self.name}: invalid step name {definition.name!r}")
            if definition.name in index:
                raise WorkflowDefinitionError(f"{self.name}: duplicate step {definition.name!r}")
            index[definition.name] = definition
        if self.start not in index:
            raise WorkflowDefinitionError(f"{self.name}: start step {self.start!r} does not exist")
        for definition in self.steps:
            self._check_step(definition, index)
        in_types, out_types = self._propagate_types(index)
        unreachable = sorted(set(index) - set(in_types))
        if unreachable:
            raise WorkflowDefinitionError(
                f"{self.name}: steps are unreachable from {self.start!r}: {', '.join(unreachable)}"
            )
        self._by_name.update(index)
        self._in_types.update(in_types)
        self._out_types.update(out_types)
        self._reach.update(self._reachability(index))

    def _check_step(self, definition: StepDef, index: Mapping[str, StepDef]) -> None:
        where = f"{self.name}.{definition.name}"
        route = definition.next
        if isinstance(route, str) and route not in index:
            raise WorkflowDefinitionError(f"{where}: next step {route!r} does not exist")
        if isinstance(route, Branch):
            for label, target in route.cases.items():
                if target is not None and target not in index:
                    raise WorkflowDefinitionError(
                        f"{where}: case {label!r} targets missing step {target!r}"
                    )
        if definition.kind is StepKind.STEP:
            if definition.handler is None or definition.output_type is None:
                raise WorkflowDefinitionError(f"{where}: handler steps need a handler")
            if definition.signal is not None or definition.duration is not None:
                raise WorkflowDefinitionError(f"{where}: handler steps take no signal or duration")
        elif definition.kind is StepKind.WAIT:
            if definition.signal not in self.signals:
                raise WorkflowDefinitionError(
                    f"{where}: signal {definition.signal!r} is not declared"
                )
            if definition.handler is not None or definition.duration is not None:
                raise WorkflowDefinitionError(f"{where}: wait steps take only a signal")
        elif definition.kind is StepKind.SLEEP:
            if definition.duration is None:
                raise WorkflowDefinitionError(f"{where}: sleep steps need a duration")
            if definition.handler is not None or definition.signal is not None:
                raise WorkflowDefinitionError(f"{where}: sleep steps take only a duration")

    def _propagate_types(
        self, index: Mapping[str, StepDef]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        in_types: dict[str, Any] = {self.start: self.input_type}
        out_types: dict[str, Any] = {}
        queue: deque[str] = deque([self.start])
        while queue:
            name = queue.popleft()
            definition = index[name]
            incoming = in_types[name]
            if definition.kind is StepKind.STEP:
                if not _accepts(definition.input_type, incoming):
                    raise WorkflowDefinitionError(
                        f"{self.name}.{name} accepts {type_name(definition.input_type)} "
                        f"but the graph feeds it {type_name(incoming)}"
                    )
                outgoing = definition.output_type
            elif definition.kind is StepKind.WAIT:
                outgoing = self.signals[definition.signal]
            else:
                outgoing = incoming
            out_types[name] = outgoing
            for target in _successors(definition):
                if target in in_types:
                    if in_types[target] != outgoing:
                        raise WorkflowDefinitionError(
                            f"{self.name}.{target} receives {type_name(in_types[target])} from one "
                            f"edge and {type_name(outgoing)} from another"
                        )
                    continue
                in_types[target] = outgoing
                queue.append(target)
        return in_types, out_types

    def _reachability(self, index: Mapping[str, StepDef]) -> dict[str, frozenset[str]]:
        reach: dict[str, frozenset[str]] = {}
        for name in index:
            seen: set[str] = {name}
            queue: deque[str] = deque([name])
            while queue:
                current = queue.popleft()
                for target in _successors(index[current]):
                    if target not in seen:
                        seen.add(target)
                        queue.append(target)
            reach[name] = frozenset(seen)
        return reach

    def step(self, name: str) -> StepDef:
        try:
            return self._by_name[name]
        except KeyError as exc:
            raise UnknownStep(f"{self.name} has no step {name!r}") from exc

    def input_type_of(self, name: str) -> Any:
        return self._in_types[name]

    def output_type_of(self, name: str) -> Any:
        return self._out_types[name]

    def next_step(self, name: str, output: Any) -> str | None:
        """Return the step that follows ``name`` for this output, or ``None`` to end the run."""
        route = self.step(name).next
        if route is None:
            return None
        if isinstance(route, str):
            return route
        try:
            label = route.choose(output)
        except Exception as exc:
            raise RoutingError(f"routing from {name!r} failed: {exc}") from exc
        if label not in route.cases:
            raise RoutingError(f"routing from {name!r} produced unknown case {label!r}")
        return route.cases[label]

    def can_consume_later(self, name: str, signal: str) -> bool:
        """True if a wait step for ``signal`` is ``name`` itself or reachable from it."""
        return any(
            self._by_name[target].kind is StepKind.WAIT and self._by_name[target].signal == signal
            for target in self._reach[name]
        )

    def labels_for(self, typed_input: Any) -> dict[str, str]:
        if self.labels is None:
            return {}
        return {str(key): str(value) for key, value in self.labels(typed_input).items()}

    def describe(self) -> dict[str, Any]:
        steps = []
        for definition in self.steps:
            route = definition.next
            if isinstance(route, Branch):
                next_value: Any = {"cases": dict(route.cases)}
            else:
                next_value = route
            steps.append(
                {
                    "name": definition.name,
                    "kind": definition.kind.value,
                    "input_type": type_name(self._in_types[definition.name]),
                    "output_type": type_name(self._out_types[definition.name]),
                    "max_attempts": definition.retry.max_attempts
                    if definition.kind is StepKind.STEP
                    else None,
                    "signal": definition.signal,
                    "next": next_value,
                }
            )
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "start": self.start,
            "input_type": type_name(self.input_type),
            "signals": {name: type_name(tp) for name, tp in self.signals.items()},
            "steps": steps,
        }
