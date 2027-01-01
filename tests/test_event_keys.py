"""A rule's event key names its trigger: equal exactly when the editor calls two triggers the same."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from src.rules.config import AnyMonitor
from src.rules.monitor_config import MonitorType


def _cast(target):
    return {"type": "ability", "target": target, "event": "COOLDOWN_STARTED"}


# At least one trigger of every monitor type, with near misses that must get different keys
# (from feature/sound-packs, tests/test_sound_packs.py)
TRIGGERS = [
    _cast("x"), _cast("y"),
    {"type": "item", "target": "item_blink", "event": "COOLDOWN_READY"}, {"type": "blink", "event": "COOLDOWN_READY"},
    {"type": "blink", "event": "COOLDOWN_STARTED"}, {"type": "item", "target": "item_bkb", "event": "COOLDOWN_READY"},
    {"type": "midas", "event": "CHARGED"}, {"type": "midas", "event": "OVERCHARGED"},
    {"type": "map", "event": "DAYTIME_STARTED"}, {"type": "map", "event": "PAUSED"},
    {"type": "match", "event": "MATCH_WON"}, {"type": "match", "event": "MATCH_LOST"},
    {"type": "hero", "event": "HERO_KILLED"}, {"type": "hero", "event": "HERO_RESPAWNED"},
    {"type": "hero_bool", "field": "stunned"}, {"type": "hero_bool", "field": "stunned", "value": False},
    {"type": "hero_bool", "field": "aghanims_shard"},
    {"type": "hero_int", "field": "buyback_cooldown"}, {"type": "hero_int", "field": "health"},
    {"type": "hero_buff", "buff": "a"}, {"type": "hero_buff", "buff": "a", "event": "STACK_LOST"}, {"type": "hero_buff", "buff": "b"},
    {"type": "periodic", "period": 60}, {"type": "periodic", "period": 60, "offset": 0}, {"type": "periodic", "period": 60, "offset": 5},
    {"type": "periodic", "period": 60, "min_time": 0}, {"type": "periodic", "period": 60, "max_time": 600},
    {"type": "once", "time": 60}, {"type": "once", "time": -10},
]


def _monitors():
    # One at a time: a config of rules would reject the triggers here that are the same
    reader = TypeAdapter(AnyMonitor)
    return [reader.validate_python(m) for m in TRIGGERS]


def test_every_monitor_type_is_covered():
    assert {m.type for m in _monitors()} == set(MonitorType)


def test_keys_name_the_trigger():
    keys = [m.event_key for m in _monitors()]
    assert keys[:4] == ["ability:x:COOLDOWN_STARTED", "ability:y:COOLDOWN_STARTED",
                        "item:item_blink:COOLDOWN_READY", "item:item_blink:COOLDOWN_READY"]
    assert "hero_bool:STUNNED_FALSE" in keys
    assert "periodic:60:0:-:600" in keys
    assert "once:-10" in keys


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the editor's code")
def test_the_editor_names_each_trigger_like_the_backend():
    # Both as written in TRIGGERS (defaults left out, as the editor builds some) and as saved
    monitors = [*TRIGGERS, *(m.model_dump(mode="json") for m in _monitors())]
    expected = [m.event_key for m in _monitors()] * 2
    source = Path(__file__).parents[1].joinpath("src/config_ui/static/app.js").read_text(encoding="utf-8")
    parts = [re.search(pattern, source, re.M | re.S).group() for pattern in (
        r"^const isBlink = .*?;$", r"^const monitorTarget = .*?;$", r"^function triggerKey\(.*?^}$")]
    script = "\n".join([*parts, f"console.log(JSON.stringify({json.dumps(monitors)}.map(triggerKey)))"])
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == expected


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the editor's code")
def test_the_editor_hides_friends_rules_it_does_not_know():
    known = [
        {"type": "item", "target": "item_bkb", "event": "ITEM_LOST"}, {"type": "blink", "event": "COOLDOWN_READY"},
        {"type": "midas", "event": "OVERCHARGED"}, _cast("x"),
        {"type": "map", "event": "PAUSED"}, {"type": "hero", "event": "HERO_KILLED"},
        {"type": "match", "event": "MATCH_WON"}, {"type": "match", "event": "MATCH_LOST"},
        {"type": "hero_bool", "field": "aghanims_shard", "value": True, "event": "AGHANIMS_SHARD_TRUE"},
        {"type": "hero_int", "field": "buyback_cooldown", "event": "BUYBACK_COOLDOWN_RISES"},
        {"type": "hero_buff", "buff": "a", "event": "STACK_GAINED"},
        {"type": "periodic", "period": 60}, {"type": "once", "time": 60},
    ]
    unknown = [
        {"type": "from_the_future"}, {"type": "hero", "event": "HERO_TELEPORTED"},
        {"type": "ability", "target": "x", "event": "COOLDOWN_READY"}, {"type": "item", "target": "x", "event": "X"},
    ]
    assert {m["type"] for m in known} == set(MonitorType)
    source = Path(__file__).parents[1].joinpath("src/config_ui/static/app.js").read_text(encoding="utf-8")
    parts = [re.search(pattern, source, re.M | re.S).group() for pattern in (
        r"^const ITEM_EVENTS = .*?^\];$", r"^const ABILITY_EVENTS = .*?^\];$", r"^const GAME_EVENTS = .*?^\];$",
        r"^const isReminder = .*?;$", r"^function isKnown\(.*?^}$")]
    script = "\n".join(["const itemImg = () => '';", *parts,
                        f"console.log(JSON.stringify({json.dumps(known + unknown)}.map(isKnown)))"])
    out = subprocess.run(["node", "-e", script], capture_output=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == [True] * len(known) + [False] * len(unknown)
