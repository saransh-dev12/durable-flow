"""Shared fixtures. Every test runs against the real PostgreSQL server configured in settings."""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command

import tests.probe_workflows  # noqa: F401 - registers the probe workflows


@pytest.fixture
def seeded(db):
    """The viewer and operator accounts, created exactly as deployments create them."""
    call_command("seed", verbosity=0)
    return get_user_model()
