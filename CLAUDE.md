# CLAUDE.md

## Project

Dota 2 GSI (Game State Integration) receiver. Accepts raw POST payloads from the Dota 2 client, holds the latest snapshot in memory, and drives a rule engine that triggers sound/lighting actions on game events.

## Tech Stack

- Python 3.13
- `asyncio` — async runtime
- `aiohttp` — HTTP server
- `pydantic` — rule/action config validation
- `uv` — dependency and environment management
- `yt-dlp` — fetches audio from video links for the soundboard
- `lameenc` — encodes soundboard clips to MP3
- `aiosqlite` — the use stats database (`stats.db`)

## Running

```bash
uv run python -m src.main
```

Tests: `uv run pytest`.

Listens on `http://127.0.0.1:6969` (override with the `GSI_PORT` env var). Dota 2 sends POST requests to `/`.

A browser rules editor (formerly "Rule Forge"; the app is now called Soundbo) is served on the same port at `http://127.0.0.1:6969/ui`. Each save validates with `RulesConfig`, writes `rules.json`, and hot-reloads the rules (`reload_rules` in `main.py`); only lighting vendor/enabled changes need a restart.

The editor's Soundboard tab (`src/config_ui/soundboard.py`) keeps clip details in `soundboard.json` and saves each change immediately, separately from the rules. The browser decodes the source at 44.1 kHz and trims it to `MAX_CLIP_SECONDS` (5.2 s, as in Discord), then uploads a 16-bit WAV. The server encodes it to MP3 with `lameenc` as `media/<clip name>.mp3`, so clips appear in the rule sound pickers. Renaming a clip renames the file and rewrites matching `play_sound` actions in `rules.json`; deleting it disables them (`retarget_rules`). On startup, clips from the first version (WAVs in `media/soundboard/`) are converted. Links are fetched server-side with yt-dlp (`POST /api/soundboard/fetch`, audio only, no ffmpeg needed), and the raw audio is returned for trimming in the browser. YouTube needs a JS runtime (deno or node, whichever is installed); an age-restricted video is retried with the cookies of Chrome, Edge, Firefox or Brave on the machine, else it fails with a message asking the user to sign in to YouTube in one of them.

The editor saves rules by itself (the "Auto save" and "Undo" sections of `app.js`; there is no Save button): every edit calls `markDirty()`, which saves 1.2 s after the last click or key. `GET /api/config` returns the file's version as an `ETag` and a save sends it as `If-Match`; if `rules.json` changed since (another tab, a clip rename), the PUT returns 409 with the newer rules, and `merge(base, next)` combines them per rule, keeping what this tab changed, before saving again. A focused tab also checks for newer rules. `merge` edits the config objects in place (`adopt`), because the inspector's inputs point at them. A rule the app refuses (a half-typed webhook) is held back at its saved version while the rest is saved, with the reason behind the status text. Undo steps are before/after snapshots applied with the same `merge`, so undoing one keeps later edits. Call `recordUndo()` before and after a big change to make it a step of its own (`toastUndo`).

Sharing with friends (`src/sharing.py`, editor API in `src/config_ui/sharing_routes.py`): settings live in local `sharing.json` (folder, name, a device id that stops two people publishing under one name). With a folder set, `media/<file>` references resolve to `<folder>/media/` through `src/media.py` (`resolve`, `media_dir`, `media_ref`); always store `media/<name>` in rules and clips, never a resolved path. `publish()` writes `<folder>/people/<name>.json` (rules without webhooks, plus soundboard clips) on startup, on each rules save and on each soundboard change. Friends' rules are only shown in the Friends tab, to copy into your own rules (there is no "follow" that plays their sounds); with "Only differences" on (default, one setting for all friends) the tab hides rules where you already have the same trigger and sound files (volume and odds ignored). Joining or leaving a folder copies sounds with `_bring_media`, which renames a same-name-different-content file and rewrites rules.json and soundboard.json to match.

Rule lists (All rules, and each friend's in the Friends tab) are split into foldable groups by hero and type (`groupRules` / `sortRules` in `app.js`), with group and sort choices kept in the browser's `localStorage` (`soundbo.lists`). Friends' lists default to newest first, and each group has a button that copies its rules you don't have, and "Replace all", which also swaps your sounds for theirs on triggers you both have. Both take one sound rule per trigger, since a friend may have several and they would play over each other. "Newest" uses `Rule.updated`, which the editor's save stamps on new and changed rules (`RulesConfig.stamp_updated`); rules without it count as older, in file order.

Switchable sound packs (`src/sound_packs.py`, API in `src/config_ui/pack_routes.py`, the editor's Sound packs tab and top bar Packs menu) are themed sets of your rules such as "Metal"; don't confuse them with the whole-setup `.zip`s of `src/packs.py` below. `sound_packs.json` keeps `mine` (your share of each pack: `rules` as `{id, files}`, where empty `files` means all the rule's sounds, also ones added later, plus `files`, loose sounds that count wherever they are played), `friends` (what friends published as last seen, so an off pack stays off while Drive isn't mounted; refreshed by `watch_friends`) and `off` (local only, never published). Packs follow the rules: `main.py` calls `sound_packs.set_rules` at startup and on every reload, `_covers` works out which rules and sounds a pack has right now, and a deleted rule's id is kept (harmless) so undoing brings it back. `published()` writes each rule's trigger and sounds to your people file, plus `files` with every sound for versions from before packs had rules; a friend's pack covers your rules with one of its sounds on the same trigger (`trigger_key` in `rules/config.py`, which must agree with `sameMonitor` in `app.js`; a test runs both). Packs with the same name ignoring case are shown as one, and each person can only remove what they added. Anything in an off pack is muted as (rule id, sound) pairs: `SoundExecutor.set_muted` skips them, so a rule's other variants take their odds, and a fully muted rule is skipped before the burst and chattiness filters. Soundboard clicks and previews always play. In the editor, packs are made from existing rules: "Select for a pack" in All rules (`S.picking`), "Make pack" on a rule group, the ideas on the Sound packs tab (`packIdeas`: per friend copied from, taken from the `Friend/` prefix of copied rule ids, items, events, biggest heroes), and the pack editor (`openPackEditor`). The overview the API returns lists `members` (your rules in the pack, worked out by the app, not the editor), `sounds` and friends' `triggers`. Changes save at once, separately from the rules.

Packs from other people (`src/installed_packs.py`, same API file): "Share" on one of your packs makes a `.zip` (`build`, `format` 2) of its rules and sounds: sound actions only, rule ids without the friend's name they were copied from, and a rule with only some sounds in the pack gets their odds scaled to 100 (`sound_packs._only`). `SoundPack.about` keeps the pack's permanent `id` and the author, description and credits for the next version; it is never published to the shared folder. Adding one is two steps: `stage` unpacks and checks it (size limits while unpacking, safe file names, every sound decoded, rules validated, other actions dropped, unknown triggers skipped and counted) so the editor can show and play it, and `add` makes it play. Files live in `installed_packs/<id>/<version>/`, never in `media/`; each version has its own folder because `SoundManager` caches sounds by path, and `load` clears folders that were never added. `installed_packs/packs.json` holds on/off, `over` ("Play over my sounds") and the link, checked every 30 minutes by `refresh_packs` (only a newer `created` is taken). The rules are compiled next to yours (`merge_packs` in `main.py`) and never written to rules.json; their ids are `pack:<id>/<rule>`. `merge` picks one winner per trigger: packs with `over`, then your own sounds (ones in an off pack don't count), then packs in the order added, then friends' packs you use. "Play these too" on a pack friends have (`sound_packs.using`, `friends_rules`) plays their rules from what they publish (`clips` per trigger), without copying. Old `format` 1 files raise `OldPack` and go to the Friends tab.

Whole-setup exports as `.zip` files (`src/packs.py`) are the no-install alternative: `export_pack` zips `pack.json` (rules without webhooks, plus soundboard clips) and the sounds they reference. `import_pack` unpacks into the media folder, renaming clashing sounds and recording `files` (original name to stored name) so a later update overwrites its own files instead of piling up copies. Packs are stored in `packs/<id>.json` and re-downloaded from their `source` link every 30 minutes (`refresh_packs` in `main.py`). `download_url` turns Google Drive and Dropbox share links into direct downloads.

Admins and listeners: `packs.write_library` (run every 30 s by `publish_library` in `main.py` while a shared folder is set) writes `<folder>/Soundbo library.zip` (an old `Rule Forge library.zip` is renamed in place, keeping its Drive id and link). It merges everyone's sound rules (lights dropped, duplicates removed) and clips, and builds byte-identical zips from identical contents (fixed zip timestamps, `created` = newest `updated` among people). A copy is only replaced by a newer `created` (or more sounds), so two admins' apps don't overwrite each other, and it is written in place so Drive keeps its file id. Listeners import it as a pack from its link. `src/drive.py` finds a Drive folder from its link: `.shortcut-targets-by-id/<id>/<name>` for shared folders, and the `com.google.drivefs.item-id#S` xattr on macOS for your own (also used for invite links). `POST /api/sharing/join` joins from a folder link or reports `no_drive` / `not_added` (the editor polls it); `GET /api/sharing/invite` returns the folder and library links and whether the library link opens without signing in.

Packaged app: `_enter_app_dir` uses `Application Support/Soundbo` (macOS) or `%APPDATA%\Soundbo` (Windows, unless rules.json sits beside the .exe), first renaming a `dota2-integrations` folder from before the rename. `--tray` (on by default when frozen) runs the asyncio app in a thread and a pystray icon on the main thread (`src/tray.py`); Quit and the power button both end both. On macOS a clicked Dock icon reopens the editor. `dota_setup.install_gsi_config` writes the GSI cfg into every Dota install found through Steam's libraryfolders.vdf, unless a cfg there already targets this port; it is skipped for dev instances with `GSI_PORT` set. `packs.default_library_link()` (`src/library_link.txt`, written by the Build workflow's `library_link` input, or `GSI_LIBRARY`) is fetched and followed on first run.

Uploads never overwrite a different file (`unique_path`) and are decoded with pygame first (`SoundManager.check`), so a broken file is rejected at upload rather than failing mid-game. A second launch finds the port taken (`PortInUse`), and if the running process is this app it opens that editor and exits. Sound files are checked for existence on every `RulesConfig` validation, enabled or not: a missing sound makes the editor's save fail and `publish()` refuse to write. The running app loads with `RulesConfig.load(path, allow_missing_sounds=True)` (startup and every reload), which logs missing sounds instead, so it still starts when Google Drive mounts late or a friend's file is gone; `sharing.reconnect()` (polled by `watch_friends`) switches to the shared folder once it appears. Renaming a soundboard clip copies the file when sharing is on, so friends' copied rules keep the old name; changing shared folders brings the sounds from the current media folder. Deleting a soundboard clip removes it from the sound actions that play it; the first remaining clip takes its odds, and an action with no clips left is removed (logged per rule, `retarget_rules`). The file itself stays in the library, so other rules and friends keep working. In the inspector, every trigger with a rule has a red "Delete" button, which removes only rules, with no confirm box since it can be undone. Copying a friend's rule in the editor is all-or-nothing and refused if its sound isn't in your library. `SoundExecutor` still skips a file that vanishes mid-game.

Chat translation (`src/translate.py`): non-English chat is detected (`lingua`, English plus Russian, Spanish, Tagalog and Chinese (`Detector.SUPPORTED`), needs >= 8 characters (`Detector.MIN_LENGTH`) and >= 0.5 confidence, so slang like "gg wp" is skipped) and translated to English offline, then logged as `Chat [team] player 3 (ru->en): ...` after the original line (`ChatTranslator.on_chat` also does the plain chat logging) and published as `ChatTranslated` under `CHAT_TRANSLATED_KEY` (`chat:translated`), which carries the original message. `UseStats` and `LiveMatch` subscribe to both the chat and its translations. The Argos library is not used (it pulls in torch): `ctranslate2` + `sentencepiece` run the Argos `<lang>->en` packages directly, extracting only `model/` and `sentencepiece.model`. Spanish is pinned to the 1.0 package (`PINNED_LINKS`): the index's 1.9 has a `bpe.model` tokenizer instead, which `Model` can't run. A pack is ~150 MB and is downloaded on first sight of that language into `translate_models/` (gitignored); messages arriving during the download are queued (5 per language) and translated once it is ready, and a failed download retries after 10 minutes. `ChatTranslator.on_chat` only queues (bus handlers must not block); `run()` is the worker task in `main.py`.

Use stats: `UsesMonitor` (`src/rules/uses_monitor.py`) is a built-in monitor (`MonitorType.USES`, not in `AnyMonitor`, so never in rules.json) that `compile_rules` always adds to `CompiledRules.builtin`, which `evaluate_all` and `clear_all` run like rule monitors. It publishes a `Use(kind, name, hero)` event under `USES_KEY` (`stats:uses`) for every spell or item use. Inside, it builds a `COOLDOWN_STARTED` monitor (the same classes rules use, so Blink/BKB/wards/Charge of Darkness/Invoker behave the same) on a private bus for every non-passive ability and cooldown item seen this match; one that appears after its first update is first shown a frame without it, so an Invoker spell invoked and cast between updates counts. Items without a cooldown (Tango, Salve) aren't counted. `SoundExecutor` publishes `ClipPlayed(file, rule_id)` under `CLIP_PLAYED_KEY` (`stats:clip_played`) after each clip it actually plays (not burst-dropped, filtered or missing). `UseStats.on_use` and `on_clip_played` (`src/stats.py`, persistent bus subscribers) count each match in memory, keyed by `Event.match_id` (the bus stamps every event with the match id `GameState` sets, like game and clock time); clips are kind `clip` in the same `uses` table. At post-game its summary is logged and it is published as a `MatchFinished` event under `MATCH_FINISHED_KEY` (`stats:match_finished`), on `GAME_ENDED_KEY` (`event:game_ended`, a `GameEnded(matchid, timestamp)` event `GameState` publishes once per match on its first `POST_GAME` update, `timestamp` being the game client's `provider.timestamp`, so the match's `ended_at` is the real time even for a replayed recording; post-game lasts about 8-17 updates). `StatsWriter` (shaped like the action executors: `on_event` only queues, its worker from `workers()` does the write) saves it with `StatsStore.save` into `stats.db` (SQLite through `aiosqlite`, tables `matches` and `uses`), replacing an earlier copy of the same match (a replayed recording). Only post-game writes: a match left before it (abandoned, app stopped or restarted, a new match started) is dropped. Match id `0` (demo mode, hero practice) is not counted. `UseStats.on_chat` also keeps the match's chat from hero selection on (GameState stamps events with the frame's match id as soon as it changes, and clears the bus clock until pre-game), saved in the `chat` table with the in-game clock (chat's `game_time` counts from match load; `game_time - clock_time` is constant from pre-game on, so it is converted at post-game, negative before the horn). Chat goes on after the first post-game update ("gg"), so a message for the match just published is emitted as `ChatAdded` under `CHAT_ADDED_KEY` and appended by `StatsWriter`. Translations are saved in the `language` and `translation` columns (`StatsStore._connect` adds them to an older database); one that arrives after the match was published follows as `TranslationAdded`. Chat only names a player id (0-4 Radiant, 5-9 Dire; your own is `team_slot`, +5 on Dire); which hero each played comes from OpenDota (`src/opendota.py`, `players[].player_slot` 0-4 / 128-132), along with everyone's result, damage and healing (GSI never sends damage) and how your damage ranks on that hero (`parse_match`). It is looked up by `GET /api/stats/<matchid>/players` the first time the editor shows that match (the Stats tab also fetches the 20 newest for Won / Lost) and saved as JSON in `matches.opendota` once OpenDota has it (an older `players` table may still exist, unused). `matches.details` is your own end result as `LiveMatch` had it (map, player, hero, items, GPM/XPM history), emitted as `MatchDetails` under `MATCH_DETAILS_KEY` on its first post-game update, right after `MatchFinished`. The editor's Stats tab (`renderStats` in `app.js`) reads `GET /api/stats` (`src/config_ui/stats_routes.py`) when opened, so it shows finished matches: total tiles and ranked bars of spells, items and sounds, and the match list. One match (`statMatch`) also shows how it ended with the Live tab's panels (`matchResult` shapes `details`, or OpenDota's numbers for a match from before they were saved, like a live match), the damage scoreboard (`scoreboard`) and its chat (clock, hero icon and the player's Steam name from OpenDota, channel, message); each match linking to `https://www.opendota.com/matches/<id>`.

Live tab: `LiveMatch` (`src/live.py`) keeps the match going on now in memory: the `ingest` task passes it every payload after `GameState`, and spell, item and clip counts, chat and translations come from the bus. `GET /api/live` returns it, without account details. Unlike the stats it includes demo mode, and the last match stays up until another starts. It keeps a GPM and XPM point every 15 in-game seconds for the chart. The editor (`renderLive` in `app.js`) asks once a second, only while the tab is open and visible, and `updateLive` replaces only the parts whose data changed, so the chat's scroll position and chart hover survive. GSI only describes your own hero (Dota writes no local file listing the others either), so during a match others in the chat are shown by Dota's player colour. Once it ends, `lookUpLivePlayers` asks OpenDota (through `/api/stats/<id>/players`) every 20 s, for up to 15 minutes, for everyone's name, hero and damage (the same `scoreboard`); `chatWho` draws them here and in the Stats chat. A finished match also gets a "See match stats" button to its Stats page. `buyback_cooldown` is the game time buyback is ready again. `gold_from_hero_kills` already includes `gold_from_shared` (checked on four recorded matches), so `GOLD_SOURCES` subtracts it. The Farm panel's "last 5 min" gold and XP rates (`recentRates`) come from the difference in average times clock, since GSI only sends match averages, and are compared with the benchmarks over the same 5 minutes. `sounds` is the last 50 clips played with the rule that set each off. The editor opens on this tab during a match, and switches to it once per match when its window regains focus, unless something is selected, unsaved or open (`isNewMatch` / `showNewMatch`); demo mode doesn't trigger it.

Expected stats on the Live tab: the Farm panel (`farmPanel` in `app.js`, also on a finished match) sets last hits, denies, GPM and XPM beside an average player of that hero at that minute (`expectedStats`, from 2:00 on), with a bar growing right of the middle line when ahead and left when behind. The numbers are in `static/benchmarks.json`, made by `tools/build_benchmarks.py` (about 4 minutes; run it again after a big patch or for a new hero, which shows no colours until then). It takes the level from OpenDota's per-hero benchmarks of recent matches and only the shape of the minute-by-minute curve from pro matches. Each hero has a core and a support standard, and starts on its usual one; the player's choice is kept in `localStorage` (`soundbo.roles`). Turbo has no standard of its own, so its gold and XP look high.

Requires `lighting_config_{vendor}.json` (e.g. `lighting_config_tapo.json`, auto-created on first run) and an optional `rules.json` in the project root.

## Project Structure

```
src/
├── main.py                    # entry point — wires all subsystems, runs asyncio tasks
├── media.py                   # resolves "media/<file>" to local media/ or the shared folder
├── sharing.py                 # shared-folder settings, publish own rules/clips, read friends
├── sound_packs.py             # switchable sound packs: sets of your rules, on/off per person
├── installed_packs.py         # packs from other people: build/check/add the .zip, which of them plays (merge)
├── packs.py                   # whole-setup .zip export/import, import from link, update checks, shared library .zip
├── drive.py                   # find a Google Drive folder on disk from its link; Drive ids for invites
├── live.py                    # the match going on now, for the editor's Live tab (LiveMatch)
├── translate.py               # offline chat translation (lingua + ctranslate2 Argos models)
├── dota_setup.py              # writes Dota's gamestate_integration cfg
├── tray.py                    # menu bar / tray icon for the packaged app
├── log_setup.py               # stdout + rotating file logging
├── stats.py                   # counts spell / item uses and played clips per match and keeps its chat (UseStats), publishes it at post-game; StatsWriter saves it to stats.db (StatsStore)
├── opendota.py                # a finished match's players, results and damage, from OpenDota's API
├── recorder.py                # Recorder — keeps payloads in memory for --record, saves JSONL
├── ingress/
│   └── http_server.py         # POST / handler (logs and strips a top-level `note` field if present), GET /state debug dump, /record/save in record mode
├── state/
│   ├── store.py               # GameState — snapshot store; builds a StateSnapshot per update and runs every monitor
│   ├── items.py               # Items / item type parsing (EmptyItem, NoChargeItem, SingleChargeItem, MultiChargeItem)
│   ├── abilities.py           # Abilities / Ability / ChargeAbility — one dataclass per ability slot
│   ├── map.py / hero.py / player.py   # typed parsers
├── rules/
│   ├── config.py              # Pydantic models: Rule, RulesConfig, actions, and the AnyMonitor union (the one list of monitor configs)
│   ├── monitor_config.py      # MonitorType, MonitorConfig base (_create(bus, rule), takes_light_priority; build(bus, rule) wraps _create and tags the monitor's type)
│   ├── compiler.py            # compile_rules() — one monitor per rule, binds actions to executors; CompiledRules
│   ├── bus.py                 # EventBus — synchronous topic router; Event, EventType
│   ├── monitor_base.py        # StateSnapshot, Monitor ABC, StatefulMonitor (_fire / _end)
│   ├── item_monitors.py       # item / midas / blink configs + monitors (classes found by for_type/for_event/for_target)
│   ├── ability_monitors.py    # ability config + monitor (cooldown-started tracking)
│   ├── map_monitor.py         # map config + monitor (day/night, pause)
│   ├── hero_monitor.py        # hero configs + monitors: HeroAliveMonitor (killed / respawned, ends) and generic stateful HeroBoolMonitor (any HeroState bool via `field`; HeroAliveMonitor is its alive case) and HeroIntMonitor (fires when any HeroState int rises)
│   ├── hero_buff_monitor.py   # hero_buff config + monitor (permanent-buff stack gained / lost)
│   ├── periodic_monitor.py    # periodic and once configs + monitors (game clock)
│   ├── uses_monitor.py        # built-in monitor: a `Use` event for every spell / item use, for the stats
│   └── actions/
│       ├── base.py            # ActionBinding, ActionExecutor ABC
│       ├── light.py           # LightExecutor — sets/clears LightingArbiter requests
│       ├── sound.py           # SoundExecutor — queue + worker, burst drop; publishes each played clip (ClipPlayed)
│       └── webhook.py         # WebhookExecutor — queue + worker, cooldown
├── config_ui/
│   ├── routes.py              # /ui editor + /api (config get/put, media list/upload, play, catalog)
│   ├── catalog.py             # hero/ability/item names from dotaconstants, cached in .cache/catalog.json; the newest release is looked up (jsDelivr, at most every 6 h) and the cache refetched when it differs from the cached `game_version`, falling back to the cache or `PINNED_VERSION` if that fails
│   ├── soundboard.py          # soundboard clips API (create/edit/delete/play, link fetch via yt-dlp)
│   ├── files.py               # allowed audio extensions, safe_filename()
│   ├── pack_routes.py         # /api/sound-packs (make, edit, delete, switch, share; look at, add, change, remove other people's)
│   ├── sharing_routes.py      # /api/sharing (on/off, folder browser) and /api/pack(s) (export, import, refresh, remove)
│   ├── stats_routes.py        # /api/stats: every finished match with its spell, item and clip counts and chat; /api/stats/<id>/players (OpenDota); /api/live
│   └── static/                # index.html, app.js, app.css (vanilla, no build step); emoji.js (every emoji with CLDR keywords and slang aliases) is generated by tools/build_emoji.py
├── lighting/                  # LightingArbiter, LightingController, vendor drivers (tapo, tuya, log)
└── sound/
    └── manager.py             # SoundManager — async audio playback
tests/                         # pytest
tools/replay.py                # replay / step through recordings
tools/frames.py                # print how one ability/item/hero block changes across a recording
tools/build_benchmarks.py      # makes static/benchmarks.json: expected last hits, denies, GPM and XPM per hero and minute
tools/check_buff_icons.py      # check every permanent_buffs.json icon loads from Valve's CDN (no fallback in the editor)
```

## Key Design Decisions

A block diagram of the live flow (ingress, rule engine, actions) is in `docs/architecture.md`.

- **No schema assumptions on raw state** — GSI payload is stored as an opaque `dict`; typed state (`Items`, `MapState`) is parsed alongside it.
- **Latest snapshot wins** — each `state.update(data)` fully replaces the previous state.
- **Transport-agnostic state layer** — `GameState` has no aiohttp dependency.
- **Queue handoff** — the HTTP handler only pushes payloads onto an `asyncio.Queue`; the `ingest` task is the single writer that calls `state.update()`.
- **Only timers run before the horn** — updates outside `GAME_IN_PROGRESS` are ignored, except `PRE_GAME` (clock about -1:30 to 0:00), which runs monitors with `runs_before_horn` (`periodic`, `once`). Earlier states (hero selection etc.) have unrelated clock values.
- **No locks** — single writer (the ingest task), multiple readers allowed.
- **Rule engine is compiled at startup** — `compile_rules()` builds one monitor per rule and registers each enabled action on its executor. No runtime routing logic.
- **The bus is a plain topic router** — `EventBus` is synchronous publish/subscribe: a monitor `emit`s (STARTED) or `retract`s (ENDED) an event key, and the executors subscribed to that key handle it, in subscription order. A handler that raises is logged and does not stop the others. The bus knows nothing about actions.
- **Executors own their action type** — `LightExecutor` sets lights on the arbiter synchronously (the arbiter commits once per update); `SoundExecutor` and `WebhookExecutor` put work on their own queue, drained by async workers (`workers()`), so `update()` never does I/O.
- **One monitor per rule, keyed by rule id** — each rule publishes under its own bus key (its id; config validation rejects duplicate ids), so two rules on the same trigger just get separate monitors and every action runs once. The compiler also accepts rules that never went through `RulesConfig` (e.g. rules built in code), as long as their ids are unique.
- **First-look events are silent** — `Monitor.run(snap)` (what the compiler calls; it wraps `evaluate`) marks every event a monitor publishes during its first update since startup, a rules reload or `reset()` (match change) as `Event.initial`: the state was already true (starting items, day/night), nothing happened. `SoundExecutor` skips initial events; lights and webhooks still run, since day/night colour needs the starting state. "First" means the monitor's first update, not the first one carrying the data it needs. The burst drop in `SoundExecutor` stays as a backstop.
- **Monitors are self-contained** — each monitor module holds its config model (with `_create(bus, rule)`) and its monitor class. Every monitor is constructed with `(rule, bus)` and reads its settings from `rule.monitor`. All monitors take one `StateSnapshot` (`items`, `prev_items`, `abilities`, `hero`, `player`, `map`) and return early if the part they need is missing.

## State API (`src/state/store.py`)

```python
GameState(compiled_rules, bus, light_arbiter)  # all required, wired once at startup
state.update(data)               # -> None              replace snapshot, run rule monitors
state.version()                  # -> int               monotonic counter, increments on every set
state.items                      # -> Items | None       parsed item slots
state.abilities                  # -> Abilities | None   parsed ability slots (ability0..abilityN)
state.map                        # -> MapState | None    parsed map state
```

## Rule Engine (`src/rules/`)

Rules are loaded from `rules.json` (array of `Rule` objects) and compiled once at startup.

### Monitor types

| `type`   | Config model         | Events                                          |
|----------|----------------------|-------------------------------------------------|
| `item`   | `ItemMonitorConfig`  | `COOLDOWN_READY`, `COOLDOWN_STARTED`, `ITEM_ACQUIRED`, `ITEM_LOST` |
| `midas`  | `MidasMonitorConfig` | `CHARGED` (0→1 charge), `OVERCHARGED` (→2 charges) |
| `blink`  | `BlinkMonitorConfig` | same events as `item`, target fixed to `item_blink` (its own editor card; uses the item classes) |
| `map`    | `MapMonitorConfig`   | `DAYTIME_STARTED`, `NIGHTTIME_STARTED`          |
| `hero`   | `HeroMonitorConfig`  | `HERO_KILLED`, `HERO_RESPAWNED` (`HeroAliveMonitor`) |
| `ability`| `AbilityMonitorConfig` | `COOLDOWN_STARTED` (any rise in cooldown, or a drop in charges; see below) |
| `periodic`| `PeriodicMonitorConfig` | fires when the game clock passes `k*period + offset` (`period` ≥ 1 s, `offset` -59..59, default 0; optional `min_time` / `max_time` clock seconds, inclusive, limit which triggers fire) |
| `once`   | `OnceMonitorConfig`  | fires once per match when the game clock reaches `time` seconds (may be negative) |
| `hero_bool` | `HeroBoolMonitorConfig` | active while a `HeroState` bool `field` equals `value` (default true), from the change to it; the editor offers Aghanim's Scepter and Shard under Game events. `event` is computed (`AGHANIMS_SHARD_TRUE`) and serialized so the editor matches triggers like the others |
| `hero_int` | `HeroIntMonitorConfig` | fires the moment a `HeroState` int `field` is higher than in the previous update, ends on the next one (a moment). The editor offers Buyback used (`buyback_cooldown`, event `BUYBACK_COOLDOWN_RISES`) under Game events. `buyback_cooldown` is a game-time stamp, not a countdown: it jumps 0 -> ~3000 in the frame the buyback is bought and stays there, so only a rise means anything. `alive` flips True in the same frame, so a respawn rule fires then too |
| `hero_buff` | `HeroBuffMonitorConfig` | fires the moment the stack count of one permanent buff (`buff`, a modifier name from `hero.permanent_buffs`, parsed to `HeroState.permanent_buffs: dict[str, int]`) changes, ends on the next update (a moment). `event` is `STACK_GAINED` (a rise) or `STACK_LOST` (a fall). The backend does not know which buffs can drop; the editor decides that (it takes Dota knowledge). Its buffs come from `src/config_ui/static/permanent_buffs.json` (`key`, `name`, `tooltip` (hover text on the grid), `description` (shown in the inspector), `kind` monotonic = gained only / bidirectional = gained and lost, `icon` as `ability:<name>`, `item:<name>` or `hero:<name>` for buffs with no ability icon), so tracking a new buff is a data change. They have their own "Permanent buffs" tab: one icon per buff, with a "Stack gained" tab (and "Stack lost" for bidirectional ones) in the inspector A missing key counts as 0, a gap spanning several steps fires once, the first update only records the count |

In the editor, periodic and once rules are "Reminders" under Game events; a "Repeats" toggle switches a reminder between the two (off shows just the target game time). Repeating ones have presets (stack camps, bounty, power and wisdom runes, lotus) or a custom timer, with "every", an early/late shift (offset), "from" / "until" (`m:ss`) and a preview of the first play times. Each reminder is its own rule (`reminder_<preset>`); the compiler keys periodic monitors per rule, so two reminders on the same schedule each fire, and `sharing._trigger` keys them by schedule. `periodic` monitors (`periodic_monitor.py`) use `map.clock_time`, which starts negative but never goes backwards. A trigger fires when it lies in (previous clock, current clock]; a gap spanning several triggers fires once, and the first update after start or a match change only records the clock.

`ability` monitors take a `target` — the internal ability name from the GSI `abilities` block (e.g. `spectre_reality`), so no ability list is maintained in code. Dota sometimes adds a seasonal or ability draft tag to names, at the end (`axe_berserkers_call_dc`) or in the middle (`largo_dc_catchy_lick`), so `Abilities.find` also matches the name with its tag removed (`_strip_tag_from_name`; the tags are the `_ABILITY_NAME_TAGS` list, `dc` and `ad`, add new ones there). Only known tags, not any `target_*`, because some abilities turn into `<name>_<something>` in place while active and that must stay a transform. They only track learned abilities (`level > 0`) and ignore `max_cooldown` (the game reports it unreliably). Choosing an ability that actually has a cooldown is the rule author's responsibility.

### Action types

| `type`         | Fields                  | Notes                                      |
|----------------|-------------------------|--------------------------------------------|
| `play_sound`   | `clips: [{file, probability, volume}]` | Integer probabilities must sum to 100; one clip is picked by weight (a plain sound is one clip at 100) |
| `light`        | `r`, `g`, `b` (0–255)  |                                            |
| `reset_light`  | _(none)_                | Restores day/night colour from `map_colours`; forbidden on map monitors |
| `webhook`      | `endpoints: [{url, api_key, auth_type, timeout, cooldown}]` | Every endpoint is called when the rule fires; cooldown is per endpoint. |

A rule holds at most one action of each type (`Rule.one_action_per_type`): several sounds are `clips` (variants) of one `play_sound`, several webhooks are `endpoints` of one `webhook`. Separate rules on the same trigger are still allowed.

### `rules.json` format

`rules.json` can be either a plain array (legacy) or an object with a `rules` key and optional `map_colours`:

```json
{
  "map_colours": {
    "day":   { "r": 255, "g": 220, "b": 100 },
    "night": { "r":  30, "g":  30, "b": 100 }
  },
  "rules": [
    {
      "id": "midas-overcharged",
      "monitor": { "type": "midas", "event": "OVERCHARGED" },
      "actions": [{ "type": "light", "r": 255, "g": 180, "b": 0 }]
    },
    {
      "id": "midas-charged",
      "monitor": { "type": "midas", "event": "CHARGED" },
      "actions": [{ "type": "reset_light" }]
    }
  ]
}
```

`map_colours` is required when any rule uses `reset_light`. The plain array format remains supported for configs that don't use `reset_light`.

Ability monitors follow an ability that transforms in place (Centaur's `centaur_work_horse` becomes `centaur_mount` in the same slot while active): they remember the target's slot, and the target's name vanishing from a slot while it was ready counts as the cooldown starting (fired once; the later revert does not fire again). That only counts when exactly one new name appeared that frame and it was not in any slot the frame before, so Invoker's rolling slot shifts and Kez's/Largo's stance switches (several slots renamed at once) do not fire.

Charge of Darkness has its own subclass (registered with `target=`, like Blink and BKB; see "Adding a monitor"): the game restarts its cooldown when the hero arrives, which the generic rule below would read as a second cast, so only a jump from 0 counts.

Ability cooldowns fire on any rise in `cooldown`, not only 0 -> >0, because frames arrive about 1 s apart and a short cooldown recast the instant it comes up can jump 1 -> 3 without a zero frame. Abilities with charges (Shrapnel, Demonic Purge) parse as `ChargeAbility` (`charges`, `max_charges`, `charge_cooldown`); for them `cooldown` doesn't track the recharge, so a cast is a drop in `charges`, and the monitor is active while a charge is recharging.

## Record, replay and debugging

**Temporary, to be removed:** recording is on by default in every build (`--no-record` turns it off; `--record` is a `BooleanOptionalAction` with `default=True` in `main.py`), because a double-clicked exe can't take arguments. Restore `action="store_true"` and delete this note when it is no longer needed. When on, the app keeps every payload in memory; `GET /record/save`, or the editor's "Save recording" button (shown only in this mode, it asks for a file name first), writes `recordings/gsi_*.jsonl` (`{"ts", "data"}` per line, optional `"note"`). `/record/clear` (also a button in the editor) empties the buffer and returns `{count}`. `tools/replay.py <file>` POSTs a recording to a running app (`--speed`, `--instant`), and `--step` is an interactive stepper (start the app with `--debug` to see fired events) (next N frames, run to next change, diff, state dump, `note` to annotate). Notes live in `<file>.notes.json` keyed by `ts` and are injected into the POSTed JSON as a top-level `note`, which the app logs and strips. `GET /state` returns `{version, raw, events}` after draining the ingest queue (`events` = bus `published` count plus, only when started with `--debug`, the last 100 events; the stepper's `c` stops on new ones and prints them as `FIRED`). Rule ids are not in events; for those check `logs/dota2-integrations.log` for `rule='<id>' ... ->` lines. See the `dota-replay` skill (`.agents/skills/dota-replay/`) for the workflow. When a monitor misbehaves, reproduce it from a recording and inspect the per-frame diff first; the skill has a debugging checklist. Rules with no enabled actions are skipped at compile time, so use a harmless action (e.g. a light) when reproducing a bug.

## Adding a monitor

One new module with the monitor's config model (a `MonitorConfig` subclass: `type`, fields, `_create(bus, rule)`, and `takes_light_priority = False` if its lights are the baseline) and its monitor class (`Monitor`, `StatefulMonitor` or `TargetedStatefulMonitor`, `evaluate(snap)` + `clear()`). Then add its `MonitorType` value in `monitor_config.py` and its config class to the `AnyMonitor` union in `config.py`. Nothing else changes: the compiler calls `rule.monitor.build(bus, rule)`.

When one config has several events (item, midas, blink, ability), the config subclasses `TargetedMonitorConfig` (in `monitor_base.py`; it has `target`, `event` and the shared `_create`), and each monitor class says which event it handles with class fields (`for_type = MonitorType.ITEM`, `for_event = "COOLDOWN_READY"`). A fixed target (Midas, Blink) is a `Literal` field with `Field(default, exclude=True)`, so it is never saved; Blink sets `uses_classes_of = MonitorType.ITEM` to use the item classes. `_create` calls `monitor_class(type, event, target)`, which finds the class among `Monitor`'s subclasses (there is no registry dict). `for_target = ("item_blink",)` is a tuple of the item or ability names a class is limited to (the three wards share `WardCooldownStartedMonitor`: a use is `cooldown` 0 -> >0, since their `max_cooldown` sticks at 1 and the generic check fired every frame); other targets fall back to the class without one. Fields are inherited, so a specialised subclass sets only what differs (Blink, BKB and Charge of Darkness set just `for_target`). The fields are typed `ClassVar`s defaulting to None on `TargetedStatefulMonitor`. `__init__` and `declared_for()` assert `for_type` and `for_event` are set, and `declared_for()` also asserts a subclass changes at least one of them (no intermediate or code-sharing subclasses exist; drop those asserts if one is ever needed). `monitor_class` asserts no two classes declare the same values and that a class exists for the event. `tests/test_monitor_registry.py` checks every event a config allows has a class.

Every item-, ability- or field-specific monitor class or config type (one with `for_target`, a fixed `Literal` target, or a subclass that remaps a generic monitor, like `HeroAliveMonitor`) must have, right after its docstring's summary line, a 1-2 line "Why its own class:" (or "Why its own type:") note: what the generic monitor gets wrong for that target, citing the recording or commit if there is one. If you can't write that note, the generic monitor is probably enough.

## Build & Release

```bash
uv run pyinstaller --onefile --windowed --paths . --name Soundbo --icon src/config_ui/static/icon.png --hidden-import pystray._win32 \
  --add-data "src/config_ui/static:src/config_ui/static" src/main.py   # -> dist/Soundbo.exe
```

The `--add-data` is required: without the editor's static files the server crashes on startup. On startup the app opens the editor (`/ui`) in the default browser; pass `--no-browser` or set `GSI_NO_BROWSER=1` to skip that. The editor's power button (`POST /api/shutdown`) sets the stop event in `main()`, which cancels every task so the port is closed before the process exits.

`.github/workflows/build.yml` (manual) builds Windows (`.exe`) and macOS (`.app` for Apple Silicon, zipped with `ditto` so the bundle's symlinks and signature survive; there is no Intel build, its dependency install hung on `macos-15-intel`) from the current code as workflow artifacts. `release.yml` (manual, takes a tag) reuses it and publishes a GitHub release with the binaries plus `rules.example.json` (shipped as `rules.json`: no sounds, lighting disabled, empty actions) and a zip of `.agents/skills`. Both builds are windowed (no console) and keep data in the user's app data folder (see Packaged app above).
