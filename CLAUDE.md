# CLAUDE.md

## Project

Dota 2 GSI (Game State Integration) receiver. Accepts raw POST payloads from the Dota 2 client, holds the latest snapshot in memory, and drives a rule engine that plays sounds on game events.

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

A browser rules editor (formerly "Rule Forge"; the app is now called Soundbo) is served on the same port at `http://127.0.0.1:6969/ui`. Saving there validates with `RulesConfig`, writes `rules.json`, and hot-reloads the rules (`reload_rules` in `main.py`); no change needs a restart.

The editor's Soundboard tab (`src/config_ui/soundboard.py`) keeps clip details in `soundboard.json` and saves each change immediately instead of through the Save button. The browser decodes the source at 44.1 kHz and trims it to `MAX_CLIP_SECONDS` (5.2 s, as in Discord), then uploads a 16-bit WAV. The server encodes it to MP3 with `lameenc` as `media/<clip name>.mp3`, so clips appear in the rule sound pickers. Renaming a clip renames the file and rewrites matching `play_sound` actions in `rules.json`; deleting it disables them (`retarget_rules`). On startup, clips from the first version (WAVs in `media/soundboard/`) are converted. Links are fetched server-side with yt-dlp (`POST /api/soundboard/fetch`, audio only, no ffmpeg needed), and the raw audio is returned for trimming in the browser. YouTube needs a JS runtime (deno or node, whichever is installed); an age-restricted video is retried with the cookies of Chrome, Edge, Firefox or Brave on the machine, else it fails with a message asking the user to sign in to YouTube in one of them.

Sharing with friends (`src/sharing.py`, editor API in `src/config_ui/sharing_routes.py`): settings live in local `sharing.json` (folder, name, a device id that stops two people publishing under one name). With a folder set, `media/<file>` references resolve to `<folder>/media/` through `src/media.py` (`resolve`, `media_dir`, `media_ref`); always store `media/<name>` in rules and clips, never a resolved path. `publish()` writes `<folder>/people/<name>.json` (rules with only their sound actions, plus soundboard clips) on startup, on each rules save and on each soundboard change. Friends' rules are only shown in the Friends tab, to copy into your own rules (there is no "follow" that plays their sounds); with "Only differences" on (default, one setting for all friends) the tab hides rules where you already have the same trigger and sound files (volume and odds ignored). Rules this version can't read (a trigger from a newer version) are left out of the friends' and packs' lists by the editor (`isKnown` in `app.js`), since copying one would make every save fail. Joining or leaving a folder copies sounds with `_bring_media`, which renames a same-name-different-content file and rewrites rules.json and soundboard.json to match.

Rule lists (All rules, and each friend's in the Friends tab) are split into foldable groups by hero and type (`groupRules` / `sortRules` in `app.js`), with group and sort choices kept in the browser's `localStorage` (`soundbo.lists`). Friends' lists default to newest first, and each group has a button that copies its rules you don't have. "Newest" uses `Rule.updated`, which the editor's save stamps on new and changed rules (`RulesConfig.stamp_updated`); rules without it count as older, in file order.

Sound packs (`src/packs.py`) are the no-install alternative: `export_pack` zips `pack.json` (rules with only their sound actions, plus soundboard clips) and the sounds they reference. `import_pack` unpacks into the media folder, renaming clashing sounds and recording `files` (original name to stored name) so a later update overwrites its own files instead of piling up copies. Packs are stored in `packs/<id>.json` and re-downloaded from their `source` link every 30 minutes (`refresh_packs` in `main.py`). `download_url` turns Google Drive and Dropbox share links into direct downloads.

Admins and listeners: `packs.write_library` (run every 30 s by `publish_library` in `main.py` while a shared folder is set) writes `<folder>/Soundbo library.zip` (an old `Rule Forge library.zip` is renamed in place, keeping its Drive id and link). It merges everyone's sound rules (other actions dropped, duplicates removed) and clips, and builds byte-identical zips from identical contents (fixed zip timestamps, `created` = newest `updated` among people). A copy is only replaced by a newer `created` (or more sounds), so two admins' apps don't overwrite each other, and it is written in place so Drive keeps its file id. Listeners import it as a pack from its link. `src/drive.py` finds a Drive folder from its link: `.shortcut-targets-by-id/<id>/<name>` for shared folders, and the `com.google.drivefs.item-id#S` xattr on macOS for your own (also used for invite links). `POST /api/sharing/join` joins from a folder link or reports `no_drive` / `not_added` (the editor polls it); `GET /api/sharing/invite` returns the folder and library links and whether the library link opens without signing in.

Packaged app: `_enter_app_dir` uses `Application Support/Soundbo` (macOS) or `%APPDATA%\Soundbo` (Windows, unless rules.json sits beside the .exe), first renaming a `dota2-integrations` folder from before the rename. `--tray` (on by default when frozen) runs the asyncio app in a thread and a pystray icon on the main thread (`src/tray.py`); Quit and the power button both end both. On macOS a clicked Dock icon reopens the editor. `dota_setup.install_gsi_config` writes the GSI cfg into every Dota install found through Steam's libraryfolders.vdf, unless a cfg there already targets this port; it is skipped for dev instances with `GSI_PORT` set. `packs.default_library_link()` (`src/library_link.txt`, written by the Build workflow's `library_link` input, or `GSI_LIBRARY`) is fetched and followed on first run.

Uploads never overwrite a different file (`unique_path`) and are decoded with pygame first (`SoundManager.check`), so a broken file is rejected at upload rather than failing mid-game. A second launch finds the port taken (`PortInUse`), and if the running process is this app it opens that editor and exits. Sound files are checked for existence on every `RulesConfig` validation, enabled or not: a missing sound makes the editor's save fail and `publish()` refuse to write. The running app loads with `RulesConfig.load(path, allow_missing_sounds=True)` (startup and every reload), which logs missing sounds instead, so it still starts when Google Drive mounts late or a friend's file is gone; `sharing.reconnect()` (polled by `watch_friends`) switches to the shared folder once it appears. Renaming a soundboard clip copies the file when sharing is on, so friends' copied rules keep the old name; changing shared folders brings the sounds from the current media folder. Deleting a soundboard clip removes it from the sound actions that play it; the first remaining clip takes its odds, and an action with no clips left is removed (logged per rule, `retarget_rules`). The file itself stays in the library, so other rules and friends keep working. In the inspector, every trigger with a rule has a red "Delete" button, which removes only rules, with no confirm box since nothing is final until Save. Copying a friend's rule in the editor is all-or-nothing and refused if its sound isn't in your library. A copy onto a trigger you already have a rule for adds its clips to your sound as variants (or takes the place of a missing or disabled sound; "Replace mine" swaps it), otherwise it is added as a new rule. `SoundExecutor` still skips a file that vanishes mid-game.

Chat translation (`src/translate.py`): non-English chat is detected (`lingua`, English plus Russian, Spanish, Tagalog and Chinese (`Detector.SUPPORTED`), needs >= 8 characters (`Detector.MIN_LENGTH`) and >= 0.5 confidence, so slang like "gg wp" is skipped) and translated to English offline, then logged as `Chat [team] player 3 (ru->en): ...` after the original line (`ChatTranslator.on_chat` also does the plain chat logging; `UseStats.on_chat` is the other chat subscriber). The Argos library is not used (it pulls in torch): `ctranslate2` + `sentencepiece` run the Argos `<lang>->en` packages directly, extracting only `model/` and `sentencepiece.model`. A pack is ~150 MB and is downloaded on first sight of that language into `translate_models/` (gitignored); messages arriving during the download are queued (5 per language) and translated once it is ready, and a failed download retries after 10 minutes. `ChatTranslator.on_chat` only queues (bus handlers must not block); `run()` is the worker task in `main.py`.

Use stats: `UsesMonitor` (`src/rules/uses_monitor.py`) is a built-in monitor (a plain class with its own `run(prev, curr)`, no rule, never in rules.json) that `compile_rules` always adds to `CompiledRules.builtin`, which `evaluate_all` runs after the rule monitors. It publishes a `Use(kind, name, hero)` event under `USES_KEY` (`stats:uses`) for every spell or item use. Inside, it builds a `COOLDOWN_STARTED` monitor (the same classes rules use, so Blink/wards/Charge of Darkness/Invoker behave the same) on a private bus for every non-passive ability and cooldown item the first time it is seen (kept across matches, since they hold no state), and runs them on the same `(prev, curr)` pair, so a spell Invoker invoked and cast between two updates counts (the ability monitor's "first seen near its full cooldown" rule). Items without a cooldown (Tango, Salve) aren't counted. `SoundExecutor` publishes `ClipPlayed(file, event_key)` under `CLIP_PLAYED_KEY` (`stats:clip_played`) after each clip it actually plays (not dropped by the chattiness filter, missing, or skipped because every mixer channel was busy). `UseStats.on_use` and `on_clip_played` (`src/stats.py`, persistent bus subscribers) count each match in memory, keyed by `Event.match_id` (the bus stamps every event with the match id `GameState` sets, like game and clock time); clips are kind `clip` in the same `uses` table. At post-game its summary is logged and it is published as a `MatchFinished` event under `MATCH_FINISHED_KEY` (`stats:match_finished`), on `GAME_ENDED_KEY` (`event:game_ended`, a `GameEnded(matchid, timestamp)` event `GameState` publishes once per match on its first `POST_GAME` update, `timestamp` being the game client's `provider.timestamp`, so the match's `ended_at` is the real time even for a replayed recording; post-game lasts about 8-17 updates). `StatsWriter` (shaped like the action executors: `on_event` only queues, its worker from `workers()` does the write) saves it with `StatsStore.save` into `stats.db` (SQLite through `aiosqlite`, tables `matches` and `uses`), replacing an earlier copy of the same match (a replayed recording). Only post-game writes: a match left before it (abandoned, app stopped or restarted, a new match started) is dropped. Match id `0` (demo mode, hero practice) is not counted. A clip played after the match was published (a victory sound) is not counted either. `UseStats.on_chat` also keeps the match's chat from hero selection on (GameState stamps events with the frame's match id as soon as it changes, and clears the bus clock until pre-game), saved in the `chat` table with the in-game clock (chat's `game_time` counts from match load; `game_time - clock_time` is constant from pre-game on, so it is converted at post-game, negative before the horn). Chat goes on after the first post-game update ("gg"), so a message for the match just published is emitted as `ChatAdded` under `CHAT_ADDED_KEY` and appended by `StatsWriter`. Chat only names a player id (0-4 Radiant, 5-9 Dire; your own is `team_slot`, +5 on Dire); which hero each played comes from OpenDota (`src/opendota.py`, `players[].player_slot` 0-4 / 128-132), looked up by `GET /api/stats/<matchid>/players` the first time the editor shows that match and saved in the `players` table once OpenDota has it. The editor's Stats tab (`renderStats` in `app.js`) reads `GET /api/stats` (`src/config_ui/stats_routes.py`) when opened, so it shows finished matches: total tiles, ranked bars of spells, items and sounds for all matches or one (one match also shows its chat: clock, hero icon and the player's Steam name from OpenDota, channel, message), and the match list, each match linking to `https://www.opendota.com/matches/<id>`.

Reads an optional `rules.json` in the project root (created on first run).

## Project Structure

```
src/
├── main.py                    # entry point — wires all subsystems, runs asyncio tasks
├── media.py                   # resolves "media/<file>" to local media/ or the shared folder
├── sharing.py                 # shared-folder settings, publish own rules/clips, read friends
├── packs.py                   # sound pack .zip export/import, import from link, update checks, shared library .zip
├── drive.py                   # find a Google Drive folder on disk from its link; Drive ids for invites
├── translate.py               # offline chat translation (lingua + ctranslate2 Argos models), logs only
├── dota_setup.py              # writes Dota's gamestate_integration cfg
├── tray.py                    # menu bar / tray icon for the packaged app
├── log_setup.py               # stdout + rotating file logging
├── stats.py                   # counts spell / item uses and played clips per match and keeps its chat (UseStats), publishes it at post-game; StatsWriter saves it to stats.db (StatsStore)
├── opendota.py                # which hero each player id played in a match, from OpenDota's API
├── recorder.py                # Recorder — keeps payloads in memory for --record, saves JSONL
├── ingress/
│   └── http_server.py         # POST / handler (logs and strips a top-level `note` field if present), GET /state debug dump, /record/save in record mode
├── state/
│   ├── store.py               # GameState — snapshot store; builds a StateSnapshot per update and runs every monitor
│   ├── items.py               # Items / item type parsing (EmptyItem, NoChargeItem, SingleChargeItem, MultiChargeItem)
│   ├── abilities.py           # Abilities / Ability / ChargeAbility — one dataclass per ability slot
│   ├── map.py / hero.py / player.py   # typed parsers (player.py isn't used yet)
├── rules/
│   ├── config.py              # Pydantic models: Rule, RulesConfig, actions, and the AnyMonitor union (the one list of monitor configs)
│   ├── monitor_config.py      # MonitorType, MonitorConfig base (_create(bus, rule); build(bus, rule) wraps _create and tags the monitor's type)
│   ├── compiler.py            # compile_rules() — one monitor per rule (one rule per trigger), binds actions to executors; CompiledRules
│   ├── bus.py                 # EventBus — synchronous topic router; Event
│   ├── monitor_base.py        # StateSnapshot, EdgeMonitor (the lowest base), Edge, LevelMonitor, TargetedMonitor and monitor_class
│   ├── item_monitors.py       # item / midas / blink configs + monitors (classes found by for_type/for_event/for_target)
│   ├── ability_monitors.py    # ability config + monitor (cooldown-started tracking)
│   ├── map_monitor.py         # map config + monitor (day/night, pause)
│   ├── match_monitor.py       # match config + monitor (won / lost)
│   ├── hero_monitor.py        # hero configs + monitors: HeroAliveMonitor (killed / respawned) and generic HeroBoolMonitor (any HeroState bool via `field`; HeroAliveMonitor is its alive case) and HeroIntMonitor (fires when any HeroState int rises)
│   ├── hero_buff_monitor.py   # hero_buff config + monitor (permanent-buff stack gained / lost)
│   ├── periodic_monitor.py    # periodic and once configs + monitors (game clock)
│   ├── uses_monitor.py        # built-in monitor: a `Use` event for every spell / item use, for the stats
│   └── actions/
│       ├── base.py            # ActionBinding, ActionExecutor ABC
│       ├── sound.py           # SoundExecutor — queue + worker, chattiness filter (the only drop); publishes each played clip (ClipPlayed)
├── config_ui/
│   ├── routes.py              # /ui editor + /api (config get/put, media list/upload, play, catalog)
│   ├── catalog.py             # hero/ability/item names from dotaconstants, cached in .cache/catalog.json; the newest release is looked up (jsDelivr, at most every 6 h) and the cache refetched when it differs from the cached `game_version`, falling back to the cache or `PINNED_VERSION` if that fails
│   ├── soundboard.py          # soundboard clips API (create/edit/delete/play, link fetch via yt-dlp)
│   ├── files.py               # allowed audio extensions, safe_filename()
│   ├── sharing_routes.py      # /api/sharing (on/off, folder browser) and /api/pack(s) (export, import, refresh, remove)
│   ├── stats_routes.py        # /api/stats: every finished match with its spell, item and clip counts and chat; /api/stats/<id>/players (OpenDota)
│   └── static/                # index.html, app.js, app.css (vanilla, no build step); emoji.js (every emoji with CLDR keywords and slang aliases) is generated by tools/build_emoji.py
└── sound/
    └── manager.py             # SoundManager — async audio playback
tests/                         # pytest
tools/replay.py                # replay / step through recordings
tools/frames.py                # print how one ability/item/hero block changes across a recording
tools/check_buff_icons.py      # check every permanent_buffs.json icon loads from Valve's CDN (no fallback in the editor)
```

## Key Design Decisions

A block diagram of the live flow (ingress, rule engine, actions) is in `docs/architecture.md`.

- **No schema assumptions on raw state** — GSI payload is stored as an opaque `dict`; typed state (`Items`, `MapState`) is parsed alongside it.
- **Latest snapshot wins** — each `state.update(data)` fully replaces the previous state.
- **Transport-agnostic state layer** — `GameState` has no aiohttp dependency.
- **Queue handoff** — the HTTP handler only pushes payloads onto an `asyncio.Queue`; the `ingest` task is the single writer that calls `state.update()`.
- **Only timers run before the horn, only the match result after the game** — updates outside `GAME_IN_PROGRESS` are ignored, except `PRE_GAME` (clock about -1:30 to 0:00), which runs monitors with `runs_before_horn` (`periodic`, `once`), and `POST_GAME`, which runs those with `runs_after_game` (`match`) on a snapshot of only the map and your team. Earlier states (hero selection etc.) have unrelated clock values.
- **No locks** — single writer (the ingest task), multiple readers allowed.
- **Rule engine is compiled at startup** — `compile_rules()` builds one monitor per rule and registers each enabled action on its executor. No runtime routing logic.
- **The bus is a plain topic router** — `EventBus` is synchronous publish/subscribe: a monitor `emit`s an event key when its trigger happens (every event is a moment; nothing is sent when a state ends), and the executors subscribed to that key handle it, in subscription order. A handler that raises is logged and does not stop the others. The bus knows nothing about actions.
- **Executors own their action type** — `SoundExecutor` (the only one: sound is the only action) puts work on its own queue, drained by an async worker (`workers()`), so `update()` never does I/O.
- **One rule per trigger, keyed by its event key** — a rule is a trigger (its monitor) and its actions, and has no id. Each monitor config's `event_key` names its trigger (`item:item_blink:COOLDOWN_READY`, `hero:HERO_KILLED`, `periodic:60:-7:0:-`; Blink is `item` on `item_blink`), and the monitor publishes under it. `RulesConfig.one_rule_per_trigger` rejects two rules with one key: more sounds for a trigger are variants (clips) of its rule. The compiler skips a repeated key with a warning, for rules built in code that never went through `RulesConfig`. The editor's `triggerKey` in `app.js` builds the same strings (`tests/test_event_keys.py` runs it under node and compares).
- **Monitors compare two updates** — `GameState` keeps the last snapshot the monitors saw and calls `run(prev, curr)` on every monitor, with `prev` None at the start of a match. Every monitor is an `EdgeMonitor` (`should_fire(prev, curr)`) or a `LevelMonitor` (`get_level(snap)` reads a true/false signal such as item held, daytime or alive, and it fires on its `edge`: `Edge.RISING` or `Edge.FALLING`, so acquired / lost, day / night and respawned / killed share one signal); item and ability monitors combine one with `TargetedMonitor`. They keep no state: nothing fires without a `prev` (startup, a new match, so a starting item or the starting day/night is silent) or when the block they need is missing from either update (e.g. the inventory's first appearance is not a purchase), and a rules reload doesn't reset anything. The last pre-game update reports night, so DAYTIME_STARTED fires at the horn. The chattiness filter (`DropFilter`) is the only place a sound is dropped on purpose; the mixer's 16 channels are the one hard limit (`SoundManager.play` logs a skip).
- **Monitors are self-contained** — each monitor module holds its config model (with `_create(bus, rule)`) and its monitor class. Every monitor is constructed with `(rule, bus)` and reads its settings from `rule.monitor`. Every monitor gets two `StateSnapshot`s (`items`, `abilities`, `hero`, `map`, `team`), the previous update and the current one, and does nothing if the part it needs is missing from either.

## State API (`src/state/store.py`)

```python
GameState(compiled_rules, bus)  # both required, wired once at startup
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
| `match`  | `MatchMonitorConfig` | `MATCH_WON`, `MATCH_LOST`: `map.win_team` goes from `none` to your team (`player.team_name`) or the other. Fires once, on the first post-game update or the last in-progress one, whichever first names the winner. Silent in demo mode, when spectating, and if you leave before the end |
| `hero`   | `HeroMonitorConfig`  | `HERO_KILLED`, `HERO_RESPAWNED` (`HeroAliveMonitor`) |
| `ability`| `AbilityMonitorConfig` | `COOLDOWN_STARTED` (any rise in cooldown, or a drop in charges; see below) |
| `periodic`| `PeriodicMonitorConfig` | fires when the game clock passes `k*period + offset` (`period` ≥ 1 s, `offset` -59..59, default 0; optional `min_time` / `max_time` clock seconds, inclusive, limit which triggers fire) |
| `once`   | `OnceMonitorConfig`  | fires once per match when the game clock reaches `time` seconds (may be negative) |
| `hero_bool` | `HeroBoolMonitorConfig` | fires when a `HeroState` bool `field` changes to `value` (default true); the editor offers Aghanim's Scepter and Shard under Game events. `event` is computed (`AGHANIMS_SHARD_TRUE`) and serialized so the editor matches triggers like the others |
| `hero_int` | `HeroIntMonitorConfig` | fires the moment a `HeroState` int `field` is higher than in the previous update. The editor offers Buyback used (`buyback_cooldown`, event `BUYBACK_COOLDOWN_RISES`) under Game events. `buyback_cooldown` is a game-time stamp, not a countdown: it jumps 0 -> ~3000 in the frame the buyback is bought and stays there, so only a rise means anything. `alive` flips True in the same frame, so a respawn rule fires then too |
| `hero_buff` | `HeroBuffMonitorConfig` | fires the moment the stack count of one permanent buff (`buff`, a modifier name from `hero.permanent_buffs`, parsed to `HeroState.permanent_buffs: dict[str, int]`) changes. `event` is `STACK_GAINED` (a rise) or `STACK_LOST` (a fall). The backend does not know which buffs can drop; the editor decides that (it takes Dota knowledge). Its buffs come from `src/config_ui/static/permanent_buffs.json` (`key`, `name`, `tooltip` (hover text on the grid), `description` (shown in the inspector), `kind` monotonic = gained only / bidirectional = gained and lost, `icon` as `ability:<name>`, `item:<name>` or `hero:<name>` for buffs with no ability icon), so tracking a new buff is a data change. They have their own "Permanent buffs" tab: one icon per buff, with a "Stack gained" tab (and "Stack lost" for bidirectional ones) in the inspector A missing key counts as 0, a gap spanning several steps fires once, nothing fires without a previous update |

In the editor, periodic and once rules are "Reminders" under Game events; a "Repeats" toggle switches a reminder between the two (off shows just the target game time). Repeating ones have presets (stack camps, bounty, power and wisdom runes, lotus) or a custom timer, with "every", an early/late shift (offset), "from" / "until" (`m:ss`) and a preview of the first play times. A reminder's schedule is its trigger, so two reminders can't share one: "Custom timer" starts on the first schedule no reminder has (5:00, then 6:00, ...), a preset reopens its reminder if you have it, the inspector warns when an edited schedule matches another reminder's, and Save refuses it (the editor names the reminder before the backend would). The open reminder is held by the rule object in the browser, re-found by its trigger after a save. `periodic` monitors (`periodic_monitor.py`) use `map.clock_time`, which starts negative but never goes backwards. A trigger fires when it lies in (previous clock, current clock]; a gap spanning several triggers fires once, and nothing fires without a previous update (after start or a match change).

`ability` monitors take a `target` — the internal ability name from the GSI `abilities` block (e.g. `spectre_reality`), so no ability list is maintained in code. Dota sometimes adds a seasonal or ability draft tag to names, at the end (`axe_berserkers_call_dc`) or in the middle (`largo_dc_catchy_lick`), so `Abilities.find` also matches the name with its tag removed (`_strip_tag_from_name`; the tags are the `_ABILITY_NAME_TAGS` list, `dc` and `ad`, add new ones there). Only known tags, not any `target_*`, because some abilities turn into `<name>_<something>` in place while active and that must stay a transform. They only track learned abilities (`level > 0`) and ignore `max_cooldown` (the game reports it unreliably). Choosing an ability that actually has a cooldown is the rule author's responsibility.

### Action types

| `type`         | Fields                  | Notes                                      |
|----------------|-------------------------|--------------------------------------------|
| `play_sound`   | `clips: [{file, probability, volume}]` | Integer probabilities must sum to 100; one clip is picked by weight (a plain sound is one clip at 100) |

A rule holds at most one action of each type (`Rule.one_action_per_type`): several sounds are `clips` (variants) of one `play_sound`. Only one rule per trigger (see Key Design Decisions). Webhooks were removed (2026-12); `AnyAction` is still a union picked by `type`, with `PlaySoundAction` its only member, so a new action type is one more member and an executor.

### `rules.json` format

`rules.json` is an object with `rules` and `sound` (master volume and soundboard chattiness):

```json
{
  "rules": [
    {
      "monitor": { "type": "midas", "event": "OVERCHARGED" },
      "actions": [{ "type": "play_sound", "clips": [{ "file": "media/kaching.mp3", "probability": 100, "volume": 100 }] }]
    }
  ],
  "sound": { "volume": 100, "drop_ratio": 0.0, "min_interval": 0.0 }
}
```

Lights were removed (2026-12). A file from before still has `light` / `reset_light` actions and `lighting` / `map_colours` keys; `_strip_removed_actions` in `main.py` (temporary, run at startup before anything else; it drops `webhook` actions the same way) cleans it once: it drops those actions, the rules left with no action and the keys, after copying the old file to `rules.backup-<time>.json`. `RulesConfig.load` knows nothing about lights. Rules from other people (friends' files, packs, the library) are reduced to their sound actions with `sound_only`.

Rules had ids and several could share a trigger until 2026-12. `_merge_duplicate_triggers` in `main.py` (temporary, run at startup right after `_strip_removed_actions`) folds rules on one trigger into the first in the file, after its own backup (`rules.backup-merge-<time>.json`, so the two never overwrite each other): the others' enabled clips are added as variants (equal share, the rest scaled, as the editor's `addClipVariant`), and a disabled action is replaced by an enabled one. An old file's ids are ignored and dropped by the next `RulesConfig.load` write-back. Everything that goes to other people (`publish()`, pack export, the library) gets `id` = the event key from `with_legacy_ids`, also temporary, for friends on older versions.

Ability monitors follow an ability that transforms in place (Centaur's `centaur_work_horse` becomes `centaur_mount` in the same slot while active): the target's name vanishing from its slot while it was ready (cooldown 0 or 1, since updates are a second apart: Ringmaster's Tame the Beasts) counts as the cast. That only counts when exactly one new name appeared that update and it was not in any slot the update before, so Invoker's rolling slot shifts and Kez's/Largo's stance switches (several slots renamed at once) do not fire. A target that first appears already near its full cooldown counts as cast (Invoker invoked and cast it between two updates), unless the ability it replaced in that slot vanished: that is a transform changing back (Work Horse after a one-update mount) or a stance switch (Largo's songs appear at 1/1).

Charge of Darkness and Work Horse share their own subclass (`RestartingCooldownStartedMonitor`, registered with `for_target`, like Blink; see "Adding a monitor"): the game restarts their cooldown when the effect ends (Spirit Breaker arrives, the cart's six seconds run out), which the generic rule below would read as a second cast, so only a jump from 0 counts.

Ability cooldowns fire on any rise in `cooldown`, not only 0 -> >0, because frames arrive about 1 s apart and a short cooldown recast the instant it comes up can jump 1 -> 3 without a zero frame. Abilities with charges (Shrapnel, Demonic Purge) parse as `ChargeAbility` (`charges`, `max_charges`, `charge_cooldown`); for them `cooldown` doesn't track the recharge, so a cast is a drop in `charges`.

## Record, replay and debugging

**Temporary, to be removed:** recording is on by default in every build (`--no-record` turns it off; `--record` is a `BooleanOptionalAction` with `default=True` in `main.py`), because a double-clicked exe can't take arguments. Restore `action="store_true"` and delete this note when it is no longer needed. When on, the app keeps every payload in memory; `GET /record/save`, or the editor's "Save recording" button (shown only in this mode, it asks for a file name first), writes `recordings/gsi_*.jsonl` (`{"ts", "data"}` per line, optional `"note"`). `/record/clear` (also a button in the editor) empties the buffer and returns `{count}`. `tools/replay.py <file>` POSTs a recording to a running app (`--speed`, `--instant`), and `--step` is an interactive stepper (start the app with `--debug` to see fired events) (next N frames, run to next change, diff, state dump, `note` to annotate). Notes live in `<file>.notes.json` keyed by `ts` and are injected into the POSTed JSON as a top-level `note`, which the app logs and strips. `GET /state` returns `{version, raw, events}` after draining the ingest queue (`events` = bus `published` count plus, only when started with `--debug`, the last 100 events; the stepper's `c` stops on new ones and prints them as `FIRED`). Events are published under their rule's event key; every action run is also logged in `logs/soundbo.log` as `trigger=<key> ... ->` lines. See the `dota-replay` skill (`.agents/skills/dota-replay/`) for the workflow. When a monitor misbehaves, reproduce it from a recording and inspect the per-frame diff first; the skill has a debugging checklist. Rules with no enabled actions are skipped at compile time, so give a reproduction rule a sound and set `sound.volume` to 0.

## Adding a monitor

One new module with the monitor's config model (a `MonitorConfig` subclass: `type`, fields, and `_create(bus, rule)`) and its monitor class: a `LevelMonitor` if the trigger is one edge of a true/false signal (`get_level(snap)` and `edge`, rising or falling), else an `EdgeMonitor` (`should_fire(prev, curr)`); both keep no state. A monitor for a named item or ability also takes `TargetedMonitor` first: `class ItemAcquiredMonitor(TargetedMonitor, LevelMonitor)`. Then add its `MonitorType` value in `monitor_config.py` and its config class to the `AnyMonitor` union in `config.py`. Nothing else changes: the compiler calls `rule.monitor.build(bus, rule)`.

When one config has several events (item, midas, blink, ability), the config subclasses `TargetedMonitorConfig` (in `monitor_base.py`; it has `target`, `event` and the shared `_create`), and each monitor class says which event it handles with class fields (`for_type = MonitorType.ITEM`, `for_event = "COOLDOWN_READY"`). A fixed target (Midas, Blink) is a `Literal` field with `Field(default, exclude=True)`, so it is never saved; Blink sets `uses_classes_of = MonitorType.ITEM` to use the item classes. `_create` calls `monitor_class(type, event, target)`, which finds the class among `TargetedMonitor`'s subclasses (there is no registry dict). `for_target = ("item_blink",)` is a tuple of the item or ability names a class is limited to (the three wards share `WardCooldownStartedMonitor`: a use is `cooldown` 0 -> >0, since their `max_cooldown` sticks at 1 and the generic check fired every frame); other targets fall back to the class without one. Fields are inherited, so a specialised subclass sets only what differs (Blink and Charge of Darkness set just `for_target`). The fields are typed `ClassVar`s defaulting to None on `TargetedMonitor`. `__init__` and `declared_for()` assert `for_type` and `for_event` are set, and `declared_for()` also asserts a subclass changes at least one of them (Midas Overcharged subclasses Charged with another event and charge count; no subclass exists only to share code; drop those asserts if one is ever needed). `monitor_class` asserts no two classes declare the same values and that a class exists for the event. `tests/test_monitor_registry.py` checks every event a config allows has a class.

Every item-, ability- or field-specific monitor class or config type (one with `for_target`, a fixed `Literal` target, or a subclass that remaps a generic monitor, like `HeroAliveMonitor`) must have, right after its docstring's summary line, a 1-2 line "Why its own class:" (or "Why its own type:") note: what the generic monitor gets wrong for that target, citing the recording or commit if there is one. If you can't write that note, the generic monitor is probably enough.

## Build & Release

```bash
uv run pyinstaller --onefile --windowed --paths . --name Soundbo --icon src/config_ui/static/icon.png --hidden-import pystray._win32 \
  --add-data "src/config_ui/static:src/config_ui/static" src/main.py   # -> dist/Soundbo.exe
```

The `--add-data` is required: without the editor's static files the server crashes on startup. On startup the app opens the editor (`/ui`) in the default browser; pass `--no-browser` or set `GSI_NO_BROWSER=1` to skip that. The editor's power button (`POST /api/shutdown`) sets the stop event in `main()`, which cancels every task so the port is closed before the process exits.

`.github/workflows/build.yml` (manual) builds Windows (`.exe`) and macOS (`.app` for Apple Silicon, zipped with `ditto` so the bundle's symlinks and signature survive; there is no Intel build, its dependency install hung on `macos-15-intel`) from the current code as workflow artifacts. `release.yml` (manual, takes a tag) reuses it and publishes a GitHub release with the binaries plus `rules.example.json` (shipped as `rules.json`: no sounds, empty actions) and a zip of `.agents/skills`. Both builds are windowed (no console) and keep data in the user's app data folder (see Packaged app above).
