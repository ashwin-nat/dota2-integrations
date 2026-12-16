from __future__ import annotations

from dataclasses import fields
from typing import TYPE_CHECKING, Literal, cast, final

from pydantic import computed_field, field_validator

from src.rules.monitor_base import MonitorBase, StateSnapshot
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

    def _create(self, bus: EventBus, rule: Rule) -> HeroIntMonitor:
        return HeroIntMonitor(rule, bus)


class HeroBoolMonitor(MonitorBase):
    """Fires when a hero flag changes to the wanted value.

    The first update only records the flag, so joining mid-game with the flag already
    in the wanted state does not fire.
    """

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._field, self._value = self._settings(rule)
        self._prev: bool | None = None

    def _settings(self, rule: Rule) -> tuple[str, bool]:
        """The hero flag to watch and the value that counts as 'in state'."""
        cfg = cast("HeroBoolMonitorConfig", rule.monitor)
        return cfg.field, cfg.value

    def evaluate(self, snap: StateSnapshot) -> None:
        hero = snap.hero
        if hero is None:
            return
        current = getattr(hero, self._field)
        if current is None:
            return
        if current == self._value and self._prev is not None and self._prev != current:
            self._fire()
        self._prev = current

    @final
    def on_clear(self) -> None:
        self._prev = None


class HeroAliveMonitor(HeroBoolMonitor):
    """HERO_KILLED fires when the hero dies, HERO_RESPAWNED when it respawns.

    Why its own class: death/respawn came before hero_bool and keeps its legacy `hero` config and
    event names, so this maps those events onto the `alive` flag instead of reading field/value.
    """

    def _settings(self, rule: Rule) -> tuple[str, bool]:
        return "alive", rule.monitor.event == "HERO_RESPAWNED"


class HeroIntMonitor(MonitorBase):
    """Fires when a hero number is higher than in the previous update.

    The first update only records the number, so joining mid-game does not fire. Buyback is
    the motivating case: `buyback_cooldown` jumps 0 -> a large value (a game-time stamp, not a
    countdown) in the frame the buyback is bought, and stays there.
    """

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._field = cast("HeroIntMonitorConfig", rule.monitor).field
        self._prev: int | None = None

    def evaluate(self, snap: StateSnapshot) -> None:
        hero = snap.hero
        if hero is None:
            return
        current = getattr(hero, self._field)
        if current is None:
            return
        if self._prev is not None and current > self._prev:
            self._fire()
        self._prev = current

    @final
    def on_clear(self) -> None:
        self._prev = None
