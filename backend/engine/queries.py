"""Read-side queries for the API and the console. They never lock and never write."""

from __future__ import annotations

import contextlib
import uuid
from typing import Any

from django.db.models import Case, CharField, Count, F, Q, QuerySet, When
from django.db.models.fields.json import KeyTextTransform

from .models import Event, Run, RunStatus

# The stage a run is in, for dashboards: the live step, or the terminal outcome.
RUN_STAGE = Case(
    When(status=RunStatus.SUCCEEDED, then=F("outcome")),
    When(status__in=[RunStatus.DEAD_LETTERED, RunStatus.CANCELLED], then=F("status")),
    default=F("current_step"),
    output_field=CharField(),
)


def filter_runs(
    *,
    statuses: list[str] | None = None,
    workflow: str | None = None,
    stage: str | None = None,
    university: str | None = None,
    role: str | None = None,
    search: str | None = None,
) -> QuerySet[Run]:
    queryset = Run.objects.all()
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    if workflow:
        queryset = queryset.filter(workflow=workflow)
    if stage:
        queryset = queryset.annotate(stage=RUN_STAGE).filter(stage=stage)
    if university:
        queryset = queryset.filter(labels__university=university)
    if role:
        queryset = queryset.filter(labels__role=role)
    if search:
        query = Q(labels__candidate_ref__icontains=search)
        with contextlib.suppress(ValueError):
            query |= Q(pk=uuid.UUID(search))
        queryset = queryset.filter(query)
    return queryset.order_by("-created_at", "-id")


def pipeline_rows(workflow: str) -> list[dict[str, Any]]:
    """Counts grouped by university, role and stage, computed in SQL."""
    rows = (
        Run.objects.filter(workflow=workflow)
        .annotate(
            stage=RUN_STAGE,
            university=KeyTextTransform("university", "labels"),
            role=KeyTextTransform("role", "labels"),
        )
        .values("university", "role", "stage")
        .annotate(total=Count("id"))
        .order_by("university", "role", "stage")
    )
    return list(rows)


def events_after(run_id: uuid.UUID, after_seq: int, limit: int) -> QuerySet[Event]:
    return Event.objects.filter(run_id=run_id, seq__gt=after_seq).order_by("seq")[:limit]
