"""The match being played right now, for the editor's Live tab (GET /api/live).

`LiveMatch.update` keeps the parts of each GSI payload the page shows; spell, item and clip counts, chat
and its translations come from the bus. Nothing is stored here, but at post-game your end result is handed
to src/stats.py (`MatchDetails`) to save with the match. Unlike there, demo mode counts too, and the last
match stays visible after it ends until another one starts.
"""
from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from src.rules.actions.sound import ClipPlayed
from src.rules.bus import Event
from src.rules.uses_monitor import ABILITY, ITEM, Use
from src.state.abilities import _strip_tag_from_name
from src.state.events import ChatMessage, ChatTranslated
from src.stats import CLIP, MatchDetails

MAP_FIELDS = ("matchid", "game_state", "clock_time", "game_time", "daytime", "nightstalker_night", "radiant_score",
              "dire_score", "paused", "win_team")
PLAYER_FIELDS = ("name", "kills", "deaths", "assists", "last_hits", "denies", "kill_streak", "gold", "gold_reliable",
                 "gold_unreliable", "gpm", "xpm", "team_name", "gold_from_hero_kills", "gold_from_creep_kills",
                 "gold_from_summon_kills", "gold_from_income", "gold_from_shared", "kill_list")
HERO_FIELDS = ("name", "level", "alive", "respawn_seconds", "buyback_cost", "buyback_cooldown", "health", "max_health",
               "mana", "max_mana", "aghanims_scepter", "aghanims_shard")

IN_PROGRESS = "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"
POST_GAME = "DOTA_GAMERULES_STATE_POST_GAME"
CLOCK_RUNS = (IN_PROGRESS, "DOTA_GAMERULES_STATE_PRE_GAME")  # the states whose clock is the in-game clock


@dataclass
class _Match:
    matchid: str
    map: dict = field(default_factory=dict)
    player: dict = field(default_factory=dict)
    hero: dict = field(default_factory=dict)
    items: list[dict] = field(default_factory=list)
    me: int | None = None  # your player id, as chat uses it
    history: list[tuple[int, int, int]] = field(default_factory=list)  # (clock, gpm, xpm)
    uses: Counter[tuple[str, str]] = field(default_factory=Counter)
    sounds: list[tuple[int | None, str, str]] = field(default_factory=list)  # latest played: (clock, file, rule id)
    chat: list[ChatMessage] = field(default_factory=list)
    translations: dict[ChatMessage, ChatTranslated] = field(default_factory=dict)
    clock_offset: int | None = None  # chat's game_time minus the in-game clock
    ended: bool = False  # its details were handed over

    def details(self) -> dict:
        return {"map": self.map, "player": self.player, "hero": self.hero, "items": self.items, "me": self.me,
                "history": self.history}


def _pick(data: dict | None, fields: tuple[str, ...]) -> dict:
    return {k: data[k] for k in fields if k in data} if data else {}


def _items(raw: dict | None) -> list[dict]:
    """The carried items by slot (stash left out)."""
    return [
        {"slot": slot, "name": _strip_tag_from_name(item["name"]), "cooldown": item.get("cooldown", 0),
         "charges": item.get("charges")}
        for slot, item in (raw or {}).items()
        if isinstance(item, dict) and not slot.startswith("stash") and item.get("name", "empty") != "empty"
    ]


class LiveMatch:
    SAMPLE_EVERY = 15  # in-game seconds between points of the gold and XP chart
    FIRST_SAMPLE = 60  # per-minute numbers jump around before the first minute
    MAX_CHAT = 300
    MAX_SOUNDS = 50

    def __init__(self, downloading: Callable[[], list[str]] = list,
                 on_ended: Callable[[MatchDetails], None] = lambda details: None) -> None:
        self._on_ended = on_ended  # gets your end result once per match, at its post-game
        self._downloading = downloading  # languages whose translation model is being fetched
        self._match: _Match | None = None
        self._in_match = False
        self._updated: float | None = None

    def _open(self, matchid: str) -> _Match:
        if self._match is None or self._match.matchid != matchid:
            self._match = _Match(matchid)
        return self._match

    def update(self, data: dict) -> None:
        """Take in one GSI payload."""
        self._updated = time.monotonic()
        map = data.get("map") or {}
        self._in_match = map.get("matchid") is not None
        if not self._in_match:
            return  # back in the menu: keep showing the last match
        if (last := self._match) and map.get("game_time", 0) < last.map.get("game_time", 0) and last.matchid == map["matchid"]:
            self._match = None  # another demo session: they all have match id 0
        match = self._open(map["matchid"])
        match.map = _pick(map, MAP_FIELDS)
        player = data.get("player") or {}
        hero = data.get("hero") or {}
        if player:
            match.player = _pick(player, PLAYER_FIELDS)
            if isinstance(slot := player.get("team_slot"), int):
                match.me = slot + (5 if player.get("team_name") == "dire" else 0)
        if hero:
            match.hero = _pick(hero, HERO_FIELDS)
        if "items" in data:
            match.items = _items(data["items"])
        if map.get("game_state") in CLOCK_RUNS and "game_time" in map and "clock_time" in map:
            match.clock_offset = map["game_time"] - map["clock_time"]
        self._sample(match)
        if map.get("game_state") == POST_GAME and not match.ended:
            match.ended = True
            self._on_ended(MatchDetails(match.matchid, match.details()))

    def _sample(self, match: _Match) -> None:
        clock = match.map.get("clock_time")
        if match.map.get("game_state") != IN_PROGRESS or clock is None or clock < self.FIRST_SAMPLE or "gpm" not in match.player:
            return
        if not match.history or clock - match.history[-1][0] >= self.SAMPLE_EVERY:
            match.history.append((clock, match.player["gpm"], match.player.get("xpm", 0)))

    # --- Bus handlers ---

    def on_use(self, event: Event) -> None:
        if isinstance(use := event.payload, Use) and not event.initial and event.match_id is not None:
            self._open(event.match_id).uses[use.kind, use.name] += 1

    def on_clip_played(self, event: Event) -> None:
        if isinstance(clip := event.payload, ClipPlayed) and event.match_id is not None:
            match = self._open(event.match_id)
            match.uses[CLIP, clip.file] += 1
            match.sounds.append((event.clock_time, clip.file, clip.rule_id))
            del match.sounds[:-self.MAX_SOUNDS]

    def on_chat(self, event: Event) -> None:
        if isinstance(msg := event.payload, ChatMessage) and event.match_id is not None:
            chat = self._open(event.match_id).chat
            chat.append(msg)
            del chat[:-self.MAX_CHAT]

    def on_chat_translated(self, event: Event) -> None:
        if isinstance(done := event.payload, ChatTranslated) and self._match and done.message in self._match.chat:
            self._match.translations[done.message] = done

    def view(self) -> dict:
        """What the page shows. `age` is seconds since the game last sent anything, None if it never did."""
        age = None if self._updated is None else round(time.monotonic() - self._updated, 1)
        out = {"age": age, "in_match": self._in_match, "downloading": self._downloading(), "match": None}
        if (m := self._match) is None or not m.map:
            return out
        counts = {kind: {name: n for (k, name), n in m.uses.items() if k == kind} for kind in (ABILITY, ITEM, CLIP)}
        out["match"] = {
            **m.details(), **counts,
            "sounds": m.sounds,
            "chat": [self._chat_line(m, msg) for msg in m.chat],
        }
        return out

    @staticmethod
    def _chat_line(m: _Match, msg: ChatMessage) -> dict:
        done = m.translations.get(msg)
        return {
            "clock_time": None if m.clock_offset is None else msg.game_time - m.clock_offset,
            "player_id": msg.player_id, "channel": int(msg.channel), "message": msg.message,
            "language": done.language if done else None, "translation": done.text if done else None,
        }
