from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EventPayload:
    """Base class for the data an Event carries. Subclass it (frozen dataclass) for each kind of game event."""


@dataclass(frozen=True)
class Event:
    """Something happened: a rule's trigger, or a game event (chat, game ended, stats)."""
    key: str
    game_time: int | None
    clock_time: int | None
    payload: EventPayload | None = None  # parsed data for events that carry some (e.g. a chat message)
    initial: bool = False  # from a monitor's first update, so the state was already true; nothing just happened
    match_id: str | None = None  # the match being played when it was published


Handler = Callable[[Event], None]  # plain function: must not block or await


class EventBus:
    """Synchronous topic router. Knows nothing about actions or queues."""

    def __init__(self, history_size: int = 0) -> None:
        """`history_size` > 0 keeps that many recent events for debugging (--debug); 0 keeps none."""
        self._subscribers: dict[str, list[Handler]] = {}
        self._persistent: dict[str, list[Handler]] = {}  # survive reset(), for app-level subscribers
        # Stamped onto events; GameState sets these on each update, before monitors run.
        self.game_time: int | None = None
        self.clock_time: int | None = None  # negative before the horn
        self.match_id: str | None = None
        self.initial = False  # set by Monitor.run while a monitor handles its first update
        self.published = 0  # total events published
        self.history: deque[Event] | None = deque(maxlen=history_size) if history_size > 0 else None

    def reset(self) -> None:
        """Drop every subscriber except persistent ones, before recompiling rules on a config reload."""
        self._subscribers = {k: list(v) for k, v in self._persistent.items()}

    def subscribe(self, key: str, handler: Handler, persistent: bool = False) -> None:
        """Register a handler for a key. Startup only; handlers run in subscription order.
        Persistent handlers (not tied to rules) are kept by reset()."""
        self._subscribers.setdefault(key, []).append(handler)
        if persistent:
            self._persistent.setdefault(key, []).append(handler)

    def emit(self, key: str, payload: EventPayload | None = None) -> None:
        """Publish an event to the key's handlers, in subscription order."""
        event = Event(key, self.game_time, self.clock_time, payload, self.initial, self.match_id)
        self.published += 1
        if self.history is not None:
            self.history.append(event)
        handlers = self._subscribers.get(key)
        if not handlers:
            return
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                # One broken executor must not stop the others or break the tick
                logger.exception(f"Handler failed for event {key!r}")
