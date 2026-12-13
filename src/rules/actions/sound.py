from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import Any

from src.media import resolve
from src.rules.actions.base import ActionBinding, ActionExecutor, describe
from src.rules.actions.drop_filter import DropFilter
from src.rules.bus import Event, EventBus, EventPayload, EventType
from src.rules.config import ActionType, PlaySoundAction, SoundClip
from src.sound import SoundManager

logger = logging.getLogger(__name__)

CLIP_PLAYED_KEY = "stats:clip_played"  # the bus key every played clip is published under


@dataclass(frozen=True)
class ClipPlayed(EventPayload):
    file: str  # as in the rule, "media/<name>"
    rule_id: str


class SoundExecutor(ActionExecutor[PlaySoundAction]):
    action_type = ActionType.PLAY_SOUND

    BURST_LIMIT = 3  # this many sounds from one game update are treated as a burst and dropped

    def __init__(self, sound: SoundManager, bus: EventBus, dump_filter: bool = False) -> None:
        super().__init__()
        self._sound = sound
        self._bus = bus  # each clip played is published on it, for the stats
        self._dump_filter_enabled = dump_filter
        self._queue: asyncio.Queue[tuple[ActionBinding[PlaySoundAction], Event]] = asyncio.Queue()
        self._filter_settings = (0.0, 0.0)
        self._filter = DropFilter(*self._filter_settings)
        self._muted: frozenset[tuple[str, str]] = frozenset()

    def set_muted(self, sounds: frozenset[tuple[str, str]]) -> None:
        """(rule id, sound file) pairs not to play: the ones in sound packs that are switched off."""
        self._muted = sounds

    def _audible(self, binding: ActionBinding[PlaySoundAction]) -> list[SoundClip]:
        return [c for c in binding.action.clips if (binding.rule_id, c.file) not in self._muted]

    def configure_filter(self, drop_ratio: float, min_interval: float) -> None:
        """Set the soundboard chattiness. Learned state restarts only when the numbers change."""
        if (drop_ratio, min_interval) != self._filter_settings:
            self._filter_settings = (drop_ratio, min_interval)
            self._filter = DropFilter(drop_ratio, min_interval)

    def on_event(self, event: Event) -> None:
        """Queue every sound bound to the event's key on STARTED; ENDED is ignored."""
        if event.type is not EventType.STARTED or event.initial:
            return  # an initial event is a state already true on first look, not something that just happened
        for binding in self._bindings.get(event.key, []):
            if self._muted and not self._audible(binding):
                # Before the queue, so silent sounds don't count as a burst or as chattiness
                logger.info(f"{describe(binding, event)} -> {binding.action.type} skipped (muted by a sound pack)")
                continue
            self._queue.put_nowait((binding, event))

    def workers(self) -> dict[str, Coroutine[Any, Any, None]]:
        """The queue-draining coroutine that plays the sounds."""
        tasks = {"action_sound": self._drain()}
        if self._dump_filter_enabled:
            tasks["drop_filter_dump"] = self._dump_filter()
        return tasks

    DUMP_INTERVAL = 5  # seconds between drop filter state dumps

    async def _dump_filter(self) -> None:
        """Log the drop filter's state every DUMP_INTERVAL seconds while it is active."""
        while True:
            await asyncio.sleep(self.DUMP_INTERVAL)
            if self._filter_settings[0] > 0 and self._filter_settings[1] > 0:
                logger.info(f"Drop filter: {self._filter.dump()}")

    async def _drain(self) -> None:
        """Sounds queued together, BURST_LIMIT or more, are dropped.

        That many at once is the state already true when a monitor first looks (starting items,
        day/night, ...), e.g. at match start or after a rules reload, and playing them overlaps
        into noise. Updates are processed synchronously, so a burst is all in the queue together.
        """
        while True:
            batch = [await self._queue.get()]
            while not self._queue.empty():
                batch.append(self._queue.get_nowait())
            if len(batch) >= self.BURST_LIMIT:
                logger.warning(
                    f"Dropped {len(batch)} sounds fired at once: " + ", ".join(b.rule_id for b, _ in batch)
                )
                continue
            for binding, event in batch:
                if not self._filter.should_allow(binding.rule_id):
                    logger.info(f"{describe(binding, event)} -> {binding.action.type} dropped (chattiness)")
                    continue
                logger.info(f"{describe(binding, event)} -> {binding.action.type}")
                try:
                    if file := await self._play(binding):
                        self._bus.emit(CLIP_PLAYED_KEY, ClipPlayed(file, binding.rule_id))
                except Exception:
                    # A bad file or audio device error must not kill the worker for the rest of the session
                    logger.exception(f"Sound failed for rule {binding.rule_id!r}")

    async def _play(self, binding: ActionBinding[PlaySoundAction]) -> str | None:
        """Play one of the rule's clips that isn't muted, picked by weight. Returns its file, or None if it was skipped."""
        clips = self._audible(binding)
        if not clips:
            return None  # its pack was switched off while it was queued
        weights = [c.probability for c in clips]
        # With only never-picked (0%) variants left, they share the odds
        clip = random.choices(clips, weights=weights if any(weights) else None)[0]
        path = resolve(clip.file)
        if not path.is_file():
            logger.warning(f"Sound file not found, skipping: {path}")
            return None
        await self._sound.play(str(path), volume=clip.volume / 100)
        return clip.file
