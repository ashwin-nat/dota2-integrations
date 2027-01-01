from __future__ import annotations

from typing import TYPE_CHECKING, Literal, cast, final

from src.rules.monitor_base import Edge, LevelMonitor, StateSnapshot
from src.rules.monitor_config import MonitorConfig, MonitorType

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule

_TEAMS = ("radiant", "dire")


class MatchMonitorConfig(MonitorConfig):
    """Fires when the match ends, by its result for your team."""
    type: Literal[MonitorType.MATCH]
    event: Literal["MATCH_WON", "MATCH_LOST"]

    @property
    def event_key(self) -> str:
        return f"{self.type}:{self.event}"

    def _create(self, bus: EventBus, rule: Rule) -> MatchMonitor:
        return MatchMonitor(rule, bus)


class MatchMonitor(LevelMonitor):
    """Fires once when the winner becomes known: your team (MATCH_WON) or the other (MATCH_LOST).

    `win_team` is "none" until the match ends. It usually changes on the first post-game update,
    but sometimes on the last in-progress one, so this runs in both. Demo mode never sets it.
    """

    edge = Edge.RISING
    runs_after_game = True

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._won = cast("MatchMonitorConfig", rule.monitor).event == "MATCH_WON"

    @final
    def get_level(self, snap: StateSnapshot) -> bool | None:
        """Has the match ended with this rule's result? None without a team (spectating)."""
        if snap.map is None or snap.team not in _TEAMS:
            return None
        winner = snap.map.win_team
        return winner in _TEAMS and (winner == snap.team) == self._won
