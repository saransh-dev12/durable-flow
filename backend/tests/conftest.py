"""Shared fixtures. Every test runs against the real PostgreSQL server configured in settings."""

from __future__ import annotations

import os

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.test import APIClient

import tests.probe_workflows  # noqa: F401 - registers the probe workflows
from tests.support import login


@pytest.fixture(autouse=True)
def frozen_rate_window(monkeypatch):
    """Pin each test's requests to one rate-limit window (no minute boundary splits)."""
    from api import throttling

    monkeypatch.setattr(throttling, "current_window", lambda: 1_800_000_000)


@pytest.fixture
def seeded(db):
    """The viewer and operator accounts, created exactly as deployments create them."""
    call_command("seed", verbosity=0)
    return get_user_model()


def sign_in(client: APIClient, username: str, password: str) -> None:
    response = login(client, username, password)
    assert response.status_code == 200, response.content


@pytest.fixture
def viewer(seeded) -> APIClient:
    client = APIClient()
    sign_in(client, "demo-viewer", os.environ["DEMO_VIEWER_PASSWORD"])
    return client


@pytest.fixture
def operator(seeded) -> APIClient:
    client = APIClient()
    sign_in(client, "operator", os.environ["OPERATOR_PASSWORD"])
    return client
