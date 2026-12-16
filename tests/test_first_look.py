"""Nothing fires without two updates to compare: a state already true on the first look is never announced."""
from src.rules import compile_rules
from src.rules.actions import SoundExecutor
from src.rules.bus import EventBus
from src.rules.config import ActionType
from tests.helpers import sound, validate_rules
from tests.test_game_state import _state, _update

_BLINK_RULE = {"monitor": {"type": "blink", "event": "ITEM_ACQUIRED"}, "actions": [sound()]}


def _capture(state, key="item:item_blink:ITEM_ACQUIRED"):
    """Collect every event published under the event key (the Blink rule's by default) on the state's bus."""
    events = []
    state._bus.subscribe(key, events.append)
    return events


def _blink(present):
    blink = {"name": "item_blink", "purchaser": 0, "item_level": 1, "can_cast": True,
             "cooldown": 0, "max_cooldown": 0, "passive": False}
    return {"slot0": blink if present else {"name": "empty"}}


def test_nothing_is_published_on_the_first_look_only_on_a_later_change():
    state, _ = _state([_BLINK_RULE])
    events = _capture(state)
    _update(state, "GAME_IN_PROGRESS", 10, items=_blink(True))   # first look: already held
    _update(state, "GAME_IN_PROGRESS", 11, items=_blink(True))
    assert events == []
    _update(state, "GAME_IN_PROGRESS", 12, items=_blink(False))  # sold, then bought again: a real change
    _update(state, "GAME_IN_PROGRESS", 13, items=_blink(True))
    assert len(events) == 1


def test_a_new_match_starts_without_a_previous_update():
    state, _ = _state([_BLINK_RULE])
    events = _capture(state)
    _update(state, "GAME_IN_PROGRESS", 10, matchid="1", items=_blink(False))
    _update(state, "GAME_IN_PROGRESS", 10, matchid="2", items=_blink(True))   # not compared with match 1
    assert events == []


def test_a_block_missing_from_one_update_loses_the_comparison_across_it():
    state, _ = _state([_BLINK_RULE])
    events = _capture(state)
    _update(state, "GAME_IN_PROGRESS", 10, items=_blink(False))
    _update(state, "GAME_IN_PROGRESS", 11)                        # no items block
    _update(state, "GAME_IN_PROGRESS", 12, items=_blink(True))   # compared with 11, which has no items
    assert events == []


def test_an_item_held_before_the_horn_is_not_acquired_at_the_horn():
    # The pre-game update is the previous one at the horn (the once rule at 0:00 fires), but it
    # carries only the map, so the item has nothing to compare with
    state, probe = _state([_BLINK_RULE, {"monitor": {"type": "once", "time": 0}, "actions": [sound()]}])
    _update(state, "PRE_GAME", -1, items=_blink(True))
    _update(state, "GAME_IN_PROGRESS", 0, items=_blink(True))
    assert probe.keys == ["once:0"]


def test_a_rules_reload_mid_game_announces_nothing_already_true():
    state, _ = _state([])
    _update(state, "GAME_IN_PROGRESS", 10, items=_blink(True))
    # Reload with a rule on the bus the app already uses, as main.reload_rules does
    executors = {ActionType.PLAY_SOUND: SoundExecutor(sound=None, bus=EventBus())}
    state.set_compiled_rules(compile_rules(validate_rules([_BLINK_RULE]).rules, state._bus, executors))
    events = _capture(state)
    _update(state, "GAME_IN_PROGRESS", 11, items=_blink(True))   # held before the reload too: nothing
    assert events == []
    _update(state, "GAME_IN_PROGRESS", 12, items=_blink(False))
    _update(state, "GAME_IN_PROGRESS", 13, items=_blink(True))   # the next real change fires
    assert len(events) == 1


def test_day_already_true_on_the_first_look_publishes_nothing():
    state, _ = _state([{"monitor": {"type": "map", "event": "DAYTIME_STARTED"}, "actions": [sound()]}])
    events = _capture(state, "map:DAYTIME_STARTED")
    _update(state, "GAME_IN_PROGRESS", 10)   # day already: nothing to compare with
    state.update({"map": {**state.raw["map"], "daytime": False}})
    state.update({"map": {**state.raw["map"], "daytime": True}})
    assert len(events) == 1
