"""Exception types. The API maps them to HTTP status codes; workers map them to outcomes."""


class EngineError(Exception):
    """Base class for errors the engine raises on purpose."""


class UnknownWorkflow(EngineError):
    """No workflow with that name or version is registered."""


class UnknownStep(EngineError):
    """The workflow has no step with that name."""


class RunNotFound(EngineError):
    """No run has that identifier."""


class InvalidInput(EngineError):
    """A value does not match the workflow's declared input or signal payload type."""


class UnknownSignal(EngineError):
    """The workflow does not declare a signal with that name."""


class SignalNotExpected(EngineError):
    """The run can never consume this signal from its current position."""


class RunNotActive(EngineError):
    """The run is in a state that does not accept this operation."""


class IdempotencyConflict(EngineError):
    """An idempotency key was reused with a different request body."""


class WorkflowDefinitionError(EngineError):
    """A workflow graph is malformed. Raised when definitions are imported."""


class PermanentError(Exception):
    """Raise from a step handler to fail the attempt without retrying."""


class RoutingError(PermanentError):
    """A branch returned a case the workflow does not define."""
