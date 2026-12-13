"""Sound packs from other people: one .zip with the sounds and the triggers that play them.

Adding a pack makes it play straight away, next to your own rules and without changing them.
Its files stay together in installed_packs/<id>/<version>/ (not in media/, which is the group's
folder when sharing is on), so removing it leaves nothing behind. Every version gets a folder of
its own, because the game keeps sounds in memory by path.

    installed_packs/packs.json           the packs you added, oldest first: on/off and where from
    installed_packs/<id>/<version>/      pack.json and its sounds

When more than one thing wants to play on a trigger, `merge` picks: packs set to play over your
sounds, then your own sounds, then the other packs, the one added first winning.

The file is made by `build`. Its layout is the old full-setup .zip's (packs.py) with `format` 2, so
an older Soundbo can still open it and offer its rules for copying.

Packs come from strangers. `stage` checks everything before one can be added: sizes after unpacking,
file names, that each sound really is one, that rules are valid, and only plays sounds it brought.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import shutil
import zipfile
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError, field_validator

from src.config_ui.files import AUDIO_EXTENSIONS, MAX_PACK_BYTES, MAX_SOUND_BYTES, MAX_SOUNDS, safe_filename
from src.media import media_dir, media_ref, resolve, unique_path
from src.rules.config import ActionType, PlaySoundAction, Rule, trigger_key
from src.sound_packs import PackError

logger = logging.getLogger(__name__)

ROOT = Path("installed_packs")
FORMAT = 2
MAX_MANIFEST_BYTES = 5 * 1024 * 1024
MAX_RULES = 2000


class OldPack(PackError):
    """A .zip from before packs had triggers of their own, or a group's library (see packs.py)."""


class Manifest(BaseModel):
    """What a pack says about itself."""
    id: str = Field(pattern=r"^[0-9a-f]{8,32}$")  # given once by its maker, so a new version replaces the old one
    name: str = Field(min_length=1, max_length=32)
    emoji: str = Field(default="", max_length=16)
    author: str = Field(default="", max_length=40)
    description: str = Field(default="", max_length=500)
    credits: str = Field(default="", max_length=2000)
    created: str = Field(default="", max_length=40)

    @field_validator("name", mode="before")
    @classmethod
    def tidy_name(cls, v: object) -> object:
        return " ".join(v.split()) if isinstance(v, str) else v


class Installed(Manifest):
    """A pack in installed_packs/. Its rules' sounds are "installed_packs/..." paths, which src.media.resolve leaves alone."""
    rules: list[Rule] = Field(default_factory=list)
    skipped: int = 0  # triggers this version of Soundbo doesn't know


class Entry(BaseModel):
    """Your choices for a pack you added."""
    id: str
    version: str
    on: bool = True
    over: bool = False  # plays instead of your own sounds on the same trigger
    source: str | None = None  # the link it came from, checked for new versions


class _State(BaseModel):
    packs: list[Entry] = Field(default_factory=list)


_state = _State()
_packs: dict[str, Installed] = {}
_staged: dict[str, tuple[Entry, Installed]] = {}  # looked at, not added yet


# --- Making a pack file ---

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build(about: dict, rules: Iterable[Rule]) -> bytes:
    """Zip rules with their sounds. Only sounds go in: no lights, webhooks or anything about you but `about`."""
    out, files, ids = [], {}, set()
    for rule in rules:
        action = next((a for a in rule.actions if isinstance(a, PlaySoundAction)), None)
        if action is None:
            continue
        # "Ashwin/blink_ready" -> "blink_ready": who you copied a rule from is nobody else's business
        base = rule.id.split("/")[-1] or "rule"
        rule_id, n = base, 2
        while rule_id in ids:
            rule_id, n = f"{base}_{n}", n + 1
        ids.add(rule_id)
        clips = [c.model_dump() for c in action.clips]
        files.update((c["file"], resolve(c["file"])) for c in clips)
        out.append({"id": rule_id, "monitor": rule.monitor.model_dump(mode="json"), "actions": [{"type": ActionType.PLAY_SOUND, "clips": clips}]})
    if not out:
        raise PackError("Nothing to share: none of the pack's sounds has a trigger")
    manifest = Manifest.model_validate({**about, "created": _now()})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("pack.json", json.dumps({"format": FORMAT, **manifest.model_dump(), "rules": out}, indent=2, ensure_ascii=False))
        for ref, path in sorted(files.items()):
            # MP3/OGG are already compressed
            z.write(path, f"media/{Path(ref).name}", compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


# --- Reading one ---

def _read(z: zipfile.ZipFile, name: str, limit: int) -> bytes:
    # The size in the zip's own listing can lie, so stop reading at the limit instead
    with z.open(name) as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise PackError(f"{Path(name).name} in the pack is too large")
    return data


def _unpack(data: bytes) -> tuple[Entry, Installed]:
    """Check a pack file and write it to its folder in installed_packs/. Nothing is left behind if it's refused."""
    if len(data) > MAX_PACK_BYTES:
        raise PackError("The pack is larger than 200 MB")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        raw = json.loads(_read(z, "pack.json", MAX_MANIFEST_BYTES))
    except PackError:
        raise
    except Exception as e:  # a damaged zip can fail in many ways
        raise PackError("That isn't a Soundbo sound pack") from e
    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
        raise PackError("That isn't a Soundbo sound pack")
    if raw.get("format") == 1:
        raise OldPack("This file is someone's whole setup, not a pack")
    if raw.get("format") != FORMAT:
        raise PackError("This pack was made with a newer Soundbo. Update yours to add it.")
    if len(raw["rules"]) > MAX_RULES:
        raise PackError(f"The pack has more than {MAX_RULES} triggers")
    try:
        manifest = Manifest.model_validate({k: raw[k] for k in Manifest.model_fields if k in raw})
    except ValidationError as e:
        raise PackError("The pack's details are damaged") from e

    rules, skipped, ids = [], 0, set()
    for r in raw["rules"]:
        try:
            # Sounds only, whatever else the file asks for
            sounds = [a for a in r["actions"] if a["type"] == ActionType.PLAY_SOUND]
            rule = Rule.model_validate({"id": r["id"], "monitor": r["monitor"], "actions": sounds}, context={"allow_missing_sounds": True})
            if not sounds or rule.id in ids:
                continue
        except (ValidationError, KeyError, TypeError):
            skipped += 1
            continue
        ids.add(rule.id)
        rules.append(rule)
    if not rules:
        raise PackError("The pack has no triggers this version of Soundbo knows" if skipped else "The pack has no sounds in it")

    clips = [c for r in rules for a in r.actions for c in a.clips]
    wanted = sorted({c.file for c in clips})
    if len(wanted) > MAX_SOUNDS:
        raise PackError(f"The pack has more than {MAX_SOUNDS} sounds")
    version = hashlib.sha256(data).hexdigest()[:12]
    folder = ROOT / manifest.id / version
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        stored: dict[str, str] = {}
        total = 0
        names = set(z.namelist())
        for ref in wanted:
            if not ref.startswith("media/") or ref not in names or Path(ref).suffix.lower() not in AUDIO_EXTENSIONS:
                raise PackError(f"The pack is damaged: it plays {ref!r}, which isn't a sound inside it")
            content = _read(z, ref, MAX_SOUND_BYTES)
            total += len(content)
            if total > MAX_PACK_BYTES:
                raise PackError("The pack is larger than 200 MB")
            path = unique_path(folder, safe_filename(ref))  # a plain name, whatever the zip calls it
            path.write_bytes(content)
            stored[ref] = path.relative_to(ROOT.parent).as_posix()
        for c in clips:
            c.file = stored[c.file]
        pack = Installed(**manifest.model_dump(), rules=rules, skipped=skipped)
        (folder / "pack.json").write_text(pack.model_dump_json(indent=2), encoding="utf-8")
    except Exception as e:
        _delete(folder)
        if isinstance(e, PackError):
            raise
        raise PackError(f"The pack can't be unpacked: {e}") from e
    return Entry(id=manifest.id, version=version), pack


def _delete(folder: Path) -> None:
    """Remove a version's folder, and the pack's if that was the last one."""
    shutil.rmtree(folder, ignore_errors=True)
    try:
        folder.parent.rmdir()
    except OSError:
        pass  # other versions are still in it


Check = Callable[[str], Awaitable[None]]  # raises for a file that isn't a sound (SoundManager.check)


def _drop(entry: Entry) -> None:
    """Delete the files of a pack that isn't being added, unless it is one you already have."""
    if all(entry.version != e.version for e in _state.packs):
        _delete(_folder(entry))


async def _prepare(data: bytes, check: Check, source: str | None) -> tuple[Entry, Installed]:
    entry, pack = await asyncio.to_thread(_unpack, data)
    entry.source = source
    for file in sorted({c.file for r in pack.rules for a in r.actions for c in a.clips}):
        try:
            await check(str(resolve(file)))
        except Exception as e:
            _drop(entry)
            raise PackError(f"The pack is damaged: {Path(file).name} isn't a sound that can be played") from e
    return entry, pack


async def stage(data: bytes, check: Check, source: str | None = None) -> dict:
    """Unpack and check a pack file so it can be looked at and listened to. `add` then adds it."""
    version = hashlib.sha256(data).hexdigest()[:12]
    if current := next((e for e in _state.packs if e.version == version and e.id in _packs), None):
        raise PackError(f"You already have this version of {_packs[current.id].name}")
    discard()
    entry, pack = await _prepare(data, check, source)
    _staged[entry.id] = (entry, pack)
    return {**pack.model_dump(mode="json"), "source": source, "update": entry.id in _packs}


def discard() -> None:
    """Forget the pack that was looked at but not added."""
    for entry, _ in _staged.values():
        _drop(entry)
    _staged.clear()


def add(pack_id: str) -> Installed:
    """Add the pack that was looked at."""
    if pack_id not in _staged:
        raise PackError("Choose the pack file again")
    entry, pack = _staged.pop(pack_id)
    _put(entry, pack)
    return pack


def _put(entry: Entry, pack: Installed) -> None:
    """A new version keeps your choices and its place."""
    old = next((e for e in _state.packs if e.id == entry.id), None)
    before = _folder(old) if old else None
    if old:
        old.version, old.source = entry.version, entry.source or old.source
    else:
        _state.packs.append(entry)
    _save()
    if before and before != _folder(entry):
        _delete(before)
    _packs[entry.id] = pack
    logger.info(f"Added sound pack {pack.name!r} ({len(pack.rules)} triggers)")


# --- The packs you have ---

def _folder(entry: Entry) -> Path:
    return ROOT / entry.id / entry.version


def load() -> None:
    """Read the packs you added, and clear out leftovers (a pack looked at but not added)."""
    global _state
    _state = _State()
    _packs.clear()
    _staged.clear()
    if not ROOT.is_dir():
        return
    path = ROOT / "packs.json"
    try:
        _state = _State.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        pass
    except (OSError, ValidationError) as e:
        logger.warning(f"Ignoring invalid {path}, so no added packs play: {e}")
        return  # and keep their files
    for entry in _state.packs:
        try:
            _packs[entry.id] = Installed.model_validate_json((_folder(entry) / "pack.json").read_text(encoding="utf-8"), context={"allow_missing_sounds": True})
        except (OSError, ValidationError) as e:
            logger.warning(f"Sound pack {entry.id} can't be read and won't play: {e}")
    keep = {_folder(e) for e in _state.packs}
    for folder in ROOT.glob("*/*"):
        if folder.is_dir() and folder not in keep:
            _delete(folder)


def _save() -> None:
    ROOT.mkdir(exist_ok=True)
    tmp = ROOT / ".packs.json.tmp"
    tmp.write_text(_state.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, ROOT / "packs.json")


def _entry(pack_id: str) -> Entry:
    entry = next((e for e in _state.packs if e.id == pack_id), None)
    if entry is None:
        raise PackError("You no longer have that pack")
    return entry


def change(pack_id: str, on: bool | None = None, over: bool | None = None) -> None:
    entry = _entry(pack_id)
    entry.on = entry.on if on is None else on
    entry.over = entry.over if over is None else over
    _save()


def remove(pack_id: str) -> None:
    entry = _entry(pack_id)
    _state.packs.remove(entry)
    _packs.pop(pack_id, None)
    _save()
    _delete(_folder(entry))


def linked() -> list[tuple[str, str]]:
    """(id, link) of the packs to check for new versions."""
    return [(e.id, e.source) for e in _state.packs if e.source]


async def update(pack_id: str, data: bytes, check: Check) -> bool:
    """Take a newer version from a pack's link. Returns True if there was one."""
    entry = _entry(pack_id)
    if hashlib.sha256(data).hexdigest()[:12] == entry.version:
        return False
    new, pack = await _prepare(data, check, entry.source)
    if new.id != pack_id or (pack_id in _packs and pack.created <= _packs[pack_id].created):
        _drop(new)
        if new.id != pack_id:
            raise PackError("The link now has a different pack")
        return False  # a newer one was added from a file
    _entry(pack_id)  # not removed in the meantime
    _put(new, pack)
    return True


def copy_sounds(pack_id: str, rule_ids: list[str]) -> list[dict]:
    """Rules of a pack to make your own: their sounds are copied into your library, and the rules point there."""
    _entry(pack_id)
    out = []
    folder = media_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for rule in _packs[pack_id].rules if pack_id in _packs else []:
        if rule.id not in rule_ids:
            continue
        copy = rule.model_copy(deep=True)
        for c in (c for a in copy.actions for c in a.clips):
            source = resolve(c.file)
            target = folder / source.name
            if not target.exists() or target.read_bytes() != source.read_bytes():
                target = unique_path(folder, source.name)  # never over a different sound of yours
                shutil.copyfile(source, target)
            c.file = media_ref(target)
        out.append(copy.model_dump(mode="json"))
    return out


def is_sound(file: str) -> bool:
    """Whether this is a sound of a pack you added or are looking at."""
    have = [*(p for p in _packs.values()), *(p for _, p in _staged.values())]
    return any(c.file == file for p in have for r in p.rules for a in r.actions for c in a.clips)


# --- Playing them ---

@dataclass
class Source:
    """Rules that play without being yours: an added pack, or a friend's pack you use."""
    id: str
    name: str
    rules: list[Rule]
    over: bool = False


@dataclass
class Merged:
    """What plays next to your own rules."""
    rules: list[Rule] = field(default_factory=list)  # ids are "pack:<source>/<rule>"
    muted: frozenset[tuple[str, str]] = frozenset()  # your (rule id, sound) pairs a pack plays over
    taken: dict[str, str] = field(default_factory=dict)  # pack rule id -> who plays instead ("" = your own sound)


def sources() -> list[Source]:
    return [Source(e.id, _packs[e.id].name, _packs[e.id].rules, e.over) for e in _state.packs if e.on and e.id in _packs]


def merge(own: list[Rule], muted: frozenset[tuple[str, str]], extra: list[Source] = []) -> Merged:
    """Which pack rules play. `muted` are your sounds that are off, which leave their trigger free. `extra` come last."""
    yours: dict[tuple, set[tuple[str, str]]] = {}
    for rule in own:
        pairs = {(rule.id, c.file) for a in rule.actions if isinstance(a, PlaySoundAction) and a.enabled for c in a.clips} - muted
        if pairs:
            yours.setdefault(trigger_key(rule.monitor), set()).update(pairs)
    out = Merged()
    winner: dict[tuple, Source] = {}
    quiet: set[tuple[str, str]] = set()
    for source in sorted([*sources(), *extra], key=lambda s: not s.over):
        for rule in source.rules:
            rule_id = f"pack:{source.id}/{rule.id}"
            key = trigger_key(rule.monitor)
            if key in winner and winner[key] is not source:
                out.taken[rule_id] = winner[key].name
            elif key in yours and not source.over:
                out.taken[rule_id] = ""
            else:
                winner[key] = source
                quiet |= yours.get(key, set())
                out.rules.append(rule.model_copy(update={"id": rule_id}))
    out.muted = frozenset(quiet)
    return out


def overview(merged: Merged) -> list[dict]:
    """The packs you added, for the editor. A rule's `taken` is who plays instead of it, null if it plays."""
    return [
        {
            **_packs[e.id].model_dump(mode="json", exclude={"rules"}), "on": e.on, "over": e.over, "source": e.source,
            "rules": [{**r.model_dump(mode="json"), "taken": merged.taken.get(f"pack:{e.id}/{r.id}")} for r in _packs[e.id].rules],
        }
        for e in _state.packs if e.id in _packs
    ]
