"""A stale commit racing a live commit on the same run must be refused, not crash."""

import threading

import pytest
from django.db import connection
from engine import events as ev
from engine import runtime
from engine.codec import encode
from engine.models import Event, RunStatus
from engine.runtime import Outcome, claim_next, commit_success, create_run

from tests.probe_workflows import ProbeOut
from tests.support import LEASE_SECONDS, expire_lease, reload


@pytest.mark.django_db(transaction=True)
def test_stale_commit_racing_a_live_commit_is_refused_without_error(monkeypatch):
    # The stale worker holds an old fence on "probe". The run has since moved on to "tail",
    # which a second worker claims. The stale commit pauses right after it reads the run, and
    # the live commit runs in the meantime. Both must finish cleanly.
    run, _ = create_run("test_retry_probe", {})
    stale = claim_next("worker-x", LEASE_SECONDS)
    expire_lease(run.id)
    reclaimed = claim_next("worker-y", LEASE_SECONDS)
    value = ProbeOut(attempt=2)
    assert (
        commit_success(reclaimed, output=value, encoded=encode(ProbeOut, value)) == Outcome.ADVANCED
    )
    live = claim_next("worker-z", LEASE_SECONDS)
    assert live.step == "tail"

    original_event = runtime._event
    reached = threading.Event()
    release = threading.Event()

    def pausing_event(run_obj, event_type, now, **kwargs):
        if event_type == ev.STALE_COMMIT_REJECTED and not reached.is_set():
            reached.set()
            release.wait(timeout=2)
        return original_event(run_obj, event_type, now, **kwargs)

    monkeypatch.setattr(runtime, "_event", pausing_event)
    results: dict[str, object] = {}

    def commit_stale() -> None:
        try:
            stale_value = ProbeOut(attempt=1)
            results["stale"] = commit_success(
                stale, output=stale_value, encoded=encode(ProbeOut, stale_value)
            )
        except Exception as exc:  # recorded and asserted below
            results["stale_error"] = exc
        finally:
            connection.close()

    thread = threading.Thread(target=commit_stale)
    thread.start()
    assert reached.wait(timeout=2), "the stale commit never reached the pause point"
    results["live"] = commit_success(
        live, output=ProbeOut(attempt=2), encoded=encode(ProbeOut, ProbeOut(attempt=2))
    )
    release.set()
    thread.join(timeout=10)

    assert "stale_error" not in results, results.get("stale_error")
    assert results["stale"] == Outcome.STALE
    assert results["live"] == Outcome.COMPLETED
    run = reload(run.id)
    assert run.status == RunStatus.SUCCEEDED
    seqs = list(Event.objects.filter(run=run).order_by("seq").values_list("seq", flat=True))
    assert seqs == list(range(1, len(seqs) + 1))
    assert run.event_seq == len(seqs)
    assert ev.STALE_COMMIT_REJECTED in set(
        Event.objects.filter(run=run).values_list("type", flat=True)
    )
