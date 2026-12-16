from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Dict

import pygame.mixer

logger = logging.getLogger(__name__)


class SoundManager:
    def __init__(self, *, max_channels: int = 16, default_volume: float = 1.0) -> None:
        pygame.mixer.init()
        pygame.mixer.set_num_channels(max_channels)
        self._default_volume = default_volume
        self._cache: Dict[str, pygame.mixer.Sound] = {}
        self._loading: Dict[str, asyncio.Future[pygame.mixer.Sound]] = {}
        self._loop = asyncio.get_event_loop()

    def set_default_volume(self, volume: float) -> None:
        self._default_volume = volume

    def stop_all(self) -> None:
        pygame.mixer.stop()

    async def check(self, path: str) -> None:
        """Raise if pygame can't decode the file, so a bad upload fails now instead of mid-game."""
        await self._loop.run_in_executor(None, pygame.mixer.Sound, path)

    async def play(self, path: str, *, volume: float = 1.0) -> bool:
        """Start the sound; False if every mixer channel is busy, so it doesn't play."""
        sound = await self._load(path)
        # pygame's stub says Channel, but play() returns None when every channel is busy
        channel: pygame.mixer.Channel | None = sound.play()
        if channel is None:
            logger.warning(f"Every audio channel is busy ({pygame.mixer.get_num_channels()} sounds playing): skipped {Path(path).name}")
            return False
        channel.set_volume(volume * self._default_volume)
        return True

    async def _load(self, path: str) -> pygame.mixer.Sound:
        if path in self._cache:
            return self._cache[path]

        if path in self._loading:
            return await asyncio.shield(self._loading[path])

        future: asyncio.Future[pygame.mixer.Sound] = self._loop.create_future()
        self._loading[path] = future

        try:
            sound = await self._loop.run_in_executor(
                None, pygame.mixer.Sound, path
            )
            self._cache[path] = sound
            future.set_result(sound)
            return sound
        except Exception as exc:
            future.set_exception(exc)
            future.exception()  # mark retrieved so a failure with no concurrent waiter isn't logged twice
            raise
        finally:
            self._loading.pop(path, None)
