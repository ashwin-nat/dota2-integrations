---
name: dota-setup
description: First-time setup of the Soundbo app on a machine — install deps, install the Dota 2 GSI config into the game folder, and smoke-test the receiver. Use when the user asks to set up, install, or get the app running, or when Dota isn't sending data. Not for adding or editing rules (use dota-rules).
---

# Soundbo setup

Walk the user through setup one step at a time. Check what is already done before doing it; skip finished steps instead of redoing them. Ask before overwriting any existing file.

## 1. Python deps

- Check `uv` is on PATH (`Get-Command uv`). If it isn't, point the user to https://docs.astral.sh/uv/ and stop. Don't install it yourself.
- Run `uv sync`. It installs Python 3.13 and the deps from `pyproject.toml` (aiohttp, pydantic, pygame, and others).

## 2. Dota 2 GSI config

Dota POSTs game state to the app only if a config file sits in its `gamestate_integration` folder.

**Find the install** (Windows):
1. Steam root: `(Get-ItemProperty 'HKCU:\Software\Valve\Steam').SteamPath`
2. Read `<SteamPath>\steamapps\libraryfolders.vdf` and find the library whose `apps` block has `"570"` (Dota 2). It is often not the Steam root.
3. Target folder: `<library>\steamapps\common\dota 2 beta\game\dota\cfg\gamestate_integration\`. Create it if missing.

On Linux the default Steam root is `~/.steam/steam`, on macOS `~/Library/Application Support/Steam`; the rest of the path is the same.

**List the folder first.** If a cfg already points at `http://127.0.0.1:6969/`, setup is already done; show it to the user and move on.

Otherwise write `gamestate_integration_soundbo.cfg`:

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

The port is hard-coded in `src/ingress/http_server.py`. If the user changes it there, change the `uri` here too.

Tell the user to:
- restart Dota, which only reads GSI configs at launch

## 3. Sounds

Sound files go in `media/`, which is gitignored, so each machine needs its own copy. Rules reference them by path relative to the project root (e.g. `media/wow.mp3`). Global volume is `rules.json` → `"sound": { "volume": 0-100 }`. If `media/` is empty, mention it; rules that point at missing files fail validation on startup.

## 4. Smoke test

1. Start the app in the background: `uv run python -m src.main`.
2. In the output (also written to `logs/soundbo.log`), look for `Rule engine ready: …` and `Listening on http://127.0.0.1:6969`.
3. Check the endpoint: POST `{}` to `http://127.0.0.1:6969/`. It should return `OK`. Payloads from outside a running match are ignored by design.
4. Ask the user to launch Dota and start a demo hero or a bot match. The log should print `Hero abilities:` once the match is in progress. That confirms GSI data is arriving.
5. Stop the background app when done.

If nothing arrives: check the cfg is in the right library folder, the launch option is set, Dota was restarted, and nothing else is using port 6969.

## 5. Hand off

Once the smoke test passes, ask if the user wants to set up some rules now. If yes, continue with the `dota-rules` skill.
