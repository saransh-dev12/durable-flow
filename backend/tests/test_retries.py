"""Retries, backoff, dead-letter, lease-expiry budgets and manual replay."""

import pytest
from engine import events as ev
from engine.errors import RunNotActive
from engine.models import Attempt, Event, RunStatus, Task, TaskStatus
from engine.runtime import claim_next, create_run, replay_run

from tests.support import LEASE_SECONDS, drive, event_types, expire_lease, reload, work_until_idle


def probe_attempts(run_id):
    return list(
        Attempt.objects.filter(run_id=run_id, task__step="probe")
        .order_by("number")
        .values_list("number", "outcome")
    )


def last_event(run_id, event_type):
    return Event.objects.filter(run_id=run_id, type=event_type).order_by("seq").last()


@pytest.mark.django_db
def test_transient_failures_are_retried_until_success():
    run, _ = create_run("test_retry_probe", {"fail_attempts": 2})
    run = drive(run.id)

    assert run.status == RunStatus.SUCCEEDED
    assert probe_attempts(run.id) == [(1, "failed"), (2, "failed"), (3, "succeeded")]
    types = event_types(run.id)
    assert types.count(ev.STEP_FAILED) == 2
    assert types.count(ev.RETRY_SCHEDULED) == 2
    assert types.count(ev.STEP_SUCCEEDED) == 2  # probe and tail


@pytest.mark.django_db
def test_retry_delays_grow_exponentially_within_jitter_bounds():
    # Test settings use BACKOFF_SCALE=0.01 and jitter 0.5, so retry 1 waits 0.005-0.01s and
    # retry 2 waits 0.01-0.02s (initial 1s, multiplier 2).
    run, _ = create_run("test_retry_probe", {"fail_attempts": 2})
    drive(run.id)
    retries = list(Event.objects.filter(run_id=run.id, type=ev.RETRY_SCHEDULED).order_by("seq"))
    assert len(retries) == 2
    assert 0.005 <= retries[0].data["delay_seconds"] <= 0.01
    assert 0.01 <= retries[1].data["delay_seconds"] <= 0.02


@pytest.mark.django_db
def test_permanent_failure_dead_letters_without_retrying():
    run, _ = create_run("test_retry_probe", {"permanent": True})
    assert work_until_idle() == ["dead_lettered"]

    run = reload(run.id)
    assert run.status == RunStatus.DEAD_LETTERED
    assert "permanent probe failure" in run.last_error
    assert probe_attempts(run.id) == [(1, "permanent_failure")]
    task = Task.objects.get(pk=run.current_task_id)
    assert task.status == TaskStatus.DEAD
    assert last_event(run.id, ev.DEAD_LETTERED).data["reason"] == "permanent failure"


@pytest.mark.django_db
def test_exhausted_retry_budget_dead_letters_after_max_attempts():
    run, _ = create_run("test_retry_probe", {"fail_attempts": 99})
    run = drive(run.id)

    assert run.status == RunStatus.DEAD_LETTERED
    assert probe_attempts(run.id) == [(1, "failed"), (2, "failed"), (3, "failed")]
    dead = last_event(run.id, ev.DEAD_LETTERED)
    assert dead.data == {"reason": "attempts exhausted", "attempts": 3}


@pytest.mark.django_db
def test_replay_gives_a_fresh_budget_and_the_run_completes():
    run, _ = create_run("test_retry_probe", {"fail_attempts": 3})
    run = drive(run.id)
    assert run.status == RunStatus.DEAD_LETTERED
    assert probe_attempts(run.id) == [(1, "failed"), (2, "failed"), (3, "failed")]

    replay_run(run.id, actor="operator")
    task = Task.objects.get(pk=reload(run.id).current_task_id)
    assert task.max_attempts == 6  # three spent plus a budget of three
    assert reload(run.id).status == RunStatus.QUEUED

    run = drive(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert probe_attempts(run.id)[-1] == (4, "succeeded")
    assert last_event(run.id, ev.REPLAYED).data["actor"] == "operator"


@pytest.mark.django_db
def test_only_dead_lettered_runs_can_be_replayed():
    run, _ = create_run("bench_chain", {})
    work_until_idle()
    with pytest.raises(RunNotActive):
        replay_run(run.id, actor="operator")


@pytest.mark.django_db
def test_lease_expiry_on_the_final_attempt_dead_letters_the_run():
    run, _ = create_run("test_retry_probe", {})
    for _ in range(3):  # max_attempts is 3; each claim is abandoned until its lease expires
        assert claim_next("crashy", LEASE_SECONDS) is not None
        expire_lease(run.id)
    assert claim_next("crashy", LEASE_SECONDS) is None

    run = reload(run.id)
    assert run.status == RunStatus.DEAD_LETTERED
    assert probe_attempts(run.id) == [
        (1, "lease_expired"),
        (2, "lease_expired"),
        (3, "lease_expired"),
    ]
    assert (
        last_event(run.id, ev.DEAD_LETTERED).data["reason"] == "lease expired on the final attempt"
    )
    assert event_types(run.id).count(ev.LEASE_EXPIRED) == 3
