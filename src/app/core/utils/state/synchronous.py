"""
Synchronous state machine implementation.
"""

from typing import (
    Callable,
    Optional,
    Set,
    Dict,
    Any,
    List,
)

from .base import BaseStateMachine
from .types import StateT, EventT, Transition
from .exceptions import TransitionError


class StateMachine(BaseStateMachine[StateT, EventT]):
    """
    A synchronous state machine for managing state transitions.

    This class provides a framework for managing state transitions with
    validation, guards, and hooks. Can be used directly or subclassed.

    Example:
        ```python
        from enum import Enum

        class OrderState(Enum):
            PENDING = "pending"
            CONFIRMED = "confirmed"
            SHIPPED = "shipped"

        class OrderEvent(Enum):
            CONFIRM = "confirm"
            SHIP = "ship"

        sm = StateMachine(
            initial_state=OrderState.PENDING,
            transitions=[
                Transition(OrderState.PENDING, OrderState.CONFIRMED, OrderEvent.CONFIRM),
                Transition(OrderState.CONFIRMED, OrderState.SHIPPED, OrderEvent.SHIP),
            ]
        )

        sm.trigger(OrderEvent.CONFIRM)  # -> OrderState.CONFIRMED
        ```
    """

    def __init__(
        self,
        initial_state: StateT,
        transitions: List[Transition[StateT, EventT]] = [],
    ) -> None:
        super().__init__(initial_state, transitions)
        self._global_on_enter: Optional[Callable[[StateT, StateT], None]] = None
        self._global_on_exit: Optional[Callable[[StateT, StateT], None]] = None
        self._global_on_transition: Optional[
            Callable[[StateT, StateT, Optional[EventT]], None]
        ] = None

    def on_enter(self, callback: Callable[[StateT, StateT], None]) -> None:
        """
        Set a global callback for entering any state.

        Args:
            callback: Function called with (from_state, to_state) on each entry.
        """
        self._global_on_enter = callback

    def on_exit(self, callback: Callable[[StateT, StateT], None]) -> None:
        """
        Set a global callback for exiting any state.

        Args:
            callback: Function called with (from_state, to_state) on each exit.
        """
        self._global_on_exit = callback

    def on_transition(
        self, callback: Callable[[StateT, StateT, Optional[EventT]], None]
    ) -> None:
        """
        Set a global callback for any transition.

        Args:
            callback: Function called with (from_state, to_state, event) on transition.
        """
        self._global_on_transition = callback

    def can_transition_to(self, target: StateT, **context: Any) -> bool:
        """Check if a transition to the target state is valid."""
        return self._find_transition(target, context=context) is not None

    def can_trigger(self, event: EventT, **context: Any) -> bool:
        """Check if an event can be triggered from the current state."""
        return self._find_transition_by_event(event, context=context) is not None

    def get_available_transitions(self) -> Set[StateT]:
        """Get all states that can be transitioned to from the current state."""
        available: Set[StateT] = set()
        for transition in self._find_matching_transitions():
            if transition.guard is None or transition.guard():
                available.add(transition.target)

        config = self._state_configs.get(self._state)
        if config and config.allowed_transitions is not None:
            available &= config.allowed_transitions
        return available

    def get_available_events(self) -> Set[EventT]:
        """Get all events that can be triggered from the current state."""
        events: Set[EventT] = set()
        for transition in self._transitions:
            if self._state in transition.get_sources() and transition.event is not None:
                if transition.guard is None or transition.guard():
                    events.add(transition.event)
        return events

    def transition_to(self, target: StateT, **context: Any) -> StateT:
        """
        Transition to a specific target state.

        Args:
            target: The target state.
            **context: Additional context passed to guards and callbacks.

        Returns:
            The new state after the transition.

        Raises:
            TransitionError: If the transition is not valid.
        """
        transition = self._find_transition(target, context=context)
        if transition is None:
            raise TransitionError(
                f"Cannot transition from {self._state} to {target}. "
                f"No valid transition found."
            )
        return self._execute_transition(transition, context=context)

    def trigger(self, event: EventT, **context: Any) -> StateT:
        """
        Trigger an event to cause a state transition.

        Args:
            event: The event to trigger.
            **context: Additional context passed to guards and callbacks.

        Returns:
            The new state after the transition.

        Raises:
            TransitionError: If no valid transition exists for this event.
        """
        transition = self._find_transition_by_event(event, context=context)
        if transition is None:
            raise TransitionError(
                f"Cannot trigger event {event} from state {self._state}. "
                f"No valid transition found."
            )
        return self._execute_transition(transition, event=event, context=context)

    def _find_transition(
        self,
        target: StateT,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Transition[StateT, EventT]]:
        """Find a valid transition to the target state."""
        context = context or {}
        for transition in self._find_matching_transitions(target=target):
            if self._check_guard(transition, context):
                if self._check_state_config_allows(target):
                    return transition
        return None

    def _find_transition_by_event(
        self,
        event: EventT,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Transition[StateT, EventT]]:
        """Find a valid transition triggered by the specified event."""
        context = context or {}
        for transition in self._find_matching_transitions(event=event):
            if self._check_guard(transition, context):
                if self._check_state_config_allows(transition.target):
                    return transition
        return None

    def _check_guard(
        self,
        transition: Transition[StateT, EventT],
        context: Dict[str, Any],
    ) -> bool:
        """Check if the transition guard allows the transition."""
        if transition.guard is None:
            return True
        try:
            return transition.guard(**context)
        except TypeError:
            return transition.guard()

    def _execute_transition(
        self,
        transition: Transition[StateT, EventT],
        event: Optional[EventT] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> StateT:
        """Execute the state transition with all hooks."""
        context = context or {}
        from_state = self._state
        to_state = transition.target

        # Execute exit hooks
        self._execute_exit(from_state, to_state)

        # Execute transition callback
        if transition.on_transition:
            try:
                transition.on_transition(**context)
            except TypeError:
                transition.on_transition()

        # Global transition callback
        if self._global_on_transition:
            self._global_on_transition(from_state, to_state, event)

        # Update state
        self._state = to_state

        # Execute enter hooks
        self._execute_enter(from_state, to_state)

        return self._state

    def _execute_exit(self, from_state: StateT, to_state: StateT) -> None:
        """Execute exit hooks for the from_state."""
        config = self._state_configs.get(from_state)
        if config and config.on_exit:
            config.on_exit()
        if self._global_on_exit:
            self._global_on_exit(from_state, to_state)

    def _execute_enter(self, from_state: StateT, to_state: StateT) -> None:
        """Execute enter hooks for the to_state."""
        config = self._state_configs.get(to_state)
        if config and config.on_enter:
            config.on_enter()
        if self._global_on_enter:
            self._global_on_enter(from_state, to_state)
