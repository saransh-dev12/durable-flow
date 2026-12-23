"""Cancellation: immediate for idle runs, cooperative for running attempts."""

import pytest
from engine import events as ev
from engine.errors import RunNotActive
from engine.models import Attempt, RunStatus, Task, TaskStatus
from engine.runtime import (
    Outcome,
    cancel_run,
    claim_next,
    commit_success,
    create_run,
    heartbeat,
)

from tests.support import (
    LEASE_SECONDS,
    application,
    event_types,
    expire_lease,
    reload,
    work_until_idle,
)


@pytest.mark.django_db
def test_cancelling_a_waiting_run_finishes_it_at_once():
    run, _ = create_run("application_pipeline", application(), actor="test")
    work_until_idle()
    assert reload(run.id).status == RunStatus.WAITING

    assert cancel_run(run.id, actor="operator") == "cancelled"
    run = reload(run.id)
    assert run.status == RunStatus.CANCELLED
    assert run.current_task_id is None
    assert Task.objects.filter(run=run, status=TaskStatus.CANCELLED).count() == 1
    assert ev.CANCELLED in event_types(run.id)


@pytest.mark.django_db
def test_cancelling_a_running_attempt_is_honoured_at_its_commit():
    run, _ = create_run("bench_chain", {})
    claim = claim_next("worker-a", LEASE_SECONDS)

    assert cancel_run(run.id, actor="operator") == "cancel_requested"
    assert reload(run.id).cancel_requested is True
    assert heartbeat(claim, LEASE_SECONDS).cancel_requested is True  # the worker can see it

    outcome = commit_success(claim, output=None, encoded=None)
    assert outcome == Outcome.CANCELLED
    run = reload(run.id)
    assert run.status == RunStatus.CANCELLED
    assert Attempt.objects.get(run=run, number=1).outcome == "cancelled"
    assert work_until_idle() == []


@pytest.mark.django_db
def test_cancel_request_survives_a_lease_expiry_and_stops_the_retry():
    run, _ = create_run("test_retry_probe", {"fail_attempts": 99})
    claim_next("worker-a", LEASE_SECONDS)
    cancel_run(run.id, actor="operator")
    expire_lease(run.id)

    assert claim_next("worker-b", LEASE_SECONDS) is None
    run = reload(run.id)
    assert run.status == RunStatus.CANCELLED
    assert Attempt.objects.get(run=run, number=1).outcome == "lease_expired"
    assert ev.RETRY_SCHEDULED not in event_types(run.id)


@pytest.mark.django_db
def test_repeated_cancel_of_a_running_attempt_is_harmless():
    run, _ = create_run("bench_chain", {})
    claim_next("worker-a", LEASE_SECONDS)
    assert cancel_run(run.id, actor="operator") == "cancel_requested"
    assert cancel_run(run.id, actor="operator") == "cancel_requested"
    assert event_types(run.id).count(ev.CANCEL_REQUESTED) == 1


@pytest.mark.django_db
def test_finished_runs_cannot_be_cancelled():
    run, _ = create_run("bench_chain", {})
    work_until_idle()
    with pytest.raises(RunNotActive):
        cancel_run(run.id, actor="operator")


@pytest.mark.django_db
def test_dead_lettered_runs_can_be_cancelled_to_close_them():
    run, _ = create_run("test_retry_probe", {"permanent": True})
    work_until_idle()
    assert reload(run.id).status == RunStatus.DEAD_LETTERED
    assert cancel_run(run.id, actor="operator") == "cancelled"
    assert reload(run.id).status == RunStatus.CANCELLED
