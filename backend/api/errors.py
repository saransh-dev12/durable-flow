from typing import Any

from engine.errors import (
    EngineError,
    IdempotencyConflict,
    InvalidInput,
    RunNotActive,
    RunNotFound,
    SignalNotExpected,
    UnknownSignal,
    UnknownWorkflow,
)
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Map engine errors to HTTP. Unexpected errors keep DRF's handling."""
    if isinstance(exc, RunNotFound):
        return Response({"detail": str(exc)}, status=404)
    if isinstance(exc, (RunNotActive, SignalNotExpected, IdempotencyConflict)):
        return Response({"detail": str(exc)}, status=409)
    if isinstance(exc, (InvalidInput, UnknownSignal, UnknownWorkflow)):
        return Response({"detail": str(exc)}, status=400)
    if isinstance(exc, EngineError):
        return Response({"detail": str(exc)}, status=409)
    return drf_exception_handler(exc, context)
