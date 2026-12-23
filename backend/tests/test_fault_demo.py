"""Fault-injection workflow: transient faults retry, permanent faults dead-letter."""

import pytest
from engine import events as ev
from engine.models import Attempt, RunStatus
from engine.runtime import create_run, replay_run

from tests.support import drive, event_types, fault_plan, reload, run_fault_to_completion


def flaky_attempts(run_id):
    return list(
        Attempt.objects.filter(run_id=run_id, task__step="flaky")
        .order_by("number")
        .values_list("number", "outcome")
    )


@pytest.mark.django_db
def test_healthy_run_finishes_on_its_first_attempt():
    run, _ = create_run("fault_demo", fault_plan(mode="ok"))
    run = run_fault_to_completion(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert run.state["finish"]["attempts_used"] == 1
    assert flaky_attempts(run.id) == [(1, "succeeded")]


@pytest.mark.django_db
def test_transient_faults_are_retried_until_the_step_survives():
    run, _ = create_run("fault_demo", fault_plan(mode="transient", failing_attempts=2))
    run = run_fault_to_completion(run.id)
    assert run.status == RunStatus.SUCCEEDED
    assert flaky_attempts(run.id) == [(1, "failed"), (2, "failed"), (3, "succeeded")]
    assert run.state["finish"]["attempts_used"] == 3
    assert ev.RETRY_SCHEDULED in event_types(run.id)


@pytest.mark.django_db
def test_faults_outlasting_the_budget_dead_letter_the_run():
    run, _ = create_run("fault_demo", fault_plan(mode="transient", failing_attempts=5))
    run = drive(run.id)
    assert run.status == RunStatus.DEAD_LETTERED
    assert flaky_attempts(run.id) == [(1, "failed"), (2, "failed"), (3, "failed")]


@pytest.mark.django_db
def test_permanent_faults_dead_letter_at_once_and_stay_dead_after_replay():
    run, _ = create_run("fault_demo", fault_plan(mode="permanent"))
    run = drive(run.id)
    assert run.status == RunStatus.DEAD_LETTERED
    assert flaky_attempts(run.id) == [(1, "permanent_failure")]
    assert "permanent fault injected" in reload(run.id).last_error

    replay_run(run.id, actor="operator")
    run = drive(run.id)
    assert run.status == RunStatus.DEAD_LETTERED  # replay cannot fix a permanent fault
    assert flaky_attempts(run.id) == [(1, "permanent_failure"), (2, "permanent_failure")]
