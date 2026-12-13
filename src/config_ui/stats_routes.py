from __future__ import annotations

from aiohttp import web

from src import opendota
from src.live import LiveMatch
from src.stats import StatsStore


def setup_stats(app: web.Application, store: StatsStore, live: LiveMatch) -> None:
    """Mount /api/stats: every finished match with its spell, item and clip counts, end result and chat,
    /api/stats/{matchid}/players: every player's hero, result and damage, from OpenDota, and /api/live: the match going on now."""
    routes = web.RouteTableDef()

    @routes.get("/api/live")
    async def get_live(_: web.Request) -> web.Response:
        return web.json_response(live.view())

    @routes.get("/api/stats")
    async def get_stats(_: web.Request) -> web.Response:
        return web.json_response({"matches": await store.matches()})

    @routes.get("/api/stats/{matchid}/players")
    async def get_players(request: web.Request) -> web.Response:
        """The match as `opendota.parse_match` gives it: saved, else looked up and saved. `players` is null if OpenDota hasn't got it yet."""
        matchid = request.match_info["matchid"]
        if not matchid.isdigit():
            raise web.HTTPNotFound()
        match = await store.opendota(matchid)
        if match is None and (match := await opendota.match(matchid)):
            await store.save_opendota(matchid, match)
        return web.json_response(match or {"players": None})

    app.add_routes(routes)
