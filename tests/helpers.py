"""Shared test helpers: a harmless action for rules, and a probe that records what rules publish."""
from pydantic import TypeAdapter

from src.rules import RulesConfig
from src.rules.config import AnyMonitor
from src.rules.bus import Event, EventBus


def sound(enabled=True):
    """A play_sound action; validate rules that use it with `validate_rules`, the file doesn't exist."""
    return {"type": "play_sound", "clips": [{"file": "media/test.mp3", "probability": 100}], "enabled": enabled}


def event_key_of(monitor: dict) -> str:
    """The event key a rule with this monitor publishes under."""
    return TypeAdapter(AnyMonitor).validate_python(monitor).event_key


def validate_rules(rules):
    """RulesConfig for a list of raw rules, without checking that their sound files exist."""
    return RulesConfig.model_validate({"rules": rules}, context={"allow_missing_sounds": True})


class Probe:
    """Records the key of every event published under the given keys (the rules' event keys), in order."""

    def __init__(self, bus: EventBus, keys):
        self.keys: list[str] = []
        for key in keys:
            bus.subscribe(key, self._record)

    def _record(self, event: Event) -> None:
        self.keys.append(event.key)

    @property
    def count(self) -> int:
        """How many times the rules fired."""
        return len(self.keys)


def feed(compiled, snap) -> None:
    """Run one update the way GameState does: with the update fed before it (None for the first)."""
    compiled.evaluate_all(getattr(compiled, "_fed", None), snap)
    compiled._fed = snap


def new_match(compiled) -> None:
    """Start a new match the way GameState does: the next update has no previous one."""
    compiled._fed = None
