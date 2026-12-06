"""
State machine framework for state management and transitions.

This package provides flexible state machine implementations with support for:
- Type-safe state definitions using Enums
- Transition validation and guards
- Entry/exit hooks for states
- Transition callbacks
- Event-driven state changes
- Both sync and async implementations

Classes:
    StateMachine: Full-featured synchronous state machine
    AsyncStateMachine: Full-featured async state machine for FastAPI/async workflows
    SimpleStateMachine: Lightweight state machine for simple state tracking

Usage:
    ```python
    from app.core.utils.state import StateMachine, Transition

    class OrderState(Enum):
        PENDING = "pending"
        CONFIRMED = "confirmed"

    class OrderEvent(Enum):
        CONFIRM = "confirm"

    sm = StateMachine(
        initial_state=OrderState.PENDING,
        transitions=[
            Transition(OrderState.PENDING, OrderState.CONFIRMED, OrderEvent.CONFIRM),
        ]
    )

    sm.trigger(OrderEvent.CONFIRM)
    ```
"""

from .asynchronous import AsyncStateMachine
from .exceptions import TransitionError, InvalidStateError
from .simple import SimpleStateMachine
from .synchronous import StateMachine
from .types import (
    StateT,
    EventT,
    Transition,
    StateConfig,
    AsyncTransition,
    AsyncStateConfig,
)

__all__ = [
    # Exceptions
    "TransitionError",
    "InvalidStateError",
    # Types
    "StateT",
    "EventT",
    "Transition",
    "StateConfig",
    "AsyncTransition",
    "AsyncStateConfig",
    # State Machines
    "StateMachine",
    "AsyncStateMachine",
    "SimpleStateMachine",
]
