from __future__ import annotations

import asyncio
from typing import Callable

from aiohttp import web

from src import sharing, sound_packs


def setup_packs(app: web.Application, on_change: Callable[[], None]) -> None:
    """Mount /api/sound-packs: make, edit, delete and switch sound packs. `on_change` applies them to the game."""
    routes = web.RouteTableDef()

    def state() -> web.Response:
        return web.json_response({"by_rule": True, "packs": sound_packs.overview(sharing.settings().name)})

    def refused(e: Exception) -> web.Response:
        return web.json_response({"ok": False, "error": str(e)}, status=400)

    @routes.get("/api/sound-packs")
    async def list_packs(_: web.Request) -> web.Response:
        return state()

    @routes.put("/api/sound-packs")
    async def save_pack(request: web.Request) -> web.Response:
        body = await request.json()
        files, rules = body.get("files"), body.get("rules")
        try:
            sound_packs.save_pack(str(body.get("name", "")), str(body.get("emoji", "")),
                                  [str(f) for f in files] if isinstance(files, list) else [], body.get("old_key"),
                                  rules if isinstance(rules, list) else [])
        except sound_packs.PackError as e:
            return refused(e)
        on_change()
        await asyncio.to_thread(sharing.publish_safely)
        return state()

    @routes.delete("/api/sound-packs")
    async def delete_pack(request: web.Request) -> web.Response:
        sound_packs.delete_pack(str((await request.json()).get("key", "")))
        on_change()
        await asyncio.to_thread(sharing.publish_safely)
        return state()

    @routes.put("/api/sound-packs/switch")
    async def switch(request: web.Request) -> web.Response:
        # Not published: on/off is only for this PC
        body = await request.json()
        try:
            sound_packs.switch(str(body.get("key", "")), bool(body.get("on")))
        except sound_packs.PackError as e:
            return refused(e)
        on_change()
        return state()

    app.add_routes(routes)
