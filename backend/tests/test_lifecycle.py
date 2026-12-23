"""Run lifecycle on the three-step chain: ordering, history and the append-only log."""

import pytest
from django.db import DatabaseError, transaction
from engine import events as ev
from engine.models import Event, RunStatus, Task, TaskStatus
from engine.runtime import create_run

from .support import attempt_rows, event_types, reload, work_until_idle

CHAIN_EVENTS = [
    ev.RUN_CREATED,
    ev.STEP_SCHEDULED,
    ev.ATTEMPT_STARTED,
    ev.STEP_SUCCEEDED,
    ev.STEP_SCHEDULED,
    ev.ATTEMPT_STARTED,
    ev.STEP_SUCCEEDED,
    ev.STEP_SCHEDULED,
    ev.ATTEMPT_STARTED,
    ev.STEP_SUCCEEDED,
    ev.RUN_SUCCEEDED,
]


@pytest.mark.django_db
def test_chain_runs_to_completion_with_ordered_history():
    run, replayed = create_run("bench_chain", {"tag": "t"}, actor="tester")
    assert replayed is False
    assert work_until_idle() == ["advanced", "advanced", "completed"]

    run = reload(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert run.outcome == "completed"
    assert run.current_task_id is None
    assert run.state == {"one": {"index": 1}, "two": {"index": 2}, "three": {"index": 3}}
    assert event_types(run.id) == CHAIN_EVENTS
    seqs = list(Event.objects.filter(run=run).order_by("seq").values_list("seq", flat=True))
    assert seqs == list(range(1, len(CHAIN_EVENTS) + 1))
    assert run.event_seq == len(CHAIN_EVENTS)
    assert attempt_rows(run.id) == [(1, "succeeded")] * 3
    assert set(Task.objects.filter(run=run).values_list("status", flat=True)) == {
        TaskStatus.SUCCEEDED
    }


@pytest.mark.django_db
def test_started_run_stays_queued_until_a_worker_claims_it():
    run, _ = create_run("bench_chain", {})
    assert reload(run.id).status == RunStatus.QUEUED
    assert event_types(run.id) == [ev.RUN_CREATED, ev.STEP_SCHEDULED]
    work_until_idle()
    assert reload(run.id).status == RunStatus.SUCCEEDED


@pytest.mark.django_db
def test_event_history_cannot_be_updated_or_deleted_even_with_raw_sql():
    run, _ = create_run("bench_chain", {})
    work_until_idle()
    first = Event.objects.filter(run=run).order_by("seq").first()

    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        Event.objects.filter(pk=first.pk).update(type="tampered")
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        Event.objects.filter(pk=first.pk).delete()

    assert Event.objects.get(pk=first.pk).type == ev.RUN_CREATED
