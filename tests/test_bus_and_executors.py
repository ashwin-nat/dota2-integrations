import asyncio

from src.rules.actions import ActionBinding, SoundExecutor
from src.rules.actions.sound import CLIP_PLAYED_KEY, ClipPlayed
from src.rules.bus import Event, EventBus
from src.rules.config import PlaySoundAction
from src.rules.monitor_config import MonitorType


def test_bus_runs_handlers_in_order_with_times():
    bus, seen = EventBus(), []
    bus.subscribe("k", lambda e: seen.append(("a", e)))
    bus.subscribe("k", lambda e: seen.append(("b", e)))
    bus.game_time, bus.clock_time = 10, -5
    bus.emit("k")
    assert [name for name, _ in seen] == ["a", "b"]
    assert seen[0][1] == Event("k", 10, -5)


def test_bus_failing_handler_does_not_stop_others():
    bus, seen = EventBus(), []

    def boom(_):
        raise RuntimeError("boom")

    bus.subscribe("k", boom)
    bus.subscribe("k", seen.append)
    bus.emit("k")
    assert len(seen) == 1


def test_bus_unsubscribed_key_is_ignored():
    EventBus().emit("nobody")


def test_executor_only_reacts_to_its_own_keys():
    ex = SoundExecutor(sound=None, bus=EventBus())
    ex.register("k", _sound("r1"))
    ex.on_event(Event("other", 1, 1))
    assert ex._queue.qsize() == 0
    assert list(ex.keys()) == ["k"]


def _sound(event_key, file="x.mp3"):
    action = PlaySoundAction(type="play_sound", clips=[{"file": file, "probability": 100}])
    return ActionBinding(event_key, MonitorType.HERO, "HERO_KILLED", action)


class FakeSound:
    def __init__(self):
        self.played = []

    async def play(self, file, volume=1.0):
        self.played.append(file)
        return True


async def _run_drain(ex, events, settle=0.05):
    for e in events:
        ex.on_event(e)
    task = asyncio.create_task(ex._drain())
    await asyncio.sleep(settle)
    task.cancel()


def test_sound_executor_plays_every_sound_of_one_update(tmp_path):
    # A buyback, respawn and TP in one second (ad_snap_buyback.jsonl frame 5311): all three play
    clips = [tmp_path / f"{name}.mp3" for name in ("buyback", "respawn", "tp")]
    sound = FakeSound()
    ex = SoundExecutor(sound, EventBus())
    for clip in clips:
        clip.touch()
        ex.register(clip.stem, _sound(clip.stem, str(clip)))
    asyncio.run(_run_drain(ex, [Event(clip.stem, 1, 1) for clip in clips]))
    assert sound.played == [str(clip) for clip in clips]


def test_sound_executor_publishes_each_clip_it_plays(tmp_path):
    clip = tmp_path / "x.mp3"
    clip.touch()
    bus = EventBus()
    bus.match_id = "42"
    played = []
    bus.subscribe(CLIP_PLAYED_KEY, played.append)
    ex = SoundExecutor(FakeSound(), bus)
    ex.register("k", _sound("r1", str(clip)))
    ex.register("gone", _sound("r2", str(tmp_path / "gone.mp3")))
    asyncio.run(_run_drain(ex, [Event("k", 1, 1), Event("gone", 1, 1)]))
    assert [(e.payload, e.match_id) for e in played] == [(ClipPlayed(str(clip), "r1"), "42")]


def test_sound_executor_skips_a_missing_file(tmp_path):
    sound = FakeSound()
    ex = SoundExecutor(sound, EventBus())
    ex.register("k", _sound("r1", str(tmp_path / "gone.mp3")))
    asyncio.run(_run_drain(ex, [Event("k", 1, 1)]))
    assert sound.played == []


def test_a_clip_the_mixer_had_no_channel_for_is_not_counted_as_played(tmp_path):
    clip = tmp_path / "x.mp3"
    clip.touch()

    class Full(FakeSound):
        async def play(self, file, volume=1.0):
            return False

    played = []
    bus = EventBus()
    bus.subscribe(CLIP_PLAYED_KEY, played.append)
    ex = SoundExecutor(Full(), bus)
    ex.register("k", _sound("k", str(clip)))
    asyncio.run(_run_drain(ex, [Event("k", 1, 1)]))
    assert played == []


def test_sound_worker_survives_a_failing_play(tmp_path):
    clip = tmp_path / "x.mp3"
    clip.touch()
    class Flaky(FakeSound):
        async def play(self, file, volume=1.0):
            if not self.played and not getattr(self, "failed", False):
                self.failed = True
                raise RuntimeError("audio device error")
            self.played.append(file)
            return True

    sound = Flaky()
    ex = SoundExecutor(sound, EventBus())
    ex.register("k", _sound("r1", str(clip)))

    async def scenario():
        task = asyncio.create_task(ex._drain())
        ex.on_event(Event("k", 1, 1))
        await asyncio.sleep(0.05)
        ex.on_event(Event("k", 2, 2))
        await asyncio.sleep(0.05)
        alive = not task.done()
        task.cancel()
        return alive

    assert asyncio.run(scenario())
    assert sound.played == [str(clip)]


def test_bus_history_is_off_by_default():
    bus = EventBus()
    bus.emit("a")
    assert bus.published == 1
    assert bus.history is None


def test_bus_records_history_when_enabled():
    bus = EventBus(history_size=10)
    bus.game_time, bus.clock_time = 5, -2
    bus.emit("a")
    bus.emit("b")
    assert bus.published == 2
    assert [(e.key, e.clock_time) for e in bus.history] == [("a", -2), ("b", -2)]
