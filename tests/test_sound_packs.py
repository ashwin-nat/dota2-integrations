import json
from collections import Counter
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from src import media, sharing, sound_packs
from src.config_ui.pack_routes import setup_packs
from src.rules.actions import SoundExecutor
from src.rules.actions.base import ActionBinding
from src.rules.bus import Event, EventBus, EventType
from src.rules.config import PlaySoundAction
from src.rules.monitor_config import MonitorType
from src.sound_packs import PackError, SoundPack


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fresh app folder; module state is restored afterwards."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(media, "_media_dir", media.LOCAL_MEDIA_DIR)
    monkeypatch.setattr(sharing, "_settings", sharing.SharingSettings(name="Me"))
    monkeypatch.setattr(sound_packs, "_store", sound_packs._Store())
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
    assert sound_packs.muted_files() == {"media/b.mp3"}


def test_deleting_unmutes(home):
    sound_packs.save_pack("Metal", "", ["media/a.mp3"])
    sound_packs.switch("metal", False)
    sound_packs.delete_pack("metal")
    assert sound_packs.muted_files() == frozenset()
    # A new pack of the same name starts on
    sound_packs.save_pack("Metal", "", ["media/a.mp3"])
    assert sound_packs.overview("Me")[0]["on"]


def test_off_wins_when_a_sound_is_in_two_packs(home):
    sound_packs.save_pack("Metal", "", ["media/a.mp3", "media/b.mp3"])
    sound_packs.save_pack("Zeed", "", ["media/b.mp3", "media/c.mp3"])
    sound_packs.switch("zeed", False)
    assert sound_packs.muted_files() == {"media/b.mp3", "media/c.mp3"}


def test_renamed_sound_stays_in_its_pack(home):
    sound_packs.save_pack("Metal", "", ["media/a.mp3", "media/b.mp3"])
    sound_packs.files_renamed({"media/a.mp3": "media/new.mp3"}, keep_old=True)
    assert sound_packs.published()[0]["files"] == ["media/a.mp3", "media/new.mp3", "media/b.mp3"]
    sound_packs.files_renamed({"media/b.mp3": "media/c.mp3"}, keep_old=False)
    assert sound_packs.published()[0]["files"] == ["media/a.mp3", "media/new.mp3", "media/c.mp3"]


def test_a_broken_file_starts_empty(home):
    Path("sound_packs.json").write_text("{nope")
    sound_packs.load()
    assert sound_packs.overview("Me") == []


# --- Friends ---

def test_same_named_packs_combine(home):
    sound_packs.save_pack("Metal", "", ["media/a.mp3", "media/both.mp3"])
    sound_packs.set_friends({"Ashwin": [SoundPack(name="metal", emoji="🤘", files=["media/b.mp3", "media/both.mp3"])]})
    [pack] = sound_packs.overview("Me")
    assert (pack["name"], pack["emoji"], pack["people"], pack["mine"]) == ("Metal", "🤘", ["Me", "Ashwin"], True)
    assert {s["file"]: (s["mine"], s["by"]) for s in pack["sounds"]} == {
        "media/a.mp3": (True, ["Me"]),
        "media/b.mp3": (False, ["Ashwin"]),
        "media/both.mp3": (True, ["Me", "Ashwin"]),
    }
    sound_packs.switch("metal", False)
    assert sound_packs.muted_files() == {"media/a.mp3", "media/b.mp3", "media/both.mp3"}
    # Deleting your share leaves theirs, still off
    sound_packs.delete_pack("metal")
    assert sound_packs.muted_files() == {"media/b.mp3", "media/both.mp3"}


def test_publishing_adds_only_the_packs_and_never_on_or_off(home, monkeypatch):
    folder = _share(home, monkeypatch)
    sharing.publish()
    before = json.loads((folder / "people" / "Me.json").read_text())
    sound_packs.save_pack("Metal", "🤘", ["media/a.mp3"])
    sound_packs.switch("metal", False)
    sharing.publish()
    after = json.loads((folder / "people" / "Me.json").read_text())
    assert after["packs"] == [{"name": "Metal", "emoji": "🤘", "files": ["media/a.mp3"]}]
    assert "off" not in json.dumps(after["packs"])
    same = {k for k in before if k not in ("updated", "packs")}
    assert {k: before[k] for k in same} == {k: after[k] for k in same}


def test_reads_friends_files_with_and_without_packs(home, monkeypatch):
    folder = _share(home, monkeypatch, Old={}, Ashwin={"packs": [
        {"name": "Metal", "files": ["media/a.mp3"], "new_field": 1}, {"name": ""}, "junk", {"name": "Zeed", "files": "nope"},
    ]})
    (folder / "people" / "Syncing.json").write_text("{half")
    packs = sharing.friend_packs()
    assert packs["Old"] == []
    assert [(p.name, p.files) for p in packs["Ashwin"]] == [("Metal", ["media/a.mp3"])]
    assert packs["Syncing"] is None


def test_a_friends_pack_stays_off_while_the_folder_or_their_file_is_missing(home, monkeypatch):
    folder = _share(home, monkeypatch, Ashwin={"packs": [{"name": "Metal", "files": ["media/a.mp3"]}]})
    sound_packs.set_friends(sharing.friend_packs())
    sound_packs.switch("metal", False)

    (folder / "people" / "Ashwin.json").write_text("{half")  # still syncing
    sound_packs.set_friends(sharing.friend_packs())
    assert sound_packs.muted_files() == {"media/a.mp3"}

    folder.rename(home / "offline")
    assert sharing.friend_packs() is None  # so the app keeps what it has
    sound_packs.load()
    assert sound_packs.muted_files() == {"media/a.mp3"}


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


async def _played(executor, action, times=200):
    for _ in range(times):
        await executor._play(action)
    return Counter(executor._sound.played)


@pytest.mark.asyncio
async def test_muted_variants_pass_their_odds_on(home):
    action = _action(a=80, b=10, c=10)
    executor = _executor(home, action)
    executor.set_muted(frozenset({"media/a.mp3"}))
    played = await _played(executor, action)
    assert set(played) == {"b.mp3", "c.mp3"}
    assert min(played.values()) > 50


@pytest.mark.asyncio
async def test_variants_at_zero_share_the_odds_when_the_rest_are_muted(home):
    action = _action(a=100, b=0, c=0)
    executor = _executor(home, action)
    executor.set_muted(frozenset({"media/a.mp3"}))
    assert set(await _played(executor, action)) == {"b.mp3", "c.mp3"}


def test_a_fully_muted_rule_is_not_queued_until_switched_on(home):
    executor = _executor(home, _action(a=50, b=50))
    event = Event("r", EventType.STARTED, 0, 0)
    executor.set_muted(frozenset({"media/a.mp3", "media/b.mp3"}))
    executor.on_event(event)
    assert executor._queue.qsize() == 0
    executor.set_muted(frozenset({"media/a.mp3"}))
    executor.on_event(event)
    assert executor._queue.qsize() == 1


@pytest.mark.asyncio
async def test_switched_off_while_queued(home):
    action = _action(a=100)
    executor = _executor(home, action)
    executor.set_muted(frozenset({"media/a.mp3"}))
    assert await executor._play(action) is None  # None: not counted as played in the stats
    assert executor._sound.played == []


# --- API ---

@pytest.mark.asyncio
async def test_api(home, monkeypatch):
    published = []
    monkeypatch.setattr(sharing, "publish_safely", lambda: published.append(1))
    muted = []
    app = web.Application()
    setup_packs(app, lambda: muted.append(sorted(sound_packs.muted_files())))
    async with TestClient(TestServer(app)) as client:
        r = await client.put("/api/sound-packs", json={"name": "Metal", "emoji": "🤘", "files": ["media/a.mp3"]})
        assert (await r.json())["packs"][0]["key"] == "metal"
        assert (await client.put("/api/sound-packs", json={"name": "metal"})).status == 400
        assert len(published) == 1

        r = await client.put("/api/sound-packs/switch", json={"key": "metal", "on": False})
        assert (await r.json())["packs"][0]["on"] is False
        assert muted[-1] == ["media/a.mp3"]
        assert len(published) == 1  # on/off isn't shared
        assert (await client.put("/api/sound-packs/switch", json={"key": "gone", "on": True})).status == 400

        r = await client.delete("/api/sound-packs", json={"key": "metal"})
        assert (await r.json())["packs"] == []
        assert muted[-1] == []
