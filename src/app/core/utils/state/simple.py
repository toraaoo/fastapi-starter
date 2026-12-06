"""
Simple state machine without events.
"""

from typing import (
    Callable,
    Optional,
    Set,
    Dict,
)

from .types import StateT
from .exceptions import TransitionError


class SimpleStateMachine:
    """
    A simpler state machine without events, only direct state transitions.

    Useful when you only need to track states and their valid transitions
    without event-driven changes.

    Example:
        ```python
        from enum import Enum

        class TaskState(Enum):
            TODO = "todo"
            IN_PROGRESS = "in_progress"
            DONE = "done"

        sm = SimpleStateMachine(
            initial_state=TaskState.TODO,
            transitions={
                TaskState.TODO: {TaskState.IN_PROGRESS},
                TaskState.IN_PROGRESS: {TaskState.TODO, TaskState.DONE},
                TaskState.DONE: set(),
            }
        )

        sm.transition_to(TaskState.IN_PROGRESS)  # Works
        sm.transition_to(TaskState.DONE)  # Works
        sm.transition_to(TaskState.TODO)  # Raises TransitionError
        ```
    """

    def __init__(
        self,
        initial_state: StateT,
        transitions: Dict[StateT, Set[StateT]],
    ) -> None:
        self._state = initial_state
        self._transitions = transitions
        self._on_transition: Optional[Callable[[StateT, StateT], None]] = None

    @property
    def state(self) -> StateT:
        """Returns the current state."""
        return self._state

    def on_transition(self, callback: Callable[[StateT, StateT], None]) -> None:
        """Set a callback for any transition."""
        self._on_transition = callback

    def can_transition_to(self, target: StateT) -> bool:
        """Check if a transition to the target state is valid."""
        allowed = self._transitions.get(self._state, set())
        return target in allowed

    def get_available_transitions(self) -> Set[StateT]:
        """Get all states that can be transitioned to from the current state."""
        return self._transitions.get(self._state, set()).copy()

    def transition_to(self, target: StateT) -> StateT:
        """
        Transition to a specific target state.

        Raises:
            TransitionError: If the transition is not valid.
        """
        if not self.can_transition_to(target):
            raise TransitionError(
                f"Cannot transition from {self._state} to {target}. "
                f"Allowed transitions: {self.get_available_transitions()}"
            )

        from_state = self._state
        self._state = target

        if self._on_transition:
            self._on_transition(from_state, target)

        return self._state

    def reset(self, state: Optional[StateT] = None) -> None:
        """Reset to a specified state."""
        if state is not None:
            self._state = state

    def is_in_state(self, *states: StateT) -> bool:
        """Check if the current state is one of the specified states."""
        return self._state in states
