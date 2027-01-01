---
name: dota-monitor
description: Add a new monitor type or a new event to an existing monitor in the Soundbo app (a new trigger such as "when my ability's charge is spent", "when I level up", "when gold passes N"), decide whether generic bases are enough or special handling is needed (like Midas, Blink, wards), add a new ability or item shape to the state parser when the GSI data needs it, and write the tests. Use when the user asks to add, define or support a new trigger/monitor/event, or a hero whose ability doesn't fire. Not for writing rules in rules.json (use dota-rules) or for recording and stepping through games (use dota-replay).
---

# Adding a monitor

The code is the source of truth; this skill is the route through it. Read `src/rules/monitor_base.py`, `src/rules/monitor_config.py` and the module closest to what you are adding before you write anything. Work one step at a time and show the user the decision (step 2) before you write code.

## 1. Pin down the trigger

The user's only required input is **a recording of the relevant item, ability, hero or scenario** (and a sentence on what should trigger). Don't quiz them about GSI fields or internals; work those out yourself from the recording (step 2) and then confirm your reading with them. If they haven't supplied a recording, ask for one (and which `recordings/*.jsonl` file, or `--record` via `dota-replay`); that is the only thing to ask for up front.

From the request and the recording, infer these, and list them as assumptions for the user to confirm or correct:

- What the player experiences, in one sentence: "play a sound when X".
- The exact moment it fires: which change between two updates counts (e.g. "Midas goes to 2 charges", "the cooldown rises"). Every trigger is a moment; nothing happens when a state ends.
- Which part of the game data it reads: items, abilities, hero, map, your team. `StateSnapshot` carries exactly these (`items`, `abilities`, `hero`, `map`, `team`). The GSI `player` block (kills, gold, …) has a parser in `player.py` that isn't used yet; a monitor that needs it adds a snapshot field and parses it in `GameState.update`.
- Nothing to decide for joining a game mid-way: nothing fires without a previous update, so a state already true on the first update is never announced. For a `LevelMonitor`, say what the true/false signal is and which edge (rising or falling) is the trigger.

Ask a question only when the recording cannot answer it (for example, two plausible readings of "used" and the frames fit both).

## 2. Look at real data before choosing a design

Never design from memory of how GSI looks. Do the extraction yourself, from the recording the user gave you:

- Use `tools/frames.py` (stdlib only, no throwaway script needed). `uv run python tools/frames.py <recording> --list` shows the heroes, abilities and items in the file and the slots they sat in. Then follow one thing: `--ability <name>`, `--item <name>`, `--slot abilities.ability3` (whatever sits in that slot), `--hero`, or `--path map.paused`. It prints one row per frame where the block changed (the slot, the fields, `clock_time`), `--context N` adds frames around each change, `--fields a,b` narrows the columns, `--from/--to` bound the clock, `--all` shows every frame. It never dumps whole payloads. If it doesn't show what you need, extend the tool rather than writing a one-off.
- Show a compact table of a few frames before, during and after each trigger moment, plus one or two ordinary frames, and any frames where other slots change at the same time. Frames arrive about 1 s apart, so a quick sequence can skip a state (a 1 -> 3 cooldown with no 0 frame; this is what `8dbc24d` fixed).
- Look for edge cases in the same file: death, hero swap or transform (Centaur, Invoker, Kez, Largo), pause, a match change. If the recording has none, say that, and don't claim they work.
- From the table, state what you infer: which fields move on the trigger, what `cooldown` / `charges` / the name do, whether it needs a new ability or item shape. Then ask the user to confirm that reading (the frames you picked and the inferred trigger) before you write code. A short "this is what I see, is this the moment you mean?" is enough.

If the recording doesn't contain the trigger, say so and ask for another one; don't invent field names.

### Decision: generic base, subclass, or new type

Go down this list and stop at the first that fits.

1. **An existing event on an existing type already does it.** Check the monitor tables in `CLAUDE.md` and the `Literal[...]` of each config. Often the answer is a rule, not code (use `dota-rules`).
2. **Add an event to an existing type.** Add the literal to its config's `event`, a class that declares it (`for_type = MonitorType.ITEM`, `for_event = "X"` in the class body; the config's `_create` finds it through `monitor_class`), and a label in `app.js`.
3. **Specialise one target of a type** when most targets behave one way and a single item or ability differs. Subclass the generic monitor, override only the differing hook, and set `for_target` to a tuple of the item or ability names (type and event are inherited; other events of that target fall back to the generic classes):
   - Blink: `BlinkCooldownStartedMonitor` overrides `_started` to ignore the 3 s damage-cancel cooldown. It also has its own `blink` type as a shortcut for `item` on `item_blink`.
   - Wards: `WardCooldownStartedMonitor`, `for_target = ("item_ward_observer", "item_ward_sentry", "item_ward_dispenser")`. Their `max_cooldown` sticks at 1 after a use, so the generic `cooldown == max_cooldown - 1` check matched every frame; a use is a plain cooldown rise.
   - Midas: its own `midas` type because its events are about charges, not cooldowns, and the target is fixed (`item_hand_of_midas`).
   Prefer specialising by name inside an existing type (`for_target`) over a new `MonitorType`; a new type only earns its place when the events themselves are different or the target is fixed and the editor needs a dedicated entry.
4. **A new monitor type.** Use it when the data source or the meaning is different from every existing one.

### Choosing the base class

| Base | Use when | You write |
|---|---|---|
| `LevelMonitor` | The trigger is one edge of a true/false signal (`MapMonitor`, `OnceMonitor`, `HeroBoolMonitor`, item acquired / lost) | `get_level(snap) -> bool \| None`: the signal in this update (item held, daytime, alive), not the event's condition; None if the part you need is missing. Plus `edge = Edge.RISING` (false -> true) or `Edge.FALLING` (true -> false), as a class field or in `__init__` when the rule decides it. A pair of events on one signal shares `get_level` and differs only in `edge` (`ItemLostMonitor(ItemAcquiredMonitor)`) |
| `EdgeMonitor` | Any other change between two updates (`HeroIntMonitor`, `HeroBuffMonitor`, `PeriodicMonitor`) | `should_fire(prev, curr) -> bool`; False if the part you need is missing from either |
| `TargetedMonitor` + one of the above | Watches one named item or ability (`self._target`): `class CooldownStartedMonitor(TargetedMonitor, EdgeMonitor)` | the method of the base it's combined with; `self._target` comes from `rule.monitor.target`. A target-specific class overrides a hook (`_started`, `_is_cast`), not `should_fire`, and doesn't call `super()` outside `__init__` |

Rules for all of them:

- `LevelMonitor` and `EdgeMonitor` keep no state: `GameState` passes the previous update, and `run` calls `should_fire` only when there is one from the same match. Mark your `get_level` / `should_fire` `@final`.
- Nothing fires when the part you need is missing from either update; the comparison across that gap is lost. The "missing snapshot part" test enforces that nothing fires.
- For both parts of an update pair use the base's helpers, which return `(None, None)` if either update lacks the part: `prev_items, curr_items = self._items(prev, curr)` (also `_abilities`, `_heroes`, `_maps`).
- Only set `runs_before_horn = True` if the monitor reads nothing but the map clock (periodic and once). Pre-game frames carry no hero, items or abilities.
- Only set `runs_after_game = True` if the monitor must see post-game (the match result). Those snapshots carry only `map` and `team`.
- One monitor instance per rule. Never share state between rules or key anything by target alone.

## 3. State parsing: do the data shapes already exist?

Typed state lives in `src/state/`. A monitor should read typed fields, not the raw dict. Check whether the parser already exposes what you need, and only extend it when it does not.

**Abilities** (`src/state/abilities.py`) are parsed per slot by `_parse_ability`. The base `Ability` has the common fields (`slot_id`, `name`, `level`, `can_cast`, `passive`, `ability_active`, `cooldown`, `max_cooldown`, `ultimate`). Some abilities report extra fields and a different meaning for `cooldown`; those get their own frozen subclass of `Ability`, selected inside `_parse_ability` by which keys are present. Today:

- `ChargeAbility` (key `charges` present): Shrapnel, Demonic Purge. `cooldown` doesn't track the recharge, so a cast is a drop in `charges`.

To decide whether your ability needs a new shape:

1. Print the ability's raw dict across a cast, a recharge and a level-up from a recording.
2. If it has only the common fields and `cooldown` goes up on cast, it is the base shape: no parser change, the existing `AbilityCooldownStartedMonitor` covers it.
3. If it has extra keys, or `cooldown` stays 0 on cast, or the name changes in place, or other slots change at the same time, it is a new shape. We add shapes as we meet them, not speculatively. Add the subclass with the new fields, extend the key check in `_parse_ability` (make sure the check is specific enough not to catch existing shapes), and add a branch in `should_fire`, as the `ChargeAbility` branch does. The in-place transform check (`_transformed`) is only for a name vanishing from a slot; don't overload it.
4. Keep the shape's docstring honest: say which heroes motivated it and what `cooldown` means for it.

**Items** (`src/state/items.py`): `EmptyItem`, `NoChargeItem`, `SingleChargeItem`, `MultiChargeItem`. A new item shape follows the same rule: add a type only when the raw fields differ, and make monitors `isinstance`-check it (see `_get_cooldown`).

**Other parts** (`hero.py`, `player.py`, `map.py`): add the field to the typed parser, from `.get()` with a safe default so older recordings still parse. Remember pre-game frames only carry `map`.

Parsing changes get a parser test too (below).

## 4. Wire it up

Backend, in this order:

1. The monitor module (`src/rules/<name>_monitor.py`, or the existing module if you extended one): config model (a `MonitorConfig` subclass with `type: Literal[MonitorType.X]`, its fields, `_create(bus, rule)` and the `event_key` property) and the monitor class. One module holds both. `event_key` names the trigger as a string built from `type` and every field that tells two triggers apart (`hero_buff:<buff>:<event>`, `periodic:<period>:<offset>:<min>:<max>`); only one rule may have a given key, and the monitor publishes under it. A config with `target` and `event` gets it from `TargetedMonitorConfig`.
2. `MonitorType` value in `src/rules/monitor_config.py`.
3. The config class in the `AnyMonitor` union in `src/rules/config.py` (and its import). Nothing else in the compiler changes: it calls `rule.monitor.build(bus, rule)`.
4. **The editor's key:** `triggerKey` in `app.js` must build the same string as `event_key` (see below). The default `<type>:<target>:<event>` works for targeted monitors; a monitor identified by other fields needs a branch there (periodic, once, hero_buff, hero_bool), as one with an alias does (blink is `item` on `item_blink`). Add the new type to `TRIGGERS` in `tests/test_event_keys.py`, with near misses that must get different keys: the test fails if a type is missing, and runs `triggerKey` under node to compare.
5. **Docs:** update `CLAUDE.md` (monitor table, project structure, and any new design note, including why a special case exists) and the `dota-rules` skill if a user can now ask for the trigger.

Editor (`src/config_ui/static/app.js`, vanilla, no build step):

- An event list like `ITEM_EVENTS` / `ABILITY_EVENTS` / `GAME_EVENTS` entry giving the label and description the user sees. A `GAME_EVENTS` entry carries the monitor's extra fields in `monitor: { ... }` (e.g. `{ field: "buyback_cooldown" }` for `hero_int`); the editor merges them with `type` and `event` when it creates the rule.
- `triggerKey` and `monitorTarget` if the monitor is identified by something other than `type + target + event` (reminders and blink need this).
- `describeTrigger` for the rule's title, sub-title and image.
- `ruleKind` so the rule lands in the right "All rules" filter, and the picker path (`select(...)`, the `sel.kind` branches near the event list) so the user can pick it.
- If the monitor has fields beyond `target` and `event`, the inspector needs controls and the save path (`RulesConfig` validation) must round-trip them.

Check the editor in a browser (`uv run python -m src.main --no-browser`, open `/ui`) with sound volume set to 0 when you run the app. Create the rule, save, reload, and confirm the rule is still shown under the right filter.

## 5. Tests

Tests go in `tests/test_compiler_and_monitors.py` (monitors) and `tests/test_game_state.py` / the relevant state test (parsers), run with `uv run pytest`. Follow the helpers already there: `_setup(rules)` returns `(compiled, bus, probe, executors)`, where `probe.count` / `probe.keys` are what the rules published (`tests/helpers.py`); `sound()` is the action to use, `_ability_starts(targets, frames)` counts firings per ability, `_ability_snap` / `_slots_snap` build frames.

A new monitor needs, at minimum:

1. **Fires on the trigger, exactly once.** Build a short frame sequence and assert the exact count of events published on the bus (`probe.count`), not just "at least one".
2. **Does not fire when it shouldn't.** The nearby cases that look similar: the previous state repeating, the first frame, a different target, a different slot.
3. **A new match starts clean.** Feed frames with `feed(compiled, snap)`, call `new_match(compiled)` (no previous update, as `GameState` does on a match change), then feed a changed frame and check nothing fires (see `test_a_new_match_has_no_previous_update`).
4. **Add it to `test_every_monitor_does_nothing_when_its_snapshot_part_is_missing`.** Add a rule for the new monitor to that list; the test compiles every type and checks nothing fires on a snapshot with all parts `None`.
5. **Config round-trip.** The rule validates through `RulesConfig` (the `AnyMonitor` discriminator picks it) and bad values are rejected. Add to `tests/test_config.py` if there are fields with constraints.
6. **Event key.** Add the type to `TRIGGERS` in `tests/test_event_keys.py` (see Backend step 4): `event_key` and the editor's `triggerKey` must agree, and triggers that differ must get different keys.
8. **Parser test** for a new ability, item or other shape: raw dict in, expected typed object out, including that existing shapes still parse to their old types.

When the work started from a real recording, add a **regression test from that data**: copy the few relevant frames inline (as tuples or small dicts, the way the Invoker, Kez and Largo tests do), never reference a file in `recordings/` because that folder is gitignored and absent in CI. Name the test after the hero or situation, and put a comment saying what the real game did.

Finally, replay the recording through the running app (`dota-replay` skill, a sound action at `sound.volume` 0, since rules with no enabled actions are skipped) and confirm the fired events match what the user expected in game, then run the whole suite.

## 6. Hand-off

When the implementation and tests are done and the suite passes, give the user a short summary. Keep it brief, with these two parts:

**Code changes**
- Route taken (event on an existing type, specialised target, new type) and why.
- Whether a new ability or item shape was needed, and what it is.
- Files changed, one line each, and the tests added.
- Anything you couldn't verify without a live game.

**`rules.json` schema implications**
- The exact new or changed `monitor` block, as a JSON example (`type`, fields, allowed `event` values).
- Whether existing rules still load unchanged (they should; say so, or say what breaks and why).
- Its `event_key` format, any new validation rule, and any effect on the editor (new picker entry, new inspector field).
- Whether `rules.example.json` or the `dota-rules` skill needed an update.

Then stop and let the user review. **Do not commit until they explicitly approve.** If they ask for changes, make them and give the summary again; approval of an earlier version doesn't carry over. Once they approve, commit on the current branch (no new branch, no push, no attribution trailers).
