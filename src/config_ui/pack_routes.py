from __future__ import annotations

import asyncio
import logging
import re
from typing import Awaitable, Callable
from urllib.parse import quote

from aiohttp import web

from src import installed_packs, packs, sharing, sound_packs
from src.sound_packs import PackError

logger = logging.getLogger(__name__)


def setup_packs(
    app: web.Application,
    on_change: Callable[[], None],
    playing: Callable[[], installed_packs.Merged],
    check_sound: Callable[[str], Awaitable[None]],
) -> None:
    """Mount /api/sound-packs: make, switch and share your packs, and add other people's.

    `on_change` applies them to the game, after which `playing` says what added packs play.
    """
    routes = web.RouteTableDef()

    def state(**more: object) -> web.Response:
        return web.json_response({
            "by_rule": True, "packs": sound_packs.overview(sharing.settings().name),
            "installed": installed_packs.overview(playing()), **more,
        })

    @web.middleware
    async def refuse(request: web.Request, handler: Callable) -> web.StreamResponse:
        try:
            return await handler(request)
        except PackError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    app.middlewares.append(refuse)

    def strings(value: object) -> list[str]:
        return [str(v) for v in value] if isinstance(value, list) else []

    # --- Your packs ---

    @routes.get("/api/sound-packs")
    async def list_packs(_: web.Request) -> web.Response:
        return state()

    @routes.put("/api/sound-packs")
    async def save_pack(request: web.Request) -> web.Response:
        body = await request.json()
        rules = body.get("rules")
        sound_packs.save_pack(str(body.get("name", "")), str(body.get("emoji", "")), strings(body.get("files")),
                              body.get("old_key"), rules if isinstance(rules, list) else [])
        on_change()
        await asyncio.to_thread(sharing.publish_safely)
        return state()

    @routes.delete("/api/sound-packs")
    async def delete_pack(request: web.Request) -> web.Response:
        sound_packs.delete_pack(str((await request.json()).get("key", "")))
        on_change()
        await asyncio.to_thread(sharing.publish_safely)
        return state()

    # On/off and using friends' rules aren't published: they are only for this PC

    @routes.put("/api/sound-packs/switch")
    async def switch(request: web.Request) -> web.Response:
        body = await request.json()
        sound_packs.switch(str(body.get("key", "")), bool(body.get("on")))
        on_change()
        return state()

    @routes.put("/api/sound-packs/use")
    async def use_friends(request: web.Request) -> web.Response:
        body = await request.json()
        sound_packs.use_friends(str(body.get("key", "")), bool(body.get("on")))
        on_change()
        return state()

    @routes.post("/api/sound-packs/share")
    async def share(request: web.Request) -> web.Response:
        """The pack as one .zip, for anyone to add."""
        body = await request.json()
        about = {k: str(body.get(k, "")).strip() for k in ("author", "description", "credits")}
        about, rules = sound_packs.to_share(str(body.get("key", "")), about, strings(body.get("skip")))
        data = await asyncio.to_thread(installed_packs.build, about, rules)
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "", about["name"]).strip() or "Sound pack"
        return web.Response(body=data, content_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.zip",
        })

    # --- Other people's ---

    @routes.post("/api/sound-packs/look")
    async def look(request: web.Request) -> web.Response:
        """Check a pack file or link and show what is in it. Nothing plays until it is added."""
        link = None
        if request.content_type == "application/json":
            link = str((await request.json()).get("url", "")).strip()
            try:
                data = await packs.download(link)
            except packs.PackError as e:
                raise PackError(str(e)) from e
            except Exception as e:
                raise PackError(f"Couldn't download that link: {e}") from e
        else:
            file = await (await request.multipart()).next()
            data = bytearray()
            while file is not None and (chunk := await file.read_chunk()):  # type: ignore[union-attr]
                data += chunk
                if len(data) > packs.MAX_PACK_BYTES:
                    raise PackError("The pack is larger than 200 MB")
        try:
            return web.json_response({"pack": await installed_packs.stage(bytes(data), check_sound, link)})
        except installed_packs.OldPack:
            return web.json_response({"old": True})  # for the Friends tab, see packs.py

    @routes.post("/api/sound-packs/add")
    async def add(request: web.Request) -> web.Response:
        installed_packs.add(str((await request.json()).get("id", "")))
        on_change()
        return state()

    @routes.put("/api/sound-packs/added/{id}")
    async def change(request: web.Request) -> web.Response:
        body = await request.json()
        installed_packs.change(request.match_info["id"], body.get("on"), body.get("over"))
        on_change()
        return state()

    @routes.delete("/api/sound-packs/added/{id}")
    async def remove(request: web.Request) -> web.Response:
        installed_packs.remove(request.match_info["id"])
        on_change()
        return state()

    @routes.post("/api/sound-packs/added/{id}/update")
    async def update(request: web.Request) -> web.Response:
        """Check the pack's link for a new version now."""
        pack_id = request.match_info["id"]
        link = dict(installed_packs.linked()).get(pack_id)
        if not link:
            raise PackError("This pack was added from a file. Add the new file to update it.")
        try:
            data = await packs.download(link)
        except Exception as e:
            raise PackError(f"Couldn't check its link: {e}") from e
        changed = await installed_packs.update(pack_id, data, check_sound)
        if changed:
            on_change()
        return state(changed=changed)

    @routes.post("/api/sound-packs/added/{id}/copy")
    async def copy(request: web.Request) -> web.Response:
        """Rules of an added pack to make your own, their sounds now in your library. The editor saves the rules."""
        rules = strings((await request.json()).get("rules"))
        return web.json_response({"rules": await asyncio.to_thread(installed_packs.copy_sounds, request.match_info["id"], rules)})

    app.add_routes(routes)
