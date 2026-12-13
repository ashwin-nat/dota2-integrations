from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from aiohttp import web
from pydantic import ValidationError

from src import installed_packs, osutil, sharing
from src.config_ui.catalog import load_catalog
from src.config_ui.pack_routes import setup_packs
from src.config_ui.sharing_routes import setup_sharing
from src.config_ui.stats_routes import setup_stats
from src.config_ui.files import AUDIO_EXTENSIONS, safe_filename
from src.recorder import RECORDINGS_DIR
from src.live import LiveMatch
from src.media import media_dir, media_ref, resolve, unique_path
from src.config_ui.soundboard import setup_soundboard
from src.rules.config import RulesConfig
from src.sound import SoundManager
from src.stats import StatsStore

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024

# Called with the validated config after it has been written to disk.
# Returns True when a change needs an app restart to take effect.
ReloadFn = Callable[[RulesConfig], bool]


def setup_config_ui(
    app: web.Application,
    rules_path: Path,
    reload: ReloadFn,
    sound: SoundManager,
    stats_store: StatsStore,
    live: LiveMatch,
    shutdown: Callable[[], None] | None = None,
    recording: bool = False,
    on_packs_change: Callable[[], None] = lambda: None,
    packs_playing: Callable[[], installed_packs.Merged] = lambda: installed_packs.Merged(),
) -> None:
    """Mount the rules editor at /ui and its JSON API at /api on the GSI server's app."""
    routes = web.RouteTableDef()

    @routes.get("/ui")
    async def index(_: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    def config_version() -> str:
        """Changes whenever rules.json does, so a save can tell that its editor tab was out of date."""
        return f'"{hashlib.sha1(rules_path.read_bytes()).hexdigest()}"'

    @routes.get("/api/config")
    async def get_config(_: web.Request) -> web.Response:
        return web.json_response(json.loads(rules_path.read_text(encoding="utf-8")), headers={"ETag": config_version()})

    @routes.put("/api/config")
    async def put_config(request: web.Request) -> web.Response:
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"ok": False, "errors": [{"loc": [], "msg": "Invalid JSON"}]}, status=400)
        # No awaits from here to the write, so nothing else can change rules.json in between
        if (expected := request.headers.get("If-Match")) and expected != config_version():
            # Another tab (or a clip rename) changed the rules since: the editor merges the two and saves again
            current = json.loads(rules_path.read_text(encoding="utf-8"))
            return web.json_response({"ok": False, "error": "The rules changed since", "config": current, "version": config_version()}, status=409)
        try:
            config = RulesConfig.model_validate(data)
        except ValidationError as e:
            errors = [{"loc": list(err["loc"]), "msg": err["msg"].removeprefix("Value error, ")} for err in e.errors()]
            return web.json_response({"ok": False, "errors": errors}, status=422)
        try:
            config.stamp_updated(RulesConfig.load(rules_path, allow_missing_sounds=True), datetime.now(timezone.utc).isoformat(timespec="seconds"))
        except ValueError as e:
            # rules.json on disk is broken and about to be replaced: there is nothing to compare with
            logger.warning(f"Could not tell which rules changed: {e}")
        saved = config.model_dump(mode="json")
        sharing.write_atomic(rules_path, json.dumps(saved, indent=4))
        version = config_version()
        restart_required = reload(config)
        logger.info(f"Rules updated from editor: {len(config.rules)} rules")
        # Saves are frequent and the shared folder can be slow: never hold up the game's sounds for it
        await asyncio.to_thread(sharing.publish_safely)
        return web.json_response({"ok": True, "restart_required": restart_required, "config": saved, "version": version})

    @routes.get("/api/media")
    async def list_media(_: web.Request) -> web.Response:
        folder = media_dir()
        files = sorted(
            (p for p in folder.iterdir() if p.suffix.lower() in AUDIO_EXTENSIONS and not p.name.startswith(".")),
            key=lambda p: p.name.lower(),
        ) if folder.is_dir() else []
        return web.json_response([{"file": media_ref(p), "name": p.name, "size": p.stat().st_size} for p in files])

    @routes.post("/api/media")
    async def upload_media(request: web.Request) -> web.Response:
        reader = await request.multipart()
        field = await reader.next()
        if field is None or not getattr(field, "filename", None):
            return web.json_response({"ok": False, "error": "No file uploaded"}, status=400)
        # ?name= saves the clip under the file name a rule already expects
        expected = request.query.get("name")
        name = safe_filename(expected or field.filename)  # type: ignore[union-attr]
        if Path(name).suffix not in AUDIO_EXTENSIONS:
            return web.json_response({"ok": False, "error": "Only .mp3, .wav and .ogg files are supported"}, status=400)
        folder = media_dir()
        folder.mkdir(parents=True, exist_ok=True)
        # Never overwrite a different sound (with a shared folder it may be a friend's)
        dest = folder / name if expected else unique_path(folder, name)
        tmp = folder / f".upload-{dest.name}"
        size = 0
        with tmp.open("wb") as f:
            while chunk := await field.read_chunk():  # type: ignore[union-attr]
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    f.close()
                    tmp.unlink()
                    return web.json_response({"ok": False, "error": "File is larger than 20 MB"}, status=400)
                f.write(chunk)
        try:
            await sound.check(str(tmp))
        except Exception:
            tmp.unlink(missing_ok=True)
            return web.json_response({"ok": False, "error": (
                f"{field.filename} can't be played. It may be damaged or not really an "  # type: ignore[union-attr]
                f"{Path(name).suffix} file. Try re-saving it as MP3, or add it from the Soundboard tab."
            )}, status=400)
        tmp.replace(dest)
        logger.info(f"Uploaded sound {dest} ({size} bytes)")
        return web.json_response({"ok": True, "file": media_ref(dest), "name": dest.name, "size": size})

    @routes.post("/api/play")
    async def play(request: web.Request) -> web.Response:
        body = await request.json()
        file = str(body.get("file", ""))
        path = resolve(file)
        mine = file.startswith("media/") and path.parent == media_dir()
        if not (mine or installed_packs.is_sound(file)) or not path.is_file():
            return web.json_response({"ok": False, "error": "Unknown sound file"}, status=400)
        volume = max(0, min(100, int(body.get("volume", 100))))
        try:
            await sound.play(str(path), volume=volume / 100)
        except Exception as e:
            logger.warning(f"Could not play {path}: {e}")
            return web.json_response({"ok": False, "error": f"{path.name} can't be played ({e})"}, status=400)
        return web.json_response({"ok": True})

    @routes.get("/api/catalog")
    async def catalog(_: web.Request) -> web.Response:
        data = await load_catalog()
        if data is None:
            return web.json_response({"heroes": [], "items": [], "offline": True})
        return web.json_response(data)

    @routes.get("/api/info")
    async def info(_: web.Request) -> web.Response:
        return web.json_response({"data_dir": str(Path.cwd()), "can_shutdown": shutdown is not None, "recording": recording})

    @routes.post("/api/recordings/open")
    async def open_recordings(_: web.Request) -> web.Response:
        folder = RECORDINGS_DIR.resolve()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            osutil.open_dir(folder)
        except Exception as e:
            logger.warning(f"Could not open {folder}: {e}")
            return web.json_response({"ok": False, "error": f"Can't open {folder} ({e})"}, status=500)
        return web.json_response({"ok": True})

    @routes.post("/api/shutdown")
    async def power_off(_: web.Request) -> web.Response:
        if shutdown is None:
            return web.json_response({"ok": False, "error": "Shutdown isn't available"}, status=400)
        logger.info("Shutdown requested from the editor")
        # Give the response time to reach the browser before the server stops
        asyncio.get_running_loop().call_later(0.3, shutdown)
        return web.json_response({"ok": True})

    @routes.get("/")
    async def redirect_ui(_: web.Request) -> web.Response:
        raise web.HTTPFound("/ui")

    async def no_cache_ui(request: web.Request, response: web.StreamResponse) -> None:
        # Always revalidate the editor's files so an app update shows up on reload
        if request.path.startswith("/ui"):
            response.headers["Cache-Control"] = "no-cache"

    app.on_response_prepare.append(no_cache_ui)
    app.router.add_static("/ui/static", STATIC_DIR)
    setup_soundboard(app, sound, rules_path, reload)
    setup_sharing(app, rules_path, reload)
    setup_packs(app, on_packs_change, packs_playing, sound.check)
    setup_stats(app, stats_store, live)

    @routes.get("/media/{name}")
    async def serve_media(request: web.Request) -> web.StreamResponse:
        # Looked up per request because the media folder moves when sharing is turned on or off
        path = media_dir() / request.match_info["name"]
        if path.parent != media_dir() or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    @routes.get("/installed_packs/{path:.+}")
    async def serve_pack_sound(request: web.Request) -> web.StreamResponse:
        file = f"installed_packs/{request.match_info['path']}"
        if not installed_packs.is_sound(file) or not resolve(file).is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(resolve(file))

    app.add_routes(routes)
