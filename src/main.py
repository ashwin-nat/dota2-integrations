import argparse
import asyncio
import copy
import json
import logging
import threading
import urllib.request
import os
import sys
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import aiofiles
from pydantic import ValidationError

RULES_PATH = Path("rules.json")

from src import dota_setup, osutil, packs, sharing, stats, translate, tray
from src.config_ui import setup_config_ui
from src.ingress.http_server import BASE_URL, PORT, PortInUse, serve
from src.log_setup import setup_logging
from src.recorder import Recorder
from src.rules import RulesConfig, compile_rules
from src.rules.config import event_key_of
from src.rules.actions import ActionExecutor, SoundExecutor
from src.rules.actions.sound import CLIP_PLAYED_KEY
from src.rules.bus import EventBus
from src.rules.uses_monitor import USES_KEY
from src.sound import SoundManager
from src.state.events import GAME_ENDED_KEY, event_key
from src.state.store import GameState

logger = logging.getLogger(__name__)


def _exception_handler(loop: asyncio.AbstractEventLoop, context: dict) -> None:
    exc = context.get("exception")
    msg = context.get("message", "")
    # Suppress debugger-induced noise: pausing execution leaves the socket in a
    # state where IOCP accept() fails with WinError 64, and aiohttp's
    # _request_factory is None because the handler hasn't resumed yet.
    if isinstance(exc, OSError) and getattr(exc, "winerror", None) == 64:
        return
    if isinstance(exc, TypeError) and "'NoneType' object is not callable" in str(exc):
        return
    if "Accept failed on a socket" in msg:
        return
    loop.default_exception_handler(context)


DEBUG_EVENT_HISTORY = 100


async def main(
    record: bool = False,
    debug: bool = False,
    dump_filter: bool = False,
    on_stop: Callable[[Callable[[], None]], None] | None = None,
) -> None:
    asyncio.get_event_loop().set_exception_handler(_exception_handler)

    sharing.load()
    try:
        # A missing sound only logs: Google Drive may not have mounted yet, or a friend's file is gone
        rules_config = RulesConfig.load(RULES_PATH, allow_missing_sounds=True)
    except ValidationError as e:
        for err in e.errors():
            logger.error(f"rules.json: {err['msg'].removeprefix('Value error, ')}")
        logger.error("Fix or remove those rules in rules.json, then start again")
        raise SystemExit(1)

    queue: asyncio.Queue[dict] = asyncio.Queue()
    # Set by the editor's power button, or the tray icon's Quit (from its own thread)
    stop = asyncio.Event()
    if on_stop:
        loop = asyncio.get_running_loop()
        def request_stop() -> None:
            if not loop.is_closed():
                loop.call_soon_threadsafe(stop.set)
        on_stop(request_stop)

    # --- Rule engine setup ---
    sound = SoundManager(default_volume=rules_config.sound.volume / 100)
    bus = EventBus(history_size=DEBUG_EVENT_HISTORY if debug else 0)
    sound_executor = SoundExecutor(sound, bus, dump_filter=dump_filter)
    sound_executor.configure_filter(rules_config.sound.drop_ratio, rules_config.sound.min_interval)
    executors: list[ActionExecutor] = [sound_executor]
    executor_by_type = {e.action_type: e for e in executors}
    compiled = compile_rules(rules_config.rules, bus, executor_by_type)
    state = GameState(compiled, bus)
    use_stats = stats.UseStats(bus)
    stats_store = stats.StatsStore()
    stats_writer = stats.StatsWriter(stats_store)
    bus.subscribe(USES_KEY, use_stats.on_use, persistent=True)
    bus.subscribe(CLIP_PLAYED_KEY, use_stats.on_clip_played, persistent=True)
    bus.subscribe(GAME_ENDED_KEY, use_stats.on_game_ended, persistent=True)
    bus.subscribe(stats.MATCH_FINISHED_KEY, stats_writer.on_event, persistent=True)
    bus.subscribe(stats.CHAT_ADDED_KEY, stats_writer.on_event, persistent=True)
    chat_translator = translate.ChatTranslator()
    bus.subscribe(event_key("chat_message"), chat_translator.on_chat, persistent=True)
    bus.subscribe(event_key("chat_message"), use_stats.on_chat, persistent=True)
    counts = ", ".join(f"{n} {t}" for t, n in compiled.counts().items())
    logger.info(f"Rule engine ready: {len(compiled.monitors)} monitors ({counts})")
    # -------------------------

    def reload_rules(config: RulesConfig) -> None:
        """Recompile rules saved from the editor."""
        bus.reset()
        for executor in executors:
            executor.reset()
        state.set_compiled_rules(compile_rules(config.rules, bus, executor_by_type))
        sound.set_default_volume(config.sound.volume / 100)
        sound_executor.configure_filter(config.sound.drop_ratio, config.sound.min_interval)

    async def watch_friends() -> None:
        """Switch to the shared folder once it appears (Drive mounted late)."""
        while True:
            await asyncio.sleep(5)
            if await asyncio.to_thread(sharing.reconnect):
                # The shared folder appeared after startup (Drive mounted late): play from it now
                try:
                    reload_rules(RulesConfig.load(RULES_PATH, allow_missing_sounds=True))
                except Exception as e:
                    logger.warning(f"Could not reload rules: {e}")
                asyncio.get_running_loop().run_in_executor(None, sharing.warm_cache)

    async def publish_library() -> None:
        """Keep the shared folder's library .zip current, for friends who only have its link."""
        while True:
            folder = sharing.shared_folder()
            if folder:
                try:
                    await asyncio.wait_for(asyncio.to_thread(packs.write_library, folder), timeout=300)
                except Exception as e:
                    logger.warning(f"Could not update the shared library: {e}")
            await asyncio.sleep(30)

    async def refresh_packs() -> None:
        """Pick up new versions of packs imported from a link."""
        while True:
            # A build made for a group comes with its library link: fetch it on first run
            if (link := packs.default_library_link()) and not sharing.shared_folder() and not any(p.get("source") == link for p in packs.list_packs()):
                try:
                    record = await asyncio.to_thread(packs.import_pack, await packs.download(link), link)
                    logger.info(f"Fetched the built-in library {record['name']!r}")
                except Exception as e:
                    logger.warning(f"Could not fetch the built-in library (will retry): {e}")
            for pack in packs.list_packs():
                if not pack.get("source"):
                    continue
                try:
                    if await packs.refresh(pack):
                        logger.info(f"Pack {pack['name']!r} updated from its link")
                except Exception as e:
                    logger.warning(f"Could not check pack {pack['name']!r} for updates: {e}")
            await asyncio.sleep(30 * 60)

    async def ingest() -> None:
        while True:
            data = await queue.get()
            try:
                state.update(data)
            except Exception as e:
                timestamp = datetime.now().strftime("%Y_%m_%d_%H_%M_%S_%f")
                file_name = f"error_dump_{timestamp}.json"
                async with aiofiles.open(file_name, "w") as f:
                    await f.write(json.dumps(data, indent=2))
                logger.exception(f"Error processing update: {e} \n Dumped data to {file_name}")
            finally:
                queue.task_done()

    recorder = Recorder() if record else None
    if recorder is not None:
        logger.info("Record mode on: POST/GET http://127.0.0.1:6969/record/save writes the history to recordings/")

    tasks = [
        asyncio.create_task(ingest(), name="ingest"),
        asyncio.create_task(watch_friends(), name="friends"),
        asyncio.create_task(refresh_packs(), name="packs"),
        asyncio.create_task(publish_library(), name="library"),
        asyncio.create_task(chat_translator.run(), name="chat_translation"),
        *[asyncio.create_task(coro, name=name) for name, coro in stats_writer.workers().items()],
        *[
            asyncio.create_task(coro, name=name)
            for executor in executors
            for name, coro in executor.workers().items()
        ],
        asyncio.create_task(
            serve(
                queue,
                lambda app: setup_config_ui(app, RULES_PATH, reload_rules, sound, stats_store, shutdown=stop.set, recording=recorder is not None),
                on_started=_open_editor,
                recorder=recorder,
                state=state,
            ),
            name="http_server",
        ),
    ]

    sharing.publish_safely()
    if getattr(sys, "frozen", False) or not os.environ.get("GSI_PORT"):
        # Not for dev/test instances on other ports: they'd add configs to the real Dota
        await asyncio.to_thread(dota_setup.install_gsi_config, PORT)
    for task in tasks:
        logger.info(f"Registered task: {task.get_name()}")
    stopper = asyncio.create_task(stop.wait(), name="shutdown")
    done, _ = await asyncio.wait([*tasks, stopper], return_when=asyncio.FIRST_COMPLETED)
    # Cancelling the server task closes the port before the process exits
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    for task in done:
        if task is not stopper and not task.cancelled() and task.exception():
            raise task.exception()  # type: ignore[misc]
    logger.info("Shut down")


def _open_editor(base_url: str, force: bool = False) -> None:
    """Open the rules editor in the default browser; the packaged app has no window of its own."""
    if not force and ("--no-browser" in sys.argv or os.environ.get("GSI_NO_BROWSER")):
        return
    try:
        webbrowser.open(f"{base_url}/ui")
    except Exception as e:
        logger.warning(f"Could not open browser: {e}")


def _app_already_running() -> bool:
    try:
        with urllib.request.urlopen(f"{BASE_URL}/api/info", timeout=2) as resp:
            return "data_dir" in json.loads(resp.read())
    except Exception:
        return False


APP_DIR_NAME = "Soundbo"
OLD_APP_DIR_NAME = "dota2-integrations"


_REMOVED_ACTIONS = ("light", "reset_light", "webhook")


def _strip_removed_actions(path: Path) -> None:
    """TEMPORARY: remove light and webhook actions, and the rules left with none, from a rules.json
    made before they were removed, after keeping a copy of it. Delete once every friend has run this version.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return  # no file, or not JSON: RulesConfig.load deals with it
    if not isinstance(data, dict):
        return
    stripped = {k: v for k, v in data.items() if k not in ("lighting", "map_colours")}
    rules, dropped = [], 0
    for rule in data.get("rules", []):
        actions = [a for a in rule.get("actions", []) if a.get("type") not in _REMOVED_ACTIONS]
        if len(actions) == len(rule.get("actions", [])):
            rules.append(rule)
        elif actions:
            rules.append({**rule, "actions": actions})
        else:
            dropped += 1
    if "rules" in data:
        stripped["rules"] = rules
    if stripped == data:
        return
    backup = path.with_name(f"{path.stem}.backup-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")
    backup.write_bytes(path.read_bytes())
    path.write_text(json.dumps(stripped, indent=4), encoding="utf-8")
    logger.warning(f"Lights and webhooks are no longer supported: removed them from {path.name}, "
                   f"with {dropped} rule(s) that had nothing else (the old file is {backup.name})")


def _merge_duplicate_triggers(path: Path) -> None:
    """TEMPORARY: fold rules on the same trigger into one, after keeping a copy of rules.json.

    Each trigger may only have one rule now. The first rule in the file is kept, and the others' sounds
    (as extra clips) are added to it. Delete once every friend has run this version.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return  # no file, or not JSON: RulesConfig.load deals with it
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        return
    kept_by_key: dict[str, dict] = {}
    kept_rules: list[dict] = []
    merged: dict[str, list[str]] = {}
    for rule in copy.deepcopy(data["rules"]):
        key = event_key_of(rule.get("monitor")) if isinstance(rule, dict) else None
        if key is None or key not in kept_by_key:
            if key is not None:
                kept_by_key[key] = rule
            kept_rules.append(rule)  # an invalid rule is kept as is: RulesConfig.load reports it
            continue
        kept = kept_by_key[key]
        _fold_actions_into(kept, rule)
        kept["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # Files from before this version still name their rules by id
        merged.setdefault(key, [kept.get("id", "?")]).append(rule.get("id", "?"))
    if not merged:
        return
    # Its own name: _strip_removed_actions runs just before and may have written a backup this same second
    backup = path.with_name(f"{path.stem}.backup-merge-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")
    backup.write_bytes(path.read_bytes())
    path.write_text(json.dumps({**data, "rules": kept_rules}, indent=4), encoding="utf-8")
    for key, ids in merged.items():
        logger.warning(f"Only one rule per trigger now: merged {', '.join(ids[1:])} into {ids[0]} ({key})")
    logger.warning(f"Merged rules on the same trigger in {path.name} (the old file is {backup.name})")


def _fold_actions_into(kept: dict, rule: dict) -> None:
    """Add the enabled sound clips of `rule` that `kept` doesn't have yet."""
    for action in rule.get("actions", []):
        if not action.get("enabled", True):
            continue
        mine = _find_action(kept, action.get("type"))
        if mine is None or not mine.get("enabled", True):
            # A disabled action wasn't doing anything: the enabled one takes its place (the backup has it)
            _replace_action(kept, mine, action)
            continue
        for clip in action.get("clips", []):
            if not any(c.get("file") == clip.get("file") for c in mine["clips"]):
                _add_clip(mine["clips"], clip)


def _find_action(rule: dict, action_type: str) -> dict | None:
    for action in rule.get("actions", []):
        if action.get("type") == action_type:
            return action
    return None


def _replace_action(rule: dict, old: dict | None, new: dict) -> None:
    actions = rule.setdefault("actions", [])
    if old is None:
        actions.append(new)
    else:
        actions[actions.index(old)] = new


def _add_clip(clips: list[dict], clip: dict) -> None:
    """Add `clip` with an equal share of the odds, scaling the others to still sum to 100.

    The same rounding as addClipVariant in the editor's app.js: largest remainders get the leftover points.
    """
    share = 100 // (len(clips) + 1)
    rest = 100 - share
    scaled = [c["probability"] * rest / 100 for c in clips]
    floors = [int(value) for value in scaled]
    left = rest - sum(floors)
    by_remainder = sorted(range(len(clips)), key=lambda i: scaled[i] - floors[i], reverse=True)
    for i in by_remainder[:left]:
        floors[i] += 1
    for c, probability in zip(clips, floors):
        c["probability"] = probability
    clips.append({**clip, "probability": share})


def _enter_app_dir() -> None:
    """Keep rules.json, sounds, configs and logs in the user's app data folder in the packaged app.

    A Finder-launched .app starts in `/`, and a downloaded .exe would litter Downloads.
    An older Windows install with rules.json beside the .exe keeps using that folder.
    """
    if not getattr(sys, "frozen", False):
        return
    if osutil.IS_WINDOWS and (Path(sys.executable).parent / "rules.json").exists():
        os.chdir(Path(sys.executable).parent)
        return
    base = osutil.app_data_base()
    if base is None:
        return
    app_dir = base / APP_DIR_NAME
    old_dir = base / OLD_APP_DIR_NAME
    if not app_dir.exists() and old_dir.is_dir():
        # The app used to be called dota2-integrations: keep everyone's rules, sounds and settings
        try:
            old_dir.rename(app_dir)
        except OSError:
            app_dir = old_dir  # e.g. a file in it is open elsewhere; try again next launch
    app_dir.mkdir(parents=True, exist_ok=True)
    os.chdir(app_dir)


def _run_with_tray(record: bool, debug: bool, dump_filter: bool = False) -> None:
    """Run the app in a background thread and the tray icon on the main thread until either quits."""
    stoppers: list = []
    failure: list[BaseException] = []
    icon = tray.make_icon(lambda: _open_editor(BASE_URL, force=True), lambda: stoppers and stoppers[0]())
    if icon is None:
        asyncio.run(main(record=record, debug=debug, dump_filter=dump_filter))
        return

    def app() -> None:
        try:
            asyncio.run(main(record=record, debug=debug, dump_filter=dump_filter, on_stop=stoppers.append))
        except BaseException as e:
            failure.append(e)
        finally:
            icon.stop()

    worker = threading.Thread(target=app, name="app")
    worker.start()
    icon.run()
    # Quit from the icon (or the Dock): let the app close its port before exiting
    if stoppers and worker.is_alive():
        stoppers[0]()
    worker.join(timeout=10)
    if failure:
        raise failure[0]


if __name__ == "__main__":
    # A windowed Windows build has no console: give libraries that print (yt-dlp, pygame) somewhere to write
    if sys.stdout is None or sys.stderr is None:
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    _enter_app_dir()
    parser = argparse.ArgumentParser()
    parser.add_argument("--debug", action="store_true", help="keep recent rule events in memory so /state (and the replay stepper) can show them")
    parser.add_argument("--dump-filter", action="store_true", help="log the soundboard chattiness drop filter's state every 5 seconds")
    # TEMPORARY: recording is on by default in every build (a double-clicked exe can't take arguments).
    # Remove the default (back to action="store_true") and the CLAUDE.md note when it is no longer needed.
    parser.add_argument("--record", action=argparse.BooleanOptionalAction, default=True,
                        help="keep incoming payloads in memory; /record/save writes them to recordings/*.jsonl (default: on, temporarily)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the rules editor in the browser")
    parser.add_argument("--tray", action=argparse.BooleanOptionalAction, default=getattr(sys, "frozen", False),
                        help="show a menu bar / tray icon (default in the packaged app)")
    args = parser.parse_args()
    setup_logging()
    _strip_removed_actions(RULES_PATH)  # TEMPORARY, see its docstring
    _merge_duplicate_triggers(RULES_PATH)  # TEMPORARY, see its docstring
    try:
        if args.tray:
            _run_with_tray(args.record, args.debug, args.dump_filter)
        else:
            asyncio.run(main(record=args.record, debug=args.debug, dump_filter=args.dump_filter))
    except PortInUse:
        # Double-clicking the app again is the usual cause: show the running one instead
        if _app_already_running():
            logger.info(f"Soundbo is already running at {BASE_URL}; opening its editor")
            _open_editor(BASE_URL, force=True)
            sys.exit(0)
        logger.error(
            f"Port {PORT} is used by another program. Close it, or set GSI_PORT to a free port "
            "(and change the port in Dota's gamestate_integration config to match)."
        )
        sys.exit(1)
