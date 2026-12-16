from __future__ import annotations

from typing import TYPE_CHECKING, Literal, final

from src.state.abilities import Abilities, Ability, ChargeAbility
from src.rules.monitor_base import EdgeMonitor, StateSnapshot, TargetedMonitor, TargetedMonitorConfig
from src.rules.monitor_config import MonitorType

if TYPE_CHECKING:
    from src.rules.bus import EventBus
    from src.rules.config import Rule


class AbilityMonitorConfig(TargetedMonitorConfig):
    """Ability events. Abilities with their own class for an event (Charge of Darkness, Work Horse) set `for_target` on it."""
    type: Literal[MonitorType.ABILITY]
    target: str  # internal ability name, e.g. "spectre_spectral_dagger"
    event: Literal["COOLDOWN_STARTED"]


class AbilityCooldownStartedMonitor(TargetedMonitor, EdgeMonitor):
    """Fires when the target ability is cast: its cooldown rises, or a charge is spent.

    Only tracks learned abilities (level > 0). max_cooldown is not used for an ordinary cast
    because the game reports it unreliably. Picking an ability that actually has a cooldown is
    the rule author's responsibility.
    """
    for_type = MonitorType.ABILITY
    for_event = "COOLDOWN_STARTED"

    @final
    def should_fire(self, prev: StateSnapshot, curr: StateSnapshot) -> bool:
        prev_abilities, curr_abilities = self._abilities(prev, curr)
        if prev_abilities is None or curr_abilities is None:
            return False
        old = prev_abilities.find(self._target)
        new = curr_abilities.find(self._target)

        if new is None:
            if old is None:
                return False  # not in either update
            return self._transformed(old, prev_abilities, curr_abilities)
        if old is None:
            return self._invoked_and_cast(new, prev_abilities, curr_abilities)
        if new.level == 0:
            return False  # not learned
        if old.level == 0:
            return self._learned_and_cast(new)

        if isinstance(new, ChargeAbility):
            # Charge shape: `cooldown` doesn't track it, a cast is a charge being spent
            if not isinstance(old, ChargeAbility):
                return False
            return new.charges < old.charges
        if isinstance(old, ChargeAbility):
            return False
        # A rise means a cast. Updates arrive ~1 s apart, so a short cooldown recast the
        # moment it comes up can jump 1 -> 3 without a 0 in between.
        return self._is_cast(old.cooldown, new.cooldown)

    def _is_cast(self, prev_cooldown: int, cooldown: int) -> bool:
        """Did the cooldown change between two updates mean the ability was cast?"""
        return cooldown > prev_cooldown

    @final
    def _transformed(self, old: Ability, prev_abilities: Abilities, curr_abilities: Abilities) -> bool:
        """The target's name is gone from every slot: was it cast, transforming in place?

        Some abilities transform in place when used (Centaur's Work Horse becomes centaur_mount,
        then reverts): the slot stays, the name changes. Losing the name from a slot while it was
        ready counts as the cast. "Ready" allows a cooldown of 1: updates come about a second
        apart, so it can come up and be cast before the next one (Ringmaster's Tame the Beasts at
        1 s, then tame_the_beasts_crack, in recordings/dp_ad.jsonl frames 1654-1655).
        A real transform puts a name in the slot that was in no slot the update before. Invoker's
        rolling eviction instead shifts an existing spell into the slot, which is not a cast, and
        Kez's stance switch renames several slots at once.
        TODO: an ability that transforms into a name already sitting in another slot would be read
        as an eviction and not fire. No known case; check whether any hero does this.
        """
        if old.level == 0 or isinstance(old, ChargeAbility) or old.cooldown > 1:
            return False
        occupant = curr_abilities.at(old.slot_id)
        if occupant is None or occupant.level == 0:
            return False
        prev_names = {a.name for a in prev_abilities}
        new_names = {a.name for a in curr_abilities} - prev_names
        return occupant.name not in prev_names and len(new_names) == 1

    @final
    def _learned_and_cast(self, new: Ability) -> bool:
        """The target was learned between the two updates: was it also cast?

        Learning never starts a cooldown, so one near its full value means it was learned and
        cast before the next update (Laguna Blade the moment Lina reaches level 6).
        """
        if isinstance(new, ChargeAbility):
            return False
        return _near_full_cooldown(new)

    @final
    def _invoked_and_cast(self, new: Ability, prev_abilities: Abilities, curr_abilities: Abilities) -> bool:
        """The target just came into a slot: was it invoked and cast between the two updates?

        If Invoker invoked a spell and cast it between two updates (~1 s apart), it first shows up
        already on its full cooldown, give or take a second, with no rise to see. Less than that
        means it was cast earlier and is only being invoked again.

        A transformed ability changing back (Work Horse after a one-update mount, 35/36 in
        recordings/centaur_demo_test.jsonl) looks the same, but the ability it replaces has gone
        from every slot. Invoker's rolling slots move the replaced spell to the next slot instead
        (Ghost Walk invoked and cast at once, recordings/ghostwalk_cast_immediately_after_invoke.jsonl
        frame 11044: Tornado moves from D to F).
        Limit: invoking a spell, casting it and invoking another, all between two updates, pushes
        the replaced spell out too and reads as a transform changing back, so it doesn't fire.
        Not seen in a game; updates come 0.4 to 1.1 s apart.
        Limit: an ability cast and then hidden by a stance switch before the next update is
        missed. Frog Stomp cast just before Amphibian Rhapsody (recordings/largo_evict_bug.jsonl
        frames 12-16) is never seen on cooldown, and comes back two seconds into it (13/15), which
        looks like a cast from earlier. Telling them apart needs the ability as it was when it was
        last visible, older than the previous update; accepted as a drop.
        """
        if new.level == 0 or isinstance(new, ChargeAbility):
            return False
        if not _near_full_cooldown(new):
            return False
        replaced = prev_abilities.at(new.slot_id)
        if replaced is not None and curr_abilities.find(replaced.name) is None:
            return False  # a transform changing back
        return True


class RestartingCooldownStartedMonitor(AbilityCooldownStartedMonitor):
    """Abilities whose cooldown restarts when their effect ends: fire once, when cast.

    Why its own class: the game restarts the cooldown when the effect ends, which the generic
    monitor (any rise is a cast) reads as a second cast.

    Here only a jump from "ready" (cooldown 0) counts as a cast. The ability keeps its name in its
    slot through the restart, so the transform handling never sees it.

    - Charge of Darkness restarts when Spirit Breaker reaches the target (16 -> 22 in the long
      charge in recordings/charge_trigger_twice_bug.jsonl). On a short charge the second start
      gives the same number as the first, so it never looked like a jump.
    - Work Horse restarts when its effect ends, six seconds after the cast (30 -> 35 at clock 131
      in recordings/centaur_demo_test.jsonl).
    """
    for_target = ("spirit_breaker_charge_of_darkness", "centaur_work_horse")

    @final
    def _is_cast(self, prev_cooldown: int, cooldown: int) -> bool:
        return prev_cooldown == 0 and cooldown > 0


def _near_full_cooldown(ability: Ability) -> bool:
    """Is the ability on its full cooldown, give or take a second (it was just cast)?

    max_cooldown can be 0, which this also rules out.
    """
    if ability.cooldown <= 0:
        return False
    return 0 <= ability.max_cooldown - ability.cooldown <= 1
