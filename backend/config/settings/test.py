"""Test settings: real PostgreSQL, fast backoff, and throwaway secrets generated per run."""

import os
import secrets

os.environ.setdefault("DJANGO_SECRET_KEY", secrets.token_urlsafe(48))
os.environ.setdefault("OPERATOR_PASSWORD", secrets.token_urlsafe(24))
os.environ.setdefault("DATABASE_URL", "postgres://durable:durable@localhost:55434/durable")
os.environ.setdefault("DEMO_VIEWER_PASSWORD", "demo-viewer")

from config.settings.base import *  # noqa: E402,F403
from config.settings.base import DURABLE, RATE_LIMITS_PER_MINUTE  # noqa: E402

# Retries and leases shrink so that recovery tests finish in seconds.
DURABLE["BACKOFF_SCALE"] = 0.01
DURABLE["LEASE_SECONDS"] = 2.0
DURABLE["HEARTBEAT_SECONDS"] = 0.5
DURABLE["POLL_SECONDS"] = 0.05
DURABLE["TICK_BUDGET_SECONDS"] = 2.0

# Limits stay high for normal tests. Rate-limit tests lower them explicitly.
for scope in RATE_LIMITS_PER_MINUTE:
    RATE_LIMITS_PER_MINUTE[scope] = 100_000

TICK_SECRET = "test-tick-secret"  # noqa: S105 - test-only value

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
