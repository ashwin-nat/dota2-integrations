"""How many times each spell and item was used, and each sound clip played, per match, and its chat.

`UsesMonitor` (src/rules/uses_monitor.py) publishes every spell / item use on the bus and
`SoundExecutor` every clip it plays; `UseStats.on_use` and `on_clip_played` count them in memory,
and `on_chat` keeps the chat (from hero selection on).
At post-game `UseStats.on_game_ended` publishes the match as a `MatchFinished` event, and
`StatsWriter` (shaped like the action executors: `on_event` queues, a worker writes) saves it into
stats.db with `StatsStore`. A match that never reaches post-game (left mid-game, app stopped) is
not written. Chat goes on after the first post-game update ("gg"), so a message for a finished
match is published on its own (`ChatAdded`) and appended. The bus handlers do no I/O.

Your end result (gold, last hits, items, the GPM and XPM curve) is added by `LiveMatch` (src/live.py) as
`MatchDetails`. GSI knows nothing about the other players (chat only gives a player id, 0-4 Radiant, 5-9
Dire) and never sends damage: their heroes, names and results and everyone's damage come from OpenDota
(`src/opendota.py`), looked up when the editor first shows the match.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from collections import Counter
from collections.abc import AsyncGenerator, Coroutine, Iterable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiosqlite

from src.rules.actions.sound import ClipPlayed
from src.rules.bus import Event, EventBus, EventPayload
from src.rules.uses_monitor import ABILITY, ITEM, Use
from src.state.events import ChatMessage, ChatTranslated, GameEnded

logger = logging.getLogger(__name__)

# Demo mode and hero practice: every session has this id, so there is no one match to track
DEMO_MATCH_ID = "0"

STATS_DB = Path("stats.db")

CLIP = "clip"  # the kind of a played sound clip; spells and items are ABILITY and ITEM

MATCH_FINISHED_KEY = "stats:match_finished"  # the bus key a match is published under at post-game
MATCH_DETAILS_KEY = "stats:match_details"  # your end result, right after the match is published
CHAT_ADDED_KEY = "stats:chat_added"  # chat in a match already published (post-game)


@dataclass(frozen=True)
class ChatLine:
    """One chat message as saved."""
    clock_time: int | None  # in-game clock seconds (negative before the horn); None if never known
    player_id: int
    channel: int  # ChatChannel (11 all, 12 team) or another number the game sent
    message: str
    language: str | None = None  # what it was translated from ("ru"); None if it wasn't
    translation: str | None = None

    @classmethod
    def of(cls, msg: ChatMessage, clock_offset: int | None, done: ChatTranslated | None = None) -> ChatLine:
        clock = None if clock_offset is None else msg.game_time - clock_offset
        return cls(clock, msg.player_id, int(msg.channel), msg.message, done and done.language, done and done.text)


@dataclass(frozen=True)
class MatchFinished(EventPayload):
    """One match's counts, published at its post-game for `StatsWriter` to save."""
    matchid: str
    hero: str | None
    uses: dict[tuple[str, str], int]  # (ABILITY, ITEM or CLIP, name) -> count
    ended_at: int  # Unix seconds, by the game's own clock (so a replayed recording keeps the real date)
    chat: tuple[ChatLine, ...] = ()


@dataclass(frozen=True)
class ChatAdded(EventPayload):
    """A chat message in a match that was already published (post-game chat), to append to it."""
    matchid: str
    line: ChatLine


@dataclass(frozen=True)
class TranslationAdded(EventPayload):
    """The translation of a message in a match that was already published."""
    matchid: str
    line: ChatLine


@dataclass(frozen=True)
class MatchDetails(EventPayload):
    """How a match ended for you, as `LiveMatch` had it, to add to the saved match."""
    matchid: str
    data: dict  # map, player, hero, items, me, history: see `LiveMatch.view`


@dataclass
class _Match:
    """The match being counted."""
    matchid: str
    hero: str | None = None
    uses: Counter[tuple[str, str]] = field(default_factory=Counter)
    chat: list[ChatMessage] = field(default_factory=list)
    translations: dict[ChatMessage, ChatTranslated] = field(default_factory=dict)
    # Chat's `game_time` counts from match load; this minus the clock is constant from pre-game on
    clock_offset: int | None = None

    def note_clock(self, event: Event) -> None:
        if event.game_time is not None and event.clock_time is not None:
            self.clock_offset = event.game_time - event.clock_time


class UseStats:
    """Counts spell and item uses and played clips for the current match, in memory.

    Subscribe `on_use` to `USES_KEY`, `on_clip_played` to `CLIP_PLAYED_KEY` and `on_game_ended`
    to `GAME_ENDED_KEY`. At post-game the match is published on the bus as `MATCH_FINISHED_KEY`.
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._match: _Match | None = None
        self._finished: _Match | None = None  # the last match published, for its post-game chat

    def counts(self, kind: str) -> dict[str, int]:
        """The current match's counts of ABILITY, ITEM or CLIP."""
        if self._match is None:
            return {}
        return {name: n for (k, name), n in self._match.uses.items() if k == kind}

    def on_use(self, event: Event) -> None:
        if isinstance(use := event.payload, Use) and not event.initial:
            self._count(event, use.kind, use.name, use.hero)

    def on_clip_played(self, event: Event) -> None:
        if isinstance(clip := event.payload, ClipPlayed):
            self._count(event, CLIP, clip.file)

    def on_chat(self, event: Event) -> None:
        if not isinstance(msg := event.payload, ChatMessage) or event.match_id in (None, DEMO_MATCH_ID):
            return
        if (done := self._finished) is not None and done.matchid == event.match_id:
            done.chat.append(msg)  # so its translation is recognised
            self._bus.emit(CHAT_ADDED_KEY, ChatAdded(done.matchid, ChatLine.of(msg, done.clock_offset)))
            return
        match = self._match_for(event)
        match.chat.append(msg)

    def on_chat_translated(self, event: Event) -> None:
        """Keep a translation with its message, or publish it if the match was already published."""
        if not isinstance(done := event.payload, ChatTranslated):
            return
        if self._match is not None and done.message in self._match.chat:
            self._match.translations[done.message] = done
        elif (match := self._finished) is not None and done.message in match.chat:
            self._bus.emit(CHAT_ADDED_KEY, TranslationAdded(match.matchid, ChatLine.of(done.message, match.clock_offset, done)))

    def on_game_ended(self, event: Event) -> None:
        """The match reached post-game: log it and publish it, if it is the one being counted."""
        match = self._match
        if not isinstance(event.payload, GameEnded) or match is None or match.matchid != event.payload.matchid:
            return
        self._match, self._finished = None, match
        finished = MatchFinished(
            match.matchid, match.hero, dict(match.uses), event.payload.timestamp or int(time.time()),
            tuple(ChatLine.of(msg, match.clock_offset, match.translations.get(msg)) for msg in match.chat),
        )
        logger.info(_summary(finished))
        self._bus.emit(MATCH_FINISHED_KEY, finished)

    def _match_for(self, event: Event) -> _Match:
        """The match the event belongs to, starting a new one on a new id. Not for demo or no match."""
        assert event.match_id is not None
        if self._match is None or self._match.matchid != event.match_id:
            # A match left before its post-game is dropped
            self._match = _Match(event.match_id)
            self._finished = None
        self._match.note_clock(event)
        return self._match

    def _count(self, event: Event, kind: str, name: str, hero: str | None = None) -> None:
        """Add one to (kind, name) in the event's match."""
        if event.match_id is None or event.match_id == DEMO_MATCH_ID:
            return
        match = self._match_for(event)
        match.hero = hero or match.hero
        match.uses[kind, name] += 1


class StatsWriter:
    """Saves each finished match, its details and its later chat. Subscribe `on_event` to
    `MATCH_FINISHED_KEY`, `MATCH_DETAILS_KEY` and `CHAT_ADDED_KEY`, and run `workers()`.

    Like the action executors: the bus handler only queues, a worker does the (async) write, in order.
    """

    def __init__(self, store: StatsStore) -> None:
        self._store = store
        self._queue: asyncio.Queue[MatchFinished | MatchDetails | ChatAdded | TranslationAdded] = asyncio.Queue()

    def on_event(self, event: Event) -> None:
        if isinstance(event.payload, MatchFinished | MatchDetails | ChatAdded | TranslationAdded):
            self._queue.put_nowait(event.payload)

    def workers(self) -> dict[str, Coroutine[Any, Any, None]]:
        """The queue-draining coroutine that writes the matches."""
        return {"stats_writer": self._drain()}

    async def _drain(self) -> None:
        while True:
            item = await self._queue.get()
            if isinstance(item, MatchFinished):
                await self._store.save(item)
            elif isinstance(item, MatchDetails):
                await self._store.save_details(item.matchid, item.data)
            elif isinstance(item, TranslationAdded):
                await self._store.add_translation(item.matchid, item.line)
            else:
                await self._store.add_chat(item.matchid, [item.line])


_SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    matchid  TEXT PRIMARY KEY,
    ended_at INTEGER NOT NULL,  -- Unix seconds, by the game's clock
    hero     TEXT,
    details  TEXT,              -- JSON, MatchDetails.data
    opendota TEXT               -- JSON, opendota.parse_match, once OpenDota has the match
);
CREATE TABLE IF NOT EXISTS uses (
    matchid TEXT NOT NULL REFERENCES matches(matchid),
    kind    TEXT NOT NULL,   -- 'ability', 'item' or 'clip'
    name    TEXT NOT NULL,   -- e.g. 'item_blink', 'media/ez.mp3'
    count   INTEGER NOT NULL,
    PRIMARY KEY (matchid, kind, name)
);
CREATE TABLE IF NOT EXISTS chat (  -- in the order it was said (rowid)
    matchid    TEXT NOT NULL REFERENCES matches(matchid),
    clock_time INTEGER,          -- in-game clock seconds, negative before the horn
    player_id  INTEGER NOT NULL, -- 0-4 Radiant, 5-9 Dire
    channel    INTEGER NOT NULL, -- 11 all, 12 team
    message    TEXT NOT NULL,
    language    TEXT,            -- what it was translated from, e.g. 'ru'; NULL if it wasn't
    translation TEXT             -- in English
);
"""

# Columns a stats.db from an older version doesn't have yet
_ADDED_COLUMNS = {"chat": {"language", "translation"}, "matches": {"details", "opendota"}}


class StatsStore:
    """Match stats in a local SQLite file (aiosqlite). Each call opens its own connection."""

    def __init__(self, path: Path = STATS_DB) -> None:
        self._path = path

    async def save(self, match: MatchFinished) -> None:
        """Store the match, replacing it if it was stored before (a replayed recording). Logs, not raises, a failure."""
        try:
            async with self._connect() as db:
                await db.execute(
                    "INSERT INTO matches (matchid, ended_at, hero) VALUES (?, ?, ?)"
                    " ON CONFLICT (matchid) DO UPDATE SET ended_at = excluded.ended_at, hero = excluded.hero",
                    (match.matchid, match.ended_at, match.hero),
                )
                await db.execute("DELETE FROM uses WHERE matchid = ?", (match.matchid,))
                await db.executemany(
                    "INSERT INTO uses (matchid, kind, name, count) VALUES (?, ?, ?, ?)",
                    [(match.matchid, kind, name, n) for (kind, name), n in match.uses.items()],
                )
                await db.execute("DELETE FROM chat WHERE matchid = ?", (match.matchid,))
                await self._insert_chat(db, match.matchid, match.chat)
                await db.commit()
        except sqlite3.Error as e:
            logger.warning(f"Could not save stats for match {match.matchid}: {e}")

    async def add_chat(self, matchid: str, lines: list[ChatLine]) -> None:
        """Append chat to a saved match. Logs, not raises, a failure."""
        try:
            async with self._connect() as db:
                await self._insert_chat(db, matchid, lines)
                await db.commit()
        except sqlite3.Error as e:
            logger.warning(f"Could not save chat for match {matchid}: {e}")

    @staticmethod
    async def _insert_chat(db: aiosqlite.Connection, matchid: str, lines: Iterable[ChatLine]) -> None:
        await db.executemany(
            "INSERT INTO chat (matchid, clock_time, player_id, channel, message, language, translation) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(matchid, c.clock_time, c.player_id, c.channel, c.message, c.language, c.translation) for c in lines],
        )

    async def add_translation(self, matchid: str, line: ChatLine) -> None:
        """Put a translation beside its saved message. Logs, not raises, a failure."""
        try:
            async with self._connect() as db:
                await db.execute(
                    "UPDATE chat SET language = ?, translation = ? WHERE matchid = ? AND clock_time IS ? AND player_id = ? AND message = ?",
                    (line.language, line.translation, matchid, line.clock_time, line.player_id, line.message),
                )
                await db.commit()
        except sqlite3.Error as e:
            logger.warning(f"Could not save a chat translation for match {matchid}: {e}")

    async def save_details(self, matchid: str, details: dict) -> None:
        """Add your end result to a saved match. Logs, not raises, a failure."""
        await self._save_json(matchid, "details", details)

    async def save_opendota(self, matchid: str, match: dict) -> None:
        """Add what OpenDota knows to a saved match. Logs, not raises, a failure."""
        await self._save_json(matchid, "opendota", match)

    async def _save_json(self, matchid: str, column: str, data: dict) -> None:
        try:
            async with self._connect() as db:
                await db.execute(f"UPDATE matches SET {column} = ? WHERE matchid = ?", (json.dumps(data), matchid))
                await db.commit()
        except sqlite3.Error as e:
            logger.warning(f"Could not save the {column} of match {matchid}: {e}")

    async def opendota(self, matchid: str) -> dict | None:
        """What OpenDota knows about the match; None until `save_opendota`."""
        if not self._path.exists():
            return None
        async with self._connect() as db:
            async with db.execute("SELECT opendota FROM matches WHERE matchid = ?", (matchid,)) as rows:
                row = await rows.fetchone()
        return json.loads(row[0]) if row and row[0] else None

    async def matches(self) -> list[dict]:
        """Every saved match with its uses, newest first."""
        if not self._path.exists():
            return []
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM matches ORDER BY ended_at DESC") as rows:
                matches = [
                    dict(r) | {ABILITY: {}, ITEM: {}, CLIP: {}, "chat": []}
                    | {k: r[k] and json.loads(r[k]) for k in ("details", "opendota")} async for r in rows
                ]
            by_id = {m["matchid"]: m for m in matches}
            async with db.execute("SELECT matchid, kind, name, count FROM uses ORDER BY count DESC, name") as rows:
                async for r in rows:
                    if (m := by_id.get(r["matchid"])) is not None and r["kind"] in m:
                        m[r["kind"]][r["name"]] = r["count"]
            async with db.execute("SELECT * FROM chat ORDER BY rowid") as rows:
                async for r in rows:
                    if (m := by_id.get(r["matchid"])) is not None:
                        m["chat"].append({k: r[k] for k in ("clock_time", "player_id", "channel", "message", "language", "translation")})
        return matches

    @asynccontextmanager
    async def _connect(self) -> AsyncGenerator[aiosqlite.Connection]:
        async with aiosqlite.connect(self._path, timeout=5) as db:
            await db.executescript(_SCHEMA)
            for table, wanted in _ADDED_COLUMNS.items():
                async with db.execute(f"PRAGMA table_info({table})") as rows:
                    columns = {row[1] async for row in rows}
                for column in wanted - columns:
                    with suppress(sqlite3.OperationalError):  # another connection just added it
                        await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
            yield db


def _summary(match: MatchFinished) -> str:
    lines = [f"Match {match.matchid} uses ({match.hero or 'unknown hero'}), {len(match.chat)} chat messages:"]
    for title, kind in (("Spells", ABILITY), ("Items", ITEM), ("Clips", CLIP)):
        ranked = sorted(((name, n) for (k, name), n in match.uses.items() if k == kind), key=lambda kv: (-kv[1], kv[0]))
        lines.append(f"  {title}: " + (", ".join(f"{name} x{n}" for name, n in ranked) or "none"))
    return "\n".join(lines)
