"""Worker process hygiene: bounded memory for long runs and no leaked signal handlers."""

import signal
from io import StringIO

import pytest
from django.core.management import call_command
from engine import worker
from engine.models import Run, RunStatus
from engine.runtime import create_run
from engine.worker import drain


@pytest.mark.django_db
def test_latency_samples_are_bounded_so_a_long_running_worker_does_not_grow(monkeypatch):
    monkeypatch.setattr(worker, "LATENCY_SAMPLES", 5)
    for _ in range(20):
        create_run("bench_chain", {})
    stats = drain(worker_id="bounded", lease_seconds=30, heartbeat_seconds=5, poll_seconds=None)
    assert stats.claimed == 60
    assert len(stats.claim_latency_ms) == 5
    assert len(stats.as_dict()["claim_latency_ms"]) == 5


@pytest.mark.django_db
def test_worker_command_restores_the_signal_handlers_it_replaced():
    watched = (signal.SIGTERM, signal.SIGINT)
    before = {sig: signal.getsignal(sig) for sig in watched}
    create_run("bench_chain", {})
    call_command("worker", "--until-idle", "0.1", stdout=StringIO())
    assert {sig: signal.getsignal(sig) for sig in watched} == before
    assert Run.objects.get().status == RunStatus.SUCCEEDED
