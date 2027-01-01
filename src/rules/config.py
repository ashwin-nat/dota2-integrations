from __future__ import annotations

import json
import logging
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, ValidationInfo, field_validator, model_validator

from src.media import resolve
from src.rules.ability_monitors import AbilityMonitorConfig
from src.rules.hero_buff_monitor import HeroBuffMonitorConfig
from src.rules.hero_monitor import HeroBoolMonitorConfig, HeroIntMonitorConfig, HeroMonitorConfig
from src.rules.item_monitors import BlinkMonitorConfig, ItemMonitorConfig, MidasMonitorConfig
from src.rules.map_monitor import MapMonitorConfig
from src.rules.match_monitor import MatchMonitorConfig
from src.rules.periodic_monitor import OnceMonitorConfig, PeriodicMonitorConfig

logger = logging.getLogger(__name__)


# --- Action types ---

class ActionType(StrEnum):
    PLAY_SOUND  = "play_sound"


# --- Sound config ---

class SoundConfig(BaseModel):
    volume: int = Field(ge=0, le=100, default=100)
    # Soundboard chattiness (see DropFilter): max drop probability, and the gap in seconds
    # above which a sound is never dropped. Out-of-range values are clamped.
    drop_ratio: float = 0.0
    min_interval: float = 0.0

    @field_validator("drop_ratio")
    @classmethod
    def _clamp_ratio(cls, v: float) -> float:
        return min(1.0, max(0.0, v))

    @field_validator("min_interval")
    @classmethod
    def _clamp_interval(cls, v: float) -> float:
        return max(0.0, v)


# --- Actions ---

class BaseAction(BaseModel):
    type: ActionType
    enabled: bool = True


class SoundClip(BaseModel):
    file: str
    probability: int = Field(ge=0, le=100)
    volume: int = Field(ge=0, le=100, default=100)


class PlaySoundAction(BaseAction):
    """Plays one clip picked by weight; a single clip at probability 100 is a plain sound."""
    type: Literal[ActionType.PLAY_SOUND]
    clips: list[SoundClip] = Field(min_length=1)

    @model_validator(mode="after")
    def probabilities_must_sum_to_100(self) -> PlaySoundAction:
        total = sum(c.probability for c in self.clips)
        if total != 100:
            raise ValueError(f"clip probabilities must sum to 100, got {total}")
        return self


# Sound is the only action now (webhooks and lights were removed); kept a union picked by `type`
# so another action is one more member here, and an unknown type gets a clear error.
AnyAction = Annotated[
    Union[PlaySoundAction],
    Field(discriminator="type"),
]


def drop_sound(action: dict, file: str) -> bool:
    """Remove `file` from a raw play_sound action; the first remaining clip takes its odds.

    Returns False if no clips remain, so the caller can remove the action.
    """
    kept = [c for c in action["clips"] if c.get("file") != file]
    if not kept:
        return False
    kept[0]["probability"] += sum(c["probability"] for c in action["clips"] if c.get("file") == file)
    action["clips"] = kept
    return True


def sound_refs(action: dict) -> list[str]:
    """Sound files a raw (rules.json) action plays; empty for non-sound actions."""
    if action.get("type") != ActionType.PLAY_SOUND:
        return []
    return [c["file"] for c in action.get("clips", []) if c.get("file")]


def sound_only(rules: list) -> list:
    """Raw rules with only their sound actions, dropping rules left with none.

    For rules that come from other people: files from older versions can still have light or
    webhook actions (a webhook could carry an API key).
    """
    out = []
    for r in rules:
        actions = [a for a in r.get("actions", []) if a.get("type") == ActionType.PLAY_SOUND]
        if actions:
            out.append({**r, "actions": actions})
    return out


# --- Monitor configs ---
# Each monitor's config model lives next to its monitor class. This is the one
# place that lists them all, so pydantic can pick the right one from `type`.

AnyMonitor = Annotated[
    Union[
        ItemMonitorConfig,
        MidasMonitorConfig,
        BlinkMonitorConfig,
        MapMonitorConfig,
        MatchMonitorConfig,
        HeroMonitorConfig,
        HeroBoolMonitorConfig,
        HeroIntMonitorConfig,
        HeroBuffMonitorConfig,
        AbilityMonitorConfig,
        PeriodicMonitorConfig,
        OnceMonitorConfig,
    ],
    Field(discriminator="type"),
]

_monitor_reader: TypeAdapter = TypeAdapter(AnyMonitor)


def event_key_of(monitor) -> str | None:
    """The event key of a raw (rules.json) monitor, or None if it isn't a valid one."""
    try:
        return _monitor_reader.validate_python(monitor).event_key
    except ValidationError:
        return None


def with_legacy_ids(rules: list) -> list:
    """Raw rules with an `id` (their event key) added, for rules that go to other people.

    Versions before rules were keyed by trigger need an id on every rule. Delete once
    every friend has upgraded.
    """
    return [{**r, "id": event_key_of(r.get("monitor")) or "?"} for r in rules]


# --- Rule ---

class Rule(BaseModel):
    """A trigger (its monitor) and what happens when it fires. One rule per trigger: the
    monitor's event key identifies the rule. Old files still have an `id`, which is ignored."""
    monitor: AnyMonitor
    actions: list[AnyAction]
    # When this rule was last added or changed in the editor (UTC, ISO 8601); None for rules
    # saved before this was recorded. Only for sorting lists, the engine ignores it.
    updated: str | None = None

    # One action per type: several sounds are variants (clips) of one play_sound, so the
    # editor has one card per kind.
    @model_validator(mode="after")
    def one_action_per_type(self) -> Rule:
        seen: set[str] = set()
        for action in self.actions:
            if action.type in seen:
                raise ValueError(f"Rule on {self.monitor.event_key}: more than one {action.type} action (use variants or endpoints instead)")
            seen.add(action.type)
        return self

    # Checked here rather than on the action so the error can name the rule. Loading with
    # context {"allow_missing_sounds": True} skips it: the app still starts when a synced
    # folder is late or a friend's file is gone, and SoundExecutor skips what isn't there.
    @model_validator(mode="after")
    def sound_files_must_exist(self, info: ValidationInfo) -> Rule:
        if info.context and info.context.get("allow_missing_sounds"):
            return self
        for action in self.actions:
            if isinstance(action, PlaySoundAction):
                for clip in action.clips:
                    if not resolve(clip.file).is_file():
                        raise ValueError(f"Rule on {self.monitor.event_key}: sound file not found: {clip.file!r}")
        return self


# --- Top-level config ---

class RulesConfig(BaseModel):
    rules: list[Rule] = Field(default_factory=list)
    sound: SoundConfig = Field(default_factory=SoundConfig)

    @model_validator(mode="after")
    def one_rule_per_trigger(self) -> RulesConfig:
        # A trigger's event key is the bus key its monitor publishes under, so only one rule may
        # have it: several sounds for one trigger are variants (clips) of its rule
        seen: set[str] = set()
        for rule in self.rules:
            key = rule.monitor.event_key
            if key in seen:
                raise ValueError(f"More than one rule on the trigger {key} (add the sounds to one rule as variants)")
            seen.add(key)
        return self

    def stamp_updated(self, saved: RulesConfig, now: str) -> None:
        """Set `updated` on rules that are new or differ from `saved`; the rest keep their time."""
        before = {rule.monitor.event_key: rule for rule in saved.rules}
        for rule in self.rules:
            old = before.get(rule.monitor.event_key)
            same = old is not None and rule.model_dump(exclude={"updated"}) == old.model_dump(exclude={"updated"})
            rule.updated = old.updated if same else now

    def missing_sounds(self) -> list[tuple[str, str]]:
        """(trigger, file) for every sound file that isn't on disk."""
        return [
            (rule.monitor.event_key, clip.file)
            for rule in self.rules for action in rule.actions if isinstance(action, PlaySoundAction)
            for clip in action.clips if not resolve(clip.file).is_file()
        ]

    @classmethod
    def load(cls, path: Path, allow_missing_sounds: bool = False) -> RulesConfig:
        """Load and parse rules.json, writing back any missing keys with their defaults.

        With allow_missing_sounds, a sound file that isn't there is logged instead of failing
        (for the running app; the editor's save still refuses it).
        """
        if not path.exists():
            config = cls()
            path.write_text(config.model_dump_json(indent=4))
            return config
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        config = cls.model_validate(data, context={"allow_missing_sounds": allow_missing_sounds})
        if allow_missing_sounds and (missing := config.missing_sounds()):
            shown = ", ".join(f"{file} ({rule})" for rule, file in missing[:10])
            more = f" and {len(missing) - 10} more" if len(missing) > 10 else ""
            logger.warning(f"{len(missing)} sound file(s) not found; those sounds won't play until they're back: {shown}{more}")
        dumped = config.model_dump()
        if dumped != data:
            path.write_text(json.dumps(dumped, indent=4))
        return config
