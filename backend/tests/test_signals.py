"""Signal steps: delivery, buffering for later steps, and refusals."""

import pytest
from engine import events as ev
from engine.errors import InvalidInput, RunNotActive, SignalNotExpected, UnknownSignal
from engine.models import Event, RunStatus, Signal, Task
from engine.runtime import create_run, deliver_signal

from tests.support import application, event_types, reload, work_until_idle


def approve(run_id, note="looks good"):
    return deliver_signal(run_id, "review", {"decision": "approve", "note": note}, actor="reviewer")


@pytest.mark.django_db
def test_signal_is_accepted_while_the_run_waits_for_it():
    run, _ = create_run("application_pipeline", application(), actor="test")
    assert work_until_idle() == ["advanced", "advanced"]
    assert reload(run.id).status == RunStatus.WAITING
    assert ev.SIGNAL_AWAITED in event_types(run.id)

    assert approve(run.id) == "accepted"
    assert work_until_idle() == ["advanced", "completed"]
    run = reload(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert run.outcome == "approved"
    received = list(Event.objects.filter(run=run, type=ev.SIGNAL_RECEIVED).order_by("seq"))
    assert len(received) == 1 and received[0].data["buffered"] is False
    assert received[0].data["actor"] == "reviewer"


@pytest.mark.django_db
def test_signal_sent_before_its_wait_step_is_buffered_and_consumed_on_arrival():
    run, _ = create_run("application_pipeline", application(), actor="test")
    assert approve(run.id) == "buffered"
    assert Signal.objects.filter(run=run, consumed_at__isnull=True).count() == 1

    assert work_until_idle()[-1] == "completed"  # the wait never blocks
    run = reload(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert run.outcome == "approved"
    assert ev.SIGNAL_BUFFERED in event_types(run.id)
    consumed = Signal.objects.get(run=run)
    assert consumed.consumed_at is not None
    assert consumed.consumed_by is not None and consumed.consumed_by.step == "review"
    assert Task.objects.get(pk=consumed.consumed_by_id).status == "succeeded"


@pytest.mark.django_db
def test_signal_for_a_step_that_has_already_passed_is_refused():
    run, _ = create_run("application_pipeline", application(), actor="test")
    work_until_idle()
    assert approve(run.id) == "accepted"
    # The run now sits on "decide". No later step waits for review, so a second one is refused.
    with pytest.raises(SignalNotExpected):
        approve(run.id)


@pytest.mark.django_db
def test_unknown_signal_name_is_rejected():
    run, _ = create_run("application_pipeline", application(), actor="test")
    with pytest.raises(UnknownSignal, match="does not declare"):
        deliver_signal(run.id, "approve-me", {"decision": "approve"}, actor="x")


@pytest.mark.django_db
def test_signal_payload_is_validated_against_its_type():
    run, _ = create_run("application_pipeline", application(), actor="test")
    work_until_idle()
    with pytest.raises(InvalidInput, match="decision must be"):
        deliver_signal(run.id, "review", {"decision": "maybe"}, actor="x")
    with pytest.raises(InvalidInput):
        deliver_signal(run.id, "review", {"decision": "approve", "extra": 1}, actor="x")
    assert reload(run.id).status == RunStatus.WAITING  # a bad payload changes nothing


@pytest.mark.django_db
def test_signals_to_a_finished_run_are_refused():
    run, _ = create_run("application_pipeline", application(), actor="test")
    work_until_idle()
    approve(run.id)
    work_until_idle()
    assert reload(run.id).status == RunStatus.SUCCEEDED
    with pytest.raises(RunNotActive):
        approve(run.id)
