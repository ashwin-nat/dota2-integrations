import asyncio
import sqlite3
import time
from types import SimpleNamespace

import pytest

from src.rules.bus import Event, EventBus, EventType
from src.rules.compiler import compile_rules
from src.rules.monitor_base import StateSnapshot
from src.rules.uses_monitor import ABILITY, ITEM, USES_KEY
from src.state.abilities import parse_abilities
from src.rules.actions.sound import ClipPlayed
from src.opendota import parse_match, player_id
from src.state.events import ChatChannel, ChatMessage, ChatTranslated, GameEnded
from src.state.items import parse_items
from src.stats import (
    CHAT_ADDED_KEY, CLIP, MATCH_FINISHED_KEY, ChatLine, MatchDetails, MatchFinished, StatsStore, TranslationAdded, StatsWriter, UseStats,
)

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
        "ability": {"a": 2}, "item": {"item_blink": 1}, "clip": {"media/ez.mp3": 1}, "chat": [],
        "details": None, "opendota": None,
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


OFFSET = 600  # chat game_time (from match load) minus the game clock, in these tests


def _say(text, game_time, match_id="42", clock=None, player=3, channel=ChatChannel.ALL):
    """A chat event; `clock` is the bus's clock stamp (None in hero selection)."""
    return Event("event:chat_message", EventType.STARTED, None if clock is None else clock + OFFSET, clock,
                 ChatMessage(game_time, player, channel, text), match_id=match_id)


def test_chat_is_saved_with_the_match_on_the_game_clock():
    stats = _stats()
    stats.on_chat(_say("glhf", 100))  # hero selection: the clock isn't known yet
    stats.on_chat(_say("mid", OFFSET + 75, clock=74, player=7, channel=ChatChannel.TEAM))
    stats.on_chat(_say("demo", 5, match_id="0"))
    stats.on_chat(_say("menu", 5, match_id=None))
    (match,) = _finished(stats)
    assert match.chat == (ChatLine(100 - OFFSET, 3, 11, "glhf"), ChatLine(75, 7, 12, "mid"))


def test_post_game_chat_is_published_to_append():
    stats = _stats()
    added = []
    stats.bus.subscribe(CHAT_ADDED_KEY, lambda e: added.append(e.payload))
    stats.on_chat(_say("go", OFFSET, clock=0))
    _finished(stats)
    stats.on_chat(_say("gg", OFFSET + 2000, clock=1990))  # post-game: the bus clock stopped at the last in-progress update
    assert [(a.matchid, a.line) for a in added] == [("42", ChatLine(2000, 3, 11, "gg"))]
    stats.on_chat(_say("glhf", 50, match_id="43"))  # the next match starts its own
    assert len(added) == 1
    (match,) = _finished(stats, "43")
    assert match.chat == (ChatLine(None, 3, 11, "glhf"),)  # never saw its clock


@pytest.mark.asyncio
async def test_store_keeps_chat_in_order_and_appends_post_game_chat(tmp_path):
    store = StatsStore(tmp_path / "stats.db")
    await store.save(MatchFinished("42", "h", {}, NOV_4_2026, (ChatLine(-30, 1, 11, "glhf"), ChatLine(75, 7, 12, "mid"))))
    await store.add_chat("42", [ChatLine(2000, 3, 11, "gg")])
    (match,) = await store.matches()
    assert match["chat"] == [
        {"clock_time": -30, "player_id": 1, "channel": 11, "message": "glhf", "language": None, "translation": None},
        {"clock_time": 75, "player_id": 7, "channel": 12, "message": "mid", "language": None, "translation": None},
        {"clock_time": 2000, "player_id": 3, "channel": 11, "message": "gg", "language": None, "translation": None},
    ]
    await store.save(MatchFinished("42", "h", {}, NOV_4_2026, (ChatLine(1, 1, 11, "again"),)))  # replayed: replaces
    (match,) = await store.matches()
    assert [c["message"] for c in match["chat"]] == ["again"]


@pytest.mark.asyncio
async def test_store_keeps_the_end_result_and_opendota_when_the_match_is_saved_again(tmp_path):
    store = StatsStore(tmp_path / "stats.db")
    assert await store.opendota("42") is None
    await store.save(_match())
    await store.save_details("42", {"me": 7})
    await store.save_opendota("42", {"players": {"7": {"hero_id": 48}}})
    await store.save(_match(uses={(ABILITY, "b"): 1}))  # a replayed recording
    (match,) = await store.matches()
    assert match["details"] == {"me": 7} and match["opendota"] == await store.opendota("42") == {"players": {"7": {"hero_id": 48}}}
    await store.save_opendota("43", {"players": {}})  # not a saved match
    assert await store.opendota("43") is None


@pytest.mark.asyncio
async def test_writer_adds_the_details_after_the_match(tmp_path):
    store = StatsStore(tmp_path / "stats.db")
    writer = StatsWriter(store)
    for payload in (_match(), MatchDetails("42", {"me": 7})):
        writer.on_event(Event("k", EventType.STARTED, None, None, payload))
    (worker,) = writer.workers().values()
    task = asyncio.create_task(worker)
    for _ in range(50):
        if (matches := await store.matches()) and matches[0]["details"]:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    assert matches[0]["details"] == {"me": 7}


def test_opendota_player_slots_become_chat_player_ids():
    # recordings/luna_ad.jsonl: GSI says you are Dire team_slot 1 (id 6) on Luna (48); OpenDota has you at slot 129
    assert [player_id(s) for s in (0, 4, 128, 129, 132)] == [0, 4, 5, 6, 9]


def test_opendota_match_has_everyones_result():
    you = {"player_slot": 129, "hero_id": 48, "personaname": "a", "kills": 3, "gold_per_min": 500, "hero_damage": 80051,
           "benchmarks": {"hero_damage_per_min": {"raw": 1333, "pct": 0.938}, "tower_damage": {}}}
    match = parse_match({"duration": 3603, "radiant_win": True, "players": [{"player_slot": 0, "hero_id": 50}, you]})
    assert match["duration"] == 3603 and match["radiant_win"] is True and list(match["players"]) == ["0", "6"]
    parsed = match["players"]["6"]
    assert (parsed["name"], parsed["kills"], parsed["gpm"], parsed["hero_damage"]) == ("a", 3, 500, 80051)
    assert parsed["ranks"] == {"hero_damage": 94}
    assert match["players"]["0"]["hero_damage"] is None and match["players"]["0"]["ranks"] == {}
    assert parse_match({"error": "Not Found"}) is None
    assert parse_match({"players": [{"player_slot": 0, "hero_id": 0}]}) is None  # heroes not known yet


def _translated(event, text):
    return Event("chat:translated", EventType.STARTED, 1, 1, payload=ChatTranslated(event.payload, "ru", text))


def test_translations_are_saved_with_their_message():
    stats = _stats()
    during, after = _say("иди на мид", OFFSET + 10, clock=10), _say("хорошая игра", OFFSET + 2000, clock=1990)
    stats.on_chat(during)
    stats.on_chat_translated(_translated(during, "go mid"))
    stats.on_game_ended(Event("e", EventType.STARTED, 1, 1, payload=GameEnded("42", 1)))
    (match,) = stats.published
    assert match.chat == (ChatLine(10, 3, 11, "иди на мид", "ru", "go mid"),)
    added = []
    stats.bus.subscribe(CHAT_ADDED_KEY, lambda e: added.append(e.payload))
    stats.on_chat(after)  # said after the match was published, so its translation follows it there
    stats.on_chat_translated(_translated(after, "good game"))
    assert added[1] == TranslationAdded("42", ChatLine(2000, 3, 11, "хорошая игра", "ru", "good game"))


@pytest.mark.asyncio
async def test_store_adds_new_columns_to_an_older_database(tmp_path):
    path = tmp_path / "stats.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE matches (matchid TEXT PRIMARY KEY, ended_at INTEGER NOT NULL, hero TEXT)")
        db.execute("INSERT INTO matches VALUES ('42', 1, 'h')")
        db.execute("CREATE TABLE chat (matchid TEXT NOT NULL, clock_time INTEGER, player_id INTEGER NOT NULL, channel INTEGER NOT NULL, message TEXT NOT NULL)")
        db.execute("INSERT INTO chat VALUES ('42', NULL, 3, 11, 'привет')")
    store = StatsStore(path)
    await store.save(MatchFinished("43", None, {}, 1))
    await store.add_translation("42", ChatLine(None, 3, 11, "привет", "ru", "hello"))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT message, language, translation FROM chat").fetchall() == [("привет", "ru", "hello")]
    await store.save_details("42", {"me": 1})
    assert [(m["matchid"], m["details"]) for m in await store.matches()] == [("42", {"me": 1}), ("43", None)]
