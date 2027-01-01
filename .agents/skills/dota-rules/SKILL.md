---
name: dota-rules
description: Add, edit, remove, or debug rules in rules.json for the Soundbo app — triggers (item/ability cooldowns, item bought/lost, Midas charges, day/night, pause, hero death/respawn) mapped to sounds. Use when the user says things like "play X when I use BKB", "play a sound when I die", "why didn't my rule fire". Not for first-time install (use dota-setup).
---

# Soundbo rules

`rules.json` in the project root holds `rules` and `sound`. The schema source of truth is `src/rules/config.py`. Read it before every edit, because monitor types, events and action fields change over time. Don't rely on schema tables in project docs or agent instruction files; they lag behind the code.

## Rule shape

```json
{
  "monitor": { "type": "item", "target": "item_black_king_bar", "event": "COOLDOWN_STARTED" },
  "actions": [
    { "type": "play_sound", "clips": [{ "file": "media/yeahboi.mp3", "probability": 100, "volume": 25 }] }
  ]
}
```

Every action has `enabled` (default `true`). Use it to switch an action off without deleting it.

## Translating a request into a rule

1. **Pick the monitor.** Map the user's wording to a `type` + `event` in `config.py`. Things to know:
   - `blink` is a shortcut for `item` with `target: "item_blink"`; both use the same blink-specific logic, which ignores the 3s damage-cancel cooldown.
   - `midas` events are about charges (`CHARGED` = 1 charge, `OVERCHARGED` = 2).
   - `ability` only supports `COOLDOWN_STARTED`, and only for learned abilities. If the user asks about an ability with no cooldown (most passives), tell them the rule will never fire.
2. **Resolve the `target` key.** It is the internal game name, not the display name. Never guess it.
   - **Items:** look the key up in the item table on https://dota2.fandom.com/wiki/Cheats. Fetch the page's raw wikitext into a temp directory outside the repo. The rendered HTML page is too large to read reliably.
     ```
     curl -sS -A Mozilla/5.0 -o <tmpdir>/cheats.json "https://dota2.fandom.com/api.php?action=parse&page=Cheats&prop=wikitext&format=json"
     ```
     Then pull out display name → key pairs:
     ```
     python -I -c "import json,re,sys; w=json.load(open(sys.argv[1],encoding='utf-8'))['parse']['wikitext']['*']; [print(a,'\t',b) for a,b in re.findall(r'\{\{I\|([^}|]+)[^}]*\}\}\s*\n\|\s*<code>(item_\w+)</code>',w)]" <tmpdir>/cheats.json
     ```
     Match the user's item to a display name; abbreviations like "BKB", "aghs", "euls" are fine to resolve. Keys often differ from display names: Aghanim's Scepter → `item_ultimate_scepter`, Eul's → `item_cyclone`, Battle Fury → `item_bfury`. If several entries could match (e.g. Aghanim's Scepter vs Blessing), ask which one. Use the item key, not the `item_recipe_*` column.
   - **Abilities:** no complete list is published online, and the set is too large to keep in this repo. Instead, the app writes the player hero's ability keys to the log at the start of each match, under a `Hero abilities:` line.
     1. Grep `logs/soundbo.log*` (the log rotates, so include the backups) for `Hero abilities:` and read the names listed under each match. Keys look like `<hero>_<ability>`, e.g. `spectre_reality`.
     2. If the exact key is there, use it.
     3. If not, don't guess. Ask the user to start the app, open demo mode with that hero **as their own hero** (GSI only reports the player's hero, not allies or enemies), wait for the match to load, then come back. Then grep the log again for the exact key.
3. **Pick the sound.** The field-by-field details are in `config.py`:
   - `play_sound`: `clips` is a list of `{file, probability, volume}`; one is picked at random by `probability` (ints that must sum to 100, so a single clip is `100`). Each `file` must exist on disk, relative to the project root; the app refuses to start otherwise. List `media/` and suggest existing files before inventing a path. `volume` is per clip (0-100) and is scaled by the global `sound.volume`.
   - A rule has at most one `play_sound`: several sounds are several `clips` of it. Sound is the only action type (webhooks were removed).
4. **One rule per trigger.** A rule has no id: its trigger identifies it, and `rules.json` may only hold one rule per trigger (validation fails otherwise, naming the trigger as `item:item_black_king_bar:COOLDOWN_STARTED`). If the trigger already has a rule, add to it: another sound is another clip of its `play_sound` (rebalance `probability` to 100), another webhook another endpoint.

## When a rule fires

A sound plays once, at the moment the event happens:
- `COOLDOWN_STARTED`: the item/ability is used
- `COOLDOWN_READY`: it comes off cooldown
- `ITEM_ACQUIRED` / `ITEM_LOST`: the item is bought / sold, dropped or used up
- `CHARGED` / `OVERCHARGED`: Midas reaches 1 / 2 charges
- `HERO_KILLED` / `HERO_RESPAWNED`: death / respawn
- `match` `MATCH_WON` / `MATCH_LOST`: your team wins / loses, as soon as the winner is known: `{"type": "match", "event": "MATCH_WON"}`. Nothing in demo mode, or if you leave before the end
- `hero_int` `BUYBACK_COOLDOWN_RISES` ("buyback used"): the frame the buyback is bought: `{"type": "hero_int", "field": "buyback_cooldown"}`
- `hero_buff` `STACK_GAINED` / `STACK_LOST`: a permanent buff's stacks rise / fall: `{"type": "hero_buff", "buff": "modifier_muerta_supernatural", "event": "STACK_LOST"}`. Some buffs only grow (e.g. `modifier_tidehunter_leviathans_catch_counter`), so `STACK_LOST` never fires for them

Nothing plays for a state that is already true when the app starts or a match is joined (items already held, day already up).

## Other things to check

- **One rule per trigger** (see step 4). For reminders the schedule is the trigger: two `periodic` rules with the same `period`, `offset`, `min_time` and `max_time` are one trigger.
- A rule whose actions are all disabled, or that has no actions, is skipped at startup. That is a fine way to keep a placeholder.
- `blink` with event X and `item`/`item_blink` with the same event X are the same trigger, so only one of them may exist.

## Editing and validating

1. Read `rules.json` and `src/rules/config.py`.
2. Show the user the rule you plan to add or change (as JSON) and any warnings from above, then edit the file. Keep the existing 4-space indent.
3. Validate:
   ```
   uv run python -c "from pathlib import Path; from src.rules import RulesConfig; c=RulesConfig.load(Path('rules.json')); print(len(c.rules),'rules ok')"
   ```
   Loading rewrites `rules.json` with default values filled in (`enabled`, `volume`). That diff is expected.
4. Rules are compiled once at startup, so tell the user to restart the app.
5. Finish by showing **every** rule in `rules.json` (not just the changed ones) as a markdown table, one row per rule, in file order:

   | Trigger | Sound |
   |---|---|
   | Black King Bar used (`item_black_king_bar`) | `piles.mp3` @ 25% |
   | Day starts | `wow.mp3` @ 25% |
   | Blink Dagger off cooldown (`item_blink`) | — |

   - Trigger: plain English (e.g. "BKB used", "Hero dies", "Midas at 2 charges"), with the raw `target` key in backticks for item and ability rules.
   - Sound: file name without the `media/` prefix, plus the volume.
   - Disabled actions: show them struck through (`~~piles.mp3~~`).
   - Rules with no enabled sound: show `—`.
   - Mark rows added or changed in this session with a **bold** trigger.

## Debugging "my rule didn't fire"

Check in this order:
1. Did validation pass? An invalid rule stops the app from starting; a missing sound file is only logged at startup and refused by the editor's Save.
2. Is the `target` key right? Look it up again the same way as when adding a rule: the Cheats table for items, the `Hero abilities:` log line for abilities.
3. Was the match in progress? Updates are ignored outside `DOTA_GAMERULES_STATE_GAME_IN_PROGRESS`, which includes the pre-horn strategy phase.
4. Grep `logs/soundbo.log` for the trigger. Every fired action is logged as `trigger=<key> ... -> play_sound`, the key being `<type>:<target>:<event>` for items and abilities (`item:item_blink:COOLDOWN_STARTED`, Blink included), `<type>:<event>` for map and hero triggers, `periodic:<period>:<offset>:<min>:<max>` and `once:<time>` for reminders.
5. For an ability: was it learned (level > 0)?
