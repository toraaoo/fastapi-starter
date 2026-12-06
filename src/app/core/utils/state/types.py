"""
State machine type definitions and dataclasses.
"""

from enum import Enum
from typing import (
    TypeVar,
    Generic,
    Callable,
    Optional,
    Set,
    Awaitable,
)
from dataclasses import dataclass


StateT = TypeVar("StateT", bound=Enum)
EventT = TypeVar("EventT", bound=Enum)

# Type aliases for async callables
AsyncGuard = Callable[..., Awaitable[bool]]
AsyncCallback = Callable[..., Awaitable[None]]


@dataclass
class Transition(Generic[StateT, EventT]):
    """
    Represents a state transition.

    Attributes:
        source: The source state(s) for this transition.
        target: The target state after the transition.
        event: Optional event that triggers this transition.
        guard: Optional callable that must return True for the transition to proceed.
        on_transition: Optional callback executed during the transition.
    """

    source: StateT | Set[StateT]
    target: StateT
    event: Optional[EventT] = None
    guard: Optional[Callable[..., bool]] = None
    on_transition: Optional[Callable[..., None]] = None

    def get_sources(self) -> Set[StateT]:
        """Returns the source states as a set."""
        if isinstance(self.source, set):
            return self.source
        return {self.source}


@dataclass
class StateConfig(Generic[StateT]):
    """
    Configuration for a specific state.

    Attributes:
        state: The state this configuration applies to.
        on_enter: Optional callback executed when entering this state.
        on_exit: Optional callback executed when exiting this state.
        allowed_transitions: Optional set of states that can be transitioned to.
    """

    state: StateT
    on_enter: Optional[Callable[..., None]] = None
    on_exit: Optional[Callable[..., None]] = None
    allowed_transitions: Optional[Set[StateT]] = None


@dataclass
class AsyncTransition(Generic[StateT, EventT]):
    """
    Represents an async state transition.

    Attributes:
        source: The source state(s) for this transition.
        target: The target state after the transition.
        event: Optional event that triggers this transition.
        guard: Optional async callable that must return True for the transition to proceed.
        on_transition: Optional async callback executed during the transition.
    """

    source: StateT | Set[StateT]
    target: StateT
    event: Optional[EventT] = None
    guard: Optional[AsyncGuard] = None
    on_transition: Optional[AsyncCallback] = None

    def get_sources(self) -> Set[StateT]:
        """Returns the source states as a set."""
        if isinstance(self.source, set):
            return self.source
        return {self.source}


@dataclass
class AsyncStateConfig(Generic[StateT]):
    """
    Configuration for a specific state with async hooks.

    Attributes:
        state: The state this configuration applies to.
        on_enter: Optional async callback executed when entering this state.
        on_exit: Optional async callback executed when exiting this state.
        allowed_transitions: Optional set of states that can be transitioned to.
    """

    state: StateT
    on_enter: Optional[AsyncCallback] = None
    on_exit: Optional[AsyncCallback] = None
    allowed_transitions: Optional[Set[StateT]] = None
