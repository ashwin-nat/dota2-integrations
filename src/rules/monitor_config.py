from __future__ import annotations

from abc import abstractmethod
from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule
    from src.rules.monitor_base import MonitorBase


class MonitorType(StrEnum):
    ITEM  = "item"
    MIDAS = "midas"
    BLINK = "blink"
    MAP   = "map"
    HERO  = "hero"
    HERO_BOOL = "hero_bool"
    HERO_INT = "hero_int"
    HERO_BUFF = "hero_buff"
    ABILITY = "ability"
    PERIODIC = "periodic"
    ONCE = "once"
    USES = "uses"  # built in, every spell / item use for the stats; not a rule trigger


class MonitorConfig(BaseModel):
    """Base for the `monitor` block of a rule.

    Each monitor module defines its own subclass next to its monitor class. The
    `AnyMonitor` union in `config.py` is the one place that lists them all.
    """
    type: MonitorType

    def build(self, bus: EventBus, rule: Rule) -> MonitorBase:
        """Create the runtime monitor for `rule`, tagged with its type.

        The monitor publishes under the rule's id, so every rule has its own monitor
        and two rules on the same trigger never share (or double-fire) each other's actions.
        """
        monitor = self._create(bus, rule)
        monitor.type = self.type
        return monitor

    @abstractmethod
    def _create(self, bus: EventBus, rule: Rule) -> MonitorBase:
        """Construct the runtime monitor."""
