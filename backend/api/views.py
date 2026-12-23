"""DRF views. Reads need a viewer or operator session. Writes need an operator session."""

from __future__ import annotations

import hmac
import uuid
from collections import defaultdict
from typing import Any

from django.conf import settings
from django.db import connection
from engine.errors import InvalidInput, RunNotFound
from engine.models import Attempt, OutboxMessage, Run, Signal, Task
from engine.queries import events_after, filter_runs, pipeline_rows
from engine.registry import list_workflows
from engine.runtime import cancel_run, create_run, deliver_signal, replay_run
from engine.worker import tick
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsOperator, IsViewer
from api.presenters import (
    event_json,
    run_detail_json,
    run_json,
)
from api.throttling import (
    AnonymousThrottle,
    ReadThrottle,
    TickThrottle,
    WriteThrottle,
    prune_buckets,
)

MAX_PAGE = 100
MAX_EVENTS_PAGE = 500
MAX_IDEMPOTENCY_KEY = 200
PIPELINE_WORKFLOW = "application_pipeline"


def _maybe_inline_tick() -> None:
    cfg = settings.DURABLE
    if cfg["INLINE_TICK_AFTER_WRITE"]:
        tick(budget_seconds=min(2.0, cfg["TICK_BUDGET_SECONDS"]), max_tasks=5, worker_id="inline")


def _int_param(request: Request, name: str, default: int, low: int, high: int) -> int:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise InvalidInput(f"{name} must be an integer") from exc
    if not low <= value <= high:
        raise InvalidInput(f"{name} must be between {low} and {high}")
    return value


def _run_or_404(run_id: uuid.UUID) -> Run:
    try:
        return Run.objects.get(pk=run_id)
    except Run.DoesNotExist as exc:
        raise RunNotFound(f"run {run_id} does not exist") from exc


class HealthView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [AnonymousThrottle]

    def get(self, request: Request) -> Response:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return Response({"status": "ok", "database": "ok"})


class WorkflowsView(APIView):
    permission_classes = [IsViewer]
    throttle_classes = [ReadThrottle]

    def get(self, request: Request) -> Response:
        return Response({"workflows": [workflow.describe() for workflow in list_workflows()]})


class RunCollectionView(APIView):
    def get_permissions(self) -> list[Any]:
        return [IsViewer()] if self.request.method == "GET" else [IsOperator()]

    def get_throttles(self) -> list[Any]:
        return [ReadThrottle()] if self.request.method == "GET" else [WriteThrottle()]

    def get(self, request: Request) -> Response:
        statuses = [s for s in request.query_params.get("status", "").split(",") if s]
        queryset = filter_runs(
            statuses=statuses or None,
            workflow=request.query_params.get("workflow") or None,
            stage=request.query_params.get("stage") or None,
            university=request.query_params.get("university") or None,
            role=request.query_params.get("role") or None,
            search=(request.query_params.get("q") or "").strip() or None,
        )
        limit = _int_param(request, "limit", 25, 1, MAX_PAGE)
        offset = _int_param(request, "offset", 0, 0, 1_000_000)
        total = queryset.count()
        runs = list(queryset[offset : offset + limit])
        return Response(
            {
                "count": total,
                "limit": limit,
                "offset": offset,
                "results": [run_json(r) for r in runs],
            }
        )

    def post(self, request: Request) -> Response:
        body = request.data
        if not isinstance(body, dict) or not isinstance(body.get("workflow"), str):
            raise InvalidInput("body must be an object with a string 'workflow' and an 'input'")
        key = request.headers.get("Idempotency-Key", "").strip() or None
        if key is not None and (len(key) > MAX_IDEMPOTENCY_KEY or not key.isprintable()):
            raise InvalidInput("Idempotency-Key must be printable and at most 200 characters")
        run, replayed = create_run(
            body["workflow"],
            body.get("input"),
            idempotency_key=key,
            actor=request.user.username,
        )
        _maybe_inline_tick()
        payload = run_json(run)
        payload["replayed"] = replayed
        return Response(payload, status=status.HTTP_200_OK if replayed else status.HTTP_201_CREATED)


class RunDetailView(APIView):
    permission_classes = [IsViewer]
    throttle_classes = [ReadThrottle]

    def get(self, request: Request, run_id: uuid.UUID) -> Response:
        run = _run_or_404(run_id)
        tasks = list(Task.objects.filter(run=run).order_by("id")[:200])
        attempts = list(Attempt.objects.filter(run=run).order_by("id")[:300])
        outbox = list(OutboxMessage.objects.filter(run=run).order_by("id")[:200])
        signals = list(Signal.objects.filter(run=run).order_by("-id")[:50])
        return Response(run_detail_json(run, tasks, attempts, outbox, signals))


class RunEventsView(APIView):
    permission_classes = [IsViewer]
    throttle_classes = [ReadThrottle]

    def get(self, request: Request, run_id: uuid.UUID) -> Response:
        _run_or_404(run_id)
        after = _int_param(request, "after", 0, 0, 10**9)
        limit = _int_param(request, "limit", 200, 1, MAX_EVENTS_PAGE)
        events = [event_json(event) for event in events_after(run_id, after, limit)]
        last = events[-1]["seq"] if events else after
        return Response({"events": events, "next_after": last})


class RunSignalView(APIView):
    permission_classes = [IsOperator]
    throttle_classes = [WriteThrottle]

    def post(self, request: Request, run_id: uuid.UUID, name: str) -> Response:
        payload = request.data if request.data is not None else {}
        result = deliver_signal(run_id, name, payload, actor=request.user.username)
        _maybe_inline_tick()
        return Response({"status": result, "signal": name}, status=status.HTTP_202_ACCEPTED)


class RunCancelView(APIView):
    permission_classes = [IsOperator]
    throttle_classes = [WriteThrottle]

    def post(self, request: Request, run_id: uuid.UUID) -> Response:
        result = cancel_run(run_id, actor=request.user.username)
        return Response({"status": result})


class RunReplayView(APIView):
    permission_classes = [IsOperator]
    throttle_classes = [WriteThrottle]

    def post(self, request: Request, run_id: uuid.UUID) -> Response:
        replay_run(run_id, actor=request.user.username)
        _maybe_inline_tick()
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)


class PipelineDashboardView(APIView):
    permission_classes = [IsViewer]
    throttle_classes = [ReadThrottle]

    def get(self, request: Request) -> Response:
        workflow = next(w for w in list_workflows() if w.name == PIPELINE_WORKFLOW)
        stages = [step.name for step in workflow.steps] + [
            "approved",
            "rejected",
            "invalid",
            "dead_lettered",
            "cancelled",
        ]
        rows = pipeline_rows(PIPELINE_WORKFLOW)
        total = sum(row["total"] for row in rows)
        by_university: dict[str, dict[str, Any]] = defaultdict(lambda: {"total": 0, "stages": {}})
        by_role: dict[str, dict[str, Any]] = defaultdict(lambda: {"total": 0, "stages": {}})
        by_stage: dict[str, int] = defaultdict(int)
        for row in rows:
            university = row["university"] or "unknown"
            role = row["role"] or "unknown"
            stage = row["stage"] or "unknown"
            for bucket, key in ((by_university, university), (by_role, role)):
                bucket[key]["total"] += row["total"]
                bucket[key]["stages"][stage] = bucket[key]["stages"].get(stage, 0) + row["total"]
            by_stage[stage] += row["total"]
        return Response(
            {
                "workflow": PIPELINE_WORKFLOW,
                "total": total,
                "stages": stages,
                "by_university": [
                    {"key": key, **value} for key, value in sorted(by_university.items())
                ],
                "by_role": [{"key": key, **value} for key, value in sorted(by_role.items())],
                "by_stage": [
                    {"stage": stage, "total": by_stage[stage]}
                    for stage in stages
                    if by_stage.get(stage)
                ],
            }
        )


class TickView(APIView):
    """Scheduled trigger for hosts without a worker. Needs the bearer token TICK_SECRET."""

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [TickThrottle]

    def post(self, request: Request) -> Response:
        expected = settings.TICK_SECRET
        if not expected:
            return Response({"detail": "not found"}, status=404)
        scheme, _, token = request.META.get("HTTP_AUTHORIZATION", "").partition(" ")
        if scheme != "Bearer" or not hmac.compare_digest(token.strip().encode(), expected.encode()):
            return Response({"detail": "invalid tick token"}, status=401)
        cfg = settings.DURABLE
        stats = tick(
            budget_seconds=cfg["TICK_BUDGET_SECONDS"],
            max_tasks=cfg["TICK_MAX_TASKS"],
            worker_id="tick-http",
        )
        prune_buckets()
        return Response(stats.as_dict())
