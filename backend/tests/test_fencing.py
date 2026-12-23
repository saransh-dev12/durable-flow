"""Fencing: a worker whose lease was reclaimed can never change the run."""

import pytest
from engine import events as ev
from engine.codec import encode
from engine.models import Attempt, Event, RunStatus
from engine.runtime import (
    Outcome,
    claim_next,
    commit_failure,
    commit_success,
    create_run,
    heartbeat,
)

from tests.probe_workflows import ProbeOut
from tests.support import LEASE_SECONDS, event_types, expire_lease, reload


def probe_result(attempt: int) -> tuple[ProbeOut, object]:
    value = ProbeOut(attempt=attempt)
    return value, encode(ProbeOut, value)


@pytest.mark.django_db
def test_stale_commit_after_reclaim_is_refused_and_leaves_run_unchanged():
    run, _ = create_run("test_retry_probe", {})
    stale = claim_next("worker-x", LEASE_SECONDS)
    expire_lease(run.id)
    reclaimed = claim_next("worker-y", LEASE_SECONDS)
    assert (stale.fence, reclaimed.fence) == (1, 2)

    value, encoded = probe_result(2)
    assert commit_success(reclaimed, output=value, encoded=encoded) == Outcome.ADVANCED

    stale_value, stale_encoded = probe_result(1)
    assert commit_success(stale, output=stale_value, encoded=stale_encoded) == Outcome.STALE

    run = reload(run.id)
    assert run.state == {"probe": {"attempt": 2}}  # the stale output was never recorded
    assert ev.STALE_COMMIT_REJECTED in event_types(run.id)
    assert run.event_seq == len(event_types(run.id))  # the rejection is part of the history


@pytest.mark.django_db
def test_rejected_commit_records_both_fences_for_the_operator():
    run, _ = create_run("test_retry_probe", {})
    stale = claim_next("worker-x", LEASE_SECONDS)
    expire_lease(run.id)
    claim_next("worker-y", LEASE_SECONDS)
    value, encoded = probe_result(1)
    assert commit_success(stale, output=value, encoded=encoded) == Outcome.STALE

    event = Event.objects.get(run_id=run.id, type=ev.STALE_COMMIT_REJECTED)
    assert event.data["offered_fence"] == 1
    assert event.data["current_fence"] == 2
    assert event.data["worker"] == "worker-x"
    assert event.data["current_status"] == "claimed"


@pytest.mark.django_db
def test_stale_heartbeat_reports_the_lease_as_lost():
    run, _ = create_run("test_retry_probe", {})
    stale = claim_next("worker-x", LEASE_SECONDS)
    expire_lease(run.id)
    current = claim_next("worker-y", LEASE_SECONDS)

    assert heartbeat(stale, LEASE_SECONDS).alive is False
    assert heartbeat(current, LEASE_SECONDS).alive is True


@pytest.mark.django_db
def test_stale_failure_cannot_schedule_a_retry():
    run, _ = create_run("test_retry_probe", {})
    stale = claim_next("worker-x", LEASE_SECONDS)
    expire_lease(run.id)
    claim_next("worker-y", LEASE_SECONDS)

    assert commit_failure(stale, error="late failure", permanent=False) == Outcome.STALE
    run = reload(run.id)
    assert run.status == RunStatus.RUNNING
    assert ev.RETRY_SCHEDULED not in event_types(run.id)
    assert ev.STEP_FAILED not in event_types(run.id)


@pytest.mark.django_db
def test_reclaimed_attempt_is_recorded_as_lease_expired_and_the_new_one_succeeds():
    run, _ = create_run("test_retry_probe", {})
    stale = claim_next("worker-x", LEASE_SECONDS)
    expire_lease(run.id)
    reclaimed = claim_next("worker-y", LEASE_SECONDS)
    value, encoded = probe_result(2)
    commit_success(reclaimed, output=value, encoded=encoded)

    rows = list(
        Attempt.objects.filter(run_id=run.id, task__step="probe")
        .order_by("number")
        .values_list("number", "outcome", "worker_id")
    )
    assert rows == [(1, "lease_expired", "worker-x"), (2, "succeeded", "worker-y")]
    assert stale.attempt == 1 and reclaimed.attempt == 2


@pytest.mark.django_db
def test_the_same_attempt_cannot_commit_twice():
    run, _ = create_run("test_retry_probe", {})
    claim = claim_next("worker-x", LEASE_SECONDS)
    value, encoded = probe_result(1)
    assert commit_success(claim, output=value, encoded=encoded) == Outcome.ADVANCED
    assert commit_success(claim, output=value, encoded=encoded) == Outcome.STALE
    assert event_types(run.id).count(ev.STEP_SUCCEEDED) == 1
