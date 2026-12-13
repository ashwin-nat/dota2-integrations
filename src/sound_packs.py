"""Sound packs: a theme ("Metal", "Zeed") as a set of your rules, that each person can switch off for themselves.

Not to be confused with packs.py (.zip files of someone's whole setup). A pack here points at
rules, so it follows them: change a rule's sound and the pack has the new one. It can hold only
some of a rule's sounds, and sounds on their own ("loose"), which count wherever they are played.

Everything is kept in sound_packs.json:

    mine      the packs you made. Published in your people/<name>.json when a shared folder is
              on, with each rule's trigger and sounds, so each person still only writes their own file.
    friends   what friends published, as last seen. Kept so a pack that is off stays off while
              the shared folder isn't there (Google Drive not started yet).
    off       the packs you switched off. Never published.
    using     the packs where friends' rules you don't have play too. Never published.

Packs with the same name (ignoring case) are one pack holding everyone's rules. A friend's pack
covers your rules that play one of its sounds on the same trigger, which is what copying makes.
"""
from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError, field_validator

from src.media import resolve
from src.rules.config import AnyMonitor, PlaySoundAction, Rule, SoundClip, trigger_key

logger = logging.getLogger(__name__)

PATH = Path("sound_packs.json")


class PackError(ValueError):
    pass


def pack_key(name: str) -> str:
    """What makes two packs the same one."""
    return " ".join(name.split()).casefold()


class PackRule(BaseModel):
    """One of your rules in a pack."""
    id: str
    files: list[str] = Field(default_factory=list)  # only these of its sounds; empty = all, also ones added later


class PackTrigger(BaseModel):
    """One of a friend's rules in a pack: what sets it off and the sounds of it that are in the pack."""
    id: str = ""
    monitor: AnyMonitor
    clips: list[SoundClip] = Field(min_length=1)

    @property
    def files(self) -> list[str]:
        return [c.file for c in self.clips]


class _Pack(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    emoji: str = Field(default="", max_length=16)
    files: list[str] = Field(default_factory=list, max_length=2000)  # loose sounds, "media/<name>" references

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


class About(BaseModel):
    """What you said about a pack when you shared it as a file. Never published to the shared folder."""
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)  # the same in every version you share
    author: str = Field(default="", max_length=40)
    description: str = Field(default="", max_length=500)
    credits: str = Field(default="", max_length=2000)


class SoundPack(_Pack):
    """Your share of a pack."""
    about: About | None = None
    rules: list[PackRule] = Field(default_factory=list, max_length=2000)


class FriendPack(_Pack):
    """A friend's share of a pack."""
    rules: list[PackTrigger] = Field(default_factory=list)


class _Store(BaseModel):
    mine: list[SoundPack] = Field(default_factory=list)
    friends: dict[str, list[FriendPack]] = Field(default_factory=dict)
    off: list[str] = Field(default_factory=list)
    using: list[str] = Field(default_factory=list)  # packs whose friends' rules play without copying them


_store = _Store()
_rules: list[Rule] = []  # your rules, as the game runs them


def set_rules(rules: list[Rule]) -> None:
    """Your rules changed: packs cover whatever they play now."""
    global _rules
    _rules = rules


def _sounds(rule: Rule) -> list[str]:
    return list(dict.fromkeys(c.file for a in rule.actions if isinstance(a, PlaySoundAction) for c in a.clips))


def _covers(pack: SoundPack | FriendPack) -> list[tuple[Rule, list[str]]]:
    """Your rules in a pack, each with the sounds of it that are."""
    loose = set(pack.files)
    picked: dict[object, set[str]] = {}
    if isinstance(pack, SoundPack):
        whole = {r.id for r in pack.rules if not r.files}
        for r in pack.rules:
            picked.setdefault(r.id, set()).update(r.files)
    else:
        whole = set()
        for t in pack.rules:
            picked.setdefault(trigger_key(t.monitor), set()).update(t.files)
    out = []
    for rule in _rules:
        chosen = picked.get(rule.id if isinstance(pack, SoundPack) else trigger_key(rule.monitor), set())
        files = [f for f in _sounds(rule) if rule.id in whole or f in chosen or f in loose]
        if files:
            out.append((rule, files))
    return out


def _only(rule: Rule, files: list[str]) -> list[SoundClip]:
    """A rule's clips with only these sounds, their odds scaled back up to 100. Empty if its sound is turned off."""
    clips = [c for a in rule.actions if isinstance(a, PlaySoundAction) and a.enabled for c in a.clips if c.file in files]
    total = sum(c.probability for c in clips)
    odds = [c.probability * 100 / total if total else 100 / len(clips) for c in clips]
    whole = [int(o) for o in odds]
    # Rounding leaves a few points over: to the ones that lost most
    for i in sorted(range(len(odds)), key=lambda i: whole[i] - odds[i])[:100 - sum(whole)]:
        whole[i] += 1
    return [c.model_copy(update={"probability": p}) for c, p in zip(clips, whole)]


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
    """Your packs, for your file in the shared folder. On/off is yours alone and left out.

    `files` lists every sound, which is all that versions without `rules` know about.
    """
    out = []
    for p in _store.mine:
        covers = _covers(p)
        out.append({
            "name": p.name, "emoji": p.emoji,
            "files": list(dict.fromkeys([*p.files, *(f for _, files in covers for f in files)])),
            "rules": [{"id": rule.id, "monitor": rule.monitor.model_dump(mode="json"), "clips": [c.model_dump() for c in clips]}
                      for rule, files in covers if (clips := _only(rule, files))],
        })
    return out


def parse_published(raw: object) -> list[FriendPack]:
    """Packs from a friend's file; anything malformed is skipped."""
    out: list[FriendPack] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            pack = FriendPack.model_validate({**item, "rules": []} if isinstance(item, dict) else item)
        except ValidationError as e:
            logger.warning(f"Skipping a friend's broken sound pack: {e.error_count()} problem(s)")
            continue
        rules = item.get("rules")
        for rule in rules if isinstance(rules, list) else []:
            # Their sounds on a trigger count for that trigger only, even one this version doesn't know
            clips = rule.get("clips") if isinstance(rule, dict) else None
            files = [c.get("file") for c in clips if isinstance(c, dict)] if isinstance(clips, list) else []
            pack.files = [f for f in pack.files if f not in files]
            try:
                pack.rules.append(PackTrigger.model_validate(rule))
            except ValidationError:
                logger.warning(f"Skipping a trigger in a friend's sound pack {pack.name!r} that this version doesn't know")
        out.append(pack)
    return out


def set_friends(friends: dict[str, list[FriendPack] | None]) -> bool:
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
    """Every pack, yours and friends' merged by name, for the editor.

    `members` are your rules in it (one entry per rule and sound), `sounds` every sound in it, and
    `triggers` what friends' rules in it do, whether or not you have them.
    """
    packs: dict[str, dict] = {}
    for person, theirs in [(None, _store.mine), *sorted(_store.friends.items(), key=lambda f: f[0].lower())]:
        for p in theirs:
            pack = packs.setdefault(p.key, {
                "key": p.key, "name": p.name, "emoji": "", "on": p.key not in _store.off, "mine": False, "people": [],
                "using": p.key in _store.using, "about": None,
                "sounds": {}, "members": {}, "triggers": [],
            })
            pack["emoji"] = pack["emoji"] or p.emoji
            pack["mine"] = pack["mine"] or person is None
            pack["people"].append(person or my_name)
            if isinstance(p, SoundPack) and p.about:
                pack["about"] = p.about.model_dump(exclude={"id"})

            def add(entries: dict, key: object, **entry: str) -> None:
                found = entries.setdefault(key, {**entry, "mine": False, "by": []})
                if (person or my_name) not in found["by"]:
                    found["by"].append(person or my_name)
                found["mine"] = found["mine"] or person is None

            for f in p.files:
                add(pack["sounds"], f, file=f)
            for rule, files in _covers(p):
                for f in files:
                    add(pack["sounds"], f, file=f)
                    add(pack["members"], (rule.id, f), rule=rule.id, file=f)
            if isinstance(p, FriendPack):
                for t in p.rules:
                    for f in t.files:
                        add(pack["sounds"], f, file=f)
                    pack["triggers"].append({"by": person, "files": t.files, **t.model_dump(mode="json")})
    return [
        {**p, "sounds": sorted(p["sounds"].values(), key=lambda s: s["file"].lower()), "members": list(p["members"].values())}
        for p in sorted(packs.values(), key=lambda p: p["key"])
    ]


def muted() -> frozenset[tuple[str, str]]:
    """(rule id, sound) for everything of yours in a pack that is switched off."""
    return frozenset(
        (rule.id, f) for packs in [_store.mine, *_store.friends.values()] for p in packs if p.key in _store.off
        for rule, files in _covers(p) for f in files
    )


def _known_keys() -> set[str]:
    return {p.key for packs in [_store.mine, *_store.friends.values()] for p in packs}


def save_pack(name: str, emoji: str, files: list[str], old_key: str | None = None, rules: list[dict] | None = None) -> str:
    """Create your share of a pack, or replace it (`old_key`), e.g. under a new name. Returns the key.

    `rules` are {id, files}; `files` are its loose sounds.
    """
    try:
        pack = SoundPack.model_validate({"name": name, "emoji": emoji, "files": files, "rules": rules or []})
    except ValidationError as e:
        raise PackError("Give the pack a name of at most 32 characters" if any(x["loc"][:1] == ("name",) for x in e.errors())
                        else e.errors()[0]["msg"]) from e
    sounds = {rule.id: set(_sounds(rule)) for rule in _rules}
    for r in pack.rules:
        if r.files and sounds.get(r.id, set()) <= set(r.files):
            r.files = []  # all of them, so it follows the rule
    if pack.key != old_key and any(p.key == pack.key for p in _store.mine):
        raise PackError(f"You already have a pack called {pack.name!r}")
    at = next((i for i, p in enumerate(_store.mine) if p.key == old_key), None)
    if at is None:
        _store.mine.append(pack)
    else:
        pack.about = _store.mine[at].about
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
    _store.using = sorted({k for k in _store.using if k in known})


def switch(key: str, on: bool) -> None:
    if key not in _known_keys():
        raise PackError("That pack no longer exists")
    _store.off = sorted((set(_store.off) - {key}) | (set() if on else {key}))
    _save()


def use_friends(key: str, on: bool) -> None:
    """Play friends' rules in a pack that you don't have, without copying them."""
    if key not in _known_keys():
        raise PackError("That pack no longer exists")
    _store.using = sorted((set(_store.using) - {key}) | ({key} if on else set()))
    _save()


def friends_rules() -> list[tuple[str, str, list[Rule]]]:
    """(id, friend, rules) for every friend's share of a pack that is used like that and switched on."""
    return [
        (f"{person}:{p.key.replace('/', '_')}", person, [
            Rule.model_validate({"id": t.id or str(i), "monitor": t.monitor, "actions": [{"type": "play_sound", "clips": t.clips}]},
                                context={"allow_missing_sounds": True})
            for i, t in enumerate(p.rules) if sum(c.probability for c in t.clips) == 100])
        for person, theirs in sorted(_store.friends.items(), key=lambda f: f[0].lower()) for p in theirs
        if p.key in _store.using and p.key not in _store.off
    ]


def to_share(key: str, about: dict, skip: list[str]) -> tuple[dict, list[Rule]]:
    """What goes in a pack's file: its details and your rules in it, with only the sounds that are in the pack.

    `skip` are rule ids to leave out. The details are remembered for the next version.
    """
    shares = [p for packs in [_store.mine, *_store.friends.values()] for p in packs if p.key == key]
    mine = next((p for p in _store.mine if p.key == key), None)
    if mine is None:
        raise PackError("You can only share packs you have rules in")
    try:
        mine.about = About.model_validate({**about, "id": (mine.about or About()).id})
    except ValidationError as e:
        raise PackError(f"The {e.errors()[0]['loc'][0]} is too long") from e
    _save()
    files: dict[str, list[str]] = {}
    for p in shares:
        for rule, some in _covers(p):
            files.setdefault(rule.id, []).extend(some)
    rules = []
    for rule in _rules:
        clips = _only(rule, [f for f in files.get(rule.id, []) if resolve(f).is_file()])
        if clips and rule.id not in skip:
            rules.append(rule.model_copy(update={"actions": [PlaySoundAction(type="play_sound", clips=clips)]}))
    emoji = next((p.emoji for p in [mine, *shares] if p.emoji), "")
    return {"name": mine.name, "emoji": emoji, **mine.about.model_dump()}, rules


def files_renamed(renamed: dict[str, str], keep_old: bool) -> None:
    """Follow renamed sound files. Call it before your rules are changed to the new names.

    `keep_old` leaves the old name in too, for friends who still play it.
    """
    changed = False
    for p in _store.mine:
        before = p.model_copy(deep=True)
        kept = []
        if keep_old:
            inside = {f for _, files in _covers(p) for f in files} | set(p.files)
            kept = [old for old in renamed if old in inside]
        files = [f for old in p.files for f in ([old, renamed[old]] if old in kept else [renamed.get(old, old)])]
        p.files = list(dict.fromkeys([*files, *kept]))
        for r in p.rules:
            r.files = [renamed.get(f, f) for f in r.files]
        changed = changed or p != before
    if changed:
        _save()
