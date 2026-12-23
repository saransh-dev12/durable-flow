"""Idempotency keys on run creation: a retried request never creates a second run."""

import pytest
from engine import events as ev
from engine.errors import IdempotencyConflict, InvalidInput
from engine.models import Event, Run, RunStatus
from engine.runtime import create_run

from tests.support import reload, work_until_idle


@pytest.mark.django_db
def test_same_key_and_body_returns_the_existing_run():
    first, first_replayed = create_run("bench_chain", {"tag": "a"}, idempotency_key="k-1")
    second, second_replayed = create_run("bench_chain", {"tag": "a"}, idempotency_key="k-1")

    assert (first_replayed, second_replayed) == (False, True)
    assert first.id == second.id
    assert Run.objects.count() == 1
    assert Event.objects.filter(run=first, type=ev.RUN_CREATED).count() == 1


@pytest.mark.django_db
def test_same_key_with_a_different_body_is_a_conflict():
    create_run("bench_chain", {"tag": "a"}, idempotency_key="k-1")
    with pytest.raises(IdempotencyConflict, match="different request body"):
        create_run("bench_chain", {"tag": "b"}, idempotency_key="k-1")
    assert Run.objects.count() == 1


@pytest.mark.django_db
def test_a_retry_after_completion_still_returns_the_finished_run():
    run, _ = create_run("bench_chain", {}, idempotency_key="done-1")
    work_until_idle()
    again, replayed = create_run("bench_chain", {}, idempotency_key="done-1")
    assert replayed is True
    assert again.id == run.id
    assert reload(run.id).status == RunStatus.SUCCEEDED


@pytest.mark.django_db
def test_keys_are_scoped_to_their_workflow():
    chain, _ = create_run("bench_chain", {}, idempotency_key="shared")
    probe, _ = create_run("test_retry_probe", {}, idempotency_key="shared")
    assert chain.id != probe.id


@pytest.mark.django_db
def test_requests_without_a_key_are_never_deduplicated():
    first, _ = create_run("bench_chain", {})
    second, replayed = create_run("bench_chain", {})
    assert replayed is False
    assert first.id != second.id


@pytest.mark.django_db
def test_invalid_input_creates_nothing_even_with_a_key():
    with pytest.raises(InvalidInput):
        create_run("bench_chain", {"tag": 5}, idempotency_key="bad-1")
    assert Run.objects.count() == 0
