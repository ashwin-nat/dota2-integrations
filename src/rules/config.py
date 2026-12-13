from __future__ import annotations

import json
import logging
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Union
from urllib.parse import urlparse

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from src.media import resolve
from src.rules.ability_monitors import AbilityMonitorConfig
from src.rules.hero_buff_monitor import HeroBuffMonitorConfig
from src.rules.hero_monitor import HeroBoolMonitorConfig, HeroIntMonitorConfig, HeroMonitorConfig
from src.rules.item_monitors import BlinkMonitorConfig, ItemMonitorConfig, MidasMonitorConfig
from src.rules.map_monitor import MapMonitorConfig
from src.rules.monitor_config import MonitorConfig, MonitorType
from src.rules.periodic_monitor import OnceMonitorConfig, PeriodicMonitorConfig

logger = logging.getLogger(__name__)


# --- Action types ---

class ActionType(StrEnum):
    PLAY_SOUND  = "play_sound"
    LIGHT       = "light"
    WEBHOOK     = "webhook"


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


# --- Lighting config ---

class LightingVendor(StrEnum):
    TAPO = "tapo"
    TUYA = "tuya"
    LOG  = "log"


class LightingConfig(BaseModel):
    enabled: bool = False
    vendor: LightingVendor = LightingVendor.TAPO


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


class LightAction(BaseAction):
    type: Literal[ActionType.LIGHT]
    r: int = Field(ge=0, le=255)
    g: int = Field(ge=0, le=255)
    b: int = Field(ge=0, le=255)
    # Higher wins and doubles as the request's identity, so it must be unique
    # across rules. Required on every non-map rule; must be unset on map
    # monitors, which always use the hard-coded baseline (priority 0).
    priority: int | None = Field(ge=1, default=None)


class WebhookEndpoint(BaseModel):
    url: str
    api_key: str | None = None
    auth_type: Literal["bearer", "header", "query"] | None = None
    timeout: float = Field(default=2.0, gt=0)
    cooldown: float = Field(default=0.0, ge=0)

    @field_validator("url")
    @classmethod
    def url_must_be_http(cls, v: str) -> str:
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"url must be a valid HTTP/HTTPS URL, got: {v!r}")
        return v

    @model_validator(mode="after")
    def api_key_requires_auth_type(self) -> WebhookEndpoint:
        if self.api_key is not None and self.auth_type is None:
            raise ValueError("auth_type must be provided when api_key is set")
        return self


class WebhookAction(BaseAction):
    """Calls every endpoint when the rule fires; several webhooks are several endpoints."""
    type: Literal[ActionType.WEBHOOK]
    endpoints: list[WebhookEndpoint] = Field(min_length=1)


AnyAction = Annotated[
    Union[PlaySoundAction, LightAction, WebhookAction],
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


# --- Monitor configs ---
# Each monitor's config model lives next to its monitor class. This is the one
# place that lists them all, so pydantic can pick the right one from `type`.

AnyMonitor = Annotated[
    Union[
        ItemMonitorConfig,
        MidasMonitorConfig,
        BlinkMonitorConfig,
        MapMonitorConfig,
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


def trigger_key(m: MonitorConfig) -> tuple:
    """What sets a rule off: equal for two rules on the same trigger. `sameMonitor` in the editor's app.js agrees."""
    if isinstance(m, PeriodicMonitorConfig):
        return (m.type, m.period, m.offset, m.min_time, m.max_time)
    if isinstance(m, OnceMonitorConfig):
        return (m.type, m.time)
    # Blink is an item with an editor card of its own
    kind = MonitorType.ITEM if m.type is MonitorType.BLINK else m.type
    return (kind, getattr(m, "target", ""), getattr(m, "buff", ""), m.event)


# --- Rule ---

class Rule(BaseModel):
    id: str
    monitor: AnyMonitor
    actions: list[AnyAction]
    # When this rule was last added or changed in the editor (UTC, ISO 8601); None for rules
    # saved before this was recorded. Only for sorting lists, the engine ignores it.
    updated: str | None = None

    # One action per type: several sounds are variants of one play_sound, several
    # webhooks are endpoints of one webhook, so the editor has one card per kind.
    @model_validator(mode="after")
    def one_action_per_type(self) -> Rule:
        seen: set[str] = set()
        for action in self.actions:
            if action.type in seen:
                raise ValueError(f"Rule {self.id!r}: more than one {action.type} action (use variants or endpoints instead)")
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
                        raise ValueError(f"Rule {self.id!r}: sound file not found: {clip.file!r}")
        return self


# --- Top-level config ---

class RulesConfig(BaseModel):
    rules: list[Rule] = Field(default_factory=list)
    sound: SoundConfig = Field(default_factory=SoundConfig)
    lighting: LightingConfig = Field(default_factory=LightingConfig)

    @model_validator(mode="after")
    def validate_unique_ids(self) -> RulesConfig:
        # A rule's id is the key its monitor publishes under, so it must be unique
        seen: set[str] = set()
        for rule in self.rules:
            if rule.id in seen:
                raise ValueError(f"Rule id {rule.id!r} is used by more than one rule")
            seen.add(rule.id)
        return self

    @model_validator(mode="after")
    def validate_light_priorities(self) -> RulesConfig:
        seen: dict[int, str] = {}
        for rule in self.rules:
            for action in rule.actions:
                if not (isinstance(action, LightAction) and action.enabled):
                    continue
                if not rule.monitor.takes_light_priority:
                    if action.priority is not None:
                        raise ValueError(
                            f"Rule {rule.id!r}: priority cannot be set on map monitors (they are the baseline)"
                        )
                    continue
                if action.priority is None:
                    raise ValueError(f"Rule {rule.id!r}: light action requires a priority")
                if action.priority in seen:
                    raise ValueError(
                        f"Rule {rule.id!r}: light priority {action.priority} already used by rule {seen[action.priority]!r}"
                    )
                seen[action.priority] = rule.id
        return self

    def stamp_updated(self, saved: RulesConfig, now: str) -> None:
        """Set `updated` on rules that are new or differ from `saved`; the rest keep their time."""
        before = {rule.id: rule for rule in saved.rules}
        for rule in self.rules:
            old = before.get(rule.id)
            same = old is not None and rule.model_dump(exclude={"updated"}) == old.model_dump(exclude={"updated"})
            rule.updated = old.updated if same else now

    def missing_sounds(self) -> list[tuple[str, str]]:
        """(rule id, file) for every sound file that isn't on disk."""
        return [
            (rule.id, clip.file)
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
