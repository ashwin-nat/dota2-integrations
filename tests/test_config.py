import json

import pytest
from pydantic import ValidationError

from src.rules.config import Rule, RulesConfig, drop_sound, sound_only
from tests.helpers import sound, validate_rules


def _rule(event="COOLDOWN_READY", target="item_bkb"):
    return {
        "monitor": {"type": "item", "target": target, "event": event},
        "actions": [sound()],
    }


def test_two_rules_on_one_trigger_rejected():
    # The trigger's event key is its monitor's bus key: more sounds are variants of one rule
    with pytest.raises(ValidationError, match="item:item_bkb:COOLDOWN_READY"):
        validate_rules([_rule(), _rule()])


def test_distinct_rules_accepted():
    validate_rules([_rule(), _rule(event="ITEM_LOST")])


def test_an_old_file_with_rule_ids_loads_and_is_written_back_without_them(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"rules": [{"id": "bkb_ready", **_rule()}]}))
    config = RulesConfig.load(path, allow_missing_sounds=True)
    assert config.rules[0].monitor.event_key == "item:item_bkb:COOLDOWN_READY"
    assert "id" not in json.loads(path.read_text())["rules"][0]


def test_unknown_monitor_type_rejected():
    rule = {"monitor": {"type": "nope", "event": "E"}, "actions": []}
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
    return {"rules": [{"monitor": {"type": "hero", "event": "HERO_KILLED"}, "actions": list(actions)}]}


def _hook(url="http://localhost/x"):
    """A webhook action, as files from before webhooks were removed still have."""
    return {"type": "webhook", "endpoints": [{"url": url}]}


def test_two_actions_of_one_type_rejected():
    clip = {"type": "play_sound", "clips": [{"file": "x.mp3", "probability": 100}]}
    with pytest.raises(ValidationError, match="more than one play_sound"):
        Rule.model_validate(_with_actions(clip, clip)["rules"][0], context={"allow_missing_sounds": True})


def test_a_webhook_action_is_rejected():
    # Webhooks were removed; startup strips them from an old file before it is loaded
    with pytest.raises(ValidationError, match="'webhook'"):
        validate_rules(_with_actions(_hook())["rules"])


def test_saving_stamps_only_new_and_changed_rules():
    saved = validate_rules([
        {**_rule(), "updated": "2026-01-01T00:00:00+00:00"},
        {**_rule(target="item_blink"), "updated": "2026-01-01T00:00:00+00:00"},
        _rule(target="item_sphere"),
    ])
    config = validate_rules([
        # A stale or copied time from the editor doesn't count
        {**_rule(), "updated": "2020-01-01T00:00:00+00:00"},
        {**_rule(target="item_blink"), "actions": [sound(enabled=False)]},
        _rule(target="item_sphere"),
        {**_rule(target="item_manta"), "updated": "2020-01-01T00:00:00+00:00"},
    ])
    config.stamp_updated(saved, "2026-12-11T00:00:00+00:00")
    assert [r.updated for r in config.rules] == [
        "2026-01-01T00:00:00+00:00",  # unchanged
        "2026-12-11T00:00:00+00:00",  # edited
        None,                         # unchanged, saved before times were recorded
        "2026-12-11T00:00:00+00:00",  # new
    ]


_LIGHT = {"type": "light", "r": 1, "g": 2, "b": 3, "priority": 1}


def test_startup_strips_lights_and_webhooks_once_and_keeps_a_backup(tmp_path):
    from src.main import _strip_removed_actions

    path = tmp_path / "rules.json"
    old = {
        "rules": [
            {"id": "light_only", "monitor": {"type": "hero", "event": "HERO_KILLED"}, "actions": [_LIGHT]},
            {"id": "both", "monitor": {"type": "hero", "event": "HERO_RESPAWNED"}, "actions": [sound(), _LIGHT]},
            {"id": "empty", "monitor": {"type": "midas", "event": "CHARGED"}, "actions": []},
            {"id": "baseline", "monitor": {"type": "map", "event": "DAYTIME_STARTED"},
             "actions": [{"type": "reset_light"}, _hook()]},
            {"id": "hooked", "monitor": {"type": "map", "event": "NIGHTTIME_STARTED"}, "actions": [_hook(), sound()]},
        ],
        "sound": {"volume": 50},
        "lighting": {"enabled": True, "vendor": "tapo"},
    }
    path.write_text(json.dumps(old))
    original = path.read_bytes()

    _strip_removed_actions(path)
    saved = json.loads(path.read_text())
    assert "lighting" not in saved and [r["id"] for r in saved["rules"]] == ["both", "empty", "hooked"]
    (backup,) = tmp_path.glob("rules.backup-*.json")
    assert backup.read_bytes() == original
    config = RulesConfig.load(path, allow_missing_sounds=True)
    assert [[a.type for a in r.actions] for r in config.rules] == [["play_sound"], [], ["play_sound"]]

    # The next start finds nothing to strip
    _strip_removed_actions(path)
    assert len(list(tmp_path.glob("rules.backup-*.json"))) == 1


def _clips(*pairs):
    return {"type": "play_sound", "clips": [{"file": f, "probability": p, "volume": 100} for f, p in pairs]}


_DEATH = {"type": "hero", "event": "HERO_KILLED"}


def _merge(tmp_path, rules):
    from src.main import _merge_duplicate_triggers

    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"rules": rules, "sound": {"volume": 0}}))
    original = path.read_bytes()
    _merge_duplicate_triggers(path)
    return path, original


def test_startup_merges_rules_on_one_trigger_and_keeps_a_backup(tmp_path):
    rules = [
        {"id": "mine", "monitor": _DEATH, "actions": [_clips(("a.mp3", 34), ("b.mp3", 33), ("c.mp3", 33))]},
        {"id": "night", "monitor": {"type": "map", "event": "NIGHTTIME_STARTED"}, "actions": [_clips(("n.mp3", 100))]},
        {"id": "friend", "monitor": _DEATH, "actions": [_clips(("a.mp3", 100))]},
        {"id": "friend2", "monitor": _DEATH, "actions": [_clips(("a.mp3", 34), ("c.mp3", 33), ("d.mp3", 33))]},
    ]
    path, original = _merge(tmp_path, rules)

    saved = json.loads(path.read_text())
    assert [r["id"] for r in saved["rules"]] == ["mine", "night"]
    death = saved["rules"][0]
    assert [c["file"] for c in death["actions"][0]["clips"]] == ["a.mp3", "b.mp3", "c.mp3", "d.mp3"]
    assert sum(c["probability"] for c in death["actions"][0]["clips"]) == 100
    assert death["updated"] and "updated" not in saved["rules"][1]
    assert saved["sound"] == {"volume": 0}
    (backup,) = tmp_path.glob("rules.backup-*.json")
    assert backup.read_bytes() == original

    # The next start finds nothing to merge
    from src.main import _merge_duplicate_triggers
    _merge_duplicate_triggers(path)
    assert len(list(tmp_path.glob("rules.backup-*.json"))) == 1


def test_a_rule_with_no_sound_takes_the_sound_of_the_one_merged_into_it(tmp_path):
    ult = {"type": "ability", "target": "axe_culling_blade", "event": "COOLDOWN_STARTED"}
    rules = [
        {"id": "mine", "monitor": ult, "actions": []},
        {"id": "friend", "monitor": ult, "actions": [_clips(("dunk.mp3", 100))]},
    ]
    path, _ = _merge(tmp_path, rules)
    (rule,) = json.loads(path.read_text())["rules"]
    assert rule["id"] == "mine" and rule["actions"] == [_clips(("dunk.mp3", 100))]


def test_merging_skips_disabled_actions_and_replaces_a_disabled_one(tmp_path):
    off = {**_clips(("old.mp3", 100)), "enabled": False}
    rules = [
        {"id": "mine", "monitor": _DEATH, "actions": [off]},
        {"id": "friend", "monitor": _DEATH, "actions": [{**_clips(("skip.mp3", 100)), "enabled": False}]},
        {"id": "friend2", "monitor": _DEATH, "actions": [_clips(("new.mp3", 100))]},
    ]
    path, _ = _merge(tmp_path, rules)
    (rule,) = json.loads(path.read_text())["rules"]
    assert rule["actions"] == [_clips(("new.mp3", 100))]


def test_both_startup_cleanups_in_the_same_second_keep_their_own_backup(tmp_path):
    # A file from before lights were removed that also has two rules on one trigger: the
    # lights backup must still hold the original file, not the one the merge read
    from src.main import _merge_duplicate_triggers, _strip_removed_actions

    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"rules": [
        {"id": "a", "monitor": _DEATH, "actions": [_clips(("a.mp3", 100)), _LIGHT]},
        {"id": "b", "monitor": _DEATH, "actions": [_clips(("b.mp3", 100))]},
    ]}))
    original = path.read_bytes()
    _strip_removed_actions(path)
    stripped = path.read_bytes()
    _merge_duplicate_triggers(path)

    backups = {}
    for backup in tmp_path.glob("rules.backup-*.json"):
        kind = "merge" if ".backup-merge-" in backup.name else "strip"
        backups[kind] = backup.read_bytes()
    assert backups == {"strip": original, "merge": stripped}


def test_two_reminders_on_different_schedules_are_not_merged(tmp_path):
    rules = [
        {"id": "a", "monitor": {"type": "periodic", "period": 60}, "actions": [_clips(("a.mp3", 100))]},
        {"id": "b", "monitor": {"type": "periodic", "period": 60, "offset": -15}, "actions": [_clips(("b.mp3", 100))]},
        {"id": "bad", "monitor": {"type": "nope"}, "actions": []},
    ]
    path, original = _merge(tmp_path, rules)
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("rules.backup-*.json"))


def test_added_clips_share_the_odds_like_the_editor():
    from src.main import _add_clip

    clips = [{"file": "a", "probability": 100}]
    _add_clip(clips, {"file": "b", "probability": 7})
    assert [c["probability"] for c in clips] == [50, 50]
    _add_clip(clips, {"file": "c", "probability": 100})
    assert [c["probability"] for c in clips] == [34, 33, 33]


def test_sound_only_drops_webhooks_lights_and_rules_left_empty():
    rules = [
        {"monitor": {}, "actions": [sound(), _hook(), _LIGHT]},
        {"monitor": {}, "actions": [_LIGHT]},
        {"monitor": {}, "actions": [_hook()]},
    ]
    assert sound_only(rules) == [{"monitor": {}, "actions": [sound()]}]
