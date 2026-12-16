from __future__ import annotations

from typing import TYPE_CHECKING, Literal, final

from src.rules.monitor_base import Edge, LevelMonitor, StateSnapshot
from src.rules.monitor_config import MonitorConfig, MonitorType

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule


class MapMonitorConfig(MonitorConfig):
    type: Literal[MonitorType.MAP]
    event: Literal["DAYTIME_STARTED", "NIGHTTIME_STARTED", "PAUSED", "UNPAUSED"]

    @property
    def event_key(self) -> str:
        return f"{self.type}:{self.event}"

    def _create(self, bus: EventBus, rule: Rule) -> MapMonitor:
        return MapMonitor(rule, bus)


# Each event's signal (a MapState bool) and the edge of it that is the event
_SIGNALS: dict[str, tuple[str, Edge]] = {
    "DAYTIME_STARTED": ("daytime", Edge.RISING),
    "NIGHTTIME_STARTED": ("daytime", Edge.FALLING),
    "PAUSED": ("paused", Edge.RISING),
    "UNPAUSED": ("paused", Edge.FALLING),
}


class MapMonitor(LevelMonitor):
    """Fires when the game turns day or night, or is paused or unpaused (one event per rule).

    The last pre-game update reports night, so DAYTIME_STARTED fires at the horn.
    """

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._field, self.edge = _SIGNALS[rule.monitor.event]

    @final
    def get_level(self, snap: StateSnapshot) -> bool | None:
        """Is it daytime / paused (whichever this rule watches)?"""
        if snap.map is None:
            return None
        return getattr(snap.map, self._field)
