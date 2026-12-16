"""Shared test helpers: a harmless action for rules, and a probe that records what rules publish."""
from src.rules import RulesConfig
from src.rules.bus import Event, EventBus


def sound(enabled=True):
    """A play_sound action; validate rules that use it with `validate_rules`, the file doesn't exist."""
    return {"type": "play_sound", "clips": [{"file": "media/test.mp3", "probability": 100}], "enabled": enabled}


def validate_rules(rules):
    """RulesConfig for a list of raw rules, without checking that their sound files exist."""
    return RulesConfig.model_validate({"rules": rules}, context={"allow_missing_sounds": True})


class Probe:
    """Records the key of every event published under the given keys (rule ids), in order.

    Initial (first-look) events are recorded too: this is about what monitors publish,
    not about which actions run.
    """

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
