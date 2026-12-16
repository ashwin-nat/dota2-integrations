import json

import pytest
from pydantic import ValidationError

from src.rules.config import Rule, RulesConfig, drop_sound, sound_only
from tests.helpers import sound


def _rule(rule_id, event="COOLDOWN_READY", target="item_bkb"):
    return {
        "id": rule_id,
        "monitor": {"type": "item", "target": target, "event": event},
        "actions": [_hook()],
    }


def test_duplicate_rule_id_rejected():
    with pytest.raises(ValidationError, match="'a'"):
        RulesConfig.model_validate({"rules": [_rule("a"), _rule("a", target="item_blink")]})


def test_same_trigger_in_two_rules_is_accepted():
    # Each rule gets its own monitor and bus key, so this is fine
    RulesConfig.model_validate({"rules": [_rule("a"), _rule("b")]})


def test_distinct_rules_accepted():
    RulesConfig.model_validate({"rules": [_rule("a"), _rule("b", event="ITEM_LOST")]})


def test_unknown_monitor_type_rejected():
    rule = {"id": "x", "monitor": {"type": "nope", "event": "E"}, "actions": []}
    with pytest.raises(ValidationError, match="monitor"):
        RulesConfig.model_validate({"rules": [rule]})


def test_drop_sound_gives_its_odds_to_the_first_remaining_clip():
    action = {"type": "play_sound", "clips": [
        {"file": "a.mp3", "probability": 50}, {"file": "b.mp3", "probability": 30}, {"file": "c.mp3", "probability": 20},
    ]}
    assert drop_sound(action, "a.mp3") is True
    assert action["clips"] == [{"file": "b.mp3", "probability": 80}, {"file": "c.mp3", "probability": 20}]


def test_drop_sound_reports_when_no_clips_remain():
    action = {"type": "play_sound", "clips": [{"file": "a.mp3", "probability": 100}]}
    assert drop_sound(action, "a.mp3") is False


def _with_actions(*actions):
    return {"rules": [{"id": "r", "monitor": {"type": "hero", "event": "HERO_KILLED"}, "actions": list(actions)}]}


def _hook(url="http://localhost/x"):
    return {"type": "webhook", "endpoints": [{"url": url}]}


def test_two_actions_of_one_type_rejected():
    clip = {"type": "play_sound", "clips": [{"file": "x.mp3", "probability": 100}]}
    with pytest.raises(ValidationError, match="more than one play_sound"):
        Rule.model_validate(_with_actions(clip, clip)["rules"][0])
    with pytest.raises(ValidationError, match="more than one webhook"):
        Rule.model_validate(_with_actions(_hook(), _hook("http://localhost/y"))["rules"][0])


def test_one_action_of_each_type_accepted():
    RulesConfig.model_validate(_with_actions(sound(), _hook()), context={"allow_missing_sounds": True})


def test_webhook_several_endpoints_validated_each():
    ok = {"url": "http://localhost/a"}
    RulesConfig.model_validate(_with_actions({"type": "webhook", "endpoints": [ok, {"url": "http://localhost/b"}]}))
    with pytest.raises(ValidationError, match="auth_type"):
        RulesConfig.model_validate(_with_actions({"type": "webhook", "endpoints": [ok, {"url": "http://h/b", "api_key": "k"}]}))
    with pytest.raises(ValidationError):
        RulesConfig.model_validate(_with_actions({"type": "webhook", "endpoints": []}))


def test_saving_stamps_only_new_and_changed_rules():
    saved = RulesConfig.model_validate({"rules": [
        {**_rule("same"), "updated": "2026-01-01T00:00:00+00:00"},
        {**_rule("edited"), "updated": "2026-01-01T00:00:00+00:00"},
        _rule("untimed"),
    ]})
    config = RulesConfig.model_validate({"rules": [
        # A stale or copied time from the editor doesn't count
        {**_rule("same"), "updated": "2020-01-01T00:00:00+00:00"},
        _rule("edited", event="COOLDOWN_STARTED"),
        _rule("untimed"),
        {**_rule("Friend/new"), "updated": "2020-01-01T00:00:00+00:00"},
    ]})
    config.stamp_updated(saved, "2026-12-11T00:00:00+00:00")
    assert {r.id: r.updated for r in config.rules} == {
        "same": "2026-01-01T00:00:00+00:00",
        "edited": "2026-12-11T00:00:00+00:00",
        "untimed": None,
        "Friend/new": "2026-12-11T00:00:00+00:00",
    }


_LIGHT = {"type": "light", "r": 1, "g": 2, "b": 3, "priority": 1}


def test_load_removes_lights_once_and_keeps_a_backup(tmp_path):
    path = tmp_path / "rules.json"
    old = {
        "rules": [
            {"id": "light_only", "monitor": {"type": "hero", "event": "HERO_KILLED"}, "actions": [_LIGHT]},
            {"id": "both", "monitor": {"type": "hero", "event": "HERO_RESPAWNED"}, "actions": [sound(), _LIGHT]},
            {"id": "empty", "monitor": {"type": "midas", "event": "CHARGED"}, "actions": []},
            {"id": "baseline", "monitor": {"type": "map", "event": "DAYTIME_STARTED"},
             "actions": [{"type": "reset_light"}, _hook()]},
        ],
        "sound": {"volume": 50},
        "lighting": {"enabled": True, "vendor": "tapo"},
    }
    path.write_text(json.dumps(old))
    original = path.read_bytes()

    config = RulesConfig.load(path, allow_missing_sounds=True)
    assert [r.id for r in config.rules] == ["both", "empty", "baseline"]
    assert [[a.type for a in r.actions] for r in config.rules] == [["play_sound"], [], ["webhook"]]
    saved = json.loads(path.read_text())
    assert "lighting" not in saved and [r["id"] for r in saved["rules"]] == ["both", "empty", "baseline"]
    (backup,) = tmp_path.glob("rules.backup-*.json")
    assert backup.read_bytes() == original

    # The second load finds nothing to remove
    RulesConfig.load(path, allow_missing_sounds=True)
    assert len(list(tmp_path.glob("rules.backup-*.json"))) == 1


def test_sound_only_drops_webhooks_lights_and_rules_left_empty():
    rules = [
        {"id": "a", "monitor": {}, "actions": [sound(), _hook(), _LIGHT]},
        {"id": "b", "monitor": {}, "actions": [_LIGHT]},
        {"id": "c", "monitor": {}, "actions": [_hook()]},
    ]
    assert sound_only(rules) == [{"id": "a", "monitor": {}, "actions": [sound()]}]
