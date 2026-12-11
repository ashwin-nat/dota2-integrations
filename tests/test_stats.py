import asyncio
import time
from types import SimpleNamespace

import pytest

from src.rules.bus import Event, EventBus, EventType
from src.rules.compiler import compile_rules
from src.rules.monitor_base import StateSnapshot
from src.rules.uses_monitor import ABILITY, ITEM, USES_KEY
from src.state.abilities import parse_abilities
from src.rules.actions.sound import ClipPlayed
from src.state.events import GameEnded
from src.state.items import parse_items
from src.stats import CLIP, MATCH_FINISHED_KEY, MatchFinished, StatsStore, StatsWriter, UseStats

def _frame(clock, abilities=(), items=(), matchid="42"):
    """One in-progress update. abilities: (name, cooldown, max_cooldown); items: (slot, name, cooldown, max_cooldown)."""
    ab = parse_abilities({
        f"ability{i}": dict(name=name, level=1, can_cast=cd == 0, passive=False, ability_active=True,
                            cooldown=cd, max_cooldown=max_cd, ultimate=False)
        for i, (name, cd, max_cd) in enumerate(abilities)
    })
    it = parse_items({
        slot: dict(name=name, purchaser=0, item_level=1, can_cast=cd == 0, cooldown=cd,
                   max_cooldown=max_cd, passive=False)
        for slot, name, cd, max_cd in items
    })
    return StateSnapshot(it, None, ab, SimpleNamespace(name="npc_dota_hero_test"), None,
                         SimpleNamespace(matchid=matchid, clock_time=clock))


def _run(*frames):
    """Run the frames through compiled (empty) rules, as GameState does; count the uses."""
    bus = EventBus(history_size=100)
    compiled = compile_rules([], bus, {})
    stats = _stats(bus)
    bus.subscribe(USES_KEY, stats.on_use)
    matchid = None
    for f in frames:
        if f.map.matchid != matchid:  # GameState clears every monitor on a match change
            compiled.clear_all()
            matchid = f.map.matchid
        bus.match_id = matchid  # and stamps the match on every event
        compiled.evaluate_all(f)
    return stats


def _stats(bus=None):
    """UseStats on a bus, with every match it publishes collected in `stats.published`."""
    stats = UseStats(bus := bus or EventBus(history_size=100))
    stats.bus, stats.published = bus, []
    bus.subscribe(MATCH_FINISHED_KEY, lambda e: stats.published.append(e.payload))
    return stats


NOV_4_2026 = 1793779181  # provider.timestamp in recordings/gsi_2026_11_04_match_9075540913_muerta.jsonl


def _game_ended(matchid, timestamp=NOV_4_2026):
    return Event("event:game_ended", EventType.STARTED, None, None, GameEnded(matchid, timestamp))


def _finished(stats, matchid="42"):
    """Reach post-game in the match and return every match published for saving since the last call."""
    stats.on_game_ended(_game_ended(matchid))
    out, stats.published[:] = list(stats.published), []
    return out


def test_counts_each_cast_of_a_spell_and_an_item():
    stats = _run(
        _frame(1, [("bristleback_quill_spray", 0, 3)], [("slot0", "item_blink", 0, 15)]),
        _frame(2, [("bristleback_quill_spray", 2, 3)], [("slot0", "item_blink", 14, 15)]),
        _frame(3, [("bristleback_quill_spray", 1, 3)], [("slot0", "item_blink", 13, 15)]),
        _frame(4, [("bristleback_quill_spray", 3, 3)], [("slot0", "item_blink", 12, 15)]),
    )
    assert stats.counts(ABILITY) == {"bristleback_quill_spray": 2}
    assert stats.counts(ITEM) == {"item_blink": 1}
    (match,) = _finished(stats)
    assert match.hero == "npc_dota_hero_test"
    assert match.uses == {(ABILITY, "bristleback_quill_spray"): 2, (ITEM, "item_blink"): 1}


def test_already_on_cooldown_when_first_seen_is_not_a_use():
    stats = _run(_frame(1, [("bristleback_quill_spray", 2, 3)]), _frame(2, [("bristleback_quill_spray", 1, 3)]))
    assert stats.counts(ABILITY) == {}


def test_item_bought_mid_match_counts_its_first_use():
    stats = _run(
        _frame(1),
        _frame(2, items=[("slot0", "item_blink", 0, 15)]),
        _frame(3, items=[("slot0", "item_blink", 14, 15)]),
    )
    assert stats.counts(ITEM) == {"item_blink": 1}


def test_blink_cancel_penalty_is_not_a_use():
    # Uses the same BlinkCooldownStartedMonitor as rules: max_cooldown 4 is the damage penalty
    stats = _run(_frame(1, items=[("slot0", "item_blink", 0, 4)]), _frame(2, items=[("slot0", "item_blink", 3, 4)]))
    assert stats.counts(ITEM) == {}


def test_invoked_and_cast_between_updates_counts():
    # Alacrity first shows up already on its full cooldown: invoked and cast in one ~1 s gap
    orbs = [("invoker_quas", 0, 0), ("invoker_wex", 0, 0), ("invoker_exort", 0, 0)]
    stats = _run(
        _frame(91, [*orbs, ("invoker_sun_strike", 22, 24)]),
        _frame(92, [*orbs, ("invoker_alacrity", 15, 16), ("invoker_sun_strike", 21, 24)]),
        _frame(93, [*orbs, ("invoker_alacrity", 14, 16), ("invoker_sun_strike", 19, 24)]),
    )
    assert stats.counts(ABILITY) == {"invoker_alacrity": 1}


def test_passive_abilities_are_not_tracked():
    snap = _frame(1)
    passive = parse_abilities({"ability0": dict(name="x_passive", level=1, can_cast=False, passive=True,
                                                ability_active=True, cooldown=0, max_cooldown=5, ultimate=False)})
    stats = _run(
        StateSnapshot(None, None, passive, None, None, snap.map),
        StateSnapshot(None, None, parse_abilities({"ability0": dict(
            name="x_passive", level=1, can_cast=False, passive=True, ability_active=True,
            cooldown=5, max_cooldown=5, ultimate=False)}), None, None, snap.map),
    )
    assert stats.counts(ABILITY) == {}


def test_nothing_is_published_until_the_match_ends():
    stats = _run(_frame(1, [("bristleback_quill_spray", 0, 3)]), _frame(2, [("bristleback_quill_spray", 3, 3)]))
    assert stats.published == []


def test_a_match_left_before_post_game_is_dropped(caplog):
    caplog.set_level("INFO")
    stats = _run(
        _frame(1, [("bristleback_quill_spray", 0, 3)]),
        _frame(2, [("bristleback_quill_spray", 3, 3)]),
        _frame(1, [("bristleback_quill_spray", 0, 3)], matchid="43"),
        _frame(2, [("bristleback_quill_spray", 3, 3)], matchid="43"),
    )
    assert _finished(stats, "42") == []
    (match,) = _finished(stats, "43")
    assert (match.matchid, match.uses) == ("43", {(ABILITY, "bristleback_quill_spray"): 1})
    assert "Match 42" not in caplog.text
    assert "Match 43 uses (npc_dota_hero_test)" in caplog.text and "bristleback_quill_spray x1" in caplog.text


def test_demo_matches_are_not_counted(caplog):
    caplog.set_level("INFO")
    stats = _run(
        _frame(1, [("bristleback_quill_spray", 0, 3)], matchid="0"),
        _frame(2, [("bristleback_quill_spray", 3, 3)], matchid="0"),
    )
    assert [e.key for e in stats.bus.history] == [USES_KEY]  # the monitor still publishes it
    assert stats.counts(ABILITY) == {}
    assert _finished(stats, "0") == []
    assert "uses" not in caplog.text


def test_game_ended_ends_the_match_being_counted(caplog):
    caplog.set_level("INFO")
    stats = _run(_frame(1, [("bristleback_quill_spray", 0, 3)]), _frame(2, [("bristleback_quill_spray", 3, 3)]))
    stats.on_game_ended(_game_ended("41"))  # some other match: ignored
    assert "Match 42 uses" not in caplog.text and stats.published == []
    stats.on_game_ended(_game_ended("42"))
    assert "Match 42 uses" in caplog.text
    (match,) = _finished(stats)  # a second game-ended for it publishes nothing more
    assert match.ended_at == NOV_4_2026  # the game's clock, not the app's
    assert (match.matchid, match.uses) == ("42", {(ABILITY, "bristleback_quill_spray"): 1})


def _clip(file, match_id="42"):
    return Event("stats:clip_played", EventType.STARTED, None, None, ClipPlayed(file, "rule"), match_id=match_id)


def test_played_clips_are_counted_with_the_match_they_played_in():
    stats = _run(_frame(1, [("bristleback_quill_spray", 0, 3)]), _frame(2, [("bristleback_quill_spray", 3, 3)]))
    for file in ("media/ez.mp3", "media/ez.mp3", "media/bonk.mp3"):
        stats.on_clip_played(_clip(file))
    stats.on_clip_played(_clip("media/ez.mp3", match_id="0"))  # demo
    stats.on_clip_played(_clip("media/ez.mp3", match_id=None))  # no match yet
    assert stats.counts(CLIP) == {"media/ez.mp3": 2, "media/bonk.mp3": 1}
    (match,) = _finished(stats)
    assert match.uses == {
        (ABILITY, "bristleback_quill_spray"): 1, (CLIP, "media/ez.mp3"): 2, (CLIP, "media/bonk.mp3"): 1,
    }


def test_a_clip_can_start_the_match():
    # A reminder sound before the horn plays before any spell is cast
    stats = _stats()
    stats.on_clip_played(_clip("media/runes.mp3"))
    (match,) = _finished(stats)
    assert (match.matchid, match.hero, match.uses) == ("42", None, {(CLIP, "media/runes.mp3"): 1})


def _match(matchid="42", uses=None, hero="h", ended_at=NOV_4_2026):
    return MatchFinished(matchid, hero, dict(uses or {}), ended_at)


@pytest.mark.asyncio
async def test_store_saves_a_match_and_replaces_an_earlier_copy(tmp_path):
    db = tmp_path / "stats.db"
    await StatsStore(db).save(_match(uses={(ABILITY, "a"): 2, (ITEM, "item_blink"): 1, (CLIP, "media/ez.mp3"): 1}))
    (match,) = await StatsStore(db).matches()
    assert match == {
        "matchid": "42", "ended_at": NOV_4_2026, "hero": "h",
        "ability": {"a": 2}, "item": {"item_blink": 1}, "clip": {"media/ez.mp3": 1},
    }
    # The same match saved again (a replayed recording) replaces it, not adds to it
    await StatsStore(db).save(_match(uses={(ABILITY, "b"): 1}, ended_at=NOV_4_2026 + 60))
    (match,) = await StatsStore(db).matches()
    assert (match["ended_at"], match["ability"], match["item"]) == (NOV_4_2026 + 60, {"b": 1}, {})


@pytest.mark.asyncio
async def test_store_lists_newest_first(tmp_path):
    store = StatsStore(tmp_path / "stats.db")
    assert await store.matches() == []
    await store.save(_match("1", ended_at=NOV_4_2026))
    await store.save(_match("2", ended_at=NOV_4_2026 + 3600))
    assert [m["matchid"] for m in await store.matches()] == ["2", "1"]


def test_end_time_falls_back_to_the_app_clock_without_a_game_timestamp():
    stats = _run(_frame(1, [("bristleback_quill_spray", 0, 3)]), _frame(2, [("bristleback_quill_spray", 3, 3)]))
    before = int(time.time())
    stats.on_game_ended(_game_ended("42", timestamp=None))
    (match,) = stats.published
    assert match.ended_at >= before


@pytest.mark.asyncio
async def test_writer_saves_each_published_match(tmp_path):
    store = StatsStore(tmp_path / "stats.db")
    writer = StatsWriter(store)
    stats = _run(_frame(1, [("bristleback_quill_spray", 0, 3)]), _frame(2, [("bristleback_quill_spray", 3, 3)]))
    stats.bus.subscribe(MATCH_FINISHED_KEY, writer.on_event)
    stats.on_game_ended(_game_ended("42"))
    (worker,) = writer.workers().values()
    task = asyncio.create_task(worker)
    for _ in range(50):
        if matches := await store.matches():
            break
        await asyncio.sleep(0.01)
    task.cancel()
    assert [(m["matchid"], m["ability"]) for m in matches] == [("42", {"bristleback_quill_spray": 1})]
