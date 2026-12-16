from __future__ import annotations

from typing import TYPE_CHECKING, Literal, cast, final

from src.rules.monitor_base import EdgeMonitor, StateSnapshot
from src.rules.monitor_config import MonitorConfig, MonitorType

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule

class HeroBuffMonitorConfig(MonitorConfig):
    """Fires the moment the stack count of one permanent buff (`buff`) goes up or down.

    The backend does not know which buffs only grow (Tidehunter's Leviathan's Catch) and which
    also lose stacks (Muerta's Supernatural); that takes Dota knowledge, so the editor decides
    which events to offer for each buff.
    """
    type: Literal[MonitorType.HERO_BUFF]
    buff: str  # modifier name from hero.permanent_buffs, e.g. "modifier_muerta_supernatural"
    event: Literal["STACK_GAINED", "STACK_LOST"] = "STACK_GAINED"

    @property
    def event_key(self) -> str:
        return f"{self.type}:{self.buff}:{self.event}"

    def _create(self, bus: EventBus, rule: Rule) -> HeroBuffMonitor:
        return HeroBuffMonitor(rule, bus)


class HeroBuffMonitor(EdgeMonitor):
    """Fires when a permanent buff's stacks rise (STACK_GAINED) or fall (STACK_LOST).

    A missing key counts as 0 (Leviathan's Catch goes `{}` -> 1; Muerta starts at 0). A gap
    that spans several steps fires once. Joining mid-match with stacks already there is silent.
    """

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        cfg = cast("HeroBuffMonitorConfig", rule.monitor)
        self._buff, self._gained = cfg.buff, cfg.event == "STACK_GAINED"

    @final
    def should_fire(self, prev: StateSnapshot, curr: StateSnapshot) -> bool:
        prev_hero, curr_hero = self._heroes(prev, curr)
        if prev_hero is None or curr_hero is None:
            return False
        before = prev_hero.permanent_buffs.get(self._buff, 0)
        now = curr_hero.permanent_buffs.get(self._buff, 0)
        if self._gained:
            return now > before
        return now < before
