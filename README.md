# Soundbo

A game soundboard that reacts to your plays. Soundbo plays your sounds and sets your smart lights when things happen in your game. Dota 2 is the first integration: it receives [Dota 2 GSI](https://developer.valvesoftware.com/wiki/Dota_2_Workshop_Tools/GSI) (Game State Integration) payloads and runs your rules on them. Soundbo used to be called dota2-integrations (and its editor Rule Forge); the app moves your old settings over by itself.

## Download (no Python needed)

Grab the latest build from the [Releases page](https://github.com/ashwin-nat/dota2-integrations/releases):

- **Windows:** `soundbo-windows.exe`
- **Mac (Apple Silicon, M1 and later):** `soundbo-mac.zip`

Starting the app opens the rules editor in your browser. It also sets up Dota 2 to send it game state, by writing `gamestate_integration_soundbo.cfg` into every Dota install it finds (restart Dota if it was running). The app has no window of its own. It shows its icon in the menu bar (Mac) or the system tray (Windows); click it to reopen the editor, or choose **Quit**. On a Mac, clicking the app's Dock icon also reopens the editor.

Settings, sounds and logs (`logs/soundbo.log`) are kept in `~/Library/Application Support/Soundbo/` on a Mac and `%APPDATA%\Soundbo\` on Windows. A `dota2-integrations` folder from before the rename is moved there on first launch. An older Windows setup with `rules.json` next to the .exe keeps using that folder.

**A build for your group.** Run the *Build* workflow from the Actions tab with your library link (see below) in **library_link**. Friends who run that build get the group's sounds on first launch, and they stay up to date, with no setup at all.

**First launch on Mac:** the app isn't signed by Apple, so macOS blocks it the first time. Unzip it, move it to Applications, double-click it, then go to **System Settings → Privacy & Security** and click **Open Anyway**. If macOS says the app "is damaged", run this once in Terminal:

```bash
xattr -dr com.apple.quarantine /Applications/Soundbo.app
```

## Requirements

- Python 3.13+
- [uv](https://docs.astral.sh/uv/)

## Setup

```bash
uv sync
```

## Run

```bash
uv run python -m src.main
```

Listens on `http://127.0.0.1:6969`. Configure Dota 2 to POST to this address (see below).

Open `http://127.0.0.1:6969/ui` to edit rules in the browser: pick items from a shop-style grid or abilities from a hero's page, attach sounds (with preview and drag-and-drop upload), light colours or webhooks. Changes save by themselves a moment after you stop editing and apply without a restart. The ↶ button (or Ctrl+Z / ⌘Z) undoes the last one.

The ⏻ button at the top right turns the app off: it stops the server and frees the port, which is handy for the macOS app because it has no window to quit from.

### Sharing with friends

The **Friends** tab shares sounds, soundboard clips and rules. Everyone keeps their own rules. For each friend you can:

- **Copy** a rule into yours. If you already have a sound for that trigger, you choose **Replace mine** (only the sound changes; your lights stay) or **Add as variant** (their sound joins yours as a variant, and one is picked at random).
- **Copy all** on a group (a hero, say) copies its rules for triggers you don't have yet. **Replace all** also puts their sounds in place of yours on the ones you do.

Lights, webhooks (they can hold API keys), logs and light passwords always stay on your computer.

**The quick way: admins and listeners.** One or two people (the admins) add and edit the sounds through a shared Google Drive folder. Everyone else just listens, with nothing to install.

- **Listeners:** paste the *library link* an admin sent into the box at the top of **Friends** and press **Join**, then copy the rules you like. The library updates by itself every 30 minutes.
- **Admins** keep the library current without doing anything: every admin's app writes `Soundbo library.zip` into the shared folder whenever someone changes their rules or clips. It holds everyone's sound rules and soundboard clips with their sounds. In the editor, **Invite friends** shows both links and checks the library link works. Before listeners can open it, set its sharing to *Anyone with the link* in Drive once.
- **New admins** need [Google Drive for desktop](https://www.google.com/drive/download/) and the folder shared with them as **Editor**. They paste the folder link from **Invite friends** (or from Drive's share email) into the same box. The app tells them what's left to do: install Drive, then add the folder to My Drive (**Organize → Add shortcut**). It joins by itself once the folder appears on their computer, and then fetches the sounds so the first one doesn't play late.

**Sound packs.** A pack is a themed set of your rules, such as *Metal* or *Invoker*: each trigger with its sounds, switched on or off as one thing from **Packs** in the top bar. Make one from rules you already have:
- Pick an idea on the **Sound packs** tab: the rules you copied from a friend, all items, all game events, or one of your heroes.
- In **All rules**, press **Make pack** on a group, or **Select for a pack** and tick the rules you want.

Friends in the same shared folder see your packs and can add to them, but switching one only changes what plays for you. Where a friend's pack has rules you don't, **Play these too** plays them without copying.

**Sending a pack to anyone.** **Share** on a pack's page saves it as one `.zip`. Whoever gets it drops it on their **Sound packs** tab (or pastes a link to it), looks through it and presses **Add pack**. It plays straight away with nothing to set up, and removing it leaves nothing behind. If they already have their own sound on a trigger, theirs plays, unless they turn on **Play over my sounds**. A pack added from a link updates itself. Lights and webhooks are never in the file. Sounds you don't own the rights to are fine between friends, but don't publish them.

**Exporting everything.** **Export everything** in the Friends tab downloads one `.zip` with all your rules, soundboard clips and the sounds they use, for a friend to copy rules from.
- **Sharing yours:** upload the `.zip` to Google Drive in your browser and set its access to *Anyone with the link*. Then send the link.
- **Adding a friend's:** paste their link into the Friends tab, or drop their `.zip` on it.
- **Updates:** ones added from a link are checked for updates every 30 minutes. To publish an update, open the file in Drive and use **Manage versions** to upload the new `.zip`, so the link stays the same. Dropbox links and plain https links work too.
- **Name clashes:** a sound whose name clashes with a different sound you already have is stored under a new name, such as `wow (2).mp3`.

**Shared folder by hand.** Instead of a folder link, admins can also pick the folder under **Set up**. Google Drive, Dropbox, OneDrive and iCloud folders are listed automatically.

When you join, your sounds are copied into `<folder>/media/`, and from then on everyone's sounds play from there. If a friend already put a *different* sound there with the same name, yours is copied as `name (2).mp3` and your rules are updated to use it. Your rules and clip names are written to `<folder>/people/<your name>.json` every time you save. Nobody else writes that file, so the sync never produces conflicting copies. If you stop sharing, the shared sounds are copied back to your computer, so your rules keep working.

The **Soundboard** tab works like Discord's soundboard. Add a clip from an audio file, a video file (.mp4, .webm, .mov) or a link (YouTube, Twitch clips, TikTok, X and other sites yt-dlp supports). Trim it to at most 5.2 seconds on the waveform, then give it a name, an emoji and a volume. Clicking a tile plays the clip on this PC's speakers. Each clip is saved as an MP3 named after it (`media/<name>.mp3`), so you can also pick it as the sound for items, abilities and game events. Renaming a clip renames the file and updates the rules that use it. Deleting a clip removes it from those rules and the soundboard; the file stays in the Sounds library. Clip details (emoji, volume) are kept in `soundboard.json`.

## Record and replay

Capture real game data once, then replay it as often as you like without launching Dota.

```bash
uv run python -m src.main --record      # or the "App (record)" debug target
uv run python -m src.main --debug       # keep recent rule events so the replay stepper can show them
```

While recording, every incoming payload is kept in memory. Open (or POST to) `http://127.0.0.1:6969/record/save` to write them to `recordings/gsi_<timestamp>.jsonl`, one `{"ts": ..., "data": <payload>}` per line. The endpoint only exists in record mode, and each save contains everything since startup.

Replay is a separate tool, not part of the app. Start the app normally, then:

```bash
uv run python tools/replay.py recordings/<file>.jsonl [--speed 2] [--instant] [--url http://127.0.0.1:6969/]
```

It POSTs the payloads to the running app using the recorded timing (`--speed` scales it, `--instant` removes the delays).

### Step mode and notes

`--step` turns replay into an interactive stepper: send the next N frames, jump to the next change (`c abilities.ability3`), show what changed (`d`), dump the app's raw state (`s [path]`). `h` lists the commands. Start the app with `--debug` and the stepper also prints the rule events each frame fired (`FIRED ...`) and `c` stops on them; the actions themselves are logged in `logs/dota2-integrations.log`.

Frames can be annotated after recording: `note <text>` at the current frame writes `recordings/<file>.notes.json` (keyed by the frame's `ts`). A frame can also carry an inline `"note"` field in its jsonl line. On replay the note is injected into the POSTed JSON as a top-level `note` field; the app logs `GSI note: ...` and strips it before processing.

The stepper reads `GET /state` on the app, which returns the latest raw payload plus, with `--debug`, the recent rule events.

## Dota 2 Configuration

The app writes this file itself on startup (and replaces older copies of it). To do it by hand, create a config file at:

```
<Steam>/steamapps/common/dota 2 beta/game/dota/cfg/gamestate_integration/gamestate_integration_soundbo.cfg
```

Contents:

```
"soundbo"
{
    "uri"           "http://127.0.0.1:6969/"
    "timeout"       "5.0"
    "buffer"        "0.1"
    "throttle"      "0.1"
    "heartbeat"     "30.0"
    "data"
    {
        "buildings"     "1"
        "provider"      "1"
        "map"           "1"
        "player"        "1"
        "hero"          "1"
        "abilities"     "1"
        "items"         "1"
        "draft"         "1"
        "wearables"     "1"
        "events"        "1"
    }
}
```

## Project Structure

```
src/
├── main.py            # entry point — wires everything, runs the asyncio tasks
├── ingress/           # aiohttp server (POST /, GET /state, /record/save)
├── state/             # GameState — latest-snapshot store and typed parsers
├── rules/             # rule config, compiler, EventBus, monitors, and the light/sound/webhook executors
├── lighting/          # LightingArbiter and vendor drivers
└── sound/             # SoundManager
tests/                 # pytest (uv run pytest)
tools/replay.py        # replay and step through recordings
```

## Design

See [docs/architecture.md](docs/architecture.md) for a block diagram of the live flow.

- Incoming payloads are stored as opaque `dict` — no schema assumptions.
- Each new payload fully replaces the previous state (no merging).
- `GameState` has no HTTP dependency; handler receives it via `functools.partial`.
