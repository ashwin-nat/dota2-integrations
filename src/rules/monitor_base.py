from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, ClassVar, final

from src.rules.monitor_config import MonitorConfig, MonitorType

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule
    from src.state.abilities import Abilities
    from src.state.hero import HeroState
    from src.state.items import Items
    from src.state.map import MapState


@dataclass(frozen=True)
class StateSnapshot:
    """Everything a monitor can look at, built once per update by GameState.

    A part is None when the update did not carry it; each monitor returns early
    if the part it needs is missing.
    """
    items: Items | None
    abilities: Abilities | None
    hero: HeroState | None
    map: MapState | None
    team: str | None = None  # your team, "radiant" or "dire"; None when spectating


class EdgeMonitor(ABC):
    """Watches the game and publishes its rule's event on the bus when the trigger happens between
    two updates (`should_fire(prev, curr)`). The lowest base of every monitor.

    Every event is a moment: a sound plays once. Nothing is sent when a state ends. A monitor
    remembers nothing: `GameState` passes the update before, and with none (startup, a new match)
    nothing fires, so a state that is already true (starting items, day) is never announced.
    """

    type: MonitorType  # set by MonitorConfig.build; used for logs and the startup counts
    # Also run during pre-game (clock -1:30 to the horn). Only monitors that read just the map clock.
    runs_before_horn: bool = False
    # Also run during post-game, whose snapshots carry only the map and your team.
    runs_after_game: bool = False

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        self._event_key = rule.monitor.event_key  # the bus key this monitor publishes under
        self._bus = bus

    @final
    def run(self, prev: StateSnapshot | None, curr: StateSnapshot) -> None:
        """Look at one update and the one before it (None at the start of a match); publish the
        rule's event if the trigger happened."""
        if prev is None:
            return
        if self.should_fire(prev, curr):
            self._bus.emit(self._event_key)

    @abstractmethod
    def should_fire(self, prev: StateSnapshot, curr: StateSnapshot) -> bool:
        """Did the trigger happen between these two updates? False if a part it needs is missing from either."""

    # Helpers for `should_fire`: one part of both updates, or (None, None) if either update lacks it
    # (nothing can be compared then).

    @final
    @staticmethod
    def _heroes(prev: StateSnapshot, curr: StateSnapshot) -> tuple[HeroState, HeroState] | tuple[None, None]:
        if prev.hero is None or curr.hero is None:
            return None, None
        return prev.hero, curr.hero

    @final
    @staticmethod
    def _maps(prev: StateSnapshot, curr: StateSnapshot) -> tuple[MapState, MapState] | tuple[None, None]:
        if prev.map is None or curr.map is None:
            return None, None
        return prev.map, curr.map

    @final
    @staticmethod
    def _items(prev: StateSnapshot, curr: StateSnapshot) -> tuple[Items, Items] | tuple[None, None]:
        if prev.items is None or curr.items is None:
            return None, None
        return prev.items, curr.items

    @final
    @staticmethod
    def _abilities(prev: StateSnapshot, curr: StateSnapshot) -> tuple[Abilities, Abilities] | tuple[None, None]:
        if prev.abilities is None or curr.abilities is None:
            return None, None
        return prev.abilities, curr.abilities


class Edge(Enum):
    """Which change of a level monitor's signal is its trigger."""
    RISING = "rising"    # false -> true (item bought, day starts, hero respawns)
    FALLING = "falling"  # true -> false (item lost, night starts, hero killed)


class LevelMonitor(EdgeMonitor):
    """An edge monitor whose trigger is one edge of a true/false signal from the game (the item is
    held, it is daytime, the hero is alive). It reads the signal in one update (`get_level`) and
    fires when it changes in the direction of `edge`, so a pair of events (item acquired / lost,
    day / night, respawned / killed) share one signal and differ only in the edge.

    Monitors whose trigger is not a change of a signal (a number rising, a timer, a cooldown
    starting) are plain EdgeMonitors and have no level.
    """

    # Set by every subclass: a class field when it is fixed (ItemLostMonitor), or in __init__ when
    # it depends on the rule (MapMonitor: day or night)
    edge: Edge

    @abstractmethod
    def get_level(self, snap: StateSnapshot) -> bool | None:
        """The signal in this update, whatever happened before. None if the update lacks the part
        it needs."""

    @final
    def should_fire(self, prev: StateSnapshot, curr: StateSnapshot) -> bool:
        was_true = self.get_level(prev)
        is_true = self.get_level(curr)
        # Only a change between two known values counts; None means we couldn't tell
        if was_true is None or is_true is None:
            return False
        if self.edge is Edge.RISING:
            return not was_true and is_true
        return was_true and not is_true


class TargetedMonitor(EdgeMonitor):
    """A monitor that watches one named target (an item or ability name).

    Combine it with the base for the kind of trigger: `LevelMonitor` for an edge of a true/false
    signal, `EdgeMonitor` for any other change. It adds the target and the lookup below.

    The target comes from the rule's monitor config (`target`). Its configs have several
    events, so every subclass says which one it handles, and the config finds it with
    `monitor_class`:

        class CooldownReadyMonitor(TargetedMonitor, LevelMonitor):
            for_type = MonitorType.ITEM
            for_event = "COOLDOWN_READY"

    `for_target` is a tuple of the item or ability names a class is limited to (others fall
    back to the class without one). The fields are inherited, so a
    specialised subclass sets only what differs (Blink: `for_target = ("item_blink",)`); a
    subclass that changes none just shares code.
    """

    # Every subclass must set for_type and for_event (checked in __init__)
    for_type: ClassVar[MonitorType | None] = None
    for_event: ClassVar[str | None] = None
    for_target: ClassVar[tuple[str, ...] | None] = None

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        assert self.for_type is not None, f"{type(self).__name__} must set for_type"
        assert self.for_event is not None, f"{type(self).__name__} must set for_event"
        super().__init__(rule, bus)
        self._target: str = rule.monitor.target

    @classmethod
    def declared_for(cls) -> list[tuple[MonitorType, str, str | None]]:
        """One (for_type, for_event, target) key per target this class handles (one key with
        target None when it has no `for_target`)."""
        # Every subclass today is a monitor for its own event; none exists only to share code.
        # These asserts catch a forgotten for_type / for_event, and a subclass that changes none
        # of the fields (it would claim its parent's event). If an intermediate base or a
        # code-sharing subclass is ever needed, remove them and skip such classes in monitor_class.
        assert cls.for_type is not None, f"{cls.__name__} must set for_type"
        assert cls.for_event is not None, f"{cls.__name__} must set for_event"
        for base in cls.__bases__:
            if issubclass(base, TargetedMonitor):
                assert (base.for_type, base.for_event, base.for_target) != (
                    cls.for_type, cls.for_event, cls.for_target
                ), f"{cls.__name__} sets the same for_type, for_event and for_target as {base.__name__}"
        assert cls.for_target is None or (
            isinstance(cls.for_target, tuple) and all(isinstance(t, str) for t in cls.for_target)
        ), f"{cls.__name__}.for_target must be a tuple of strings, e.g. (\"item_blink\",)"
        targets = cls.for_target or (None,)
        return [(cls.for_type, cls.for_event, target) for target in targets]


def _subclasses(cls: type[TargetedMonitor]) -> set[type[TargetedMonitor]]:
    found: set[type[TargetedMonitor]] = set()
    for sub in cls.__subclasses__():
        found.add(sub)
        found |= _subclasses(sub)
    return found


def monitor_class(
    monitor_type: MonitorType, event: str, target: str | None = None
) -> type[TargetedMonitor]:
    """The monitor class declared for this event and target, else the one for the event alone."""
    by_key: dict[tuple[MonitorType, str, str | None], type[TargetedMonitor]] = {}
    for cls in _subclasses(TargetedMonitor):
        for key in cls.declared_for():
            assert key not in by_key, f"{cls.__name__} and {by_key[key].__name__} both declare {key}"
            by_key[key] = cls
    found = by_key.get((monitor_type, event, target)) or by_key.get((monitor_type, event, None))
    # Config validation only lets through events listed in the config's Literal
    assert found is not None, f"no monitor class declared for {monitor_type} {event}"
    return found


class TargetedMonitorConfig(MonitorConfig):
    """Config for a type whose events each have their own TargetedMonitor subclass.

    `_create` builds the class declared for this config's type, event and target. A config
    with a fixed target (Midas, Blink) overrides `target` with a default that is not saved.
    """
    target: str
    event: str

    # Look up the classes declared for this type instead of the config's own (Blink rules use
    # the item classes); None means the config's `type`.
    uses_classes_of: ClassVar[MonitorType | None] = None

    @property
    def event_key(self) -> str:
        """`<type>:<target>:<event>`. Blink is an item rule on item_blink with its own editor card,
        so it uses the item type (the same trigger as an `item` rule on item_blink)."""
        kind = self.uses_classes_of or self.type
        return f"{kind}:{self.target}:{self.event}"

    def _create(self, bus: EventBus, rule: Rule) -> TargetedMonitor:
        return monitor_class(self.uses_classes_of or self.type, self.event, self.target)(rule, bus)
