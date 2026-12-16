from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import Any

from src.media import resolve
from src.rules.actions.base import ActionExecutor, describe
from src.rules.actions.drop_filter import DropFilter
from src.rules.bus import EventBus, EventPayload
from src.rules.config import ActionType, PlaySoundAction
from src.sound import SoundManager

logger = logging.getLogger(__name__)

CLIP_PLAYED_KEY = "stats:clip_played"  # the bus key every played clip is published under


@dataclass(frozen=True)
class ClipPlayed(EventPayload):
    file: str  # as in the rule, "media/<name>"
    event_key: str  # the trigger the action fired on (its rule's monitor.event_key)


class SoundExecutor(ActionExecutor[PlaySoundAction]):
    action_type = ActionType.PLAY_SOUND

    def __init__(self, sound: SoundManager, bus: EventBus, dump_filter: bool = False) -> None:
        super().__init__()
        self._sound = sound
        self._bus = bus  # each clip played is published on it, for the stats
        self._dump_filter_enabled = dump_filter
        self._filter_settings = (0.0, 0.0)
        self._filter = DropFilter(*self._filter_settings)

    def configure_filter(self, drop_ratio: float, min_interval: float) -> None:
        """Set the soundboard chattiness. Learned state restarts only when the numbers change."""
        if (drop_ratio, min_interval) != self._filter_settings:
            self._filter_settings = (drop_ratio, min_interval)
            self._filter = DropFilter(drop_ratio, min_interval)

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
        """Play each queued sound, unless the chattiness filter drops it: the only place that decides to."""
        while True:
            binding, event = await self._queue.get()
            if not self._filter.should_allow(binding.event_key):
                logger.info(f"{describe(binding, event)} -> {binding.action.type} dropped (chattiness)")
                continue
            logger.info(f"{describe(binding, event)} -> {binding.action.type}")
            try:
                if file := await self._play(binding.action):
                    self._bus.emit(CLIP_PLAYED_KEY, ClipPlayed(file, binding.event_key))
            except Exception:
                # A bad file or audio device error must not kill the worker for the rest of the session
                logger.exception(f"Sound failed for trigger {binding.event_key}")

    async def _play(self, action: PlaySoundAction) -> str | None:
        """Play one of the action's clips, picked by weight. Returns its file, or None if it was skipped
        (missing file, or every mixer channel busy)."""
        clip = random.choices(action.clips, weights=[c.probability for c in action.clips])[0]
        path = resolve(clip.file)
        if not path.is_file():
            logger.warning(f"Sound file not found, skipping: {path}")
            return None
        if not await self._sound.play(str(path), volume=clip.volume / 100):
            return None
        return clip.file
