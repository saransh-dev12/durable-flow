"""Rate limits shared by every process. Fixed one-minute windows in the database.

Each request does one atomic upsert, so the count stays correct across gunicorn workers and
across serverless instances. A process-local cache would not.
"""

from __future__ import annotations

import random
import time
from typing import Any

from django.conf import settings
from django.db import connection
from rest_framework.throttling import BaseThrottle

from api.models import RateLimitBucket

WINDOW_SECONDS = 60
PRUNE_AFTER_SECONDS = 3600
# Old windows are cleared by a small share of requests, so anonymous traffic cannot pile up rows.
PRUNE_PROBABILITY = 0.01


def client_ip(request: Any) -> str:
    if settings.TRUST_PROXY_HEADERS:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            # The proxy appends the address it saw; entries to the left are client-supplied.
            return forwarded.split(",")[-1].strip()[:64]
    return request.META.get("REMOTE_ADDR", "unknown")[:64]


def current_window() -> int:
    """Start of the current one-minute window, in epoch seconds. Tests replace it to freeze time."""
    return int(time.time()) // WINDOW_SECONDS * WINDOW_SECONDS


def allow(key: str, limit_per_minute: int) -> bool:
    window = current_window()
    table = RateLimitBucket._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table} (key, window_start, hits) VALUES (%s, %s, 1) "
            f"ON CONFLICT (key, window_start) DO UPDATE SET hits = {table}.hits + 1 "
            "RETURNING hits",
            [key[:200], window],
        )
        (hits,) = cursor.fetchone()
    if random.random() < PRUNE_PROBABILITY:
        prune_buckets()
    return hits <= limit_per_minute


def prune_buckets() -> int:
    cutoff = int(time.time()) - PRUNE_AFTER_SECONDS
    deleted, _ = RateLimitBucket.objects.filter(window_start__lt=cutoff).delete()
    return deleted


class ScopedThrottle(BaseThrottle):
    """Per user and address when signed in, per address otherwise. ``scope`` picks the budget.

    The address is part of the key because the demo viewer account is shared: without it one
    visitor could use up the budget of everyone signed in to it.
    """

    scope = "anon"

    def allow_request(self, request: Any, view: Any) -> bool:
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            key = f"{self.scope}:user:{user.pk}:{client_ip(request)}"
        else:
            key = f"{self.scope}:ip:{client_ip(request)}"
        return allow(key, settings.RATE_LIMITS_PER_MINUTE[self.scope])

    def wait(self) -> None:
        return None


class ReadThrottle(ScopedThrottle):
    scope = "read"


class WriteThrottle(ScopedThrottle):
    scope = "write"


class AnonymousThrottle(ScopedThrottle):
    scope = "anon"


class TickThrottle(ScopedThrottle):
    scope = "tick"
