from __future__ import annotations

from aiohttp import web

from src import opendota
from src.live import LiveMatch
from src.stats import StatsStore


def setup_stats(app: web.Application, store: StatsStore, live: LiveMatch) -> None:
    """Mount /api/stats: every finished match with its spell, item and clip counts and its chat,
    /api/stats/{matchid}/players: which hero each player id played, and /api/live: the match going on now."""
    routes = web.RouteTableDef()

    @routes.get("/api/live")
    async def get_live(_: web.Request) -> web.Response:
        return web.json_response(live.view())

    @routes.get("/api/stats")
    async def get_stats(_: web.Request) -> web.Response:
        return web.json_response({"matches": await store.matches()})

    @routes.get("/api/stats/{matchid}/players")
    async def get_players(request: web.Request) -> web.Response:
        """Saved players, else looked up on OpenDota and saved. `players` is null if OpenDota hasn't got the match yet."""
        matchid = request.match_info["matchid"]
        if not matchid.isdigit():
            raise web.HTTPNotFound()
        players = await store.players(matchid)
        if not players:
            players = await opendota.match_players(matchid)
            if players:
                await store.save_players(matchid, players)
        return web.json_response({"players": None if not players else {
            str(pid): {"hero_id": p.hero_id, "name": p.name} for pid, p in players.items()
        }})

    app.add_routes(routes)
