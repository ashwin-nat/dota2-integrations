from __future__ import annotations

import logging
from typing import ClassVar, Literal, final

from pydantic import Field

from src.rules.monitor_base import Edge, EdgeMonitor, LevelMonitor, StateSnapshot, TargetedMonitor, TargetedMonitorConfig
from src.rules.monitor_config import MonitorType
from src.state.items import BaseItem, NoChargeItem, SingleChargeItem, MultiChargeItem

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


class CooldownReadyMonitor(TargetedMonitor, LevelMonitor):
    """Fires when the target item comes off cooldown (> 0 to 0): the falling edge of "on cooldown".

    The rising edge is not a use (see CooldownStartedMonitor), so it has no event of its own.
    """
    for_type = MonitorType.ITEM
    for_event = "COOLDOWN_READY"
    edge = Edge.FALLING

    @final
    def get_level(self, snap: StateSnapshot) -> bool | None:
        """Is the item on cooldown? None without items, or without this item (or a cooldown on it)."""
        if snap.items is None:
            return None
        cooldown = _get_cooldown(snap.items.find(self._target))
        if cooldown is None:
            return None
        return cooldown > 0


class CooldownStartedMonitor(TargetedMonitor, EdgeMonitor):
    """Fires when the target item is used: its cooldown rises to (nearly) its full value.

    Any rise counts, not only one from 0: updates come about a second apart, so an item used the
    moment it comes off cooldown can read 1 -> 55 with no 0 in between (Arcane Boots in
    recordings/ad_snap_buyback.jsonl, frame 2501), as abilities do.
    """
    for_type = MonitorType.ITEM
    for_event = "COOLDOWN_STARTED"

    @final
    def should_fire(self, prev: StateSnapshot, curr: StateSnapshot) -> bool:
        prev_items, curr_items = self._items(prev, curr)
        if prev_items is None or curr_items is None:
            return False
        item = curr_items.find(self._target)
        before = _get_cooldown(prev_items.find(self._target))
        now = _get_cooldown(item)
        if before is None or now is None:
            return False  # not held in both updates, or no cooldown
        assert isinstance(item, (NoChargeItem, SingleChargeItem, MultiChargeItem))
        if not self._started(item, before, now):
            return False
        logger.info(f"Emitting {self._event_key} because cooldown started (was {before}, now {now})")
        logger.info(f"Item state: {item}")
        return True

    def _started(self, item: NoChargeItem | SingleChargeItem | MultiChargeItem, before: int, now: int) -> bool:
        """Does the cooldown going from `before` to `now` mean the item was used?"""
        return now > before and _just_used(item, now)


class ItemAcquiredMonitor(TargetedMonitor, LevelMonitor):
    """Fires when the target item appears anywhere in the inventory (rising edge of "held")."""
    for_type = MonitorType.ITEM
    for_event = "ITEM_ACQUIRED"
    edge = Edge.RISING

    @final
    def get_level(self, snap: StateSnapshot) -> bool | None:
        """Is the item held?"""
        if snap.items is None:
            return None
        return snap.items.find(self._target) is not None


class ItemLostMonitor(ItemAcquiredMonitor):
    """Fires when the target item disappears from the inventory (falling edge of "held")."""
    for_event = "ITEM_LOST"
    edge = Edge.FALLING


class MidasChargedMonitor(TargetedMonitor, LevelMonitor):
    """Fires when Midas reaches exactly 1 charge, including when it is bought (it comes with 1).

    Assumes charges never jump 2 -> 0 (would be a game bug).
    """
    for_type = MonitorType.MIDAS
    for_event = "CHARGED"
    edge = Edge.RISING
    wanted_charges: ClassVar[int] = 1  # the charge count this event is about

    @final
    def get_level(self, snap: StateSnapshot) -> bool | None:
        """Does Midas have `wanted_charges`? False without a Midas, so buying one counts."""
        if snap.items is None:
            return None
        midas = snap.items.find(self._target)
        if not isinstance(midas, MultiChargeItem):
            return False
        return midas.charges == self.wanted_charges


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

    @final
    def _started(self, item: NoChargeItem | SingleChargeItem | MultiChargeItem, before: int, now: int) -> bool:
        # When the player gets hit, blink gets cancelled for 3 sec (game for whatever reason reports it as 4)
        cancelled = item.max_cooldown == 4
        return not cancelled and before == 0 and now > 0


class WardCooldownStartedMonitor(CooldownStartedMonitor):
    """Fires when an observer, sentry or dispenser ward is placed (cooldown 0 -> > 0).

    Why its own class: wards report max_cooldown 1 (cooldown 1) only for the frame or two after
    a use, and keep max_cooldown 1 at cooldown 0 for the rest of the match if charges remain.
    The generic check (cooldown == max_cooldown - 1) is then 0 == 0 on every frame, so it fired
    once a second until the ward was gone (soundbo.log, 2026-11-22 13:26), and never on a real use.
    """
    for_target = ("item_ward_observer", "item_ward_sentry", "item_ward_dispenser")

    @final
    def _started(self, item: NoChargeItem | SingleChargeItem | MultiChargeItem, before: int, now: int) -> bool:
        return before == 0 and now > 0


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
