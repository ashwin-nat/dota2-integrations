from __future__ import annotations

from abc import abstractmethod
from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule
    from src.rules.monitor_base import EdgeMonitor


class MonitorType(StrEnum):
    ITEM  = "item"
    MIDAS = "midas"
    BLINK = "blink"
    MAP   = "map"
    MATCH = "match"
    HERO  = "hero"
    HERO_BOOL = "hero_bool"
    HERO_INT = "hero_int"
    HERO_BUFF = "hero_buff"
    ABILITY = "ability"
    PERIODIC = "periodic"
    ONCE = "once"


class MonitorConfig(BaseModel):
    """Base for the `monitor` block of a rule.

    Each monitor module defines its own subclass next to its monitor class. The
    `AnyMonitor` union in `config.py` is the one place that lists them all.
    """
    type: MonitorType

    @property
    @abstractmethod
    def event_key(self) -> str:
        """The trigger, as a string: equal for two rules on the same trigger, and the bus key
        its monitor publishes under. Built from `type` and whatever else tells this config's
        triggers apart (event, target, buff, schedule). `triggerKey` in the editor's app.js
        must agree (tests/test_event_keys.py checks it)."""

    def build(self, bus: EventBus, rule: Rule) -> EdgeMonitor:
        """Create the runtime monitor for `rule`, tagged with its type.

        The monitor publishes under the rule's id, so every rule has its own monitor
        and two rules on the same trigger never share (or double-fire) each other's actions.
        """
        monitor = self._create(bus, rule)
        monitor.type = self.type
        return monitor

    @abstractmethod
    def _create(self, bus: EventBus, rule: Rule) -> EdgeMonitor:
        """Construct the runtime monitor."""
