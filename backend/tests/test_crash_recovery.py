"""Real processes die or stall mid-step. Recovery must reclaim the work without a double commit.

These tests start worker processes, so they use the transactional database: the child processes
must see committed rows, and the test database is the one they are pointed at.
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from django.db import connection
from engine import events as ev
from engine.models import Attempt, Event, Run, RunStatus
from engine.runtime import create_run, deliver_signal
from engine.worker import drain

from tests.support import drive, fault_plan, reload

BACKEND = Path(__file__).resolve().parents[1]
LEASE_SECONDS = 2.0  # test settings
WAIT_FOR_LEASE = LEASE_SECONDS + 0.7


def child_env() -> dict[str, str]:
    db = connection.settings_dict
    url = f"postgres://{db['USER']}:{db['PASSWORD']}@{db['HOST']}:{db['PORT']}/{db['NAME']}"
    env = dict(os.environ)
    env.update(
        DATABASE_URL=url,
        DJANGO_SETTINGS_MODULE="config.settings.test",
        PYTHONUNBUFFERED="1",
    )
    return env


def wait_until(predicate, timeout=30.0, step=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(step)
    raise AssertionError("condition not met in time")


def flaky_attempts(run_id):
    return list(
        Attempt.objects.filter(run_id=run_id, task__step="flaky")
        .order_by("number")
        .values_list("number", "outcome", "worker_id")
    )


@pytest.mark.django_db(transaction=True)
def test_sigkill_during_a_step_is_recovered_by_lease_expiry():
    run, _ = create_run("fault_demo", fault_plan(mode="hang", hold_seconds=60))
    victim = subprocess.Popen(
        [sys.executable, "manage.py", "worker", "--worker-id", "victim", "--poll-seconds", "0.05"],
        cwd=BACKEND,
        env=child_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_until(
            lambda: Attempt.objects.filter(
                run_id=run.id, task__step="flaky", outcome="running"
            ).exists()
        )
    finally:
        victim.kill()  # SIGKILL: no cleanup, no final heartbeat, no commit
        victim.wait(timeout=10)

    time.sleep(WAIT_FOR_LEASE)  # the victim's lease runs out
    run = drive(run.id)  # the survivor reclaims the step and carries on
    assert run.status == RunStatus.WAITING
    assert deliver_signal(run.id, "go", {"note": "after crash"}, actor="tester") == "accepted"
    run = drive(run.id)

    assert run.status == RunStatus.SUCCEEDED
    rows = flaky_attempts(run.id)
    assert [(number, outcome) for number, outcome, _ in rows] == [
        (1, "lease_expired"),
        (2, "succeeded"),
    ]
    assert rows[0][2] == "victim"  # the killed process made the first attempt
    assert Event.objects.filter(run=run, type=ev.LEASE_EXPIRED).count() == 1
    assert Event.objects.filter(run=run, type=ev.STEP_SUCCEEDED, task__step="flaky").count() == 1
    assert run.state["finish"]["attempts_used"] == 2
    assert reload(run.id).event_seq == Event.objects.filter(run=run).count()


STALLED_WORKER = """
import json, os, signal, sys
import django
django.setup()
from engine.codec import encode
from engine.runtime import claim_next, commit_success
from workflows.bench_chain import Beat

claim = claim_next("stalled", float(sys.argv[1]))
print(json.dumps({"fence": claim.fence}), flush=True)
os.kill(os.getpid(), signal.SIGSTOP)  # frozen mid-attempt: no heartbeats, no commit
beat = Beat(index=1)
outcome = commit_success(claim, output=beat, encoded=encode(Beat, beat), outbox=())
print(json.dumps({"outcome": outcome}), flush=True)
"""


@pytest.mark.django_db(transaction=True)
def test_stalled_worker_that_wakes_up_after_reclaim_has_its_commit_refused():
    run, _ = create_run("bench_chain", {})
    env = child_env()
    stalled = subprocess.Popen(
        [sys.executable, "-c", STALLED_WORKER, str(LEASE_SECONDS)],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        claimed = json.loads(stalled.stdout.readline())
        assert claimed["fence"] == 1
        time.sleep(WAIT_FOR_LEASE)  # its lease expires while it is frozen

        stats = drain(
            worker_id="survivor", lease_seconds=30, heartbeat_seconds=5, poll_seconds=None
        )
        assert stats.outcomes["completed"] == 1
        assert reload(run.id).status == RunStatus.SUCCEEDED

        stalled.send_signal(signal.SIGCONT)
        outcome = json.loads(stalled.stdout.readline())
        assert outcome == {"outcome": "stale"}
    finally:
        stalled.kill()
        stalled.wait(timeout=10)

    rejected = Event.objects.get(run=run, type=ev.STALE_COMMIT_REJECTED)
    assert rejected.data["worker"] == "stalled"
    assert rejected.data["offered_fence"] == 1
    assert rejected.data["current_fence"] == 2
    first_step = [
        (row[0], row[1], row[2])
        for row in Attempt.objects.filter(run=run, task__step="one")
        .order_by("number")
        .values_list("number", "outcome", "worker_id")
    ]
    assert first_step == [(1, "lease_expired", "stalled"), (2, "succeeded", "survivor")]
    assert Event.objects.filter(run=run, type=ev.STEP_SUCCEEDED).count() == 3
    assert Run.objects.get(pk=run.id).event_seq == Event.objects.filter(run=run).count()
