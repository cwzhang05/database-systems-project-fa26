class WorkflowError(ValueError):
    """A request that violates a business rule; the message is shown to the user."""


class NotAllowed(WorkflowError):
    """The current role may not perform the action."""
