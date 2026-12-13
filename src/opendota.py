"""Finished matches from OpenDota's public API (no key needed, ~60 requests a minute): who played which hero,
and everyone's end result.

GSI only describes your own player, and never damage; other players appear only as a player id (0-4 Radiant,
5-9 Dire), e.g. in chat. OpenDota's `players[].player_slot` (0-4 Radiant, 128-132 Dire) maps onto those ids.
It has a match shortly after it ends; until then `match` returns None, so ask again later.
"""
from __future__ import annotations

import logging
import ssl

import aiohttp
import certifi

logger = logging.getLogger(__name__)

MATCH_URL = "https://api.opendota.com/api/matches/{matchid}"

# Our name (the same as GSI's where it has the stat) -> OpenDota's
PLAYER_STATS = {
    "kills": "kills", "deaths": "deaths", "assists": "assists", "last_hits": "last_hits", "denies": "denies",
    "gpm": "gold_per_min", "xpm": "xp_per_min", "level": "level", "net_worth": "net_worth",
    "hero_damage": "hero_damage", "tower_damage": "tower_damage", "hero_healing": "hero_healing",
}
# How the player did against others on the same hero: the share of them (0-100) they were ahead of
RANKS = {"hero_damage": "hero_damage_per_min", "tower_damage": "tower_damage", "hero_healing": "hero_healing_per_min"}


def player_id(player_slot: int) -> int:
    """Chat / event player id from a Steam player slot: Radiant 0-4 stay, Dire 128-132 become 5-9."""
    return player_slot - 128 + 5 if player_slot >= 128 else player_slot


def parse_match(data: dict) -> dict | None:
    """What the editor shows of an OpenDota match, or None if it doesn't list every player's hero yet.

    `players` is keyed by player id, as a string since it is stored and sent as JSON. `name` is the Steam
    name as OpenDota knows it now, None for a private profile.
    """
    players = {}
    for p in data.get("players") or []:
        if not isinstance(p.get("player_slot"), int) or not p.get("hero_id"):
            return None
        benchmarks = p.get("benchmarks") or {}
        ranks = {name: (benchmarks.get(key) or {}).get("pct") for name, key in RANKS.items()}
        players[str(player_id(p["player_slot"]))] = {
            "hero_id": p["hero_id"], "name": p.get("personaname"),
            **{name: p.get(key) for name, key in PLAYER_STATS.items()},
            "ranks": {name: round(pct * 100) for name, pct in ranks.items() if pct is not None},
        }
    if not players:
        return None
    return {**{k: data.get(k) for k in ("duration", "radiant_win", "radiant_score", "dire_score")}, "players": players}


async def match(matchid: str) -> dict | None:
    """The match as `parse_match` gives it, or None when OpenDota doesn't have it (yet) or can't be reached."""
    connector = aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where()))
    try:
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(MATCH_URL.format(matchid=matchid), timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 404:
                    return None
                resp.raise_for_status()
                return parse_match(await resp.json(content_type=None))
    except Exception as e:
        logger.warning(f"Could not look up match {matchid} on OpenDota: {e}")
        return None
