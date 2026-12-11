"""How many times each spell and item was used, and each sound clip played, per match.

`UsesMonitor` (src/rules/uses_monitor.py) publishes every spell / item use on the bus and
`SoundExecutor` every clip it plays; `UseStats.on_use` and `on_clip_played` count them in memory.
`UseStats.on_game_ended` finishes the match at post-game and puts it on `UseStats.finished`, and the
app writes it with `StatsStore.save()` into stats.db. A match that never reaches post-game (left
mid-game, app stopped) is not written. The handlers run on the bus and do no I/O.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import time
from pathlib import Path

import aiosqlite

from src.rules.actions.sound import ClipPlayed
from src.rules.bus import Event
from src.rules.uses_monitor import ABILITY, ITEM, Use
from src.state.events import GameEnded

logger = logging.getLogger(__name__)

# Demo mode and hero practice: every session has this id, so there is no one match to track
DEMO_MATCH_ID = "0"

STATS_DB = Path("stats.db")

CLIP = "clip"  # the kind of a played sound clip; spells and items are ABILITY and ITEM


@dataclass
class FinishedMatch:
    """One match's counts, written to the database at its post-game."""
    matchid: str
    hero: str | None = None
    uses: Counter[tuple[str, str]] = field(default_factory=Counter)  # (ABILITY, ITEM or CLIP, name) -> count
    # When the match ended, Unix seconds, by the game's own clock (so a replayed recording keeps
    # the real date); set at post-game
    ended_at: int | None = None


class UseStats:
    """Counts spell and item uses and played clips for the current match, in memory.

    Subscribe `on_use` to `USES_KEY`, `on_clip_played` to `CLIP_PLAYED_KEY` and `on_game_ended`
    to `GAME_ENDED_KEY`. At post-game the match is put on `finished`, for the app to save.
    """

    def __init__(self) -> None:
        self._match: FinishedMatch | None = None  # the match being counted
        self.finished: asyncio.Queue[FinishedMatch] = asyncio.Queue()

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
        """The match reached post-game: log it and hand it over, if it is the one being counted."""
        match = self._match
        if not isinstance(event.payload, GameEnded) or match is None or match.matchid != event.payload.matchid:
            return
        self._match = None
        match.ended_at = event.payload.timestamp or int(time.time())
        logger.info(_summary(match))
        self.finished.put_nowait(match)

    def _count(self, match_id: str | None, kind: str, name: str, hero: str | None = None) -> None:
        """Add one to (kind, name) in the match, starting a new match on a new id."""
        if match_id is None or match_id == DEMO_MATCH_ID:
            return
        if self._match is None or self._match.matchid != match_id:
            # A match left before its post-game is dropped
            self._match = FinishedMatch(match_id)
        self._match.hero = hero or self._match.hero
        self._match.uses[kind, name] += 1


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

    async def save(self, match: FinishedMatch) -> None:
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


def _summary(match: FinishedMatch) -> str:
    lines = [f"Match {match.matchid} uses ({match.hero or 'unknown hero'}):"]
    for title, kind in (("Spells", ABILITY), ("Items", ITEM), ("Clips", CLIP)):
        ranked = sorted(((name, n) for (k, name), n in match.uses.items() if k == kind), key=lambda kv: (-kv[1], kv[0]))
        lines.append(f"  {title}: " + (", ".join(f"{name} x{n}" for name, n in ranked) or "none"))
    return "\n".join(lines)
