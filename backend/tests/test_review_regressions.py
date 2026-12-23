"""Regressions found in review: unstorable values, shared-account budgets, failing commits."""

from types import SimpleNamespace
from typing import Any

import pytest
from django.test import override_settings
from engine import worker
from engine.codec import CodecError, decode
from engine.errors import EngineError

from api import throttling


@pytest.mark.parametrize(
    ("tp", "value"),
    [
        (float, float("inf")),
        (float, float("nan")),
        (str, "a\x00b"),
        (Any, {"a": float("inf")}),
        (Any, {"a": "\x00"}),
    ],
)
def test_values_postgres_cannot_store_are_rejected(tp, value):
    with pytest.raises(CodecError):
        decode(tp, value)


@pytest.mark.django_db
def test_visitors_sharing_an_account_have_separate_budgets(monkeypatch):
    monkeypatch.setattr(throttling, "current_window", lambda: 1_700_000_040)
    viewer = SimpleNamespace(is_authenticated=True, pk=7)

    def request(address):
        return SimpleNamespace(user=viewer, META={"REMOTE_ADDR": address})

    with override_settings(RATE_LIMITS_PER_MINUTE={"read": 1}, TRUST_PROXY_HEADERS=False):
        throttle = throttling.ReadThrottle()
        assert throttle.allow_request(request("192.0.2.1"), None)
        assert not throttle.allow_request(request("192.0.2.1"), None)
        assert throttle.allow_request(request("192.0.2.2"), None)


def test_a_commit_that_raises_is_recorded_as_a_permanent_failure(monkeypatch):
    def broken_commit(*args, **kwargs):
        raise EngineError("timer has a negative duration")

    failures = []
    monkeypatch.setattr(worker, "commit_success", broken_commit)
    monkeypatch.setattr(worker, "commit_failure", lambda claim, **kw: failures.append(kw) or "dead")

    claim = SimpleNamespace(step="wait")
    assert worker._commit(claim, output=None, encoded=None, outbox=()) == "dead"
    assert failures[0]["permanent"] is True
    assert "negative duration" in failures[0]["error"]
