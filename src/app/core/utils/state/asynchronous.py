"""
Asynchronous state machine implementation.
"""

from typing import (
    Callable,
    Optional,
    Set,
    Dict,
    Any,
    List,
    Awaitable,
)

from .base import BaseStateMachine
from .types import StateT, EventT, AsyncTransition, AsyncStateConfig
from .exceptions import TransitionError


class AsyncStateMachine(BaseStateMachine[StateT, EventT]):
    """
    An async state machine for managing state transitions with async hooks and guards.

    Designed for use with async/await patterns in FastAPI and other async frameworks.

    Example:
        ```python
        from enum import Enum

        class OrderState(Enum):
            PENDING = "pending"
            CONFIRMED = "confirmed"

        class OrderEvent(Enum):
            CONFIRM = "confirm"

        async def check_stock():
            return await inventory_service.check_availability()

        async def allocate_inventory():
            await inventory_service.allocate()

        sm = AsyncStateMachine(
            initial_state=OrderState.PENDING,
            transitions=[
                AsyncTransition(
                    source=OrderState.PENDING,
                    target=OrderState.CONFIRMED,
                    event=OrderEvent.CONFIRM,
                    guard=check_stock,
                    on_transition=allocate_inventory,
                ),
            ]
        )

        await sm.trigger(OrderEvent.CONFIRM)  # -> OrderState.CONFIRMED
        ```
    """

    def __init__(
        self,
        initial_state: StateT,
        transitions: List[AsyncTransition[StateT, EventT]] = [],
    ) -> None:
        # Note: We don't call super().__init__ because we use AsyncTransition
        self._initial_state: StateT = initial_state
        self._state: StateT = initial_state
        self._transitions: List[AsyncTransition[StateT, EventT]] = list(transitions)
        self._state_configs: Dict[StateT, AsyncStateConfig[StateT]] = {}
        self._global_on_enter: Optional[Callable[[StateT, StateT], Awaitable[None]]] = (
            None
        )
        self._global_on_exit: Optional[Callable[[StateT, StateT], Awaitable[None]]] = (
            None
        )
        self._global_on_transition: Optional[
            Callable[[StateT, StateT, Optional[EventT]], Awaitable[None]]
        ] = None

    @property
    def initial_state(self) -> StateT:
        """Returns the initial state for this state machine."""
        return self._initial_state

    @property
    def state(self) -> StateT:
        """Returns the current state."""
        return self._state

    @property
    def transitions(self) -> List[AsyncTransition[StateT, EventT]]:
        """Returns a copy of the current transitions."""
        return self._transitions.copy()

    def configure_state(self, config: AsyncStateConfig[StateT]) -> None:
        """Configure a specific state with async hooks and allowed transitions."""
        self._state_configs[config.state] = config

    def add_transition(self, transition: AsyncTransition[StateT, EventT]) -> None:
        """Add a transition at runtime."""
        self._transitions.append(transition)

    def add_transitions(
        self, transitions: List[AsyncTransition[StateT, EventT]]
    ) -> None:
        """Add multiple transitions at runtime."""
        self._transitions.extend(transitions)

    def remove_transition(
        self,
        source: StateT,
        target: StateT,
        event: Optional[EventT] = None,
    ) -> bool:
        """Remove a transition matching the given criteria."""
        for i, transition in enumerate(self._transitions):
            if (
                source in transition.get_sources()
                and transition.target == target
                and (event is None or transition.event == event)
            ):
                self._transitions.pop(i)
                return True
        return False

    def clear_transitions(self) -> None:
        """Remove all transitions."""
        self._transitions.clear()

    def reset(self, state: Optional[StateT] = None) -> None:
        """Reset the state machine to its initial state or a specified state."""
        self._state = state or self._initial_state

    def is_in_state(self, *states: StateT) -> bool:
        """Check if the current state is one of the specified states."""
        return self._state in states

    def on_enter(self, callback: Callable[[StateT, StateT], Awaitable[None]]) -> None:
        """Set a global async callback for entering any state."""
        self._global_on_enter = callback

    def on_exit(self, callback: Callable[[StateT, StateT], Awaitable[None]]) -> None:
        """Set a global async callback for exiting any state."""
        self._global_on_exit = callback

    def on_transition(
        self,
        callback: Callable[[StateT, StateT, Optional[EventT]], Awaitable[None]],
    ) -> None:
        """Set a global async callback for any transition."""
        self._global_on_transition = callback

    async def can_transition_to(self, target: StateT, **context: Any) -> bool:
        """Check if a transition to the target state is valid."""
        return await self._find_transition(target, context=context) is not None

    async def can_trigger(self, event: EventT, **context: Any) -> bool:
        """Check if an event can be triggered from the current state."""
        return await self._find_transition_by_event(event, context=context) is not None

    async def get_available_transitions(self, **context: Any) -> Set[StateT]:
        """Get all states that can be transitioned to from the current state."""
        available: Set[StateT] = set()
        for transition in self._transitions:
            if self._state in transition.get_sources():
                if await self._check_guard(transition, context):
                    available.add(transition.target)

        config = self._state_configs.get(self._state)
        if config and config.allowed_transitions is not None:
            available &= config.allowed_transitions
        return available

    async def get_available_events(self, **context: Any) -> Set[EventT]:
        """Get all events that can be triggered from the current state."""
        events: Set[EventT] = set()
        for transition in self._transitions:
            if self._state in transition.get_sources() and transition.event is not None:
                if await self._check_guard(transition, context):
                    events.add(transition.event)
        return events

    async def transition_to(self, target: StateT, **context: Any) -> StateT:
        """
        Transition to a specific target state.

        Raises:
            TransitionError: If the transition is not valid.
        """
        transition = await self._find_transition(target, context=context)
        if transition is None:
            raise TransitionError(
                f"Cannot transition from {self._state} to {target}. "
                f"No valid transition found."
            )
        return await self._execute_transition(transition, context=context)

    async def trigger(self, event: EventT, **context: Any) -> StateT:
        """
        Trigger an event to cause a state transition.

        Raises:
            TransitionError: If no valid transition exists for this event.
        """
        transition = await self._find_transition_by_event(event, context=context)
        if transition is None:
            raise TransitionError(
                f"Cannot trigger event {event} from state {self._state}. "
                f"No valid transition found."
            )
        return await self._execute_transition(transition, event=event, context=context)

    async def _find_transition(
        self,
        target: StateT,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[AsyncTransition[StateT, EventT]]:
        """Find a valid transition to the target state."""
        context = context or {}
        for transition in self._transitions:
            if self._state in transition.get_sources() and transition.target == target:
                if await self._check_guard(transition, context):
                    if self._check_state_config_allows(target):
                        return transition
        return None

    async def _find_transition_by_event(
        self,
        event: EventT,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[AsyncTransition[StateT, EventT]]:
        """Find a valid transition triggered by the specified event."""
        context = context or {}
        for transition in self._transitions:
            if self._state in transition.get_sources() and transition.event == event:
                if await self._check_guard(transition, context):
                    if self._check_state_config_allows(transition.target):
                        return transition
        return None

    async def _check_guard(
        self,
        transition: AsyncTransition[StateT, EventT],
        context: Dict[str, Any],
    ) -> bool:
        """Check if the transition guard allows the transition."""
        if transition.guard is None:
            return True
        try:
            return await transition.guard(**context)
        except TypeError:
            return await transition.guard()

    def _check_state_config_allows(self, target: StateT) -> bool:
        """Check if the state configuration allows the transition."""
        config = self._state_configs.get(self._state)
        if config is None or config.allowed_transitions is None:
            return True
        return target in config.allowed_transitions

    async def _execute_transition(
        self,
        transition: AsyncTransition[StateT, EventT],
        event: Optional[EventT] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> StateT:
        """Execute the state transition with all async hooks."""
        context = context or {}
        from_state = self._state
        to_state = transition.target

        # Execute exit hooks
        await self._execute_exit(from_state, to_state)

        # Execute transition callback
        if transition.on_transition:
            try:
                await transition.on_transition(**context)
            except TypeError:
                await transition.on_transition()

        # Global transition callback
        if self._global_on_transition:
            await self._global_on_transition(from_state, to_state, event)

        # Update state
        self._state = to_state

        # Execute enter hooks
        await self._execute_enter(from_state, to_state)

        return self._state

    async def _execute_exit(self, from_state: StateT, to_state: StateT) -> None:
        """Execute async exit hooks for the from_state."""
        config = self._state_configs.get(from_state)
        if config and config.on_exit:
            await config.on_exit()
        if self._global_on_exit:
            await self._global_on_exit(from_state, to_state)

    async def _execute_enter(self, from_state: StateT, to_state: StateT) -> None:
        """Execute async enter hooks for the to_state."""
        config = self._state_configs.get(to_state)
        if config and config.on_enter:
            await config.on_enter()
        if self._global_on_enter:
            await self._global_on_enter(from_state, to_state)
