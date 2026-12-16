from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar, Literal, final

from pydantic import Field

from src.rules.monitor_base import StateSnapshot, TargetedMonitorConfig, TargetedMonitor
from src.rules.monitor_config import MonitorType
from src.state.items import BaseItem, NoChargeItem, SingleChargeItem, MultiChargeItem

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule

logger = logging.getLogger(__name__)


class ItemMonitorConfig(TargetedMonitorConfig):
    """Item events. Items with their own class for an event (Blink, wards) set `for_target` on it."""
    type: Literal[MonitorType.ITEM]
    event: Literal["COOLDOWN_READY", "COOLDOWN_STARTED", "ITEM_ACQUIRED", "ITEM_LOST"]


class MidasMonitorConfig(TargetedMonitorConfig):
    """Monitor for Hand of Midas charge-specific events.

    Why its own type: what matters for Midas is its charge count (0-2), which the generic item
    events (cooldown, in inventory) don't look at. Midas bought/lost still uses the `item` type.
    """
    type: Literal[MonitorType.MIDAS]
    target: Literal["item_hand_of_midas"] = Field("item_hand_of_midas", exclude=True)
    event: Literal["CHARGED", "OVERCHARGED"]


class BlinkMonitorConfig(TargetedMonitorConfig):
    """Monitor for Blink Dagger item events: an `item` rule on item_blink, with its own editor entry.

    Why its own type: only so Blink gets its own card in the editor. The behaviour lives in the
    item classes (`uses_classes_of`), with BlinkCooldownStartedMonitor for its cancel penalty.
    """
    type: Literal[MonitorType.BLINK]
    target: Literal["item_blink"] = Field("item_blink", exclude=True)
    event: Literal["COOLDOWN_READY", "COOLDOWN_STARTED", "ITEM_ACQUIRED", "ITEM_LOST"]
    uses_classes_of = MonitorType.ITEM


class CooldownReadyMonitor(TargetedMonitor):
    """Fires when the target item comes off cooldown (> 0 to 0)."""
    for_type = MonitorType.ITEM
    for_event = "COOLDOWN_READY"

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._prev_cooldown: int | None = None

    def evaluate(self, snap: StateSnapshot) -> None:
        items = snap.items
        if items is None:
            return
        curr = items.find(self._target)
        cooldown = _get_cooldown(curr)
        if cooldown is None:
            self._prev_cooldown = None
            return
        if self._prev_cooldown is not None and self._prev_cooldown > 0 and cooldown == 0:
            self._fire()
        self._prev_cooldown = cooldown

    @final
    def on_clear(self) -> None:
        self._prev_cooldown = None


class CooldownStartedMonitor(TargetedMonitor):
    """Fires when the target item is used: its cooldown rises to (nearly) its full value.

    Any rise counts, not only one from 0: updates come about a second apart, so an item used the
    moment it comes off cooldown can read 1 -> 55 with no 0 in between (Arcane Boots in
    recordings/ad_snap_buyback.jsonl, frame 2501), as abilities do.
    """
    for_type = MonitorType.ITEM
    for_event = "COOLDOWN_STARTED"

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._prev_cooldown: int | None = None

    def evaluate(self, snap: StateSnapshot) -> None:
        items = snap.items
        if items is None:
            return
        curr = items.find(self._target)
        cooldown = _get_cooldown(curr)
        if cooldown is None:
            self._prev_cooldown = None
            return
        assert isinstance(curr, (NoChargeItem, SingleChargeItem, MultiChargeItem))
        if self._started(curr, cooldown):
            logger.info(f"Emitting {self._event_key} because cooldown started (was {self._prev_cooldown}, now {cooldown})")
            logger.info(f"Item state: {curr}")
            self._fire()
        self._prev_cooldown = cooldown

    def _started(self, curr: NoChargeItem | SingleChargeItem | MultiChargeItem, cooldown: int) -> bool:
        return self._prev_cooldown is not None and cooldown > self._prev_cooldown and _just_used(curr, cooldown)

    @final
    def on_clear(self) -> None:
        self._prev_cooldown = None


class ItemAcquiredMonitor(TargetedMonitor):
    """Fires when the target item appears anywhere in the inventory."""
    for_type = MonitorType.ITEM
    for_event = "ITEM_ACQUIRED"

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._seen: bool = False

    def evaluate(self, snap: StateSnapshot) -> None:
        items = snap.items
        if items is None:
            return
        found = items.find(self._target) is not None
        if not found:
            self._seen = False
        elif not self._seen:
            self._seen = True
            self._fire()

    @final
    def on_clear(self) -> None:
        self._seen = False


class ItemLostMonitor(TargetedMonitor):
    """Fires when the target item disappears from the inventory."""
    for_type = MonitorType.ITEM
    for_event = "ITEM_LOST"

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._had_item: bool = False

    def evaluate(self, snap: StateSnapshot) -> None:
        items = snap.items
        if items is None:
            return
        has_item = items.find(self._target) is not None
        if self._had_item and not has_item:
            self._fire()
        self._had_item = has_item

    @final
    def on_clear(self) -> None:
        self._had_item = False


class MidasChargedMonitor(TargetedMonitor):
    """Fires when Midas reaches exactly 1 charge, including when first seen at 1 (it is bought with 1).

    Assumes charges never jump 2 -> 0 (would be a game bug).
    """
    for_type = MonitorType.MIDAS
    for_event = "CHARGED"
    wanted_charges: ClassVar[int] = 1  # the charge count this event is about

    def __init__(self, rule: Rule, bus: EventBus) -> None:
        super().__init__(rule, bus)
        self._prev_charges: int | None = None  # None while there is no Midas

    def evaluate(self, snap: StateSnapshot) -> None:
        items = snap.items
        if items is None:
            return
        curr = items.find(self._target)
        charges = curr.charges if isinstance(curr, MultiChargeItem) else None
        if charges == self.wanted_charges and self._prev_charges != self.wanted_charges:
            self._fire()
        self._prev_charges = charges

    @final
    def on_clear(self) -> None:
        self._prev_charges = None


class MidasOverchargedMonitor(MidasChargedMonitor):
    """Fires when Midas reaches 2 charges."""
    for_event = "OVERCHARGED"
    wanted_charges = 2


class BlinkCooldownStartedMonitor(CooldownStartedMonitor):
    """Fires when Blink Dagger is used (cooldown 0 -> >0), ignoring cancel-penalty cooldowns (max_cooldown==4).

    Why its own class: taking damage puts Blink on a 3 s cooldown without it being used, which
    the generic item monitor would read as a cast.
    """
    for_target = ("item_blink",)

    def _started(self, curr: NoChargeItem | SingleChargeItem | MultiChargeItem, cooldown: int) -> bool:
        # When the player gets hit, blink gets cancelled for 3 sec (game for whatever reason reprots it as 4)
        cancelled = curr.max_cooldown == 4
        return not cancelled and self._prev_cooldown == 0 and cooldown > 0


class WardCooldownStartedMonitor(CooldownStartedMonitor):
    """Fires when an observer, sentry or dispenser ward is placed (cooldown 0 -> > 0).

    Why its own class: wards report max_cooldown 1 (cooldown 1) only for the frame or two after
    a use, and keep max_cooldown 1 at cooldown 0 for the rest of the match if charges remain.
    The generic check (cooldown == max_cooldown - 1) is then 0 == 0 on every frame, so it fired
    once a second until the ward was gone (soundbo.log, 2026-11-22 13:26), and never on a real use.
    """
    for_target = ("item_ward_observer", "item_ward_sentry", "item_ward_dispenser")

    def _started(self, curr: NoChargeItem | SingleChargeItem | MultiChargeItem, cooldown: int) -> bool:
        return self._prev_cooldown == 0 and cooldown > 0


def _just_used(item: NoChargeItem | SingleChargeItem | MultiChargeItem, cooldown: int) -> bool:
    """Is this cooldown a fresh use: the item's full cooldown, or up to 2 s into it?

    The game usually shows one second less than max_cooldown right after a use. Updates
    come about once a second, so the first one after a use can also show two seconds
    less, or (for some items, like Bottle and Meteor Hammer) the full max_cooldown.
    A cooldown much shorter than that isn't a use (e.g. a penalty for swapping items).
    """
    return cooldown > 0 and 0 <= item.max_cooldown - cooldown <= 2


def _get_cooldown(item: BaseItem | None) -> int | None:
    if isinstance(item, (NoChargeItem, SingleChargeItem, MultiChargeItem)):
        return item.cooldown
    return None
