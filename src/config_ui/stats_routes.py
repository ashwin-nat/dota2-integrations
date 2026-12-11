from __future__ import annotations

from aiohttp import web

from src.stats import StatsStore


def setup_stats(app: web.Application, store: StatsStore) -> None:
    """Mount /api/stats: every finished match with its spell, item and clip counts."""
    routes = web.RouteTableDef()

    @routes.get("/api/stats")
    async def get_stats(_: web.Request) -> web.Response:
        return web.json_response({"matches": await store.matches()})

    app.add_routes(routes)
