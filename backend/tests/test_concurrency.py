"""Many workers at once on one PostgreSQL database: nothing claimed, committed or lost twice."""

import threading

import pytest
from django.db import connection
from engine import events as ev
from engine.errors import RunNotActive, SignalNotExpected
from engine.models import Attempt, Event, Run, RunStatus
from engine.runtime import cancel_run, create_run, deliver_signal
from engine.worker import drain

from tests.support import application, work_until_idle

WORKERS = 8
RUNS = 40


def run_in_threads(target, count):
    """Start ``count`` threads at once. Returns their results and any exceptions raised."""
    barrier = threading.Barrier(count)
    results: list[object] = [None] * count
    errors: list[BaseException] = []
    guard = threading.Lock()

    def body(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = target(index)
        except BaseException as exc:
            with guard:
                errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=body, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not any(thread.is_alive() for thread in threads), "a worker thread hung"
    return results, errors


def assert_history_is_consistent(run_id):
    seqs = list(Event.objects.filter(run_id=run_id).order_by("seq").values_list("seq", flat=True))
    assert seqs == list(range(1, len(seqs) + 1)), f"gap or duplicate in history of {run_id}"
    run = Run.objects.get(pk=run_id)
    assert run.event_seq == len(seqs)


@pytest.mark.django_db(transaction=True)
def test_many_workers_claim_and_commit_every_task_exactly_once():
    for _ in range(RUNS):
        create_run("bench_chain", {})

    def work(index: int):
        return drain(
            worker_id=f"worker-{index}",
            lease_seconds=30,
            heartbeat_seconds=5,
            poll_seconds=None,
        )

    stats, errors = run_in_threads(work, WORKERS)
    assert not errors, errors
    sweep = drain(worker_id="sweep", lease_seconds=30, heartbeat_seconds=5, poll_seconds=None)

    claimed = sum(s.claimed for s in stats) + sweep.claimed
    assert claimed == RUNS * 3
    assert sum(s.errors for s in stats) == 0
    assert Attempt.objects.count() == RUNS * 3
    assert set(Attempt.objects.values_list("outcome", flat=True)) == {"succeeded"}
    assert Attempt.objects.filter(number=1).count() == RUNS * 3  # nobody attempted twice
    assert Event.objects.filter(type=ev.STALE_COMMIT_REJECTED).count() == 0
    assert set(Run.objects.values_list("status", flat=True)) == {RunStatus.SUCCEEDED}
    for run_id in Run.objects.values_list("id", flat=True):
        assert_history_is_consistent(run_id)
        assert Event.objects.filter(run_id=run_id, type=ev.STEP_SUCCEEDED).count() == 3


@pytest.mark.django_db(transaction=True)
def test_concurrent_creates_with_one_idempotency_key_make_exactly_one_run():
    results, errors = run_in_threads(
        lambda _: create_run("bench_chain", {}, idempotency_key="race-key"), 8
    )
    assert not errors, errors
    assert Run.objects.count() == 1
    created = [replayed for _, replayed in results if replayed is False]
    assert len(created) == 1
    assert len({run.id for run, _ in results}) == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("attempt", range(8))
def test_cancel_and_signal_racing_on_a_waiting_run_resolve_cleanly(attempt):
    run, _ = create_run("application_pipeline", application(candidate_ref=f"cand-{attempt:02d}"))
    work_until_idle()

    def operate(index: int):
        if index == 0:
            return ("cancel", cancel_run(run.id, actor="operator"))
        return ("signal", deliver_signal(run.id, "review", {"decision": "approve"}, actor="r"))

    results, errors = run_in_threads(operate, 2)
    expected = (RunNotActive, SignalNotExpected)
    assert all(isinstance(error, expected) for error in errors), errors
    # The cancel must take effect whichever order the two landed in.
    done = {result[0] for result in results if result}
    assert "cancel" in done, errors
    assert Run.objects.get(pk=run.id).status == RunStatus.CANCELLED
    seen = list(Event.objects.filter(run=run).values_list("type", flat=True))
    signalled = "signal" in done
    assert (ev.SIGNAL_RECEIVED in seen) == signalled
    assert_history_is_consistent(run.id)
