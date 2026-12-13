import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from src import installed_packs, media, sharing, sound_packs
from src.config_ui.pack_routes import setup_packs
from src.rules.actions import SoundExecutor
from src.rules.actions.base import ActionBinding
from src.rules.bus import Event, EventBus, EventType
from src.rules.config import PlaySoundAction, RulesConfig, trigger_key
from src.rules.monitor_config import MonitorType
from src.sound_packs import FriendPack, PackError


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fresh app folder; module state is restored afterwards."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(media, "_media_dir", media.LOCAL_MEDIA_DIR)
    monkeypatch.setattr(sharing, "_settings", sharing.SharingSettings(name="Me"))
    monkeypatch.setattr(sound_packs, "_store", sound_packs._Store())
    monkeypatch.setattr(sound_packs, "_rules", [])
    Path("media").mkdir()
    return tmp_path


def _share(home, monkeypatch, **people):
    """Turn sharing on with a folder holding a file per friend."""
    folder = home / "Drive"
    (folder / "media").mkdir(parents=True)
    (folder / "people").mkdir()
    for name, data in people.items():
        (folder / "people" / f"{name}.json").write_text(json.dumps({"name": name, "device": name, **data}))
    monkeypatch.setattr(sharing, "_settings", sharing.SharingSettings(name="Me", folder=str(folder)))
    return folder


def _rules(**rules):
    """Your rules: id=(monitor, sound, ...). A monitor given as a name is that ability being cast."""
    config = RulesConfig.model_validate({"rules": [
        {"id": id, "monitor": _cast(monitor) if isinstance(monitor, str) else monitor,
         "actions": [{"type": "play_sound", "clips": [
             {"file": f"media/{s}.mp3", "probability": 100 if i == 0 else 0} for i, s in enumerate(sounds)]}]}
        for id, (monitor, *sounds) in rules.items()
    ]}, context={"allow_missing_sounds": True})
    sound_packs.set_rules(config.rules)
    return config


def _cast(ability):
    return {"type": "ability", "target": ability, "event": "COOLDOWN_STARTED"}


def _clips(*sounds):
    return [{"file": f"media/{s}.mp3", "probability": 100 if i == 0 else 0, "volume": 100} for i, s in enumerate(sounds)]


def _muted():
    """What is muted, as "rule sound"."""
    return {f"{rule} {Path(file).stem}" for rule, file in sound_packs.muted()}


# --- Making packs ---

def test_packs_are_saved_and_loaded(home):
    sound_packs.save_pack("Metal", "🤘", ["media/a.mp3", "media/a.mp3", "media/b.mp3", "../etc/passwd"])
    sound_packs.switch("metal", False)
    sound_packs.load()
    [pack] = sound_packs.overview("Me")
    assert (pack["name"], pack["emoji"], pack["on"]) == ("Metal", "🤘", False)
    assert [s["file"] for s in pack["sounds"]] == ["media/a.mp3", "media/b.mp3"]


def test_names_are_unique_ignoring_case_and_must_not_be_blank(home):
    sound_packs.save_pack("Metal", "", [])
    for name in ("METAL ", "", "x" * 33):
        with pytest.raises(PackError):
            sound_packs.save_pack(name, "", [])


def test_editing_and_renaming_keeps_the_pack_off(home):
    sound_packs.save_pack("Metal", "", ["media/a.mp3"])
    sound_packs.switch("metal", False)
    sound_packs.save_pack("Heavy  metal", "", ["media/b.mp3"], old_key="metal")
    [pack] = sound_packs.overview("Me")
    assert (pack["key"], pack["name"], pack["on"]) == ("heavy metal", "Heavy metal", False)


def test_deleting_unmutes(home):
    _rules(blink=("blink", "a"))
    sound_packs.save_pack("Metal", "", ["media/a.mp3"])
    sound_packs.switch("metal", False)
    assert _muted() == {"blink a"}
    sound_packs.delete_pack("metal")
    assert _muted() == set()
    # A new pack of the same name starts on
    sound_packs.save_pack("Metal", "", ["media/a.mp3"])
    assert sound_packs.overview("Me")[0]["on"]


def test_off_wins_when_a_rule_is_in_two_packs(home):
    _rules(one=("x", "a"), both=("y", "b"), three=("z", "c"))
    sound_packs.save_pack("Metal", "", [], rules=[{"id": "one"}, {"id": "both"}])
    sound_packs.save_pack("Zeed", "", [], rules=[{"id": "both"}, {"id": "three"}])
    sound_packs.switch("zeed", False)
    assert _muted() == {"both b", "three c"}


def test_only_the_packs_triggers_go_quiet(home):
    """One sound on several triggers: the pack's are muted, the others still play."""
    _rules(blink=("blink", "die bro"), hook=("hook", "die bro"))
    sound_packs.save_pack("Metal", "", [], rules=[{"id": "blink"}])
    sound_packs.switch("metal", False)
    assert _muted() == {"blink die bro"}


def test_a_loose_sound_counts_wherever_it_is_played(home):
    _rules(blink=("blink", "a"), hook=("hook", "a", "b"))
    sound_packs.save_pack("Metal", "", ["media/a.mp3"])
    sound_packs.switch("metal", False)
    assert _muted() == {"blink a", "hook a"}


def test_a_pack_follows_its_rules(home):
    _rules(blink=("blink", "old"), hook=("hook", "b"))
    sound_packs.save_pack("Metal", "", [], rules=[{"id": "blink"}, {"id": "hook"}])
    sound_packs.switch("metal", False)
    _rules(blink=("blink", "new", "extra"))  # a new sound, a variant more, and the other rule deleted
    assert _muted() == {"blink new", "blink extra"}
    _rules(blink=("blink", "new"), hook=("hook", "b"))  # undone
    assert _muted() == {"blink new", "hook b"}


def test_a_rule_can_be_in_a_pack_by_single_sounds(home):
    _rules(blink=("blink", "zeed", "metal"))
    sound_packs.save_pack("Metal", "", [], rules=[{"id": "blink", "files": ["media/metal.mp3"]}])
    sound_packs.save_pack("All", "", [], rules=[{"id": "blink", "files": ["media/metal.mp3", "media/zeed.mp3"]}])
    sound_packs.switch("metal", False)
    assert _muted() == {"blink metal"}
    _rules(blink=("blink", "zeed", "metal", "third"))
    all_, metal = sound_packs.overview("Me")
    assert [m["file"] for m in metal["members"]] == ["media/metal.mp3"]
    assert len(all_["members"]) == 3  # every sound was picked, so later ones are in too


def test_renamed_sound_stays_in_its_pack(home):
    _rules(blink=("blink", "c", "d"))
    sound_packs.save_pack("Metal", "", ["media/a.mp3", "media/b.mp3"], rules=[{"id": "blink", "files": ["media/c.mp3"]}])
    sound_packs.files_renamed({"media/a.mp3": "media/new.mp3"}, keep_old=True)
    assert sound_packs._store.mine[0].files == ["media/a.mp3", "media/new.mp3", "media/b.mp3"]
    sound_packs.files_renamed({"media/b.mp3": "media/b2.mp3"}, keep_old=False)
    assert sound_packs._store.mine[0].files == ["media/a.mp3", "media/new.mp3", "media/b2.mp3"]
    # A friend who copied the rule still plays the old name
    sound_packs.files_renamed({"media/c.mp3": "media/c2.mp3"}, keep_old=True)
    _rules(blink=("blink", "c2", "d"))
    [published] = sound_packs.published()
    assert [c["file"] for c in published["rules"][0]["clips"]] == ["media/c2.mp3"]
    assert "media/c.mp3" in published["files"]


def test_a_broken_file_starts_empty(home):
    Path("sound_packs.json").write_text("{nope")
    sound_packs.load()
    assert sound_packs.overview("Me") == []


# --- Friends ---

def test_same_named_packs_combine(home):
    _rules(mine=("x", "a"), copied=("y", "b"), other=("z", "b"))
    sound_packs.save_pack("Metal", "", [], rules=[{"id": "mine"}])
    theirs = FriendPack(name="metal", emoji="🤘", files=["media/loose.mp3"], rules=[
        {"id": "r1", "monitor": _cast("y"), "clips": _clips("b")},
        {"id": "r2", "monitor": _cast("not mine"), "clips": _clips("c")},
        {"id": "r3", "monitor": _cast("x"), "clips": _clips("not your sound")},
    ])
    sound_packs.set_friends({"Ashwin": [theirs]})
    [pack] = sound_packs.overview("Me")
    assert (pack["name"], pack["emoji"], pack["people"], pack["mine"]) == ("Metal", "🤘", ["Me", "Ashwin"], True)
    assert pack["members"] == [
        {"rule": "mine", "file": "media/a.mp3", "mine": True, "by": ["Me"]},
        {"rule": "copied", "file": "media/b.mp3", "mine": False, "by": ["Ashwin"]},
    ]
    assert {s["file"]: s["mine"] for s in pack["sounds"]} == {
        "media/a.mp3": True, "media/b.mp3": False, "media/c.mp3": False, "media/loose.mp3": False, "media/not your sound.mp3": False}
    assert [(t["by"], t["id"]) for t in pack["triggers"]] == [("Ashwin", "r1"), ("Ashwin", "r2"), ("Ashwin", "r3")]
    sound_packs.switch("metal", False)
    assert _muted() == {"mine a", "copied b"}  # "other" plays b on a trigger that isn't in the pack
    # Deleting your share leaves theirs, still off
    sound_packs.delete_pack("metal")
    assert _muted() == {"copied b"}


def test_publishing_adds_only_the_packs_and_never_on_or_off(home, monkeypatch):
    folder = _share(home, monkeypatch)
    _rules(blink=("blink", "a", "b"))
    sharing.publish()
    before = json.loads((folder / "people" / "Me.json").read_text())
    sound_packs.save_pack("Metal", "🤘", ["media/loose.mp3"], rules=[{"id": "blink", "files": ["media/a.mp3"]}, {"id": "gone"}])
    sound_packs.switch("metal", False)
    sharing.publish()
    after = json.loads((folder / "people" / "Me.json").read_text())
    assert after["packs"] == [{
        "name": "Metal", "emoji": "🤘", "files": ["media/loose.mp3", "media/a.mp3"],  # every sound, for older versions
        "rules": [{"id": "blink", "monitor": _cast("blink"), "clips": _clips("a")}],
    }]
    assert "off" not in json.dumps(after["packs"])
    same = {k for k in before if k not in ("updated", "packs")}
    assert {k: before[k] for k in same} == {k: after[k] for k in same}


def test_reads_friends_files_with_and_without_packs(home, monkeypatch):
    folder = _share(home, monkeypatch, Old={}, Ashwin={"packs": [
        {"name": "Metal", "files": ["media/a.mp3"], "new_field": 1}, {"name": ""}, "junk", {"name": "Zeed", "files": "nope"},
        {"name": "New", "files": ["media/a.mp3", "media/b.mp3", "media/c.mp3"], "rules": [
            {"id": "r", "monitor": _cast("x"), "clips": _clips("a")},
            {"id": "later", "monitor": {"type": "from_the_future"}, "clips": _clips("b")}, "junk"]},
    ]})
    (folder / "people" / "Syncing.json").write_text("{half")
    packs = sharing.friend_packs()
    assert packs["Old"] == []
    metal, new = packs["Ashwin"]
    assert (metal.name, metal.files, metal.rules) == ("Metal", ["media/a.mp3"], [])  # loose, as before packs had rules
    assert (new.name, new.files, [r.id for r in new.rules]) == ("New", ["media/c.mp3"], ["r"])
    assert packs["Syncing"] is None


def test_a_friends_pack_stays_off_while_the_folder_or_their_file_is_missing(home, monkeypatch):
    folder = _share(home, monkeypatch, Ashwin={"packs": [{"name": "Metal", "files": ["media/a.mp3"]}]})
    _rules(blink=("blink", "a"))
    sound_packs.set_friends(sharing.friend_packs())
    sound_packs.switch("metal", False)

    (folder / "people" / "Ashwin.json").write_text("{half")  # still syncing
    sound_packs.set_friends(sharing.friend_packs())
    assert _muted() == {"blink a"}

    folder.rename(home / "offline")
    assert sharing.friend_packs() is None  # so the app keeps what it has
    sound_packs.load()
    assert _muted() == {"blink a"}


# --- Playing ---

class FakeSound:
    def __init__(self):
        self.played = []

    async def play(self, path, volume):
        self.played.append(Path(path).name)


def _action(**clips):
    return PlaySoundAction(type="play_sound", clips=[{"file": f"media/{n}.mp3", "probability": p} for n, p in clips.items()])


def _executor(home, action):
    for clip in action.clips:
        media.resolve(clip.file).write_bytes(b"x")
    executor = SoundExecutor(FakeSound(), EventBus())
    executor.register("r", ActionBinding("r", MonitorType.HERO, "HERO_KILLED", action))
    return executor


async def _played(executor, times=200):
    for _ in range(times):
        await executor._play(executor._bindings["r"][0])
    return Counter(executor._sound.played)


@pytest.mark.asyncio
async def test_muted_variants_pass_their_odds_on(home):
    action = _action(a=80, b=10, c=10)
    executor = _executor(home, action)
    executor.set_muted(frozenset({("r", "media/a.mp3")}))
    played = await _played(executor)
    assert set(played) == {"b.mp3", "c.mp3"}
    assert min(played.values()) > 50


@pytest.mark.asyncio
async def test_variants_at_zero_share_the_odds_when_the_rest_are_muted(home):
    action = _action(a=100, b=0, c=0)
    executor = _executor(home, action)
    executor.set_muted(frozenset({("r", "media/a.mp3")}))
    assert set(await _played(executor)) == {"b.mp3", "c.mp3"}


def test_a_fully_muted_rule_is_not_queued_until_switched_on(home):
    executor = _executor(home, _action(a=50, b=50))
    event = Event("r", EventType.STARTED, 0, 0)
    executor.set_muted(frozenset({("r", "media/a.mp3"), ("r", "media/b.mp3")}))
    executor.on_event(event)
    assert executor._queue.qsize() == 0
    executor.set_muted(frozenset({("r", "media/a.mp3")}))
    executor.on_event(event)
    assert executor._queue.qsize() == 1


@pytest.mark.asyncio
async def test_switched_off_while_queued(home):
    action = _action(a=100)
    executor = _executor(home, action)
    executor.set_muted(frozenset({("r", "media/a.mp3")}))
    assert await executor._play(executor._bindings["r"][0]) is None  # None: not counted as played in the stats
    assert executor._sound.played == []


# --- API ---

@pytest.mark.asyncio
async def test_api(home, monkeypatch):
    _rules(blink=("blink", "a"), hook=("hook", "b"))
    published = []
    monkeypatch.setattr(sharing, "publish_safely", lambda: published.append(1))
    muted = []
    app = web.Application()
    setup_packs(app, lambda: muted.append(_muted()), installed_packs.Merged, None)
    async with TestClient(TestServer(app)) as client:
        r = await client.put("/api/sound-packs", json={"name": "Metal", "emoji": "🤘", "rules": [{"id": "blink"}]})
        assert (await r.json())["packs"][0]["key"] == "metal"
        assert (await client.put("/api/sound-packs", json={"name": "metal"})).status == 400
        assert len(published) == 1

        r = await client.put("/api/sound-packs/switch", json={"key": "metal", "on": False})
        assert (await r.json())["packs"][0]["on"] is False
        assert muted[-1] == {"blink a"}
        assert len(published) == 1  # on/off isn't shared
        assert (await client.put("/api/sound-packs/switch", json={"key": "gone", "on": True})).status == 400

        r = await client.delete("/api/sound-packs", json={"key": "metal"})
        assert (await r.json())["packs"] == []
        assert muted[-1] == set()


# --- Which rules share a trigger ---

TRIGGERS = [
    _cast("x"), _cast("y"),
    {"type": "item", "target": "item_blink", "event": "COOLDOWN_READY"}, {"type": "blink", "event": "COOLDOWN_READY"},
    {"type": "blink", "event": "COOLDOWN_STARTED"}, {"type": "item", "target": "item_bkb", "event": "COOLDOWN_READY"},
    {"type": "midas", "event": "CHARGED"}, {"type": "midas", "event": "OVERCHARGED"},
    {"type": "map", "event": "DAYTIME_STARTED"}, {"type": "map", "event": "PAUSED"},
    {"type": "hero", "event": "HERO_KILLED"}, {"type": "hero", "event": "HERO_RESPAWNED"},
    {"type": "hero_bool", "field": "stunned"}, {"type": "hero_bool", "field": "stunned", "value": False}, {"type": "hero_bool", "field": "aghanims_shard"},
    {"type": "hero_int", "field": "buyback_cooldown"}, {"type": "hero_int", "field": "health"},
    {"type": "hero_buff", "buff": "a"}, {"type": "hero_buff", "buff": "a", "event": "STACK_LOST"}, {"type": "hero_buff", "buff": "b"},
    {"type": "periodic", "period": 60}, {"type": "periodic", "period": 60, "offset": 0}, {"type": "periodic", "period": 60, "offset": 5},
    {"type": "periodic", "period": 60, "min_time": 0}, {"type": "periodic", "period": 60, "max_time": 600},
    {"type": "once", "time": 60}, {"type": "once", "time": -10},
]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the editor's code")
def test_the_editor_agrees_on_which_triggers_are_the_same():
    monitors = [r.monitor for r in RulesConfig.model_validate({"rules": [{"id": str(i), "monitor": m, "actions": []} for i, m in enumerate(TRIGGERS)]}).rules]
    assert {m.type for m in monitors} == {t for t in MonitorType if t is not MonitorType.USES}
    source = Path(__file__).parents[1].joinpath("src/config_ui/static/app.js").read_text(encoding="utf-8")
    parts = [re.search(pattern, source, re.M | re.S).group() for pattern in (
        r"^const isBlink = .*?;$", r"^const periodicKey = .*?;$", r"^function sameMonitor\(.*?^}$")]
    raw = json.dumps([m.model_dump(mode="json") for m in monitors])
    script = "\n".join([*parts, f"const ms = {raw}; console.log(JSON.stringify(ms.map((a) => ms.map((b) => sameMonitor(a, b)))))"])
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [[trigger_key(a) == trigger_key(b) for b in monitors] for a in monitors]
