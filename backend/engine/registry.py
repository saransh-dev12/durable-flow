"""Process-wide registry of workflow definitions. Definitions register at import time."""

from __future__ import annotations

from .definitions import Workflow
from .errors import UnknownWorkflow, WorkflowDefinitionError

_WORKFLOWS: dict[str, dict[int, Workflow]] = {}


def register(workflow: Workflow) -> Workflow:
    versions = _WORKFLOWS.setdefault(workflow.name, {})
    if workflow.version in versions:
        raise WorkflowDefinitionError(f"{workflow.name} v{workflow.version} is already registered")
    versions[workflow.version] = workflow
    return workflow


def unregister(name: str, version: int) -> None:
    """Remove a definition. Used by tests that register throwaway workflows."""
    versions = _WORKFLOWS.get(name, {})
    versions.pop(version, None)
    if not versions:
        _WORKFLOWS.pop(name, None)


def get_workflow(name: str, version: int | None = None) -> Workflow:
    versions = _WORKFLOWS.get(name)
    if not versions:
        raise UnknownWorkflow(f"unknown workflow {name!r}")
    if version is None:
        return versions[max(versions)]
    try:
        return versions[version]
    except KeyError as exc:
        raise UnknownWorkflow(f"unknown workflow {name!r} version {version}") from exc


def list_workflows() -> list[Workflow]:
    return [versions[max(versions)] for _, versions in sorted(_WORKFLOWS.items())]
