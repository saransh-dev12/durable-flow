"""Three trivial steps. Used by the benchmark and the concurrency tests to measure the engine."""

from __future__ import annotations

from dataclasses import dataclass

from engine.context import StepContext
from engine.definitions import Workflow, step
from engine.registry import register


@dataclass(frozen=True)
class ChainInput:
    tag: str = ""


@dataclass(frozen=True)
class Beat:
    index: int


def first(ctx: StepContext, value: ChainInput) -> Beat:
    return Beat(index=1)


def second(ctx: StepContext, value: Beat) -> Beat:
    return Beat(index=value.index + 1)


def third(ctx: StepContext, value: Beat) -> Beat:
    return Beat(index=value.index + 1)


BENCH_CHAIN = register(
    Workflow(
        name="bench_chain",
        version=1,
        description="Three no-op steps for measuring claim and commit throughput.",
        input_type=ChainInput,
        start="one",
        steps=(
            step("one", first, next="two"),
            step("two", second, next="three"),
            step("three", third, next=None),
        ),
    )
)
