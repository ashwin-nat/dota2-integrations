"""Sharing a pack as a file, adding someone's, and which of them plays."""
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from src import installed_packs, media, packs, sharing, sound_packs
from src.config_ui.pack_routes import setup_packs
from src.rules.config import RulesConfig
from src.sound_packs import FriendPack, PackError

ID = "0123456789abcdef"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(media, "_media_dir", media.LOCAL_MEDIA_DIR)
    monkeypatch.setattr(sharing, "_settings", sharing.SharingSettings(name="Me"))
    monkeypatch.setattr(sound_packs, "_store", sound_packs._Store())
    monkeypatch.setattr(sound_packs, "_rules", [])
    Path("media").mkdir()
    installed_packs.load()
    yield tmp_path
    monkeypatch.chdir(tmp_path.parent)
    installed_packs.load()


def _cast(ability):
    return {"type": "ability", "target": ability, "event": "COOLDOWN_STARTED"}


def _sound(*clips):
    return {"type": "play_sound", "clips": [{"file": f"media/{f}.mp3", "probability": p, "volume": 70} for f, p in clips]}


def _rule(id, ability, *clips, more=()):
    return {"id": id, "monitor": _cast(ability), "actions": [_sound(*clips), *more]}


def _own(*rules):
    """Your rules, with their sounds on disk."""
    for r in rules:
        for a in r["actions"]:
            for c in a.get("clips", []):
                media.resolve(c["file"]).write_bytes(b"sound " + c["file"].encode())
    config = RulesConfig.model_validate({"rules": list(rules)})
    sound_packs.set_rules(config.rules)
    return config.rules


def _zip(rules, files=("a",), **details):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("pack.json", json.dumps({"format": 2, "id": ID, "name": "Metal", "created": "2026-01-01", "rules": rules, **details}))
        for f in files:
            z.writestr(f if "/" in f or "\\" in f else f"media/{f}.mp3", f"sound {f}")
    return buf.getvalue()


async def _ok(path):
    if b"broken" in Path(path).read_bytes():
        raise ValueError("not a sound")


async def _add(data, source=None):
    return installed_packs.add((await installed_packs.stage(data, _ok, source))["id"])


def _plays(own=(), **kw):
    """What each added pack's rules do: "plays", "yours", or who plays instead."""
    merged = installed_packs.merge(list(own), kw.get("muted", frozenset()), kw.get("extra", []))
    return {**{r.id: "plays" for r in merged.rules}, **{k: v or "yours" for k, v in merged.taken.items()}}


# --- Sharing ---

@pytest.mark.asyncio
async def test_share_then_add_gives_the_same_triggers(home):
    light = {"type": "light", "r": 1, "g": 2, "b": 3, "priority": 1}
    webhook = {"type": "webhook", "endpoints": [{"url": "https://example.com", "api_key": "secret", "auth_type": "bearer"}]}
    _own(_rule("Ashwin/one", "x", ("a", 60), ("b", 30), ("c", 10), more=[light, webhook]), _rule("two", "y", ("a", 100)), _rule("not in it", "z", ("d", 100)),
         {"id": "off", "monitor": _cast("w"), "actions": [{**_sound(("a", 100)), "enabled": False}]})
    sound_packs.save_pack("Metal", "🤘", ["media/no trigger.mp3"], rules=[{"id": "Ashwin/one", "files": ["media/a.mp3", "media/b.mp3"]}, {"id": "two"}, {"id": "off"}])
    about, rules = sound_packs.to_share("metal", {"author": "Me", "description": "Loud", "credits": "Some band"}, [])
    data = installed_packs.build(about, rules)

    text = zipfile.ZipFile(io.BytesIO(data)).read("pack.json").decode()
    assert not any(secret in text for secret in ("secret", "webhook", "light", "Ashwin"))
    assert sorted(zipfile.ZipFile(io.BytesIO(data)).namelist()) == ["media/a.mp3", "media/b.mp3", "pack.json"]

    sound_packs.set_rules([])  # someone with nothing
    pack = await _add(data)
    assert (pack.name, pack.emoji, pack.author, pack.description, pack.credits) == ("Metal", "🤘", "Me", "Loud", "Some band")
    assert [(r.id, r.monitor.target, [(Path(c.file).name, c.probability, c.volume) for c in r.actions[0].clips]) for r in pack.rules] == [
        ("one", "x", [("a.mp3", 67, 70), ("b.mp3", 33, 70)]), ("two", "y", [("a.mp3", 100, 70)])]
    assert media.resolve(pack.rules[0].actions[0].clips[0].file).read_bytes() == b"sound media/a.mp3"
    assert list(Path("media").glob("installed*")) == []
    assert _plays() == {f"pack:{pack.id}/one": "plays", f"pack:{pack.id}/two": "plays"}


def test_the_id_stays_when_a_pack_is_renamed_and_shared_again(home):
    _own(_rule("one", "x", ("a", 100)))
    sound_packs.save_pack("Metal", "", [], rules=[{"id": "one"}])
    first, _ = sound_packs.to_share("metal", {"author": "Me"}, [])
    sound_packs.save_pack("Heavy", "", [], old_key="metal", rules=[{"id": "one"}])
    sound_packs.load()
    second, rules = sound_packs.to_share("heavy", {"author": "Me"}, ["one"])
    assert first["id"] == second["id"] and rules == []
    assert "about" not in sound_packs.published()[0]
    with pytest.raises(PackError):
        installed_packs.build(second, rules)


def test_odds_are_scaled_back_to_100(home):
    [rule] = _own(_rule("r", "x", ("a", 1), ("b", 1), ("c", 1), ("d", 97), ("e", 0), ("f", 0)))
    odds = lambda *files: [c.probability for c in sound_packs._only(rule, [f"media/{f}.mp3" for f in files])]
    assert odds("a", "b", "c") == [34, 33, 33]
    assert odds("e", "f") == [50, 50]
    assert odds("a", "d") == [1, 99]
    assert odds() == []


# --- Which one plays ---

@pytest.mark.asyncio
async def test_your_own_sound_wins_unless_the_pack_plays_over(home):
    await _add(_zip([_rule("p", "x", ("a", 100)), _rule("free", "y", ("a", 100))]))
    own = _own(_rule("mine", "x", ("m", 100)))
    assert _plays(own) == {f"pack:{ID}/p": "yours", f"pack:{ID}/free": "plays"}
    installed_packs.change(ID, over=True)
    assert _plays(own) == {f"pack:{ID}/p": "plays", f"pack:{ID}/free": "plays"}
    assert installed_packs.merge(own, frozenset()).muted == {("mine", "media/m.mp3")}


@pytest.mark.asyncio
async def test_your_sound_that_is_off_leaves_the_trigger_free(home):
    await _add(_zip([_rule("p", "x", ("a", 100))]))
    own = _own(_rule("mine", "x", ("m", 50), ("n", 50)))
    assert _plays(own, muted=frozenset({("mine", "media/m.mp3")})) == {f"pack:{ID}/p": "yours"}
    assert _plays(own, muted=frozenset({("mine", "media/m.mp3"), ("mine", "media/n.mp3")})) == {f"pack:{ID}/p": "plays"}


@pytest.mark.asyncio
async def test_between_packs_the_first_added_plays(home):
    other = "f" * 16
    await _add(_zip([_rule("p", "x", ("a", 100)), _rule("p2", "x", ("a", 100))]))
    await _add(_zip([_rule("q", "x", ("a", 100))], id=other, name="Zeed"))
    assert _plays() == {f"pack:{ID}/p": "plays", f"pack:{ID}/p2": "plays", f"pack:{other}/q": "Metal"}
    installed_packs.change(other, over=True)
    assert _plays()[f"pack:{other}/q"] == "plays"
    installed_packs.change(other, on=False)
    assert _plays() == {f"pack:{ID}/p": "plays", f"pack:{ID}/p2": "plays"}


def test_using_a_friends_pack(home):
    clips = lambda f: [{"file": f"media/{f}.mp3", "probability": 100}]
    sound_packs.set_friends({"Ashwin": [FriendPack(name="Metal", rules=[
        {"id": "r1", "monitor": _cast("x"), "clips": clips("a")}, {"id": "r2", "monitor": _cast("y"), "clips": clips("b")}])]})
    own = _own(_rule("mine", "x", ("m", 100)))
    use = lambda: _plays(own, extra=[installed_packs.Source(*s) for s in sound_packs.friends_rules()])
    assert use() == {}
    sound_packs.use_friends("metal", True)
    assert use() == {"pack:Ashwin:metal/r1": "yours", "pack:Ashwin:metal/r2": "plays"}
    sound_packs.switch("metal", False)
    assert use() == {}


# --- Keeping them ---

@pytest.mark.asyncio
async def test_an_update_keeps_your_choices_and_replaces_the_files(home):
    await _add(_zip([_rule("p", "x", ("a", 100))]), source="https://example.com/pack.zip")
    installed_packs.change(ID, on=False, over=True)
    newer = _zip([_rule("p", "x", ("b", 100))], files=["b"], created="2026-02-01", name="Metal 2")
    with pytest.raises(PackError, match="already have this version"):
        await installed_packs.stage(_zip([_rule("p", "x", ("a", 100))]), _ok)
    assert await installed_packs.update(ID, newer, _ok)
    assert not await installed_packs.update(ID, newer, _ok)
    older = _zip([_rule("p", "x", ("a", 100))], created="2025-01-01")
    assert not await installed_packs.update(ID, older, _ok)
    with pytest.raises(PackError, match="different pack"):
        await installed_packs.update(ID, _zip([_rule("p", "x", ("a", 100))], id="f" * 16), _ok)
    installed_packs.load()
    [pack] = installed_packs.overview(installed_packs.Merged())
    assert (pack["name"], pack["on"], pack["over"], pack["source"]) == ("Metal 2", False, True, "https://example.com/pack.zip")
    assert [p.name for p in installed_packs.ROOT.rglob("*.mp3")] == ["b.mp3"]


@pytest.mark.asyncio
async def test_removing_leaves_nothing_and_looking_adds_nothing(home):
    await _add(_zip([_rule("p", "x", ("a", 100))]))
    installed_packs.remove(ID)
    assert [p.name for p in installed_packs.ROOT.iterdir()] == ["packs.json"]
    seen = await installed_packs.stage(_zip([_rule("p", "x", ("a", 100))]), _ok)
    file = seen["rules"][0]["actions"][0]["clips"][0]["file"]
    assert installed_packs.is_sound(file) and _plays() == {}
    await installed_packs.stage(_zip([_rule("p", "x", ("a", 100))]), _ok)  # looked at again
    assert media.resolve(file).is_file()
    installed_packs.load()  # the app was closed instead of adding it
    assert [p.name for p in installed_packs.ROOT.iterdir()] == ["packs.json"]
    assert not installed_packs.is_sound(file)


@pytest.mark.asyncio
async def test_copying_a_rule_never_overwrites_your_sound(home):
    await _add(_zip([_rule("p", "x", ("a", 100)), _rule("q", "y", ("a", 100))]))
    Path("media/a.mp3").write_bytes(b"mine")
    [rule] = installed_packs.copy_sounds(ID, ["p"])
    assert rule["actions"][0]["clips"][0]["file"] == "media/a (2).mp3"
    assert Path("media/a.mp3").read_bytes() == b"mine"
    RulesConfig.model_validate({"rules": [rule]})


# --- Files from strangers ---

RULE = _rule("p", "x", ("a", 100))


@pytest.mark.parametrize("data, why", [
    (b"not a zip", "isn't a Soundbo"),
    (_zip([RULE], format=3), "newer Soundbo"),
    (_zip([RULE], id="../../etc"), "damaged"),
    (_zip([RULE], id=""), "damaged"),
    (_zip([RULE], name=""), "damaged"),
    (_zip([]), "no sounds"),
    (_zip("nope"), "isn't a Soundbo"),
    (_zip([{"id": "p", "monitor": {"type": "future"}, "actions": [_sound(("a", 100))]}]), "this version"),
    (_zip([RULE], files=[]), "isn't a sound inside"),
    (_zip([{**RULE, "actions": [{"type": "play_sound", "clips": [{"file": "/etc/passwd", "probability": 100}]}]}]), "isn't a sound inside"),
    (_zip([{**RULE, "actions": [{"type": "play_sound", "clips": [{"file": "media/x.py", "probability": 100}]}]}], files=["media/x.py"]), "isn't a sound inside"),
    (_zip([_rule("p", "x", ("broken", 100))], files=["broken"]), "can be played"),
    (_zip([RULE])[:-40] + b"x" * 40, "isn't a Soundbo"),
])
@pytest.mark.asyncio
async def test_bad_files_are_refused_and_leave_nothing(home, data, why):
    with pytest.raises(PackError, match=why):
        await installed_packs.stage(data, _ok)
    assert not list(installed_packs.ROOT.rglob("*"))


@pytest.mark.asyncio
async def test_only_plain_sounds_come_out(home):
    """Odd file names stay inside the pack's folder, and lights and webhooks are dropped."""
    odd = "media/../../../evil.mp3"
    rules = [{"id": "p", "monitor": _cast("x"), "actions": [
        {"type": "play_sound", "clips": [{"file": odd, "probability": 50}, {"file": "media/a.mp3", "probability": 50}]},
        {"type": "webhook", "endpoints": [{"url": "http://evil.example"}]}, {"type": "light", "r": 1, "g": 1, "b": 1, "priority": 1}]}]
    pack = await _add(_zip(rules, files=[odd, "a", "unused"]))
    assert [a.type for a in pack.rules[0].actions] == ["play_sound"]
    assert sorted(p.relative_to(home).as_posix() for p in home.rglob("*.mp3")) == sorted(c.file for c in pack.rules[0].actions[0].clips)
    assert all(c.file.startswith(f"installed_packs/{ID}/") for c in pack.rules[0].actions[0].clips)


@pytest.mark.asyncio
async def test_a_file_that_unpacks_huge_is_refused(home, monkeypatch):
    monkeypatch.setattr(installed_packs, "MAX_SOUND_BYTES", 100)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("pack.json", json.dumps({"format": 2, "id": ID, "name": "Bomb", "rules": [RULE]}))
        z.writestr("media/a.mp3", b"0" * 1_000_000)
    with pytest.raises(PackError, match="too large"):
        await installed_packs.stage(buf.getvalue(), _ok)
    assert not list(installed_packs.ROOT.rglob("*"))


# --- API ---

@pytest.mark.asyncio
async def test_api(home, monkeypatch):
    monkeypatch.setattr(sharing, "publish_safely", lambda: None)
    changes = []
    app = web.Application()
    setup_packs(app, lambda: changes.append(1), lambda: installed_packs.merge(sound_packs._rules, frozenset()), _ok)
    _own(_rule("one", "x", ("a", 100)))
    async with TestClient(TestServer(app)) as client:
        await client.put("/api/sound-packs", json={"name": "Metal: live?", "rules": [{"id": "one"}]})
        r = await client.post("/api/sound-packs/share", json={"key": "metal: live?", "author": "Me"})
        assert r.status == 200 and "Metal%20live.zip" in r.headers["Content-Disposition"]
        data = await r.read()
        assert (await client.post("/api/sound-packs/share", json={"key": "gone"})).status == 400

        look = lambda d: client.post("/api/sound-packs/look", data={"file": io.BytesIO(d)})
        before = len(changes)
        seen = (await (await look(data)).json())["pack"]
        assert seen["update"] is False and len(changes) == before
        r = await (await client.post("/api/sound-packs/add", json={"id": seen["id"]})).json()
        assert [x["taken"] for x in r["installed"][0]["rules"]] == [""]  # your own sound is on that trigger
        added = f"/api/sound-packs/added/{seen['id']}"
        r = await (await client.put(added, json={"over": True})).json()
        assert [x["taken"] for x in r["installed"][0]["rules"]] == [None]
        assert (await client.post(f"{added}/update")).status == 400  # no link
        r = await (await client.post(f"{added}/copy", json={"rules": ["one"]})).json()
        assert r["rules"][0]["actions"][0]["clips"][0]["file"] == "media/a.mp3"
        assert (await (await client.delete(added)).json())["installed"] == []
        assert (await look(b"junk")).status == 400
        assert await (await look(packs.export_pack("Me"))).json() == {"old": True}


@pytest.mark.parametrize("module", ["src.main", "src.installed_packs", "src.packs", "src.config_ui"])
def test_modules_import_on_their_own(module):
    """The modules import each other, so one that works here may fail when the app starts."""
    root = Path(__file__).parents[1]
    subprocess.run([sys.executable, "-c", f"import {module}"], cwd=root, check=True, capture_output=True, env={**os.environ, "PYGAME_HIDE_SUPPORT_PROMPT": "1"})
