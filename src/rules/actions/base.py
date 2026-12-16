from __future__ import annotations

import asyncio
from abc import ABC
from collections.abc import Coroutine, Iterable
from dataclasses import dataclass
from typing import Any, ClassVar, Generic, TypeVar

from src.rules.bus import Event
from src.rules.config import ActionType, BaseAction
from src.rules.monitor_config import MonitorType


A = TypeVar("A", bound=BaseAction)


@dataclass(frozen=True)
class ActionBinding(Generic[A]):
    """An enabled action plus the details of the rule it came from."""
    event_key: str  # the trigger the action fired on (its rule's monitor.event_key)
    monitor_type: MonitorType
    event_name: str
    action: A


def describe(binding: ActionBinding[Any], event: Event) -> str:
    """Log context for an action firing: the owning rule plus the event times."""
    return (
        f"trigger={binding.event_key} monitor={binding.monitor_type} event={binding.event_name} "
        f"game_time={event.game_time} clock_time={event.clock_time}"
    )


class ActionExecutor(ABC, Generic[A]):
    """Runs one action type. Subscribes to the event keys its bindings were registered under.

    `on_event` only queues the event's bindings; the executor's worker (`workers()`) drains
    `_queue` and does the slow part (playing a sound, an HTTP call).
    """

    action_type: ClassVar[ActionType]

    def __init__(self) -> None:
        self._bindings: dict[str, list[ActionBinding[A]]] = {}
        self._queue: asyncio.Queue[tuple[ActionBinding[A], Event]] = asyncio.Queue()

    def register(self, key: str, binding: ActionBinding[A]) -> None:
        """Startup only."""
        self._bindings.setdefault(key, []).append(binding)

    def reset(self) -> None:
        """Drop every binding, before recompiling rules on a config reload. Workers keep running."""
        self._bindings.clear()

    def keys(self) -> Iterable[str]:
        return self._bindings.keys()

    def on_event(self, event: Event) -> None:
        """Queue every action bound to the event's key. Fast, never blocks (a bus handler)."""
        for binding in self._bindings.get(event.key, []):
            self._queue.put_nowait((binding, event))

    def workers(self) -> dict[str, Coroutine[Any, Any, None]]:
        """Background coroutines to run as tasks; most executors have none."""
        return {}
