from __future__ import annotations

from dataclasses import dataclass

from src.rules.bus import Event, EventBus, EventPayload
from src.rules.config import Rule
from src.rules.monitor_base import EdgeMonitor, StateSnapshot
from src.state.items import MultiChargeItem, NoChargeItem, SingleChargeItem

USES_KEY = "stats:uses"  # the bus key every use is published under

ABILITY = "ability"
ITEM = "item"


@dataclass(frozen=True)
class Use(EventPayload):
    kind: str  # ABILITY or ITEM
    name: str  # e.g. "muerta_dead_shot", "item_blink"
    hero: str | None


class UsesMonitor:
    """Publishes a `Use` event every time any spell or item is used, for the stats.

    A use is what an `ability` / `item` COOLDOWN_STARTED rule on it would fire for: one of
    those monitors (the same classes, so Blink, wards, Charge of Darkness and Invoker
    are handled alike) is built for every non-passive ability and cooldown item the first time it
    is seen, on a private bus. Items without a cooldown (Tango, Salve) are not seen.

    Not a rule monitor (no rule, not in rules.json): `compile_rules` always adds one to
    `CompiledRules.builtin`. It publishes several events per update, each with a payload, so it
    has its own `run` instead of deriving from EdgeMonitor.
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._casts = EventBus()  # the cast monitors publish here
        # One cast monitor per "kind:name", kept for the app's lifetime: they hold no state, so
        # one built in an earlier match works in the next
        self._monitors: dict[str, EdgeMonitor] = {}
        self._used: list[tuple[str, str]] = []  # casts in the update being run, filled by _on_cast
        self._cast_targets: dict[str, tuple[str, str]] = {}  # each cast monitor's event key -> (kind, name)

    def run(self, prev: StateSnapshot | None, curr: StateSnapshot) -> None:
        """Run every cast monitor on the two updates and publish one Use event per cast."""
        if curr.map is None:
            return  # every in-progress update has one; like other monitors, skip a snapshot without its part
        # 1. Make sure every spell and item in this update has a cast monitor (new ones appear
        #    when an item is bought or a spell is invoked)
        for kind, name in _targets(curr):
            self._add(kind, name)
        # 2. Run them all; each cast lands in self._used through _on_cast
        self._used.clear()
        for monitor in self._monitors.values():
            monitor.run(prev, curr)
        # 3. Publish one Use event per cast on the app's bus, for the stats
        hero = curr.hero.name if self._used and curr.hero else None
        for kind, name in self._used:
            self._bus.emit(USES_KEY, Use(kind, name, hero))

    def _add(self, kind: str, name: str) -> None:
        """Build the cast monitor for one spell or item, unless it already has one."""
        key = f"{kind}:{name}"
        if key in self._monitors:
            return
        # The rule monitors take a Rule and read their target from it, so build the same rule an
        # `ability` / `item` COOLDOWN_STARTED trigger would have (no actions, never saved). build()
        # picks the class for the target (Blink, wards, Charge of Darkness get their own).
        rule = Rule.model_validate({
            "monitor": {"type": kind, "target": name, "event": "COOLDOWN_STARTED"},
            "actions": [],
        })
        # It publishes on the private bus, so its casts reach only _on_cast, never sounds
        # A monitor built mid-match (an item bought, a spell invoked) compares this update with
        # the previous one at once, so a spell Invoker invoked and cast between them counts.
        monitor = rule.monitor.build(self._casts, rule)
        self._monitors[key] = monitor
        event_key = rule.monitor.event_key
        self._cast_targets[event_key] = (kind, name)
        self._casts.subscribe(event_key, self._on_cast)

    def _on_cast(self, event: Event) -> None:
        """A cast monitor fired: note the cast."""
        self._used.append(self._cast_targets[event.key])


def _targets(snap: StateSnapshot) -> list[tuple[str, str]]:
    targets = [(ABILITY, a.name) for a in snap.abilities or () if not a.passive]
    targets += [
        (ITEM, i.name) for i in snap.items or ()
        if isinstance(i, (NoChargeItem, SingleChargeItem, MultiChargeItem))
    ]
    return targets
