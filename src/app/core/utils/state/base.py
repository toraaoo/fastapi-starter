"""
Base state machine with shared logic.
"""

from typing import (
    Generic,
    Optional,
    Dict,
    List,
)

from .types import StateT, EventT, Transition, StateConfig


class BaseStateMachine(Generic[StateT, EventT]):
    """
    Base class with shared state machine logic.

    This class contains common functionality used by both sync and async
    state machine implementations.
    """

    def __init__(
        self,
        initial_state: StateT,
        transitions: List[Transition[StateT, EventT]] = [],
    ) -> None:
        self._initial_state: StateT = initial_state
        self._state: StateT = initial_state
        self._transitions: List[Transition[StateT, EventT]] = list(transitions)
        self._state_configs: Dict[StateT, StateConfig[StateT]] = {}

    @property
    def initial_state(self) -> StateT:
        """Returns the initial state for this state machine."""
        return self._initial_state

    @property
    def state(self) -> StateT:
        """Returns the current state."""
        return self._state

    @property
    def transitions(self) -> List[Transition[StateT, EventT]]:
        """Returns a copy of the current transitions."""
        return self._transitions.copy()

    def configure_state(self, config: StateConfig[StateT]) -> None:
        """
        Configure a specific state with hooks and allowed transitions.

        Args:
            config: The state configuration.
        """
        self._state_configs[config.state] = config

    def add_transition(self, transition: Transition[StateT, EventT]) -> None:
        """
        Add a transition at runtime.

        Args:
            transition: The transition to add.
        """
        self._transitions.append(transition)

    def add_transitions(self, transitions: List[Transition[StateT, EventT]]) -> None:
        """
        Add multiple transitions at runtime.

        Args:
            transitions: List of transitions to add.
        """
        self._transitions.extend(transitions)

    def remove_transition(
        self,
        source: StateT,
        target: StateT,
        event: Optional[EventT] = None,
    ) -> bool:
        """
        Remove a transition matching the given criteria.

        Args:
            source: The source state of the transition.
            target: The target state of the transition.
            event: Optional event to match.

        Returns:
            True if a transition was removed, False otherwise.
        """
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
        """
        Reset the state machine to its initial state or a specified state.

        Args:
            state: Optional state to reset to. Defaults to initial_state.
        """
        self._state = state or self._initial_state

    def is_in_state(self, *states: StateT) -> bool:
        """
        Check if the current state is one of the specified states.

        Args:
            *states: States to check against.

        Returns:
            True if the current state matches any of the specified states.
        """
        return self._state in states

    def _check_state_config_allows(self, target: StateT) -> bool:
        """Check if the state configuration allows the transition."""
        config = self._state_configs.get(self._state)
        if config is None or config.allowed_transitions is None:
            return True
        return target in config.allowed_transitions

    def _find_matching_transitions(
        self,
        target: Optional[StateT] = None,
        event: Optional[EventT] = None,
    ) -> List[Transition[StateT, EventT]]:
        """Find transitions matching the current state and optional target/event."""
        matches = []
        for transition in self._transitions:
            if self._state not in transition.get_sources():
                continue
            if target is not None and transition.target != target:
                continue
            if event is not None and transition.event != event:
                continue
            matches.append(transition)
        return matches
