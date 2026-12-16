from __future__ import annotations

from dataclasses import fields
from typing import TYPE_CHECKING, Literal, cast, final

from pydantic import computed_field, field_validator

from src.rules.monitor_base import Edge, EdgeMonitor, LevelMonitor, StateSnapshot
from src.rules.monitor_config import MonitorConfig, MonitorType
from src.state.hero import HeroState

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule


# Hero flags a hero_bool rule can watch. `alive` is left out: it keeps the legacy `hero` config
# (HERO_KILLED / HERO_RESPAWNED) and its HeroAliveMonitor subclass.
HERO_BOOL_FIELDS: tuple[str, ...] = tuple(
    f.name for f in fields(HeroState) if f.type == "bool | None" and f.name != "alive"
)


# Hero numbers a hero_int rule can watch
HERO_INT_FIELDS: tuple[str, ...] = tuple(f.name for f in fields(HeroState) if f.type == "int | None")


class HeroMonitorConfig(MonitorConfig):
    type: Literal[MonitorType.HERO]
    event: Literal["HERO_KILLED", "HERO_RESPAWNED"]

    @property
    def event_key(self) -> str:
        return f"{self.type}:{self.event}"

    def _create(self, bus: EventBus, rule: Rule) -> HeroAliveMonitor:
        return HeroAliveMonitor(rule, bus)


class HeroBoolMonitorConfig(MonitorConfig):
    """Fires when one of the hero's true/false flags (`field`) changes to `value`."""
    type: Literal[MonitorType.HERO_BOOL]
    field: str  # a HeroState bool, e.g. "stunned" or "aghanims_shard"
    value: bool = True

    @field_validator("field")
    @classmethod
    def field_must_be_a_hero_flag(cls, v: str) -> str:
        if v not in HERO_BOOL_FIELDS:
            raise ValueError(f"field must be one of {', '.join(HERO_BOOL_FIELDS)}, got: {v!r}")
        return v

    # Serialized like every other monitor's `event`, so the editor can tell triggers apart by type + event
    @computed_field  # type: ignore[prop-decorator]
    @property
    def event(self) -> str:
        return f"{self.field.upper()}_{'TRUE' if self.value else 'FALSE'}"

    @property
    def event_key(self) -> str:
        return f"{self.type}:{self.event}"

    def _create(self, bus: EventBus, rule: Rule) -> HeroBoolMonitor:
        return HeroBoolMonitor(rule, bus)


class HeroIntMonitorConfig(MonitorConfig):
    """Fires the moment one of the hero's numbers (`field`) rises, e.g. `buyback_cooldown` when buyback is used."""
    type: Literal[MonitorType.HERO_INT]
    field: str  # a HeroState int, e.g. "buyback_cooldown"

    @field_validator("field")
    @classmethod
    def field_must_be_a_hero_number(cls, v: str) -> str:
        if v not in HERO_INT_FIELDS:
            raise ValueError(f"field must be one of {', '.join(HERO_INT_FIELDS)}, got: {v!r}")
        return v

    # Serialized like every other monitor's `event`, so the editor can tell triggers apart by type + event
    @computed_field  # type: ignore[prop-decorator]
    @property
    def event(self) -> str:
        return f"{self.field.upper()}_RISES"

    @property
    def event_key(self) -> str:
        return f"{self.type}:{self.event}"

    def _create(self, bus: EventBus, rule: Rule) -> HeroIntMonitor:
        return HeroIntMonitor(rule, bus)


class HeroBoolMonitor(LevelMonitor):
    """Fires when a hero flag changes to the wanted value: its rising edge for `value` true, its
    falling edge for false.

    Only a change between two updates counts, so joining mid-game with the flag already in the
    wanted state does not fire.
    """

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._field, self.edge = self._settings(rule)

    def _settings(self, rule: Rule) -> tuple[str, Edge]:
        """The hero flag to watch and which edge of it fires."""
        cfg = cast("HeroBoolMonitorConfig", rule.monitor)
        if cfg.value == True:
            return cfg.field, Edge.RISING
        return cfg.field, Edge.FALLING

    @final
    def get_level(self, snap: StateSnapshot) -> bool | None:
        """The flag's value, None if the update lacks the hero or the flag."""
        hero = snap.hero
        if hero is None:
            return None
        return getattr(hero, self._field)


class HeroAliveMonitor(HeroBoolMonitor):
    """HERO_KILLED fires when the hero dies, HERO_RESPAWNED when it respawns.

    Why its own class: death/respawn came before hero_bool and keeps its legacy `hero` config and
    event names, so this maps those events onto the edges of the `alive` flag instead of reading
    field/value.
    """

    @final
    def _settings(self, rule: Rule) -> tuple[str, Edge]:
        if rule.monitor.event == "HERO_RESPAWNED":
            return "alive", Edge.RISING
        return "alive", Edge.FALLING


class HeroIntMonitor(EdgeMonitor):
    """Fires when a hero number is higher than in the previous update.

    Buyback is the motivating case: `buyback_cooldown` jumps 0 -> a large value (a game-time
    stamp, not a countdown) in the frame the buyback is bought, and stays there.
    """

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._field = cast("HeroIntMonitorConfig", rule.monitor).field

    @final
    def should_fire(self, prev: StateSnapshot, curr: StateSnapshot) -> bool:
        prev_hero, curr_hero = self._heroes(prev, curr)
        if prev_hero is None or curr_hero is None:
            return False
        before = getattr(prev_hero, self._field)
        now = getattr(curr_hero, self._field)
        if before is None or now is None:
            return False
        return now > before
