"""How many times each spell and item was used, and each sound clip played, per match.

`UsesMonitor` (src/rules/uses_monitor.py) publishes every spell / item use on the bus and
`SoundExecutor` every clip it plays; `UseStats.on_use` and `on_clip_played` count them in memory.
At post-game `UseStats.on_game_ended` publishes the match as a `MatchFinished` event, and
`StatsWriter` (shaped like the action executors: `on_event` queues, a worker writes) saves it into
stats.db with `StatsStore`. A match that never reaches post-game (left mid-game, app stopped) is
not written. The bus handlers do no I/O.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections import Counter
from collections.abc import AsyncGenerator, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiosqlite

from src.rules.actions.sound import ClipPlayed
from src.rules.bus import Event, EventBus, EventPayload
from src.rules.uses_monitor import ABILITY, ITEM, Use
from src.state.events import GameEnded

logger = logging.getLogger(__name__)

# Demo mode and hero practice: every session has this id, so there is no one match to track
DEMO_MATCH_ID = "0"

STATS_DB = Path("stats.db")

CLIP = "clip"  # the kind of a played sound clip; spells and items are ABILITY and ITEM

MATCH_FINISHED_KEY = "stats:match_finished"  # the bus key a match is published under at post-game


@dataclass(frozen=True)
class MatchFinished(EventPayload):
    """One match's counts, published at its post-game for `StatsWriter` to save."""
    matchid: str
    hero: str | None
    uses: dict[tuple[str, str], int]  # (ABILITY, ITEM or CLIP, name) -> count
    ended_at: int  # Unix seconds, by the game's own clock (so a replayed recording keeps the real date)


@dataclass
class _Match:
    """The match being counted."""
    matchid: str
    hero: str | None = None
    uses: Counter[tuple[str, str]] = field(default_factory=Counter)


class UseStats:
    """Counts spell and item uses and played clips for the current match, in memory.

    Subscribe `on_use` to `USES_KEY`, `on_clip_played` to `CLIP_PLAYED_KEY` and `on_game_ended`
    to `GAME_ENDED_KEY`. At post-game the match is published on the bus as `MATCH_FINISHED_KEY`.
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._match: _Match | None = None

    def counts(self, kind: str) -> dict[str, int]:
        """The current match's counts of ABILITY, ITEM or CLIP."""
        if self._match is None:
            return {}
        return {name: n for (k, name), n in self._match.uses.items() if k == kind}

    def on_use(self, event: Event) -> None:
        if isinstance(use := event.payload, Use) and not event.initial:
            self._count(event.match_id, use.kind, use.name, use.hero)

    def on_clip_played(self, event: Event) -> None:
        if isinstance(clip := event.payload, ClipPlayed):
            self._count(event.match_id, CLIP, clip.file)

    def on_game_ended(self, event: Event) -> None:
        """The match reached post-game: log it and publish it, if it is the one being counted."""
        match = self._match
        if not isinstance(event.payload, GameEnded) or match is None or match.matchid != event.payload.matchid:
            return
        self._match = None
        finished = MatchFinished(match.matchid, match.hero, dict(match.uses), event.payload.timestamp or int(time.time()))
        logger.info(_summary(finished))
        self._bus.emit(MATCH_FINISHED_KEY, finished)

    def _count(self, match_id: str | None, kind: str, name: str, hero: str | None = None) -> None:
        """Add one to (kind, name) in the match, starting a new match on a new id."""
        if match_id is None or match_id == DEMO_MATCH_ID:
            return
        if self._match is None or self._match.matchid != match_id:
            # A match left before its post-game is dropped
            self._match = _Match(match_id)
        self._match.hero = hero or self._match.hero
        self._match.uses[kind, name] += 1


class StatsWriter:
    """Saves each finished match. Subscribe `on_event` to `MATCH_FINISHED_KEY` and run `workers()`.

    Like the action executors: the bus handler only queues, a worker does the (async) write.
    """

    def __init__(self, store: StatsStore) -> None:
        self._store = store
        self._queue: asyncio.Queue[MatchFinished] = asyncio.Queue()

    def on_event(self, event: Event) -> None:
        if isinstance(event.payload, MatchFinished):
            self._queue.put_nowait(event.payload)

    def workers(self) -> dict[str, Coroutine[Any, Any, None]]:
        """The queue-draining coroutine that writes the matches."""
        return {"stats_writer": self._drain()}

    async def _drain(self) -> None:
        while True:
            await self._store.save(await self._queue.get())


_SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    matchid  TEXT PRIMARY KEY,
    ended_at INTEGER NOT NULL,  -- Unix seconds, by the game's clock
    hero     TEXT
);
CREATE TABLE IF NOT EXISTS uses (
    matchid TEXT NOT NULL REFERENCES matches(matchid),
    kind    TEXT NOT NULL,   -- 'ability', 'item' or 'clip'
    name    TEXT NOT NULL,   -- e.g. 'item_blink', 'media/ez.mp3'
    count   INTEGER NOT NULL,
    PRIMARY KEY (matchid, kind, name)
);
"""


class StatsStore:
    """Match stats in a local SQLite file (aiosqlite). Each call opens its own connection."""

    def __init__(self, path: Path = STATS_DB) -> None:
        self._path = path

    async def save(self, match: MatchFinished) -> None:
        """Store the match, replacing it if it was stored before (a replayed recording). Logs, not raises, a failure."""
        try:
            async with self._connect() as db:
                await db.execute(
                    "INSERT OR REPLACE INTO matches (matchid, ended_at, hero) VALUES (?, ?, ?)",
                    (match.matchid, match.ended_at, match.hero),
                )
                await db.execute("DELETE FROM uses WHERE matchid = ?", (match.matchid,))
                await db.executemany(
                    "INSERT INTO uses (matchid, kind, name, count) VALUES (?, ?, ?, ?)",
                    [(match.matchid, kind, name, n) for (kind, name), n in match.uses.items()],
                )
                await db.commit()
        except sqlite3.Error as e:
            logger.warning(f"Could not save stats for match {match.matchid}: {e}")

    async def matches(self) -> list[dict]:
        """Every saved match with its uses, newest first."""
        if not self._path.exists():
            return []
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM matches ORDER BY ended_at DESC") as rows:
                matches = [dict(r) | {ABILITY: {}, ITEM: {}, CLIP: {}} async for r in rows]
            by_id = {m["matchid"]: m for m in matches}
            async with db.execute("SELECT matchid, kind, name, count FROM uses ORDER BY count DESC, name") as rows:
                async for r in rows:
                    if (m := by_id.get(r["matchid"])) is not None and r["kind"] in m:
                        m[r["kind"]][r["name"]] = r["count"]
        return matches

    @asynccontextmanager
    async def _connect(self) -> AsyncGenerator[aiosqlite.Connection]:
        async with aiosqlite.connect(self._path, timeout=5) as db:
            await db.executescript(_SCHEMA)
            yield db


def _summary(match: MatchFinished) -> str:
    lines = [f"Match {match.matchid} uses ({match.hero or 'unknown hero'}):"]
    for title, kind in (("Spells", ABILITY), ("Items", ITEM), ("Clips", CLIP)):
        ranked = sorted(((name, n) for (k, name), n in match.uses.items() if k == kind), key=lambda kv: (-kv[1], kv[0]))
        lines.append(f"  {title}: " + (", ".join(f"{name} x{n}" for name, n in ranked) or "none"))
    return "\n".join(lines)
