from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from src.rules.bus import Event, EventBus, EventPayload, EventType
from src.rules.config import Rule
from src.rules.monitor_base import Monitor, StateSnapshot
from src.rules.monitor_config import MonitorConfig, MonitorType
from src.state.abilities import Abilities
from src.state.items import MultiChargeItem, NoChargeItem, SingleChargeItem

USES_KEY = "stats:uses"  # the bus key every use is published under

ABILITY = "ability"
ITEM = "item"


@dataclass(frozen=True)
class Use(EventPayload):
    kind: str  # ABILITY or ITEM
    name: str  # e.g. "muerta_dead_shot", "item_blink"
    hero: str | None


class UsesMonitorConfig(MonitorConfig):
    """Built in, not a rule trigger: `compile_rules` always adds one (see `uses_rule`)."""
    type: Literal[MonitorType.USES] = MonitorType.USES

    def _create(self, bus: EventBus, rule: Rule) -> UsesMonitor:
        return UsesMonitor(rule, bus)


def uses_rule() -> Rule:
    """The built-in rule that carries the uses monitor; it has no actions and is not in rules.json."""
    return Rule.model_construct(id=USES_KEY, monitor=UsesMonitorConfig(), actions=[])


class UsesMonitor(Monitor):
    """Publishes a `Use` event every time any spell or item is used, for the stats.

    A use is what an `ability` / `item` COOLDOWN_STARTED rule on it would fire for: one of
    those monitors (the same classes, so Blink, BKB, wards, Charge of Darkness and Invoker
    are handled alike) is built for every non-passive ability and cooldown item seen this
    match, on a private bus. Items without a cooldown (Tango, Salve) are not seen.
    """

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self.clear()

    def evaluate(self, snap: StateSnapshot) -> None:
        if snap.map is None:
            return  # every in-progress update has one; like other monitors, skip a snapshot without its part
        # 1. Make sure every spell and item in this update has a cast monitor (new ones appear
        #    when an item is bought or a spell is invoked)
        for kind, name in _targets(snap):
            self._add(kind, name)
        self._seen_a_frame = True
        # 2. Run them all; each cast lands in self._used through _on_cast
        self._used.clear()
        for monitor in self._monitors.values():
            monitor.run(snap)
        # 3. Publish one Use event per cast on the app's bus, for the stats
        hero = snap.hero.name if self._used and snap.hero else None
        for kind, name in self._used:
            self._bus.emit(self._event_key, Use(kind, name, hero))

    def clear(self) -> None:
        self._casts = EventBus()  # the per-target monitors publish here
        self._monitors: dict[str, Monitor] = {}
        self._used: list[tuple[str, str]] = []
        self._seen_a_frame = False

    def _add(self, kind: str, name: str) -> None:
        """Build the cast monitor for one spell or item, unless it already has one this match."""
        key = f"{kind}:{name}"
        if key in self._monitors:
            return
        # The rule monitors take a Rule and read their target from it, so build the same rule an
        # `ability` / `item` COOLDOWN_STARTED trigger would have (no actions, never saved). build()
        # picks the class for the target (Blink, BKB, wards, Charge of Darkness get their own).
        rule = Rule.model_validate({
            "id": key,
            "monitor": {"type": kind, "target": name, "event": "COOLDOWN_STARTED"},
            "actions": [],
        })
        # It publishes on the private bus, so its casts reach only _on_cast, never sounds or lights
        monitor = rule.monitor.build(self._casts, rule)
        if self._seen_a_frame:
            # Appeared mid-match (bought, or invoked): first show it a frame without it, as if it
            # had been watched all match. So its first real frame isn't a silent first look, and a
            # spell Invoker invoked and cast between two updates counts.
            monitor.run(StateSnapshot(None, None, Abilities({}), None, None, None))
        self._monitors[key] = monitor
        self._casts.subscribe(key, self._on_cast)

    def _on_cast(self, event: Event) -> None:
        """A cast monitor fired: note the cast. Initial events are a first look at a cooldown
        already running, not a cast."""
        if event.type is EventType.STARTED and not event.initial:
            kind, name = event.key.split(":", 1)
            self._used.append((kind, name))


def _targets(snap: StateSnapshot) -> list[tuple[str, str]]:
    targets = [(ABILITY, a.name) for a in snap.abilities or () if not a.passive]
    targets += [
        (ITEM, i.name) for i in snap.items or ()
        if isinstance(i, (NoChargeItem, SingleChargeItem, MultiChargeItem))
    ]
    return targets
