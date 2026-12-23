"""Durable timers: a run sleeps in the database and resumes only when its timer is due."""

from datetime import timedelta

import pytest
from django.utils import timezone
from engine import events as ev
from engine.models import RunStatus, Task
from engine.runtime import cancel_run, create_run, deliver_signal

from tests.support import event_types, reload, work_until_idle


def plan(**overrides):
    base = {
        "mode": "ok",
        "failing_attempts": 2,
        "hang_attempts": 1,
        "hold_seconds": 0.0,
        "sleep_seconds": 0.0,
    }
    base.update(overrides)
    return base


@pytest.mark.django_db
def test_timer_holds_the_run_until_it_is_due_then_resumes():
    run, _ = create_run("fault_demo", plan(sleep_seconds=600))
    assert work_until_idle() == ["advanced"]  # prepare hands over to the timer

    run = reload(run.id)
    assert run.status == RunStatus.SLEEPING
    timer = Task.objects.get(pk=run.current_task_id)
    assert timer.step == "cool_down"
    assert timer.due_at > timezone.now() + timedelta(minutes=9)
    assert work_until_idle() == []  # nothing is due, so nothing runs early

    Task.objects.filter(pk=timer.pk).update(due_at=timezone.now() - timedelta(seconds=1))
    assert work_until_idle()[0] == "advanced"
    assert ev.TIMER_FIRED in event_types(run.id)

    assert work_until_idle() == []  # now waiting for the "go" signal
    assert reload(run.id).status == RunStatus.WAITING


@pytest.mark.django_db
def test_run_completes_after_its_timer_and_signal():
    run, _ = create_run("fault_demo", plan(sleep_seconds=0))
    work_until_idle()
    assert deliver_signal(run.id, "go", {"note": "ship it"}, actor="operator") == "accepted"
    work_until_idle()
    run = reload(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert run.outcome == "completed"
    assert run.state["finish"] == {"mode": "ok", "attempts_used": 1, "outcome": "completed"}


@pytest.mark.django_db
def test_cancelling_a_run_during_its_timer_means_the_timer_never_fires():
    run, _ = create_run("fault_demo", plan(sleep_seconds=600))
    work_until_idle()
    assert cancel_run(run.id, actor="operator") == "cancelled"
    Task.objects.filter(run=run).update(due_at=timezone.now() - timedelta(seconds=1))
    assert work_until_idle() == []
    assert reload(run.id).status == RunStatus.CANCELLED
    assert ev.TIMER_FIRED not in event_types(run.id)
