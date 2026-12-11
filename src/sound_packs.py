"""Sound packs: named lists of sounds ("Metal", "Zeed") that each person can switch off for themselves.

Not to be confused with packs.py (.zip files of someone's rules and sounds). A sound pack here
only says which sounds belong together; the rules that play them stay where they are.

Everything is kept in sound_packs.json:

    mine      the packs and sounds you added. Also published in your people/<name>.json when a
              shared folder is on, so each person still only writes their own file.
    friends   what friends published, as last seen. Kept so a pack that is off stays off while
              the shared folder isn't there (Google Drive not started yet).
    off       the packs you switched off. Never published.

Packs with the same name (ignoring case) are one pack holding everyone's sounds.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError, field_validator

logger = logging.getLogger(__name__)

PATH = Path("sound_packs.json")


class PackError(ValueError):
    pass


def pack_key(name: str) -> str:
    """What makes two packs the same one."""
    return " ".join(name.split()).casefold()


class SoundPack(BaseModel):
    """One person's share of a pack."""
    name: str = Field(min_length=1, max_length=32)
    emoji: str = Field(default="", max_length=16)
    files: list[str] = Field(default_factory=list, max_length=2000)  # "media/<name>" references

    @field_validator("name", mode="before")
    @classmethod
    def tidy_name(cls, v: object) -> object:
        return " ".join(v.split()) if isinstance(v, str) else v

    @field_validator("files")
    @classmethod
    def only_media(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(f for f in v if f.startswith("media/")))

    @property
    def key(self) -> str:
        return pack_key(self.name)


class _Store(BaseModel):
    mine: list[SoundPack] = Field(default_factory=list)
    friends: dict[str, list[SoundPack]] = Field(default_factory=dict)
    off: list[str] = Field(default_factory=list)


_store = _Store()


def load() -> None:
    global _store
    _store = _Store()
    if not PATH.exists():
        return
    try:
        _store = _Store.model_validate_json(PATH.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as e:
        logger.warning(f"Ignoring invalid {PATH}: {e}")


def _save() -> None:
    tmp = PATH.with_name(f".{PATH.name}.tmp")
    tmp.write_text(_store.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, PATH)


def published() -> list[dict]:
    """Your packs, for your file in the shared folder. On/off is yours alone and left out."""
    return [p.model_dump() for p in _store.mine]


def parse_published(raw: object) -> list[SoundPack]:
    """Packs from a friend's file; anything malformed is skipped."""
    out: list[SoundPack] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            out.append(SoundPack.model_validate(item))
        except ValidationError as e:
            logger.warning(f"Skipping a friend's broken sound pack: {e.error_count()} problem(s)")
    return out


def set_friends(friends: dict[str, list[SoundPack] | None]) -> bool:
    """Take what friends publish now; None means unreadable, so keep what they had. Returns True if it changed."""
    new = {
        name: packs if packs is not None else _store.friends.get(name, [])
        for name, packs in friends.items()
    }
    new = {name: packs for name, packs in new.items() if packs}
    if new == _store.friends:
        return False
    _store.friends = new
    _save()
    return True


def overview(my_name: str) -> list[dict]:
    """Every pack, yours and friends' merged by name, for the editor."""
    packs: dict[str, dict] = {}
    for person, theirs in [(None, _store.mine), *sorted(_store.friends.items(), key=lambda f: f[0].lower())]:
        for p in theirs:
            pack = packs.setdefault(p.key, {
                "key": p.key, "name": p.name, "emoji": "", "on": p.key not in _store.off, "mine": False, "people": [], "sounds": {},
            })
            pack["emoji"] = pack["emoji"] or p.emoji
            if person is None:
                pack["mine"] = True
            pack["people"].append(person or my_name)
            for f in p.files:
                sound = pack["sounds"].setdefault(f, {"file": f, "mine": False, "by": []})
                sound["by"].append(person or my_name)
                sound["mine"] = sound["mine"] or person is None
    return [
        {**p, "sounds": sorted(p["sounds"].values(), key=lambda s: s["file"].lower())}
        for p in sorted(packs.values(), key=lambda p: p["key"])
    ]


def muted_files() -> frozenset[str]:
    """Sounds in any pack that is switched off."""
    return frozenset(
        f for packs in [_store.mine, *_store.friends.values()] for p in packs if p.key in _store.off for f in p.files
    )


def _known_keys() -> set[str]:
    return {p.key for packs in [_store.mine, *_store.friends.values()] for p in packs}


def save_pack(name: str, emoji: str, files: list[str], old_key: str | None = None) -> str:
    """Create your share of a pack, or replace it (`old_key`), e.g. under a new name. Returns the key."""
    try:
        pack = SoundPack(name=name, emoji=emoji, files=files)
    except ValidationError as e:
        raise PackError("Give the pack a name of at most 32 characters" if any(x["loc"][:1] == ("name",) for x in e.errors())
                        else e.errors()[0]["msg"]) from e
    if pack.key != old_key and any(p.key == pack.key for p in _store.mine):
        raise PackError(f"You already have a pack called {pack.name!r}")
    at = next((i for i, p in enumerate(_store.mine) if p.key == old_key), None)
    if at is None:
        _store.mine.append(pack)
    else:
        _store.mine[at] = pack
    if old_key and old_key != pack.key and old_key in _store.off:
        # A renamed pack stays off; the old name too if friends still use it
        _store.off.append(pack.key)
    _forget_gone()
    _save()
    return pack.key


def delete_pack(key: str) -> None:
    """Remove your share of a pack. Friends' sounds in it stay."""
    _store.mine = [p for p in _store.mine if p.key != key]
    _forget_gone()
    _save()


def _forget_gone() -> None:
    known = _known_keys()
    _store.off = sorted({k for k in _store.off if k in known})


def switch(key: str, on: bool) -> None:
    if key not in _known_keys():
        raise PackError("That pack no longer exists")
    _store.off = sorted((set(_store.off) - {key}) | (set() if on else {key}))
    _save()


def files_renamed(renamed: dict[str, str], keep_old: bool) -> None:
    """Follow renamed sound files. `keep_old` leaves the old name in too, for friends still using it."""
    changed = False
    for p in _store.mine:
        files = [f for old in p.files for f in ([old, renamed[old]] if old in renamed and keep_old else [renamed.get(old, old)])]
        files = list(dict.fromkeys(files))
        if files != p.files:
            p.files, changed = files, True
    if changed:
        _save()
