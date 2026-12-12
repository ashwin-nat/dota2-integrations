"""Who played which hero in a match, from OpenDota's public API (no key needed, ~60 requests a minute).

GSI only describes your own player; other players appear only as a player id (0-4 Radiant, 5-9 Dire),
e.g. in chat. OpenDota's `players[].player_slot` (0-4 Radiant, 128-132 Dire) maps onto those ids.
It has a match shortly after it ends; until then `match_players` returns None, so ask again later.
"""
from __future__ import annotations

import logging
import ssl
from dataclasses import dataclass

import aiohttp
import certifi

logger = logging.getLogger(__name__)

MATCH_URL = "https://api.opendota.com/api/matches/{matchid}"


@dataclass(frozen=True)
class Player:
    hero_id: int
    name: str | None  # Steam name as OpenDota knows it now; None for a private profile


def player_id(player_slot: int) -> int:
    """Chat / event player id from a Steam player slot: Radiant 0-4 stay, Dire 128-132 become 5-9."""
    return player_slot - 128 + 5 if player_slot >= 128 else player_slot


def parse_players(data: dict) -> dict[int, Player] | None:
    """Players by id from an OpenDota match, or None if it doesn't list every player's hero yet."""
    players = {}
    for p in data.get("players") or []:
        if not isinstance(p.get("player_slot"), int) or not p.get("hero_id"):
            return None
        players[player_id(p["player_slot"])] = Player(p["hero_id"], p.get("personaname"))
    return players or None


async def match_players(matchid: str) -> dict[int, Player] | None:
    """The match's players, or None when OpenDota doesn't have it (yet) or can't be reached."""
    connector = aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where()))
    try:
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(MATCH_URL.format(matchid=matchid), timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 404:
                    return None
                resp.raise_for_status()
                return parse_players(await resp.json(content_type=None))
    except Exception as e:
        logger.warning(f"Could not look up match {matchid} on OpenDota: {e}")
        return None
