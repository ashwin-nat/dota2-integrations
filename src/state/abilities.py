from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Generator

# Dota tags ability names in some seasons / modes, at the end
# The reason we are stripping the tag, instead of checking for a suffix is because
# dota is not consistent with the placement of the tag.
# (`axe_berserkers_call_dc`) or in the middle (`largo_dc_catchy_lick`).
_ABILITY_NAME_TAGS = [
    "dc",
    "ad",
]

# Matches `_<tag>` only as a whole word, so `_adrenaline` is left alone.
_TAG = re.compile("_(" + "|".join(_ABILITY_NAME_TAGS) + ")(?=_|$)")


def _strip_tag_from_name(name: str) -> str:
    """The ability name without its tag (see `_ABILITY_NAME_TAGS`)."""
    return _TAG.sub("", name)


@dataclass(frozen=True)
class Ability:
    slot_id: str
    name: str  # without the season tag; rules match on this
    raw_name: str  # as the game sent it, tag included; for debugging
    level: int
    can_cast: bool
    passive: bool
    ability_active: bool
    cooldown: int
    max_cooldown: int
    ultimate: bool


@dataclass(frozen=True)
class ChargeAbility(Ability):
    """Charge shape (Shrapnel, Demonic Purge): the common fields plus three.

    `cooldown` / `max_cooldown` don't track the recharge here (usually 0), so a
    cast is a drop in `charges`; `charge_cooldown` is seconds to the next charge.
    """
    charges: int
    max_charges: int
    charge_cooldown: int


@dataclass(frozen=True)
class Abilities:
    slots: dict[str, Ability]

    def find(self, name: str) -> Ability | None:
        """Return the first slot holding the named ability, or None.

        Names are stored without their tag (see `_parse_ability`), so `name` is
        the plain name: `axe_berserkers_call`, not `axe_berserkers_call_dc`.
        """
        return next((a for a in self if a.name == name), None)

    def at(self, slot_id: str) -> Ability | None:
        """Return whatever ability sits in the slot, or None if the slot is absent."""
        return self.slots.get(slot_id)

    def __iter__(self) -> Generator[Ability, None, None]:
        yield from self.slots.values()


def _parse_ability(slot_id: str, data: dict) -> Ability:
    common = dict(
        slot_id=slot_id,
        name=_strip_tag_from_name(data["name"]),  # rules use the plain name
        raw_name=data["name"],
        level=data["level"],
        can_cast=data["can_cast"],
        passive=data["passive"],
        ability_active=data["ability_active"],
        cooldown=data["cooldown"],
        max_cooldown=data["max_cooldown"],
        ultimate=data["ultimate"],
    )
    if "charges" in data:
        return ChargeAbility(
            **common,
            charges=data["charges"],
            max_charges=data["max_charges"],
            charge_cooldown=data["charge_cooldown"],
        )
    return Ability(**common)


def parse_abilities(data: dict) -> Abilities:
    # Slot count varies per hero (e.g. ability0..ability6), so take whatever is present.
    return Abilities(slots={
        key: _parse_ability(key, value)
        for key, value in data.items()
        if key.startswith("ability")
    })
