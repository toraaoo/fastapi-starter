"""
State machine exceptions.
"""

from ...exceptions import ValidationError


class TransitionError(ValidationError):
    """Raised when a state transition is invalid or not allowed."""

    pass


class InvalidStateError(ValidationError):
    """Raised when an invalid state is encountered."""

    pass
