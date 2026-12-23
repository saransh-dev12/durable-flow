from dataclasses import dataclass
from datetime import timedelta

import pytest
from engine.definitions import Branch, RetryPolicy, StepKind, Workflow, sleep, step, wait_for_signal
from engine.errors import RoutingError, WorkflowDefinitionError


@dataclass(frozen=True)
class In:
    value: int


@dataclass(frozen=True)
class Mid:
    doubled: int


@dataclass(frozen=True)
class Out:
    text: str


@dataclass(frozen=True)
class Approval:
    decision: str


def double(ctx, value: In) -> Mid:
    return Mid(value.value * 2)


def describe(ctx, value: Mid) -> Out:
    return Out(str(value.doubled))


def needs_out(ctx, value: Out) -> Out:
    return value


def finish(ctx, value: Approval) -> Out:
    return Out(value.decision)


def graph(*steps, signals=None, start="double"):
    return Workflow(
        name="defs_test",
        version=1,
        input_type=In,
        start=start,
        steps=tuple(steps),
        signals=signals or {},
    )


def valid_steps():
    return (
        step("double", double, next="pause"),
        sleep("pause", duration=lambda _: timedelta(seconds=1), next="await"),
        wait_for_signal("await", "approve", next="finish"),
        step("finish", finish, next=None),
    )


def test_valid_graph_propagates_types_through_timers_and_waits():
    wf = graph(*valid_steps(), signals={"approve": Approval})
    assert wf.input_type_of("double") == In
    assert wf.input_type_of("pause") == Mid
    assert wf.output_type_of("pause") == Mid  # a timer passes its value through
    assert wf.input_type_of("await") == Mid
    assert wf.output_type_of("await") == Approval
    assert wf.input_type_of("finish") == Approval
    assert wf.step("await").kind is StepKind.WAIT


def test_unknown_next_step_is_rejected():
    with pytest.raises(WorkflowDefinitionError, match="does not exist"):
        graph(step("double", double, next="nowhere"))


def test_unreachable_steps_are_rejected():
    with pytest.raises(WorkflowDefinitionError, match="unreachable.*orphan"):
        graph(
            step("double", double, next=None),
            step("orphan", describe, next=None),
        )


def test_handler_that_does_not_accept_the_fed_type_is_rejected():
    with pytest.raises(WorkflowDefinitionError, match="accepts Out but the graph feeds it Mid"):
        graph(
            step("double", double, next="needs"),
            step("needs", needs_out, next=None),
        )


def test_branch_targets_must_accept_the_type_routed_to_them():
    with pytest.raises(WorkflowDefinitionError, match="accepts Out"):
        graph(
            step(
                "double", double, next=Branch(choose=lambda m: "a", cases={"a": "one", "b": "two"})
            ),
            step("one", describe, next=None),
            step("two", needs_out, next=None),
        )


def test_undeclared_signal_is_rejected():
    with pytest.raises(WorkflowDefinitionError, match="signal 'approve' is not declared"):
        graph(*valid_steps())


def test_duplicate_step_names_are_rejected():
    with pytest.raises(WorkflowDefinitionError, match="duplicate step"):
        graph(
            step("double", double, next=None),
            step("double", double, next=None),
        )


def test_handler_must_declare_value_and_return_types():
    def untyped(ctx, value):
        return value

    with pytest.raises(WorkflowDefinitionError, match="annotation"):
        step("bad", untyped, next=None)


def test_routing_to_an_undefined_case_is_a_permanent_error():
    wf = graph(
        step(
            "double",
            double,
            next=Branch(choose=lambda m: "maybe", cases={"yes": None, "no": None}),
        ),
    )
    with pytest.raises(RoutingError, match="unknown case 'maybe'"):
        wf.next_step("double", Mid(2))


def test_reachability_tells_whether_a_signal_can_still_be_consumed():
    wf = graph(*valid_steps(), signals={"approve": Approval})
    assert wf.can_consume_later("double", "approve")
    assert wf.can_consume_later("await", "approve")
    assert not wf.can_consume_later("finish", "approve")


def test_retry_delays_are_exponential_capped_and_jittered_within_bounds():
    policy = RetryPolicy(
        max_attempts=5, initial_backoff_seconds=1, max_backoff_seconds=10, multiplier=2, jitter=0.5
    )
    assert policy.delay_seconds(1, 1.0, 0.0) == pytest.approx(0.5)
    assert policy.delay_seconds(1, 1.0, 1.0) == pytest.approx(1.0)
    assert policy.delay_seconds(4, 1.0, 0.0) == pytest.approx(4.0)  # 8 * (1 - 0.5)
    assert policy.delay_seconds(9, 1.0, 0.0) == pytest.approx(5.0)  # capped at 10, then halved
    assert policy.delay_seconds(4, 0.5, 0.0) == pytest.approx(
        2.0
    )  # the scale applies to all delays


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_attempts": 0},
        {"initial_backoff_seconds": 0},
        {"max_backoff_seconds": 0.5, "initial_backoff_seconds": 1},
        {"multiplier": 0.5},
        {"jitter": 2},
    ],
)
def test_invalid_retry_policies_are_rejected(kwargs):
    with pytest.raises(WorkflowDefinitionError):
        RetryPolicy(**kwargs)


def test_describe_lists_the_graph_for_the_console():
    wf = graph(*valid_steps(), signals={"approve": Approval})
    described = wf.describe()
    names = [s["name"] for s in described["steps"]]
    assert names == ["double", "pause", "await", "finish"]
    assert described["signals"] == {"approve": "Approval"}
    assert described["steps"][0]["output_type"] == "Mid"
