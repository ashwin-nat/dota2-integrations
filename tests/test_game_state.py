import pytest

from src.rules import compile_rules
from src.rules.actions import SoundExecutor
from src.rules.bus import EventBus
from src.rules.config import ActionType
from src.state.events import GAME_ENDED_KEY
from src.state.store import GameState
from tests.helpers import Probe, sound, validate_rules


def _state(rules):
    """A GameState for the rules, and a probe on every rule's events."""
    executors = {
        ActionType.PLAY_SOUND: SoundExecutor(sound=None, bus=EventBus()),
    }
    bus = EventBus()
    config = validate_rules(rules)
    state = GameState(compile_rules(config.rules, bus, executors), bus)
    return state, Probe(bus, [r.monitor.event_key for r in config.rules])


def _map(game_state, clock, matchid="1"):
    return {
        "name": "start", "matchid": matchid, "game_time": clock + 90, "clock_time": clock, "daytime": True,
        "nightstalker_night": False, "game_state": f"DOTA_GAMERULES_STATE_{game_state}", "paused": False,
        "win_team": "none", "radiant_score": 0, "dire_score": 0, "customgamename": "", "ward_purchase_cooldown": 0,
    }


def _update(state, game_state, clock, matchid="1", **extra):
    state.update({"map": _map(game_state, clock, matchid), **extra})


def test_once_fires_before_the_horn():
    state, probe = _state([{"monitor": {"type": "once", "time": -10}, "actions": [sound()]}])
    for clock in (-12, -11, -10, -9):
        _update(state, "PRE_GAME", clock)
    assert probe.count == 1


def test_once_at_the_horn_fires_on_the_switch_to_in_progress():
    state, probe = _state([{"monitor": {"type": "once", "time": 0}, "actions": [sound()]}])
    _update(state, "PRE_GAME", -1)
    _update(state, "GAME_IN_PROGRESS", 0)
    _update(state, "GAME_IN_PROGRESS", 1)
    assert probe.count == 1


def test_periodic_with_no_start_fires_before_the_horn_and_a_start_time_still_holds():
    state, probe = _state([
        {"monitor": {"type": "periodic", "period": 60, "offset": -10}, "actions": [sound()]},
        {"monitor": {"type": "periodic", "period": 60, "offset": -10, "min_time": 0}, "actions": [sound()]},
    ])
    for clock in (-11, -10, -9):
        _update(state, "PRE_GAME", clock)
    assert probe.keys == ["periodic:60:-10:-:-"]


def test_clock_before_pre_game_is_ignored():
    state, probe = _state([{"monitor": {"type": "once", "time": -10}, "actions": [sound()]}])
    for game_state, clock in (("HERO_SELECTION", -25), ("STRATEGY_TIME", -29), ("TEAM_SHOWCASE", -15), ("TEAM_SHOWCASE", -5)):
        _update(state, game_state, clock)
    assert probe.count == 0


def test_hero_rules_wait_for_the_horn():
    state, probe = _state([{"monitor": {"type": "hero", "event": "HERO_KILLED"}, "actions": [sound()]}])
    hero = {"id": 1, "name": "npc_dota_hero_muerta", "alive": True}
    _update(state, "PRE_GAME", -20, hero=hero)
    _update(state, "PRE_GAME", -19, hero={**hero, "alive": False})
    assert probe.count == 0


def test_a_new_match_in_pre_game_resets_timers():
    state, probe = _state([{"monitor": {"type": "once", "time": -10}, "actions": [sound()]}])
    _update(state, "PRE_GAME", -11, matchid="1")
    _update(state, "PRE_GAME", -10, matchid="1")
    _update(state, "PRE_GAME", -11, matchid="2")
    _update(state, "PRE_GAME", -10, matchid="2")
    assert probe.count == 2


def test_events_processor_resets_on_match_change():
    state, _ = _state([])
    chat = {"events": [{"game_time": 5, "event_type": "chat_message", "player_id": 1, "channel_type": 11, "message": "hi"}]}
    _update(state, "HERO_SELECTION", 0, matchid="1", **chat)
    _update(state, "HERO_SELECTION", 0, matchid="1", **chat)
    assert state._bus.published == 1
    _update(state, "HERO_SELECTION", 0, matchid="2", **chat)
    assert state._bus.published == 2


def test_game_ended_is_published_once_on_the_first_post_game_update():
    state, _ = _state([])
    ended = []
    state._bus.subscribe(GAME_ENDED_KEY, ended.append)
    _update(state, "GAME_IN_PROGRESS", 100)
    for clock in (101, 101, 101):
        _update(state, "POST_GAME", clock)
    _update(state, "POST_GAME", 1, matchid="2", provider={"timestamp": 1793779181})
    assert [(e.payload.matchid, e.payload.timestamp) for e in ended] == [("1", None), ("2", 1793779181)]


def test_chat_in_hero_selection_carries_its_own_match_and_no_stale_clock():
    state, _ = _state([])
    chats = []
    state._bus.subscribe("event:chat_message", chats.append)
    _update(state, "GAME_IN_PROGRESS", 100, matchid="1")
    say = {"events": [{"game_time": 5, "event_type": "chat_message", "player_id": 1, "channel_type": 11, "message": "hi"}]}
    _update(state, "HERO_SELECTION", -60, matchid="2", **say)  # the next match: the bus still had match 1's clock
    (chat,) = chats
    assert (chat.match_id, chat.game_time, chat.clock_time) == ("2", None, None)


class _Pairs:
    """Stands in for the compiled rules: records the (prev, curr) clocks of every update the monitors see."""

    def __init__(self):
        self.seen = []

    def evaluate_all(self, prev, curr):
        self.seen.append((prev and prev.map.clock_time, curr.map.clock_time))

    evaluate_before_horn = evaluate_after_game = evaluate_all


def test_monitors_get_the_previous_update_of_the_same_match():
    state, _ = _state([])
    state.set_compiled_rules(pairs := _Pairs())
    _update(state, "HERO_SELECTION", -60)            # not seen by monitors, and never the previous update
    _update(state, "PRE_GAME", -2)
    _update(state, "GAME_IN_PROGRESS", 0)            # the horn: the pre-game update is the previous one
    _update(state, "GAME_IN_PROGRESS", 1)
    _update(state, "POST_GAME", 2)                   # the last in-progress update is the previous one
    _update(state, "POST_GAME", 3)
    _update(state, "GAME_IN_PROGRESS", 4, matchid="2")  # a new match has no previous update
    _update(state, "GAME_IN_PROGRESS", 5, matchid="2")
    assert pairs.seen == [(None, -2), (-2, 0), (0, 1), (1, 2), (2, 3), (None, 4), (4, 5)]


def test_day_starts_at_the_horn():
    # Pre-game reports night; the first in-progress update reports day
    state, probe = _state([{"monitor": {"type": "map", "event": "DAYTIME_STARTED"}, "actions": [sound()]}])
    state.update({"map": {**_map("PRE_GAME", -1), "daytime": False}})
    state.update({"map": _map("GAME_IN_PROGRESS", 0)})
    assert probe.count == 1


_RESULT_RULES = [{"monitor": {"type": "match", "event": e}, "actions": [sound()]} for e in ("MATCH_WON", "MATCH_LOST")]


def _result_update(state, game_state, winner, team, clock=100, matchid="1"):
    player = {"team_name": team} if team else {}
    state.update({"map": {**_map(game_state, clock, matchid), "win_team": winner}, "player": player})


# From real matches: the winner usually shows up with post-game, sometimes on the last in-progress update(s)
@pytest.mark.parametrize("winner_first_in", ["POST_GAME", "GAME_IN_PROGRESS"])
@pytest.mark.parametrize("team, winner, key", [
    ("radiant", "radiant", "match:MATCH_WON"), ("dire", "dire", "match:MATCH_WON"),
    ("radiant", "dire", "match:MATCH_LOST"), ("dire", "radiant", "match:MATCH_LOST"),
])
def test_the_match_result_fires_once(team, winner, key, winner_first_in):
    state, probe = _state(_RESULT_RULES)
    _result_update(state, "GAME_IN_PROGRESS", "none", team)
    _result_update(state, "GAME_IN_PROGRESS", "none", team)
    assert probe.count == 0
    _result_update(state, winner_first_in, winner, team)
    for _ in range(3):
        _result_update(state, "POST_GAME", winner, team)
    assert probe.keys == [key]
    _result_update(state, "GAME_IN_PROGRESS", "none", team, matchid="2")  # the next match
    _result_update(state, "POST_GAME", winner, team, matchid="2")
    assert probe.keys == [key, key]


def test_no_match_result_without_a_team_or_a_previous_update():
    state, probe = _state(_RESULT_RULES)
    _result_update(state, "GAME_IN_PROGRESS", "none", None)  # spectating
    _result_update(state, "POST_GAME", "dire", None)
    _result_update(state, "POST_GAME", "dire", "radiant", matchid="2")  # app started on the end screen
    _result_update(state, "POST_GAME", "dire", "radiant", matchid="2")
    assert probe.count == 0


def test_timers_do_not_run_after_the_game():
    state, probe = _state([{"monitor": {"type": "once", "time": 101}, "actions": [sound()]}])
    _update(state, "GAME_IN_PROGRESS", 100)
    _update(state, "POST_GAME", 101)
    assert probe.count == 0
