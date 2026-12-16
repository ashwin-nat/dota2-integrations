from __future__ import annotations

from typing import TYPE_CHECKING, Literal, cast, final

from pydantic import Field, model_validator

from src.rules.monitor_base import Edge, EdgeMonitor, LevelMonitor, StateSnapshot
from src.rules.monitor_config import MonitorConfig, MonitorType

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule


class PeriodicMonitorConfig(MonitorConfig):
    """Fires every `period` seconds of game clock, shifted by `offset` seconds."""
    type: Literal[MonitorType.PERIODIC]
    period: int = Field(ge=1)
    offset: int = Field(ge=-59, le=59, default=0)
    # Game clock seconds (may be negative); only triggers inside [min_time, max_time] fire
    min_time: int | None = None
    max_time: int | None = None

    @model_validator(mode="after")
    def min_must_not_exceed_max(self) -> PeriodicMonitorConfig:
        if self.min_time is not None and self.max_time is not None and self.min_time > self.max_time:
            raise ValueError(f"min_time ({self.min_time}) cannot be greater than max_time ({self.max_time})")
        return self

    @property
    def event(self) -> str:
        return "TICK"

    @property
    def event_key(self) -> str:
        """The schedule: `periodic:<period>:<offset>:<min_time>:<max_time>`, `-` for no limit."""
        min_time = "-" if self.min_time is None else self.min_time
        max_time = "-" if self.max_time is None else self.max_time
        return f"{self.type}:{self.period}:{self.offset}:{min_time}:{max_time}"

    def _create(self, bus: EventBus, rule: Rule) -> PeriodicMonitor:
        return PeriodicMonitor(rule, bus)


class PeriodicMonitor(EdgeMonitor):
    """Fires whenever the game clock passes a time t where t % period == offset % period.

    Clock time starts negative (pre-horn) but never goes backwards, so a trigger
    fires when it lies in (previous clock, current clock]. If a gap in updates
    spans several triggers, it fires once. Only triggers within
    [min_time, max_time] (clock seconds, both optional, inclusive) fire. Joining mid-game does
    not fire for a past trigger.
    """

    runs_before_horn = True

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        cfg = cast("PeriodicMonitorConfig", rule.monitor)
        self._period = cfg.period
        self._offset = cfg.offset
        self._min_time = cfg.min_time  # triggers before this clock time are skipped
        self._max_time = cfg.max_time  # triggers after this clock time are skipped

    @final
    def should_fire(self, prev: StateSnapshot, curr: StateSnapshot) -> bool:
        prev_map, curr_map = self._maps(prev, curr)
        if prev_map is None or curr_map is None:
            return False
        clock = curr_map.clock_time
        # Latest trigger at or before `clock`, capped at max_time (Python's % is
        # non-negative for a positive period)
        upper = clock if self._max_time is None else min(clock, self._max_time)
        latest = upper - ((upper - self._offset) % self._period)
        if latest <= prev_map.clock_time:
            return False  # no trigger since the previous update
        if self._min_time is not None and latest < self._min_time:
            return False  # before the first allowed trigger
        return True


class OnceMonitorConfig(MonitorConfig):
    """Fires a single time per match, when the game clock reaches `time` seconds (may be negative)."""
    type: Literal[MonitorType.ONCE]
    time: int

    @property
    def event(self) -> str:
        return "TICK"

    @property
    def event_key(self) -> str:
        return f"{self.type}:{self.time}"

    def _create(self, bus: EventBus, rule: Rule) -> OnceMonitor:
        return OnceMonitor(rule, bus)


class OnceMonitor(LevelMonitor):
    """Fires when the game clock passes `time`: time lies in (previous clock, current clock].

    The clock never goes backwards within a match, so this fires at most once. Joining after
    `time` does not fire.
    """

    runs_before_horn = True
    edge = Edge.RISING

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._time = cast("OnceMonitorConfig", rule.monitor).time

    @final
    def get_level(self, snap: StateSnapshot) -> bool | None:
        """Has the clock reached `time`?"""
        if snap.map is None:
            return None
        return snap.map.clock_time >= self._time
