"use strict";

const CDN = "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/";
const itemImg = (img) => `${CDN}items/${img}.png`;
const abilityImg = (key) => `${CDN}abilities/${key}.png`;
const heroImg = (key) => `${CDN}heroes/${key}.png`;

// ---- What each kind of trigger can listen for ----

const ITEM_EVENTS = [
  { event: "ITEM_ACQUIRED", label: "Bought", desc: "When the item lands in your inventory (bought, picked up or assembled)." },
  { event: "COOLDOWN_STARTED", label: "Used", desc: "When you activate the item and it goes on cooldown." },
  { event: "COOLDOWN_READY", label: "Ready", desc: "When the item comes off cooldown and can be used again." },
  { event: "ITEM_LOST", label: "Lost", desc: "When the item leaves your inventory (sold, dropped, consumed or disassembled)." },
];

const MIDAS_EVENTS = [
  { event: "CHARGED", label: "1 charge", desc: "Hand of Midas has a charge ready.", monitor: { type: "midas" } },
  { event: "OVERCHARGED", label: "2 charges", desc: "Hand of Midas is sitting on 2 charges. Use it!", monitor: { type: "midas" } },
];

const ABILITY_EVENTS = [
  { event: "COOLDOWN_STARTED", label: "Cast", desc: "When you cast this ability and it goes on cooldown. Only fires once the ability is learned." },
];

const GAME_EVENTS = [
  { type: "map", event: "DAYTIME_STARTED", label: "Day breaks", sub: "Every day cycle", glyph: "☀️", baseline: true },
  { type: "map", event: "NIGHTTIME_STARTED", label: "Night falls", sub: "Every night cycle", glyph: "🌙", baseline: true },
  { type: "map", event: "PAUSED", label: "Game paused", sub: "Anyone pauses", glyph: "⏸️", baseline: true },
  { type: "map", event: "UNPAUSED", label: "Game unpaused", sub: "Play resumes", glyph: "▶️", baseline: true },
  { type: "hero", event: "HERO_KILLED", label: "You died", sub: "Your hero is killed", glyph: "💀" },
  { type: "hero", event: "HERO_RESPAWNED", label: "You respawned", sub: "Back from the fountain", glyph: "✨" },
  { type: "hero_bool", event: "AGHANIMS_SCEPTER_TRUE", label: "Aghanim's Scepter", sub: "You get the Scepter upgrade", img: itemImg("ultimate_scepter"), monitor: { field: "aghanims_scepter", value: true } },
  { type: "hero_bool", event: "AGHANIMS_SHARD_TRUE", label: "Aghanim's Shard", sub: "You get the Shard upgrade", img: itemImg("aghanims_shard"), monitor: { field: "aghanims_shard", value: true } },
  { type: "hero_int", event: "BUYBACK_COOLDOWN_RISES", label: "Buyback used", sub: "You buy back into the game", glyph: "💰", monitor: { field: "buyback_cooldown" } },
  { type: "midas", event: "CHARGED", label: "Midas ready", sub: "1 charge available", img: itemImg("hand_of_midas") },
  { type: "midas", event: "OVERCHARGED", label: "Midas overcharged", sub: "2 charges, wasted gold!", img: itemImg("hand_of_midas") },
];

// Permanent buffs come from static/permanent_buffs.json (key, name, tooltip, description, kind, icon), so tracking a new
// buff is a data change. The backend takes any buff name; `kind` is Dota knowledge kept only here:
// "monotonic" buffs only grow (one "Stack gained" tab), "bidirectional" ones also drop (a "Stack lost" tab too).
let BUFFS = [];
const BUFF_ICON = { ability: abilityImg, item: itemImg, hero: heroImg };
const buffIcon = (b) => {
  const [src, name] = b.icon.includes(":") ? b.icon.split(":") : ["ability", b.icon];
  return (BUFF_ICON[src] || abilityImg)(name);
};
const buffEvents = (key, kind) => [
  { event: "STACK_GAINED", label: "Stack gained", desc: "Each time this buff's stack count goes up." },
  ...(kind === "bidirectional" ? [{ event: "STACK_LOST", label: "Stack lost", desc: "Each time this buff's stack count goes down." }] : []),
].map((e) => ({ ...e, monitor: { type: "hero_buff", buff: key, event: e.event } }));

// Periodic triggers on the game clock. offset shifts each trigger (negative = that many seconds early);
// min_time / max_time are clock seconds limiting which triggers fire. Timings follow the current patch.
const REMINDER_PRESETS = [
  { id: "stack", label: "Stack camps", sub: "Every minute at x:53", glyph: "🏕️", monitor: { period: 60, offset: -7, min_time: 0, max_time: null } },
  { id: "bounty_rune", label: "Bounty runes", sub: "20 s before each 3:00 bounty", glyph: "💰", monitor: { period: 180, offset: -20, min_time: 0, max_time: null } },
  { id: "power_rune", label: "Power rune", sub: "15 s before each 2:00 rune, from 6:00", glyph: "⚡", monitor: { period: 120, offset: -15, min_time: 345, max_time: null } },
  { id: "wisdom_rune", label: "Wisdom runes", sub: "30 s before each 7:00 rune", glyph: "📘", monitor: { period: 420, offset: -30, min_time: 0, max_time: null } },
  { id: "lotus", label: "Lotus pool", sub: "15 s before each 3:00 lotus", glyph: "🪷", monitor: { period: 180, offset: -15, min_time: 0, max_time: null } },
];

const LIGHT_PRESETS = ["#ff0000", "#ff8800", "#ffd23f", "#33cc33", "#00c8ff", "#3355ff", "#a020f0", "#ffffff"];

// ---- State ----

const S = {
  config: null,       // rules.json as last loaded / edited
  saved: "",          // JSON of rules.json as last seen, to tell what isn't saved yet
  version: null,      // its version (ETag), so a save never overwrites newer rules
  mark: "",           // JSON of the config at the last undo step
  media: [],
  catalog: { heroes: [], items: [] },
  tab: "rules",
  selection: null,    // { kind: "item"|"ability"|"game"|"reminder", key, event? }
  activeEvent: null,
  heroKey: null,
  itemQuery: "",
  heroQuery: "",
  heroAttr: null,
  newRuleIds: new Set(),
  clips: [],          // soundboard.json clips (saved immediately, not with the rules)
  maxClip: 5.2,
  clipQuery: "",
  ruleQuery: "",
  ruleKind: "",       // All rules filters: "" | item | ability | game | reminder
  ruleAction: "",     // "" | play_sound | light | webhook | missing
  listPrefs: {},      // group and sort choices of the rule lists (see loadListPrefs)
  packs: [],          // sound packs, yours and friends' merged (saved immediately, see src/sound_packs.py)
  installed: [],      // packs added from other people (see src/installed_packs.py)
  packsByRule: false, // whether the running app knows packs of rules (an older one only knows sounds)
  picking: null,      // ids of the rules ticked in All rules for a pack, while selecting
  packOpen: null,     // Sound packs tab: key of the pack being viewed
  onlyDiff: true,     // Friends tab: hide rules identical to yours
  sharing: null,      // /api/sharing: folder, name, friends' rules and clips
  join: null,         // joining a shared folder from its link: { link, name, status }
  invite: null,       // /api/sharing/invite links while the invite panel is open
  shareSetup: null,   // folder picker state while turning sharing on or changing it
  stats: null,        // /api/stats matches, newest first; null until loaded
  statsMatch: "",     // Stats tab: "" for all matches, else the match id shown
  statsOpen: new Set(), // Stats tab: lists showing every row, not just the top ones
  openDota: new Map(), // match id -> the finished match with everyone's result (src/opendota.py), "loading", or null if OpenDota hasn't got it
};

const lookup = { items: new Map(), abilities: new Map() };

const $ = (sel, root = document) => root.querySelector(sel);
const ICONS = {
  pencil: "M17 3a2.8 2.8 0 0 1 4 4L7.5 20.5 2 22l1.5-5.5z",
  trash: "M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2m3 0-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6m5 5v6m4-6v6",
  save: "M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2zM17 21v-8H7v8M7 3v5h8",
  sound: "M11 5 6 9H2v6h4l5 4V5zM15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14",
  light: "M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.2 1 2.3h6c0-1.1.4-1.8 1-2.3A7 7 0 0 0 12 2z",
  webhook: "M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7",
  shuffle: "M16 3h5v5M4 20 21 3M21 16v5h-5M15 15l6 6M4 4l5 5",
  plus: "M12 5v14M5 12h14",
  copy: "M9 9h13v13H9zM5 15H2V2h13v3",
  swap: "M17 1l4 4-4 4M3 11V9a4 4 0 0 1 4-4h14M7 23l-4-4 4-4M21 13v2a4 4 0 0 1-4 4H3",
  upload: "M12 16V4M7 9l5-5 5 5M4 20h16",
  invite: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM19 8v6M22 11h-6",
};
const icon = (name) => {
  const el = document.createElement("span");
  el.className = "ico";
  el.innerHTML = `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICONS[name]}"/></svg>`;
  return el;
};

const h = (tag, attrs = {}, ...children) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
};

// ---- API ----

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(body.error || res.statusText), { body });
  return body;
}

async function loadAll() {
  S.listPrefs = loadListPrefs();
  const getConfig = async () => {
    const res = await fetch("/api/config");
    if (!res.ok) throw new Error(res.statusText);
    S.version = res.headers.get("ETag");
    return res.json();
  };
  const [config, media, board, info, buffs, now] = await Promise.all([
    getConfig(), api("/api/media"), api("/api/soundboard"), api("/api/info"),
    api("/ui/static/permanent_buffs.json").catch(() => []),
    api("/api/live").catch(() => null),
  ]);
  BUFFS = buffs;
  S.dataDir = info.data_dir;
  $("#power").hidden = !info.can_shutdown;
  $("#recording-menu").hidden = !info.recording;
  S.config = config;
  S.media = media;
  S.clips = board.clips;
  S.maxClip = board.max_seconds;
  S.saved = S.mark = JSON.stringify(config);
  renderTopbar();
  if (S.tab === "rules" && isNewMatch(now)) { live.data = now; S.tab = "live"; }
  render();
  if (S.tab === "live") pollLive();
  api("/ui/static/benchmarks.json").then((b) => { live.benchmarks = b; }).catch(() => { /* shown without expected numbers */ });
  loadPacks().then(render);
  loadSharing().then(render);
  // The catalog may need a first-time download, so don't block on it.
  api("/api/catalog").then((cat) => {
    S.catalog = cat;
    lookup.items = new Map(cat.items.map((i) => [i.key, i]));
    lookup.abilities = new Map();
    for (const hero of cat.heroes) for (const ab of hero.abilities) lookup.abilities.set(ab.key, { ...ab, hero });
    if (cat.offline) toast("Couldn't download the Dota hero & item list. You can still edit existing rules.", "err");
    render();
  }).catch(() => {
    S.catalog = { heroes: [], items: [], offline: true };
    toast("Couldn't load the Dota hero & item list.", "err");
    render();
  });
}

// ---- Rule helpers ----

const isBlink = (m) => m.type === "blink";
const monitorTarget = (m) => (m.type === "midas" ? "item_hand_of_midas" : isBlink(m) ? "item_blink" : m.target);

const periodicKey = (m) => [m.period, m.offset ?? 0, m.min_time ?? null, m.max_time ?? null].join("|");

function sameMonitor(a, b) {
  const norm = (m) => (isBlink(m) ? { type: "item", target: "item_blink", event: m.event } : m);
  a = norm(a); b = norm(b);
  if (a.type === "periodic" || b.type === "periodic") return a.type === b.type && periodicKey(a) === periodicKey(b);
  if (a.type === "once" || b.type === "once") return a.type === b.type && a.time === b.time;
  return a.type === b.type && (a.target || "") === (b.target || "") && (a.buff || "") === (b.buff || "") && a.event === b.event;
}

const rulesFor = (monitor) => S.config.rules.filter((r) => sameMonitor(r.monitor, monitor));
const activeActions = (r) => r.actions.filter((a) => a.enabled !== false);

function rulesForTarget(target) {
  return S.config.rules.filter((r) => monitorTarget(r.monitor) === target && activeActions(r).length);
}

function ruleIdFor(monitor) {
  const target = (monitor.target || (monitor.buff ? monitor.buff.replace(/^modifier_/, "") : monitor.field ? "hero" : monitor.type)).replace(/^item_/, "");
  const suffix = {
    ITEM_ACQUIRED: "bought", BUYBACK_COOLDOWN_RISES: "buyback_used", COOLDOWN_STARTED: "used", COOLDOWN_READY: "ready", ITEM_LOST: "lost",
  }[monitor.event] || monitor.event.toLowerCase();
  let id = `${target}_${suffix}`;
  for (let n = 2; S.config.rules.some((r) => r.id === id); n++) id = `${target}_${suffix}_${n}`;
  return id;
}

function ensureRule(monitor) {
  let rule = rulesFor(monitor)[0];
  if (!rule) {
    rule = { id: ruleIdFor(monitor), monitor: { ...monitor }, actions: [] };
    S.config.rules.push(rule);
    S.newRuleIds.add(rule.id);
  }
  return rule;
}

function nextPriority() {
  let max = 0;
  for (const r of S.config.rules) for (const a of r.actions) if (a.type === "light" && a.priority) max = Math.max(max, a.priority);
  return max + 1;
}

const isBaseline = (monitor) => monitor.type === "map";
const hex = (a) => "#" + [a.r, a.g, a.b].map((v) => v.toString(16).padStart(2, "0")).join("");
const rgb = (hexStr) => ({ r: parseInt(hexStr.slice(1, 3), 16), g: parseInt(hexStr.slice(3, 5), 16), b: parseInt(hexStr.slice(5, 7), 16) });
const stripExt = (name) => name.replace(/\.[^.]+$/, "");
const fileName = (file) => stripExt(file.replace(/^(media|installed_packs\/[^/]+\/[^/]+)\//, ""));
const mediaLabel = (m) => stripExt(m.name);
const hasMedia = (file) => S.media.some((m) => m.file === file) || installedFiles.has(file);
// A play_sound action holds weighted clips; the editor only offers a single clip at 100% for now
const clipOf = (a) => a.clips[0];
const CLIP_COLOURS = ["#c9a65a", "#4f8fd6", "#5fa85a", "#b8392a", "#8a6ad1", "#3fb0b0"];

function describeTrigger(m) {
  const ev = (list) => list.find((e) => e.event === m.event)?.label || m.event;
  if (m.type === "item" || m.type === "blink") {
    const target = monitorTarget(m);
    const item = lookup.items.get(target);
    return { title: `${item?.name || target} · ${ev(ITEM_EVENTS)}`, sub: target, img: item ? itemImg(item.img) : itemImg(target.replace(/^item_/, "")) };
  }
  if (m.type === "hero_buff") {
    const b = BUFFS.find((x) => x.key === m.buff);
    const ev = buffEvents(m.buff, "bidirectional").find((e) => e.event === m.event);
    return { title: `${b?.name || m.buff} · ${ev?.label || m.event}`, sub: m.buff, img: b ? buffIcon(b) : undefined, glyph: b ? undefined : "✚" };
  }
  if (m.type === "ability") {
    const ab = lookup.abilities.get(m.target);
    return { title: `${ab?.name || m.target} · Cast`, sub: ab ? `${ab.hero.name} · ${m.target}` : m.target, img: abilityImg(m.target), square: true };
  }
  if (m.type === "periodic") {
    const preset = reminderPreset(m);
    return { title: preset ? `Reminder · ${preset.label}` : `Reminder · every ${clock(m.period)}`, sub: reminderSummary(m), glyph: preset?.glyph || "⏰" };
  }
  if (m.type === "once") return { title: `Reminder · at ${clock(m.time)}`, sub: `Once at ${clock(m.time)}`, glyph: "⏰" };
  const g = GAME_EVENTS.find((e) => e.type === m.type && e.event === m.event);
  return { title: g?.label || m.event, sub: g?.sub || m.type, img: g?.img, glyph: g?.glyph };
}

// ---- Reminders (periodic and once monitors) ----

const isReminder = (m) => m.type === "periodic" || m.type === "once";

// Game clock seconds as m:ss; the clock is negative before the horn
const clock = (sec) => `${sec < 0 ? "-" : ""}${Math.floor(Math.abs(sec) / 60)}:${String(Math.abs(sec) % 60).padStart(2, "0")}`;
function parseClock(text) {
  const t = text.trim();
  if (!t) return null;
  const m = t.match(/^(-)?(?:(\d+):)?(\d{1,2})$/);
  if (!m) return undefined;
  const sec = (+(m[2] || 0)) * 60 + +m[3];
  return m[1] ? -sec : sec;
}
const reminderPreset = (m) => REMINDER_PRESETS.find((p) => sameMonitor({ type: "periodic", ...p.monitor }, m));

// The first few clock times this reminder fires at, as the backend computes them
function reminderTimes(m, count = 4) {
  const off = m.offset ?? 0;
  const start = Math.max(m.min_time ?? -90, -90);
  let t = start + (((off - start) % m.period) + m.period) % m.period;
  const out = [];
  for (; out.length < count && (m.max_time == null || t <= m.max_time); t += m.period) out.push(t);
  return out;
}

function reminderSummary(m) {
  const off = m.offset ?? 0;
  const shift = off < 0 ? `, ${-off} s early` : off > 0 ? `, ${off} s late` : "";
  const range = [m.min_time != null ? `from ${clock(m.min_time)}` : "", m.max_time != null ? `until ${clock(m.max_time)}` : ""].filter(Boolean).join(" ");
  return `Every ${clock(m.period)}${shift}${range ? `, ${range}` : ""}`;
}

function addReminder(preset) {
  const monitor = { type: "periodic", period: 300, offset: 0, min_time: 0, max_time: null, ...preset?.monitor };
  let rule = preset && rulesFor(monitor)[0];
  if (!rule) {
    const base = `reminder_${preset?.id || "custom"}`;
    let id = base;
    for (let n = 2; S.config.rules.some((r) => r.id === id); n++) id = `${base}_${n}`;
    rule = { id, monitor, actions: [] };
    S.config.rules.push(rule);
    S.newRuleIds.add(id);
  }
  S.tab = "events";
  select({ kind: "reminder", key: rule.id });
}

// ---- Auto save ----
// Every edit ends in markDirty(), which saves once you pause. Saving never swaps out the objects being
// edited, so you can keep going meanwhile. If rules.json changed elsewhere (another tab), the two are merged.

const SAVE_DELAY = 1200;  // ms without a click or key before saving
const RETRY_DELAY = 5000; // ms between tries while the app isn't answering
const saver = { timer: null, running: null, errors: [], partial: 0, toasted: "" }; // partial: rules held back while the rest was saved

function markDirty() {
  scheduleSave();
  renderStatus();
}

function scheduleSave(delay = SAVE_DELAY) {
  clearTimeout(saver.timer);
  saver.timer = isDirty() ? setTimeout(save, delay) : null;
  if (!saver.timer) saver.errors = []; // the edit that couldn't be saved is gone
}

// A rule made in this session that has no actions (yet, or any more) isn't saved
const isDraft = (r) => !r.actions.length && S.newRuleIds.has(r.id);
const cleanedConfig = () => ({ ...S.config, rules: S.config.rules.filter((r) => !isDraft(r)) });
const snapshot = () => JSON.stringify(cleanedConfig());
const isDirty = () => !!S.config && snapshot() !== S.saved;

function renderStatus() {
  if (!S.config) return;
  const status = $("#status");
  const dirty = isDirty();
  const failed = dirty && saver.errors.length > 0;
  status.textContent = failed ? `${saver.partial ? `${plural(saver.partial, "rule")} not saved` : "Not saved"}: see why` : dirty ? "Saving…" : "All changes saved";
  status.className = `status ${failed ? "err" : dirty ? "" : "ok"}`;
  status.disabled = !failed;
  renderUndo();
}

function save() {
  clearTimeout(saver.timer);
  saver.timer = null;
  saver.running ||= pushChanges().finally(() => { saver.running = null; renderStatus(); });
  return saver.running;
}

// Save until the editor and rules.json agree, including edits made while a save was on its way
async function pushChanges() {
  for (let n = 0; n < 10 && isDirty(); n++) if (!await pushOnce()) return;
}

// One save. Returns whether there may be more to save.
async function pushOnce() {
  recordUndo();
  const local = snapshot();
  const was = JSON.parse(S.saved);
  let body = JSON.parse(local);
  const held = new Map(); // rules the app refused -> why; the rest is saved without them
  const finish = (errors, partial = 0) => {
    saver.errors = errors;
    saver.partial = partial;
    return snapshot() !== local;
  };
  for (;;) {
    if (JSON.stringify(body) === S.saved) return finish([...held.values()].flat(), held.size);
    let res;
    try {
      res = await api("/api/config", { method: "PUT", headers: { "Content-Type": "application/json", ...(S.version ? { "If-Match": S.version } : {}) }, body: JSON.stringify(body) });
    } catch (e) {
      if (!S.config) return false;
      if (e.body?.config) { takeNewer(e.body.config, e.body.version); return true; }
      if (!e.body) {
        clearTimeout(saver.timer);
        saver.timer = setTimeout(save, RETRY_DELAY);
        return finish([{ label: "Soundbo isn't answering", msg: "Your changes are saved as soon as it's running again. Keep this tab open." }]) && false;
      }
      const errors = e.body.errors || [{ loc: [], msg: e.message }];
      const bad = errors.map((er) => (er.loc[0] === "rules" && body.rules[er.loc[1]]) || null);
      if (bad.every((r) => r && !held.has(r.id))) {
        // Only some rules are wrong, like a webhook still being filled in: keep their saved version for now
        errors.forEach((er, i) => held.set(bad[i].id, [...(held.get(bad[i].id) || []), { label: describeTrigger(bad[i].monitor).title, msg: er.msg }]));
        body = { ...body, rules: body.rules.flatMap((r) => (held.has(r.id) ? was.rules.filter((w) => w.id === r.id) : [r])) };
        continue;
      }
      const all = errors.map((er, i) => ({ label: bad[i] ? describeTrigger(bad[i].monitor).title : er.loc.join(" › ") || "Rules", msg: er.msg }));
      const text = all.map((er) => `${er.label}: ${er.msg}`).join("\n");
      if (text !== saver.toasted) toast(h("div", {}, h("strong", {}, "Couldn't save. Fix this first:"), h("ul", {}, all.map((er) => h("li", {}, `${er.label}: ${er.msg}`)))), "err", 9000);
      saver.toasted = text;
      return finish(all);
    }
    if (!S.config) return false;
    const saved = res.config || await api("/api/config"); // an older app still running doesn't send it back
    const more = finish([...held.values()].flat(), held.size);
    saver.toasted = "";
    merge(body, saved);
    S.saved = JSON.stringify(saved);
    S.version = res.version;
    // Which rules a pack covers may have changed
    if (S.packs.length || S.installed.length) loadPacks().then(() => { if (["rules", "packs"].includes(S.tab)) render(); });
    if (res.restart_required && !same(was.lighting, saved.lighting)) toast("Saved. Restart the app for the lighting change to apply.", "ok");
    return more;
  }
}

// rules.json changed outside this tab: bring that in, keeping what you changed here
function takeNewer(config, version) {
  const changed = merge(JSON.parse(S.saved), config);
  S.saved = JSON.stringify(config);
  S.version = version;
  if (!changed) return;
  renderTopbar();
  render();
  toast("Updated with rules changed in another tab.", "ok");
}

async function checkForNewer() {
  if (!S.config || !S.version || saver.running) return;
  const res = await fetch("/api/config").catch(() => null);
  const version = res?.headers.get("ETag");
  if (!res?.ok || version === S.version) return;
  const config = await res.json();
  if (S.config && !saver.running) { takeNewer(config, version); markDirty(); }
}

// Equal apart from what the app fills in: defaults (missing on one side) and the time a rule changed
function alike(a, b) {
  if (a === undefined || b === undefined || a === b) return true;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v, i) => alike(v, b[i]));
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return false;
  return Object.keys(a).every((k) => k === "updated" || alike(a[k], b[k]));
}

// Make `mine` equal `next` without replacing its objects: the inspector's inputs point at them
function adopt(mine, next) {
  if (Array.isArray(mine) && Array.isArray(next)) {
    mine.splice(0, Infinity, ...next.map((v, i) => adopt(mine[i], v)));
    return mine;
  }
  if (!mine || !next || typeof mine !== "object" || typeof next !== "object" || Array.isArray(mine) || Array.isArray(next)) return structuredClone(next);
  const values = Object.entries(next).map(([k, v]) => [k, adopt(mine[k], v)]);
  for (const k of Object.keys(mine)) delete mine[k];
  return Object.assign(mine, Object.fromEntries(values)); // in next's key order, so the two compare equal as JSON
}

// Apply what changed from `base` to `next` to the editor's copy, except where the editor has changed
// the same thing since `base`. Returns whether anything you'd notice changed.
function merge(base, next) {
  recordUndo();
  const c = S.config;
  let changed = false;
  const take = (mine, value) => { if (!alike(mine, value)) changed = true; return adopt(mine, value); };
  const top = Object.fromEntries(Object.keys(next).map((k) => [k, k !== "rules" && alike(c[k], base[k]) ? take(c[k], next[k]) : c[k]]));
  const mine = new Map(c.rules.map((r) => [r.id, r]));
  const was = new Map(base.rules.map((r) => [r.id, r]));
  const rules = [];
  for (const n of next.rules) {
    const m = mine.get(n.id), b = was.get(n.id);
    mine.delete(n.id);
    if (!m) { if (!b) { rules.push(structuredClone(n)); changed = true; } } // else you deleted it
    else rules.push((b ? alike(m, b) : isDraft(m)) ? take(m, n) : m);
  }
  for (const m of mine.values()) {
    if (was.has(m.id) && alike(m, was.get(m.id))) changed = true; // deleted there
    else rules.push(m);
  }
  c.rules.splice(0, Infinity, ...rules);
  const rest = { ...c };
  for (const k of Object.keys(c)) delete c[k];
  Object.assign(c, top, { ...rest, ...top });
  S.mark = snapshot();
  return changed;
}

// ---- Undo ----
// One step per save, or per button press for the big ones (copying a friend's rules, deleting).

const UNDO_STEPS = 30;
const undoSteps = []; // { before, after }: the config as JSON

// Close the current step: everything changed since the last one. Returns it, or null if nothing changed.
function recordUndo() {
  const now = snapshot();
  if (now === S.mark) return null;
  const step = { before: S.mark, after: now };
  S.mark = now;
  if (alike(JSON.parse(step.before), JSON.parse(step.after))) return null;
  undoSteps.push(step);
  if (undoSteps.length > UNDO_STEPS) undoSteps.shift();
  return step;
}

function undo(step) {
  recordUndo();
  step ||= undoSteps.at(-1);
  const at = undoSteps.indexOf(step);
  if (at < 0) return;
  undoSteps.splice(at, 1);
  const before = JSON.parse(step.before), after = JSON.parse(step.after);
  const changed = merge(after, before);
  const what = describeChanges(before, after);
  toast(changed ? `Undone: ${what[0].label}${what.length > 1 ? ` and ${what.length - 1} more` : ""}` : "Nothing to undo there: it has changed since.", changed ? "ok" : "");
  markDirty();
  renderTopbar();
  render();
}

function renderUndo() {
  $("#undo").disabled = !undoSteps.length && snapshot() === S.mark;
}

// A toast for something just done, with a way back
function toastUndo(text, step) {
  const button = h("button", { class: "btn btn-sm", onclick: (e) => { undo(step); e.target.closest(".toast").remove(); } }, "Undo");
  toast(h("div", { class: "toast-undo" }, h("span", {}, text), step ? button : null), "ok", 8000);
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function actionText(a) {
  if (a.type === "play_sound") return a.clips.length > 1 ? `play one of ${a.clips.length} sounds` : `play ${clipOf(a).file || "(no sound)"}${clipOf(a).volume != null ? ` at ${clipOf(a).volume}%` : ""}`;
  if (a.type === "light") return `light rgb(${a.r}, ${a.g}, ${a.b})`;
  if (a.type === "reset_light") return "reset light";
  return a.type;
}

// Human-readable list of differences between two configs
function describeChanges(was, now) {
  const out = [];
  const add = (label, detail, monitor) => out.push({ label, detail, trigger: monitor && describeTrigger(monitor) });

  if (was.sound?.volume !== now.sound?.volume) add("Master volume", `${was.sound?.volume}% → ${now.sound?.volume}%`);
  if (was.sound?.drop_ratio !== now.sound?.drop_ratio || was.sound?.min_interval !== now.sound?.min_interval) {
    add("Soundboard chattiness", `${Math.round((was.sound?.drop_ratio ?? 0) * 100)}% / ${was.sound?.min_interval ?? 0} s → ${Math.round(now.sound.drop_ratio * 100)}% / ${now.sound.min_interval} s`);
  }
  if (was.lighting?.enabled !== now.lighting?.enabled) add("Lighting", now.lighting.enabled ? "enabled" : "disabled");
  if (was.lighting?.vendor !== now.lighting?.vendor) add("Lighting vendor", `${was.lighting?.vendor} → ${now.lighting?.vendor}`);
  if (!same(was.map_colours, now.map_colours)) add("Day/night colours", "changed");

  const wasRules = new Map((was.rules || []).map((r) => [r.id, r]));
  const nowRules = new Map(now.rules.map((r) => [r.id, r]));
  const title = (r) => describeTrigger(r.monitor).title;
  for (const [id, r] of nowRules) {
    const old = wasRules.get(id);
    if (!old) { add(`New rule: ${title(r)}`, r.actions.map(actionText).join(", "), r.monitor); continue; }
    const parts = [];
    if (!same(old.monitor, r.monitor)) parts.push(`trigger ${title(old)} → ${title(r)}`);
    if (!same(old.actions, r.actions)) {
      const o = old.actions.map(actionText), n = r.actions.map(actionText);
      parts.push(`actions: ${o.join(", ") || "none"} → ${n.join(", ") || "none"}`);
    }
    for (const k of Object.keys({ ...old, ...r })) {
      if (k === "id" || k === "monitor" || k === "actions" || k === "updated" || same(old[k], r[k])) continue;
      parts.push(`${k}: ${JSON.stringify(old[k] ?? null)} → ${JSON.stringify(r[k] ?? null)}`);
    }
    if (parts.length) add(`Edited rule: ${title(r)}`, parts.join("; "), r.monitor);
  }
  for (const [id, r] of wasRules) if (!nowRules.has(id)) add(`Deleted rule: ${title(r)}`, r.actions.map(actionText).join(", "), r.monitor);
  const common = (m, other) => [...m.keys()].filter((id) => other.has(id));
  if (!same(common(wasRules, nowRules), common(nowRules, wasRules))) add("Rule order", "changed");

  if (!out.length) add("Other settings", "changed");
  return out;
}

// Nothing is written until you confirm, so Cancel leaves no file behind
function openSaveRecording() {
  const close = () => { backdrop.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const pad = (n) => String(n).padStart(2, "0");
  const now = new Date();
  const suggested = `gsi_${now.getFullYear()}_${pad(now.getMonth() + 1)}_${pad(now.getDate())}_${pad(now.getHours())}_${pad(now.getMinutes())}_${pad(now.getSeconds())}`;
  const saveIt = async () => {
    const res = await fetch("/record/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: input.value.trim() || suggested }) })
      .catch((e) => ({ ok: false, text: async () => e.message }));
    if (!res.ok) { toast((await res.text()).trim(), "err"); input.focus(); return; }
    const { file, count } = await res.json();
    toast(`Saved ${plural(count, "update")} to ${file}`, "ok", 7000);
    close();
  };
  const input = h("input", { type: "text", value: suggested, maxlength: 100, "aria-label": "Recording name", onkeydown: (e) => { if (e.key === "Enter") saveIt(); } });
  const backdrop = h("div", { class: "modal-backdrop", onmousedown: (e) => { if (e.target === backdrop) close(); } },
    h("div", { class: "modal recording-saved", role: "dialog", "aria-modal": "true", "aria-label": "Save recording" },
      h("div", { class: "modal-head" }, h("h2", {}, "Save recording"), h("button", { class: "btn btn-ghost btn-sm", "aria-label": "Close", onclick: close }, "✕")),
      h("div", { class: "recording-name" },
        h("p", { class: "hint" }, "Saves everything recorded so far to the recordings folder."),
        h("div", { class: "field" }, input, h("span", { class: "hint" }, ".jsonl"))),
      h("div", { class: "modal-foot" },
        h("span", { style: { flex: 1 } }),
        h("button", { class: "btn btn-ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn btn-gold", onclick: saveIt }, icon("save"), "Save"))));
  document.body.append(backdrop);
  document.addEventListener("keydown", onKey);
  input.select();
}

async function clearRecording() {
  if (!confirm("Throw away everything recorded so far? This can't be undone.")) return;
  const res = await fetch("/record/clear", { method: "POST" }).catch((e) => ({ ok: false, text: async () => e.message }));
  if (!res.ok) { toast((await res.text()).trim(), "err"); return; }
  const { count } = await res.json();
  toast(`Cleared ${plural(count, "update")}`, "ok");
}

async function openRecordingsFolder() {
  const res = await fetch("/api/recordings/open", { method: "POST" }).catch((e) => ({ ok: false, text: async () => e.message }));
  if (!res.ok) toast((await res.text()).trim(), "err");
}

function showSaveErrors() {
  if (!saver.errors.length) return;
  const close = () => { backdrop.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const list = (items) => h("ul", { class: "changes" }, items.map((c) => h("li", {}, h("div", {}, h("strong", {}, c.label), c.detail || c.msg ? h("div", { class: "hint" }, c.detail || c.msg) : null))));
  const backdrop = h("div", { class: "modal-backdrop", onmousedown: (e) => { if (e.target === backdrop) close(); } },
    h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": "Not saved" },
      h("div", { class: "modal-head" }, h("h2", {}, "Not saved"), h("button", { class: "btn btn-ghost btn-sm", "aria-label": "Close", onclick: close }, "✕")),
      list(saver.errors),
      h("p", { class: "hint changes-note" }, "Waiting to be saved:"),
      list(describeChanges(JSON.parse(S.saved), cleanedConfig())),
      h("div", { class: "modal-foot" },
        h("span", { style: { flex: 1 } }),
        h("button", { class: "btn btn-ghost", onclick: close }, "Close"),
        h("button", { class: "btn btn-gold", onclick: () => { close(); save(); } }, icon("save"), "Try again"))));
  document.body.append(backdrop);
  document.addEventListener("keydown", onKey);
}

async function powerOff() {
  if (isDirty()) await save();
  const unsaved = isDirty() ? "\n\nSome changes couldn't be saved. They will be lost." : "";
  if (!confirm(`Turn off Soundbo?\n\nGame sounds and lights stop until you open the app again.${unsaved}`)) return;
  try {
    await api("/api/shutdown", { method: "POST" });
  } catch (e) {
    toast(`Couldn't turn off: ${e.message}`, "err");
    return;
  }
  S.config = null; // nothing left to protect in beforeunload
  previewAudio?.pause();
  document.body.replaceChildren(h("div", { class: "off-screen" },
    h("div", { class: "off-glyph" }, "⏻"),
    h("h1", {}, "Soundbo is off"),
    h("p", {}, "Open the app again to bring back your sounds, lights and this editor. You can close this tab."),
    S.dataDir ? h("p", { class: "hint" }, "Your rules, sounds and logs are in ", h("code", {}, S.dataDir)) : null));
  document.title = "Soundbo (off)";
}

// ---- Toasts ----

function toast(content, cls = "", ms = 4000) {
  const el = h("div", { class: `toast ${cls}`, role: "status" }, content);
  $("#toasts").append(el);
  setTimeout(() => el.remove(), ms);
}

// ---- Audio preview ----

const mediaUrl = (file) => "/" + file.split("/").map(encodeURIComponent).join("/");

let previewAudio = null;
let previewBtn = null;

function previewSound(file, volume, btn) {
  if (previewAudio) {
    previewAudio.pause();
    previewBtn?.classList.remove("playing");
    if (previewBtn === btn) { previewAudio = previewBtn = null; return; }
  }
  previewAudio = new Audio(mediaUrl(file));
  previewAudio.volume = Math.min(1, (volume ?? 100) / 100);
  previewBtn = btn;
  btn?.classList.add("playing");
  previewAudio.addEventListener("ended", () => btn?.classList.remove("playing"));
  previewAudio.play().catch(() => btn?.classList.remove("playing"));
}

const playButton = (file, getVolume) => {
  const btn = h("button", { class: "play", title: "Preview", "aria-label": `Preview ${fileName(file)}` }, "▶");
  btn.addEventListener("click", (e) => { e.stopPropagation(); previewSound(file, getVolume?.(), btn); });
  return btn;
};

async function uploadFile(file, saveAs) {
  const form = new FormData();
  form.append("file", file);
  try {
    const query = saveAs ? `?name=${encodeURIComponent(saveAs)}` : "";
    const res = await api(`/api/media${query}`, { method: "POST", body: form });
    S.media = await api("/api/media");
    toast(`Added ${res.name}`, "ok");
    return res.file;
  } catch (e) {
    toast(`Upload failed: ${e.message}`, "err");
    return null;
  }
}

// ---- Top bar ----

function renderTopbar() {
  const vol = $("#master-volume");
  vol.value = S.config.sound.volume;
  $("#master-volume-out").value = `${vol.value}%`;
  S.chatCustom = false;
  renderChattiness();
  $("#lighting-enabled").checked = S.config.lighting.enabled;
  $("#lighting-vendor").value = S.config.lighting.vendor;
  renderStatus();
}

// ---- Soundboard chattiness ----
// The backend only knows two numbers (drop_ratio, min_interval); preset names live here.
// The selected preset is worked out from the numbers, and Custom's values are remembered locally.

const CHATTINESS_PRESETS = [
  { name: "Unfiltered", ratio: 0, interval: 0, hint: "Every trigger plays." },
  { name: "Lively", ratio: 0.25, interval: 15, hint: "Light thinning of the most frequent sounds only." },
  { name: "Balanced", ratio: 0.5, interval: 30, hint: "Noticeable thinning in busy fights." },
  { name: "Quiet", ratio: 0.8, interval: 60, hint: "Heavy thinning. Only sounds rarer than 60 s always play." },
];
const CUSTOM_KEY = "soundbo.chattiness.custom";

const chatCustomValues = () => {
  try { return JSON.parse(localStorage.getItem(CUSTOM_KEY)) || null; } catch { return null; }
};
const saveChatCustomValues = (v) => { try { localStorage.setItem(CUSTOM_KEY, JSON.stringify(v)); } catch { /* storage unavailable */ } };

function chattinessChoice() {
  const { drop_ratio = 0, min_interval = 0 } = S.config.sound;
  const hit = CHATTINESS_PRESETS.find((p) => p.ratio === drop_ratio && p.interval === min_interval);
  return hit && !S.chatCustom ? hit.name : "Custom";
}

function setChattiness(ratio, interval) {
  S.config.sound.drop_ratio = ratio;
  S.config.sound.min_interval = interval;
  markDirty();
  renderChattiness();
}

function renderChattiness() {
  if (!S.config) return;
  const current = chattinessChoice();
  const wantCustom = current === "Custom";
  $("#chattiness-name").textContent = current;
  const opts = $("#chattiness-options");
  opts.replaceChildren(
    ...CHATTINESS_PRESETS.map((p) => h("button", {
      type: "button", class: "chat-option" + (!wantCustom && current === p.name ? " active" : ""),
      onclick: () => { S.chatCustom = false; setChattiness(p.ratio, p.interval); },
    }, h("b", {}, p.name), h("span", {}, p.hint))),
    h("button", {
      type: "button", class: "chat-option" + (wantCustom ? " active" : ""),
      onclick: () => {
        S.chatCustom = true;
        const v = chatCustomValues() || { ratio: S.config.sound.drop_ratio, interval: S.config.sound.min_interval };
        setChattiness(v.ratio, v.interval);
      },
    }, h("b", {}, "Custom"), h("span", {}, "Set both numbers yourself.")),
  );
  $("#chattiness-custom").hidden = !wantCustom;
  const ratio = $("#chat-ratio"), interval = $("#chat-interval");
  if (document.activeElement !== ratio) ratio.value = Math.round(S.config.sound.drop_ratio * 100);
  if (document.activeElement !== interval) interval.value = S.config.sound.min_interval;
}

function setChatPopover(open) {
  $("#chattiness-pop").hidden = !open;
  $("#chattiness-btn").setAttribute("aria-expanded", String(open));
}

$("#chattiness-btn").addEventListener("click", (e) => { e.stopPropagation(); setPacksPopover(false); setChatPopover($("#chattiness-pop").hidden); });
$("#chattiness-pop").addEventListener("click", (e) => e.stopPropagation());
// Styled tooltip for any element with data-tip (and optional data-tip-title)
const tipEl = h("div", { class: "tip", role: "tooltip", hidden: true });
document.body.append(tipEl);
document.addEventListener("mouseover", (e) => {
  const t = e.target.closest?.("[data-tip]");
  if (!t) { tipEl.hidden = true; return; }
  tipEl.replaceChildren(...[t.dataset.tipTitle ? h("div", { class: "tip-title" }, t.dataset.tipTitle) : null, h("div", {}, t.dataset.tip)].filter(Boolean));
  tipEl.hidden = false;
  const r = t.getBoundingClientRect(), w = tipEl.offsetWidth, ht = tipEl.offsetHeight;
  const left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2));
  const top = r.bottom + 10 + ht > window.innerHeight ? r.top - ht - 10 : r.bottom + 10;
  tipEl.style.left = `${left}px`;
  tipEl.style.top = `${top}px`;
});
document.addEventListener("click", () => { setChatPopover(false); setPacksPopover(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { setChatPopover(false); setPacksPopover(false); } });

const onChatCustomInput = () => {
  const ratio = Math.min(100, Math.max(0, Number($("#chat-ratio").value) || 0)) / 100;
  const interval = Math.max(0, Number($("#chat-interval").value) || 0);
  saveChatCustomValues({ ratio, interval });
  S.chatCustom = true;
  S.config.sound.drop_ratio = ratio;
  S.config.sound.min_interval = interval;
  markDirty();
  $("#chattiness-name").textContent = chattinessChoice();
};
$("#chat-ratio").addEventListener("input", onChatCustomInput);
$("#chat-interval").addEventListener("input", onChatCustomInput);

$("#add-sound").addEventListener("click", () => openClipEditor());
$("#master-volume").addEventListener("input", (e) => {
  S.config.sound.volume = +e.target.value;
  $("#master-volume-out").value = `${e.target.value}%`;
  markDirty();
});
$("#lighting-enabled").addEventListener("change", (e) => { S.config.lighting.enabled = e.target.checked; markDirty(); });
$("#lighting-vendor").addEventListener("change", (e) => { S.config.lighting.vendor = e.target.value; markDirty(); });
$("#undo").addEventListener("click", () => undo());
$("#status").addEventListener("click", showSaveErrors);
$("#power").addEventListener("click", powerOff);
$("#save-recording").addEventListener("click", openSaveRecording);
$("#clear-recording").addEventListener("click", clearRecording);
$("#open-recordings").addEventListener("click", openRecordingsFolder);
document.addEventListener("keydown", (e) => {
  if (!(e.metaKey || e.ctrlKey) || e.altKey) return;
  if (e.key === "s") { e.preventDefault(); if (isDirty()) save(); }
  // While typing, undo belongs to the text box
  const typing = e.target.closest?.("input:not([type=range], [type=checkbox], [type=color]), textarea, .modal-backdrop");
  if (e.key === "z" && !e.shiftKey && !typing && S.config) { e.preventDefault(); undo(); }
});
// Still busy: wait for a pause
for (const type of ["pointerdown", "keydown"]) document.addEventListener(type, () => { if (saver.timer && !saver.errors.length) scheduleSave(); }, true);
document.addEventListener("visibilitychange", () => { if (document.hidden && isDirty()) save(); });
window.addEventListener("focus", checkForNewer);
window.addEventListener("focus", showNewMatch);
window.addEventListener("beforeunload", (e) => { if (isDirty()) { save(); e.preventDefault(); } });

$("#tabs").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-tab]");
  if (!btn) return;
  S.tab = btn.dataset.tab;
  render();
  // Pick up whatever friends synced since last look
  if (["friends", "soundboard", "rules"].includes(S.tab)) Promise.all([loadSharing(), refreshClips(), loadPacks()]).then(render);
  if (S.tab === "packs") { S.packOpen = null; render(); Promise.all([loadPacks(), refreshClips()]).then(render); }
  if (S.tab === "stats") loadStats();
  if (S.tab === "live") pollLive();
});

// ---- Sound packs ----
// A pack is a set of your rules (trigger and sounds) that can be switched off, only for you. Saved at
// once, separately from the rules. The app works out which of your rules each pack covers (`members`).

const packsOf = new Map(); // sound file -> the packs it is in
const packMembers = new Map(); // rule id -> [{ pack, file, mine, by }], one per sound of it in a pack
const friendPacks = new Map(); // "friend|rule id" -> packs that friend has the rule in

const installedFiles = new Set(); // sounds of the packs added from other people

function setPacks({ packs, by_rule, installed = [] }) {
  S.packs = packs;
  S.installed = installed;
  installedFiles.clear();
  for (const p of installed) for (const r of p.rules) for (const c of soundClips(r)) installedFiles.add(c.file);
  S.packsByRule = !!by_rule;
  for (const map of [packsOf, packMembers, friendPacks]) map.clear();
  const put = (map, key, v) => { if (!map.has(key)) map.set(key, []); if (!map.get(key).includes(v)) map.get(key).push(v); };
  for (const p of packs) {
    p.members ||= [];
    p.triggers ||= [];
    for (const s of p.sounds) put(packsOf, s.file, p);
    for (const m of p.members) put(packMembers, m.rule, { pack: p, ...m });
    for (const t of p.triggers) put(friendPacks, `${t.by}|${t.id}`, p);
    const inRules = new Set([...p.members.map((m) => m.file), ...p.triggers.flatMap((t) => t.files)]);
    p.loose = p.sounds.filter((s) => !inRules.has(s.file)); // sounds no rule in it plays
  }
  renderPacksMenu();
}
async function loadPacks() {
  try { setPacks(await api("/api/sound-packs")); } catch { /* an older app still running: no packs */ }
}
async function packCall(method, path, body) {
  if (!S.packsByRule) throw new Error("quit Soundbo and open it again first, it was updated");
  const res = await api(`/api/sound-packs${path}`, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  setPacks(res);
  return res;
}

const packLabel = (p) => `${p.emoji || "❖"} ${p.name}`;
const membersOf = (r) => packMembers.get(r.id) || [];
const packRules = (p) => S.config.rules.filter((r) => membersOf(r).some((m) => m.pack === p));
// The packs a rule is in. For a friend's rule: where they put it, else where you have the same one
function packsOfRule(r, friend) {
  if (!friend) return [...new Set(membersOf(r).map((m) => m.pack))];
  const theirs = friendPacks.get(`${friend}|${r.id}`);
  if (theirs) return theirs;
  const files = soundClips(r).map((c) => c.file);
  const same = S.config.rules.filter((x) => packMembers.has(x.id) && sameMonitor(x.monitor, r.monitor));
  return S.packs.filter((p) => same.some((x) => membersOf(x).some((m) => m.pack === p && files.includes(m.file))) || p.loose.some((s) => files.includes(s.file)));
}

// Your share of a pack, to change and save: rule id -> its sounds in the pack, and the loose sounds
function myShare(p) {
  const rules = new Map(), mine = (p?.members || []).filter((m) => m.mine);
  for (const m of mine) rules.set(m.rule, (rules.get(m.rule) || new Set()).add(m.file));
  const played = new Set(mine.map((m) => m.file));
  return { rules, loose: new Set((p?.sounds || []).filter((s) => s.mine && !played.has(s.file)).map((s) => s.file)) };
}
async function saveShare(p, { rules, loose }, name = p.name, emoji = p.emoji) {
  if (S.config && isDirty()) await save(); // the app has to know the rules first
  await packCall("PUT", "", { name, emoji, files: [...loose], old_key: p?.mine ? p.key : null,
    rules: [...rules].filter(([, files]) => files.size).map(([id, files]) => ({ id, files: [...files] })) });
  return name.trim().split(/\s+/).join(" ").toLowerCase();
}

// The on/off switch of one of your packs, or of one you added
function packSwitch(p) {
  return h("label", { class: "toggle", title: p.on ? `Switch off ${p.name}, just for you` : `Switch on ${p.name}`, onclick: (e) => e.stopPropagation() },
    h("input", { type: "checkbox", checked: p.on, "aria-label": `${p.name} on or off`, onchange: (e) => {
      const on = e.target.checked;
      changePacks(`Couldn't switch ${p.name}`, () => (p.id ? packCall("PUT", `/added/${p.id}`, { on }) : packCall("PUT", "/switch", { key: p.key, on })));
    } }),
    h("span", { class: "toggle-track" }));
}
async function changePacks(failed, change) {
  try { await change(); } catch (e) { toast(`${failed}: ${e.message}`, "err"); await loadPacks(); }
  render();
}

function renderPacksMenu() {
  const all = [...S.packs, ...S.installed];
  $("#packs-menu").hidden = !all.length;
  const off = all.filter((p) => !p.on).length;
  $("#packs-summary").textContent = off ? `${off} off` : "All on";
  $("#packs-pop").replaceChildren(
    h("div", { class: "chat-options" }, all.map((p) => h("div", { class: "pack-line" }, h("span", {}, packLabel(p)), packSwitch(p)))),
    h("p", { class: "hint" }, "Only changes what plays for you."),
    h("button", { class: "linkish", onclick: () => { setPacksPopover(false); S.tab = "packs"; S.packOpen = null; render(); } }, "Manage packs"));
}
function setPacksPopover(open) {
  $("#packs-pop").hidden = !open;
  $("#packs-btn").setAttribute("aria-expanded", String(open));
}
$("#packs-btn").addEventListener("click", (e) => { e.stopPropagation(); setChatPopover(false); setPacksPopover($("#packs-pop").hidden); });
$("#packs-pop").addEventListener("click", (e) => e.stopPropagation());

function renderPacks() {
  const open = S.packs.find((p) => p.key === S.packOpen);
  if (open) return renderPack(open);
  const added = S.installed.find((p) => `added:${p.id}` === S.packOpen);
  if (added) return renderAddedPack(added);
  const card = (p, key, about) => h("div", { class: `pack-card ${p.on ? "" : "off"}`, role: "button", tabindex: "0",
    onclick: () => { S.packOpen = key; render(); $("#board").scrollTop = 0; },
    onkeydown: (e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.currentTarget.click(); } } },
  h("span", { class: "pack-emoji" }, p.emoji || "❖"),
  h("span", { class: "pack-text" }, h("div", { class: "t" }, p.name), h("div", { class: "s" }, about)),
  packSwitch(p));
  const mine = S.packs.map((p) => card(p, p.key, `${plural(packRules(p).length, "rule")} · ${plural(p.sounds.length, "sound")}${S.sharing?.enabled ? ` · by ${packPeople(p)}` : ""}`));
  const others = S.installed.map((p) => card(p, `added:${p.id}`, `${plural(p.rules.length, "rule")}${p.author ? ` · by ${p.author}` : ""}`));
  return [
    h("div", { class: "board-head" }, h("h1", {}, "Sound packs"),
      h("button", { class: "btn btn-gold btn-sm", onclick: () => openPackEditor() }, icon("plus"), "New pack")),
    h("p", { class: "hint" }, "Group rules that belong together, like a theme or a hero, then switch them on or off as one.",
      S.sharing?.enabled ? " Friends see the packs you make; switching one only affects you." : ""),
    h("div", { class: "section-title" }, "Your packs", h("span", { class: "count" }, mine.length)),
    mine.length ? h("div", { class: "pack-grid" }, mine)
      : h("p", { class: "hint sb-empty" }, "No packs yet. Pick one of the ideas below, or make your own from the rules you have."),
    h("div", { class: "section-title" }, "Added packs", h("span", { class: "count" }, others.length)),
    addPackBar(),
    others.length ? h("div", { class: "pack-grid" }, others) : null,
    ...renderPackIdeas(),
  ];
}

// ---- Packs from other people ----

function addPackBar() {
  const link = h("input", { type: "url", placeholder: "Drop a pack's .zip here, or paste a link to one", "aria-label": "Link to a pack" });
  const btn = h("button", { class: "btn", onclick: () => link.value.trim() && lookAtPack({ url: link.value.trim() }, btn) }, "Open link");
  link.addEventListener("keydown", (e) => { if (e.key === "Enter") btn.click(); });
  const file = h("input", { type: "file", accept: ".zip,application/zip", id: "add-pack-file", hidden: true, onchange: (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) lookAtPack({ file: f }); } });
  const bar = h("div", { class: "pack-bar" }, link, btn, h("label", { class: "btn btn-gold", for: "add-pack-file" }, icon("upload"), "Choose file"), file);
  makeDropTarget(bar, ([f]) => lookAtPack({ file: f }), (f) => /\.zip$/i.test(f.name));
  return bar;
}

// Open a pack file or link to look through before adding it. Old .zips of someone's whole setup go to the Friends tab.
async function lookAtPack({ file, url }, btn) {
  const was = btn?.textContent;
  if (btn) { btn.disabled = true; btn.textContent = url ? "Downloading…" : "Opening…"; }
  try {
    const body = new FormData();
    if (file) body.append("file", file);
    const res = S.packsByRule ? await api("/api/sound-packs/look", { method: "POST", ...(file ? { body } : { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) }) }) : { old: true };
    if (res.pack) openPackPreview(res.pack);
    else await importOldPack({ file, url });
  } catch (e) { toast(e.message, "err", 8000); }
  if (btn) { btn.disabled = false; btn.textContent = was; }
}

const yourSoundOn = (monitor) => S.config.rules.some((r) => hasSound(r) && sameMonitor(r.monitor, monitor));

// A pack's rules, grouped like your own. `extra(rule)` goes at the end of each row.
function packRuleGroups(id, rules, extra) {
  return ruleGroups(id, sortRules(rules, "name"), "hero", "name", (r) => {
    const d = describeTrigger(r.monitor);
    return h("div", { class: "rule-row friend-rule" },
      h("span", { class: `thumb ${d.square ? "square" : ""}`, style: d.img ? { backgroundImage: `url("${d.img}")` } : null }, d.glyph || ""),
      h("span", { class: "trig" }, h("div", { class: "t" }, d.title), h("div", { class: "s" }, d.sub.split(" · ")[0])),
      h("span", { class: "acts" }, soundClips(r).map((c, i, all) => h("span", { class: "chip" }, playButton(c.file, () => c.volume), all.length > 1 ? `${fileName(c.file)} · ${c.probability}%` : fileName(c.file)))),
      extra?.(r) || h("span"));
  });
}
const packAbout = (p) => [
  p.description ? h("p", { class: "pack-about" }, p.description) : null,
  p.credits ? h("p", { class: "hint pack-about" }, `Credits: ${p.credits}`) : null,
  p.skipped ? h("p", { class: "insp-warn" }, `${plural(p.skipped, "trigger")} in it need${p.skipped === 1 ? "s" : ""} a newer Soundbo.`) : null,
];

function openPackPreview(p) {
  const close = () => { backdrop.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const clash = p.rules.filter((r) => yourSoundOn(r.monitor)).length;
  const add = h("button", { class: "btn btn-gold", onclick: async () => {
    add.disabled = true;
    try {
      await packCall("POST", "/add", { id: p.id });
      close();
      S.tab = "packs";
      S.packOpen = `added:${p.id}`;
      toast(p.update ? `Updated ${p.name}` : clash === p.rules.length ? `Added ${p.name}. You already have a sound on all its triggers, so yours keep playing.`
        : `Added ${p.name}. It plays from now on.`, "ok", 6000);
      render();
    } catch (e) { add.disabled = false; toast(`Couldn't add it: ${e.message}`, "err"); }
  } }, icon("plus"), p.update ? "Update pack" : "Add pack");
  const backdrop = h("div", { class: "modal-backdrop", onmousedown: (e) => { if (e.target === backdrop) close(); } },
    h("div", { class: "modal pack-editor", role: "dialog", "aria-modal": "true", "aria-label": p.name },
      h("div", { class: "modal-head" }, h("h2", {}, packLabel(p)), h("button", { class: "btn btn-ghost btn-sm", "aria-label": "Close", onclick: close }, "✕")),
      h("div", { class: "sb-fields pack-preview" },
        h("p", { class: "hint" }, `${plural(p.rules.length, "rule")}${p.author ? ` · by ${p.author}` : ""}${p.source ? " · updates itself from its link" : ""}`),
        ...packAbout(p),
        clash ? h("p", { class: "hint" }, `You have your own sound for ${clash} of these. Yours keep${clash === 1 ? "s" : ""} playing; you can change that on the pack's page.`) : null,
        ...packRuleGroups("preview", p.rules, (r) => (yourSoundOn(r.monitor) ? h("span", { class: "have" }, "Yours plays") : null))),
      h("div", { class: "modal-foot" }, h("span", { style: { flex: 1 } }), h("button", { class: "btn btn-ghost", onclick: close }, "Cancel"), add)));
  document.body.append(backdrop);
  document.addEventListener("keydown", onKey);
  add.focus();
}

function renderAddedPack(p) {
  const taken = p.on ? p.rules.filter((r) => r.taken != null) : [];
  const copy = (rules) => copyPackRules(p, rules);
  return [
    h("div", { class: "board-head pack-head" },
      h("button", { class: "btn btn-sm btn-ghost", onclick: () => { S.packOpen = null; render(); } }, "‹ All packs"),
      h("h1", {}, packLabel(p)), packSwitch(p),
      p.source ? h("button", { class: "btn btn-sm", title: "Check its link for a newer version", onclick: (e) => {
        e.target.disabled = true;
        changePacks(`Couldn't update ${p.name}`, async () => toast((await packCall("POST", `/added/${p.id}/update`, {})).changed ? `Updated ${p.name}` : `${p.name} is up to date`, "ok"));
      } }, "↻ Check for updates") : null,
      h("button", { class: "btn btn-sm btn-ghost btn-danger", onclick: () => {
        if (!confirm(`Remove ${p.name}?\n\nIts sounds and triggers are deleted from this PC. Rules you copied from it stay.`)) return;
        S.packOpen = null;
        changePacks(`Couldn't remove ${p.name}`, async () => { await packCall("DELETE", `/added/${p.id}`, {}); toast(`Removed ${p.name}`, "ok"); });
      } }, "Remove")),
    h("p", { class: "hint" }, `${plural(p.rules.length, "rule")}${p.author ? ` · by ${p.author}` : ""}`),
    ...packAbout(p),
    h("label", { class: "toggle pack-over", title: "On triggers where you both have a sound" },
      h("input", { type: "checkbox", checked: p.over, onchange: (e) => { const over = e.target.checked; changePacks("Couldn't change that", () => packCall("PUT", `/added/${p.id}`, { over })); } }),
      h("span", { class: "toggle-track" }), h("span", {}, "Play over my sounds")),
    p.on ? null : h("p", { class: "insp-warn pack-note" }, "Switched off: nothing in this pack plays."),
    taken.length ? h("p", { class: "hint" }, `${taken.length} of ${p.rules.length} ${taken.length === 1 ? "isn't" : "aren't"} playing, because you or another pack already have a sound there.`) : null,
    h("div", { class: "section-title" }, "Rules", h("span", { class: "count" }, p.rules.length)),
    ...packRuleGroups(`added:${p.id}`, p.rules, (r) => h("span", { class: "copy-choice" },
      p.on && r.taken != null ? h("span", { class: "have" }, r.taken ? `${r.taken} plays` : "Yours plays") : null,
      h("button", { class: "btn btn-sm btn-ghost", title: "Make this rule yours, to change its sound or volume", onclick: () => copy([r]) }, icon("copy"), "Copy to my rules"))),
  ];
}

// Your own copy of a pack's rules, with their sounds in your library
async function copyPackRules(p, rules) {
  try {
    const res = await api(`/api/sound-packs/added/${p.id}/copy`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rules: rules.map((r) => r.id) }) });
    await refreshClips();
    recordUndo();
    for (const r of res.rules) {
      const base = `${p.name}/${r.id}`;
      let id = base;
      for (let n = 2; S.config.rules.some((x) => x.id === id); n++) id = `${base}_${n}`;
      S.config.rules.push({ ...r, id });
    }
    const step = recordUndo();
    markDirty();
    render();
    toastUndo(`Copied ${res.rules.length === 1 ? describeTrigger(res.rules[0].monitor).title : plural(res.rules.length, "rule")} to your rules.`, step);
  } catch (e) { toast(`Couldn't copy: ${e.message}`, "err"); }
}

// ---- Sharing a pack as a file ----

function openSharePack(p) {
  const close = () => { backdrop.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const rules = packRules(p), skip = new Set();
  const inPack = (r) => new Set(membersOf(r).filter((m) => m.pack === p).map((m) => m.file));
  const ready = (r) => hasSound(r) && [...inPack(r)].some(hasMedia);
  const going = rules.filter(ready), off = rules.filter((r) => !ready(r));
  const author = h("input", { type: "text", maxlength: 40, value: p.about?.author ?? S.sharing?.name ?? "", "aria-label": "Made by" });
  const description = h("textarea", { rows: 2, maxlength: 500, placeholder: "What's it like?", "aria-label": "Description" });
  const credits = h("textarea", { rows: 2, maxlength: 2000, placeholder: "Where the sounds are from", "aria-label": "Credits" });
  description.value = p.about?.description || "";
  credits.value = p.about?.credits || "";
  const total = h("span", { class: "hint" });
  const sync = () => { const n = going.length - skip.size; total.textContent = `${plural(n, "rule")} in the file`; btn.disabled = !n; };
  const btn = h("button", { class: "btn btn-gold", onclick: async () => {
    btn.disabled = true;
    try {
      if (isDirty()) await save();
      const res = await fetch("/api/sound-packs/share", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: p.key, author: author.value, description: description.value, credits: credits.value, skip: [...skip] }) });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || res.statusText);
      const url = URL.createObjectURL(await res.blob());
      const name = decodeURIComponent(/filename\*=UTF-8''(.+)$/.exec(res.headers.get("Content-Disposition"))?.[1] || "Sound pack.zip");
      h("a", { href: url, download: name }).click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      close();
      toast(`Saved ${name}. Send it to anyone: they drop it on their Sound packs tab.`, "ok", 8000);
      loadPacks();
    } catch (e) { btn.disabled = false; toast(`Couldn't make the file: ${e.message}`, "err"); }
  } }, icon("save"), "Save file");
  const backdrop = h("div", { class: "modal-backdrop", onmousedown: (e) => { if (e.target === backdrop) close(); } },
    h("div", { class: "modal pack-editor", role: "dialog", "aria-modal": "true", "aria-label": `Share ${p.name}` },
      h("div", { class: "modal-head" }, h("h2", {}, `Share ${p.name}`), h("button", { class: "btn btn-ghost btn-sm", "aria-label": "Close", onclick: close }, "✕")),
      h("div", { class: "sb-fields pack-preview" },
        h("p", { class: "hint" }, "Makes one .zip with these rules and their sounds. Whoever adds it hears them straight away. Lights and webhooks stay out of it."),
        h("label", { class: "field" }, h("span", { class: "lbl" }, "Made by"), author),
        h("label", { class: "field" }, h("span", { class: "lbl" }, "About"), description),
        h("label", { class: "field" }, h("span", { class: "lbl" }, "Credits"), credits),
        p.loose.length ? h("p", { class: "insp-warn" }, `Left out, because no rule plays ${p.loose.length === 1 ? "it" : "them"}: ${p.loose.map((s) => fileName(s.file)).join(", ")}`) : null,
        off.length ? h("p", { class: "insp-warn" }, `Left out, because the sound is turned off or missing: ${off.map((r) => describeTrigger(r.monitor).title).join(", ")}`) : null,
        h("div", { class: "pack-picks" }, going.map((r) => {
          const d = describeTrigger(r.monitor);
          return h("div", { class: "pack-pick" }, h("label", {},
            h("input", { type: "checkbox", checked: true, onchange: (e) => { if (e.target.checked) skip.delete(r.id); else skip.add(r.id); sync(); } }),
            h("span", { class: "n" }, h("strong", {}, d.title), h("span", { class: "u" }, ` ${d.sub.split(" · ")[0]}`)),
            h("span", { class: "n snd" }, [...inPack(r)].filter(hasMedia).map(fileName).join(", "))));
        }))),
      h("div", { class: "modal-foot" }, total, h("span", { style: { flex: 1 } }), h("button", { class: "btn btn-ghost", onclick: close }, "Cancel"), btn)));
  document.body.append(backdrop);
  document.addEventListener("keydown", onKey);
  sync();
}

const packPeople = (p) => [...new Set(p.people)].map((n) => (p.mine && n === S.sharing?.name ? "you" : n)).join(", ");

// Packs that could be made from the rules you have: per friend you copied from, items, events, and your biggest heroes
function packIdeas() {
  const rules = soundRules();
  const groups = groupRules(rules, "hero", "name");
  const heroes = groups.filter((g) => g.key.startsWith("hero:")).sort((a, b) => b.rules.length - a.rules.length).slice(0, 6);
  const events = rules.filter((r) => ["game", "buff", "reminder"].includes(ruleKind(r.monitor)));
  return [
    ...groupByMaker(rules).filter((g) => g.maker).map((g) => ({ name: `${g.maker}'s sounds`.slice(0, 32), why: `Copied from ${g.maker}`, rules: g.rules })),
    { name: "Items", why: "Every item", rules: groups.find((g) => g.key === "item")?.rules || [] },
    { name: "Game events", why: "Kills, runes, day and night…", rules: events },
    ...heroes.map((g) => ({ name: g.name, why: "One hero", img: g.img, rules: g.rules })),
  ].filter((i) => i.rules.length >= 3 && !S.packs.some((p) => p.key === i.name.toLowerCase()) && i.rules.some((r) => !membersOf(r).length));
}
function renderPackIdeas() {
  const ideas = packIdeas();
  if (!ideas.length) return [];
  return [
    h("div", { class: "section-title" }, "Ideas from your rules"),
    h("p", { class: "hint" }, "Click one to look through it and save it. For anything else, open ",
      h("button", { class: "linkish", onclick: () => { S.tab = "rules"; S.picking = new Set(); render(); $("#board").scrollTop = 0; } }, "All rules and select the ones you want"), "."),
    h("div", { class: "pack-grid" }, ideas.map((i) => h("button", { class: "pack-card pack-idea", onclick: () => openPackEditor(null, i) },
      i.img ? h("span", { class: "group-img", style: { backgroundImage: `url("${i.img}")` } }) : h("span", { class: "pack-emoji" }, "❖"),
      h("span", { class: "pack-text" }, h("div", { class: "t" }, i.name), h("div", { class: "s" }, `${plural(i.rules.length, "rule")} · ${i.why}`)),
      icon("plus")))),
  ];
}

function renderPack(p) {
  const rules = packRules(p);
  // Triggers friends have in it that you don't: yours would need the same sound on the same trigger
  const missing = p.triggers.filter((t) => !S.config.rules.some((r) => sameMonitor(r.monitor, t.monitor) && soundClips(r).some((c) => t.files.includes(c.file))));
  return [
    h("div", { class: "board-head pack-head" },
      h("button", { class: "btn btn-sm btn-ghost", onclick: () => { S.packOpen = null; render(); } }, "‹ All packs"),
      h("h1", {}, packLabel(p)), packSwitch(p),
      h("button", { class: "btn btn-sm", onclick: () => openPackEditor(p) }, icon("pencil"), p.mine ? "Edit" : "Add rules"),
      p.mine && rules.length ? h("button", { class: "btn btn-sm btn-gold", title: "Save this pack as a file to send to anyone", onclick: () => openSharePack(p) }, icon("upload"), "Share") : null),
    p.on ? null : h("p", { class: "insp-warn pack-note" }, "Switched off: these rules play no sound in your games. Soundboard clicks and previews still do."),
    h("div", { class: "section-title" }, "Rules", h("span", { class: "count" }, rules.length)),
    ...(rules.length ? ruleGroups(`pack:${p.key}`, sortRules(rules, "name"), "hero", "name", (r) => ruleRow(r, p))
      : [h("p", { class: "hint" }, "None of your rules are in this pack.")]),
    p.loose.length ? [h("div", { class: "section-title" }, "Sounds without a rule", h("span", { class: "count" }, p.loose.length)),
      h("div", { class: "sound-list" }, p.loose.map((s) => h("div", { class: "sound-row" },
        hasMedia(s.file) ? playButton(s.file) : h("span", { class: "play missing", title: "This sound isn't on this PC" }, "!"),
        h("span", { class: "n", title: fileName(s.file) }, fileName(s.file)),
        h("span", { class: "u" }, S.sharing?.enabled ? (s.mine ? "you" : s.by.join(", ")) : "")))) ] : null,
    missing.length ? [h("div", { class: "section-title" }, "From friends, not in your rules", h("span", { class: "count" }, missing.length)),
      h("label", { class: "toggle pack-over" },
        h("input", { type: "checkbox", checked: p.using, onchange: (e) => { const on = e.target.checked; changePacks("Couldn't change that", () => packCall("PUT", "/use", { key: p.key, on })); } }),
        h("span", { class: "toggle-track" }), h("span", {}, "Play these too, and follow their changes")),
      h("p", { class: "hint" }, "Where you have your own sound on the same trigger, yours plays. To change one, copy it in the Friends tab."),
      h("div", { class: "rule-list" }, missing.map((t) => {
        const d = describeTrigger(t.monitor);
        return h("div", { class: "rule-row friend-rule" },
          h("span", { class: `thumb ${d.square ? "square" : ""}`, style: d.img ? { backgroundImage: `url("${d.img}")` } : null }, d.glyph || ""),
          h("span", { class: "trig" }, h("div", { class: "t" }, d.title), h("div", { class: "s" }, `${d.sub} · ${t.by}`)),
          h("span", { class: "acts" }, t.files.map((f) => h("span", { class: `chip ${hasMedia(f) ? "" : "missing"}` }, hasMedia(f) ? playButton(f) : "♪ ", fileName(f)))));
      }))] : null,
  ].flat();
}

// Make a pack, or choose which rules you have in one. Friends' are ticked and locked: only they can remove them.
const PICK_GROUPS = [["hero", "By hero & type"], ["pack", "By sound pack"], ["friend", "By who made it"], ["none", "No groups"]];

const soundRules = () => S.config.rules.filter((r) => soundClips(r).length);

// Your rules by who you copied them from ("Ashwin/blink_ready"), then the ones you made
function groupByMaker(rules) {
  const groups = new Map();
  for (const r of rules) {
    const maker = r.id.includes("/") ? r.id.split("/")[0] : "";
    if (!groups.has(maker)) groups.set(maker, { key: `by:${maker}`, name: maker ? `From ${maker}` : "Made by you", maker, rules: [] });
    groups.get(maker).rules.push(r);
  }
  return [...groups.values()].sort((a, b) => !a.maker - !b.maker || b.rules.length - a.rules.length);
}

// `start` fills in a new pack: { name, rules }
function openPackEditor(p, start = {}) {
  // What can be ticked: each sound of each rule, and sounds no rule plays. Keys are "rule id|file".
  const unit = (rule, file) => `${rule?.id ?? ""}|${file}`;
  const share = myShare(p);
  const picked = new Set([...share.rules].flatMap(([id, files]) => [...files].map((f) => unit({ id }, f))));
  for (const f of share.loose) picked.add(unit(null, f));
  for (const r of start.rules || []) for (const c of soundClips(r)) picked.add(unit(r, c.file));
  const theirs = new Map((p?.members || []).filter((m) => !m.mine).map((m) => [unit({ id: m.rule }, m.file), m.by]));
  for (const s of p?.loose || []) if (!s.mine) theirs.set(unit(null, s.file), s.by);
  const has = (u) => picked.has(u) || theirs.has(u);

  const rules = sortRules(soundRules(), "name");
  const filesOf = (r) => [...new Set(soundClips(r).map((c) => c.file))];
  const played = new Set(rules.flatMap(filesOf));
  const loose = [...new Set([...S.media.map((m) => m.file).filter((f) => !played.has(f)), ...share.loose, ...(p?.loose || []).map((s) => s.file)])]
    .sort((a, b) => fileName(a).localeCompare(fileName(b)));
  const otherPacks = (r, file) => (r ? membersOf(r).filter((m) => m.file === file).map((m) => m.pack) : packsOf.get(file) || []).filter((x) => x.key !== p?.key);

  const close = () => { backdrop.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const name = h("input", { type: "text", maxlength: 32, placeholder: "Metal", value: p?.name || start.name || "", "aria-label": "Pack name", disabled: p && !p.mine });
  const emoji = h("input", { type: "text", class: "sb-emoji-input", maxlength: 16, placeholder: "❖", value: p?.emoji || "", "aria-label": "Emoji" });
  const emojiSlot = h("div");
  const pickEmoji = h("button", { type: "button", class: "btn btn-sm", onclick: () => emojiSlot.replaceChildren(...(emojiSlot.firstChild ? [] : [emojiBrowser((e) => { emoji.value = e; emojiSlot.replaceChildren(); })])) }, "Pick emoji");
  const search = h("input", { type: "search", placeholder: "Search heroes, triggers, sounds…", "aria-label": "Search rules" });
  const show = h("select", { "aria-label": "Which rules to show" }, [["", "All rules"], ["in", "In this pack"], ["none", "Not in any pack"]].map(([v, t]) => h("option", { value: v, selected: v === "in" && !!start.rules }, t)));
  const total = h("span", { class: "hint" });
  const list = h("div", { class: "pack-picks" });
  const groupBy = h("select", { "aria-label": "Group rules" }, PICK_GROUPS.map(([v, t]) => h("option", { value: v, selected: v === S.listPrefs.pickGroup }, t)));
  const all = h("input", { type: "checkbox" });
  const allCount = h("span", { class: "u" });
  const unfolded = new Set(); // groups start folded, so whole groups are quick to find and tick

  // Every tick box on show, each standing for one or more units; `count` is where its "3 of 5" goes
  let boxes = [], lastRow = null;
  const choose = (units, on) => {
    for (const u of units) if (!theirs.has(u)) { if (on) picked.add(u); else picked.delete(u); }
    sync();
  };
  const sync = () => {
    for (const { box, count, units } of boxes) {
      const n = units.filter(has).length;
      box.checked = units.length > 0 && n === units.length;
      box.indeterminate = n > 0 && n < units.length;
      box.disabled = units.every((u) => theirs.has(u));
      if (count) count.textContent = n ? `${n} of ${units.length}` : `${units.length}`;
    }
    const mine = rules.filter((r) => filesOf(r).some((f) => picked.has(unit(r, f)))).length;
    const extra = loose.filter((f) => picked.has(unit(null, f))).length;
    const friends = new Set([...theirs.keys()].map((u) => u.split("|")[0] || u)).size;
    total.textContent = [plural(mine, "rule"), extra ? plural(extra, "loose sound") : "", friends ? `${friends} from friends` : ""].filter(Boolean).join(" + ");
  };
  // One tick box row. `row` takes part in shift-click ranges.
  const tick = (units, label, cls = "") => {
    const row = { units, row: true };
    row.box = h("input", { type: "checkbox", onclick: (e) => {
      // Shift-click: everything between this one and the last one ticked
      const visible = boxes.filter((b) => b.row && b.box.offsetParent);
      const from = visible.indexOf(lastRow), to = visible.indexOf(row);
      const range = e.shiftKey && from >= 0 ? visible.slice(Math.min(from, to), Math.max(from, to) + 1).flatMap((b) => b.units) : units;
      const on = e.target.checked;
      lastRow = row;
      choose(range, on);
    } });
    boxes.push(row);
    return h("label", { class: cls }, row.box, label);
  };
  const note = (r, f) => (theirs.has(unit(r, f)) ? `added by ${theirs.get(unit(r, f)).join(", ")}` : otherPacks(r, f).map((x) => x.name).join(", "));
  const player = (f) => (hasMedia(f) ? playButton(f) : h("span", { class: "play missing", title: "This sound isn't on this PC" }, "!"));
  const soundRow = (r, f, sub) => h("div", { class: `pack-pick ${sub ? "sub" : ""}` }, player(f),
    tick([unit(r, f)], [h("span", { class: "n", title: fileName(f) }, fileName(f)), h("span", { class: "u" }, note(r, f))]));
  const ruleLine = (r, files) => {
    const d = describeTrigger(r.monitor);
    const one = files.length === 1 ? files[0] : null;
    const line = h("div", { class: "pack-pick" }, one ? player(one) : h("span", { class: "pick-many", title: `${files.length} sounds, one is picked each time` }, `×${files.length}`),
      tick(files.map((f) => unit(r, f)), [
        h("span", { class: "n" }, h("strong", {}, d.title), h("span", { class: "u" }, ` ${d.sub.split(" · ")[0]}`)),
        one ? h("span", { class: "n snd", title: fileName(one) }, fileName(one)) : null,
        one ? h("span", { class: "u" }, note(r, one)) : null]));
    return one ? [line] : [line, ...files.map((f) => soundRow(r, f, true))];
  };
  const groupEl = (g, open) => {
    const units = [...g.rules.flatMap(([r, files]) => files.map((f) => unit(r, f))), ...g.files.map((f) => unit(null, f))];
    const box = h("input", { type: "checkbox", "aria-label": `All of ${g.name}`, onclick: (e) => e.stopPropagation(), onchange: (e) => choose(units, e.target.checked) });
    const count = h("span", { class: "count" });
    boxes.push({ box, count, units });
    return h("details", { class: "pick-group", open, ontoggle: (e) => { if (e.target.open) unfolded.add(g.key); else if (!search.value) unfolded.delete(g.key); } },
      h("summary", {}, box, g.img ? h("span", { class: "group-img", style: { backgroundImage: `url("${g.img}")` } }) : null,
        h("span", { class: "group-name" }, g.name), count),
      g.rules.flatMap(([r, files]) => ruleLine(r, files)), g.files.map((f) => soundRow(null, f)));
  };
  const fill = () => {
    const q = search.value.trim().toLowerCase();
    const grouped = groupBy.value !== "none";
    const inView = (r, f) => (show.value === "in" ? has(unit(r, f)) : show.value === "none" ? !(r ? membersOf(r).some((m) => m.file === f) : packsOf.has(f)) : true);
    const hit = (...texts) => texts.some((t) => t.toLowerCase().includes(q));
    const some = rules.filter((r) => filesOf(r).some((f) => inView(r, f)));
    const made = groupBy.value === "friend" ? groupByMaker(some) : groupRules(some, groupBy.value, "name", { except: p });
    const groups = [...made.map((g) => ({ ...g, name: g.name || "", files: [] })), { key: "loose", name: "Sounds without a rule", rules: [], files: loose.filter((f) => inView(null, f)) }]
      .map((g) => {
        // Searching finds whole groups by their name ("invoker"), rules by their trigger, and sounds by theirs
        const whole = !q || (grouped && hit(g.name));
        return { ...g,
          rules: g.rules.map((r) => {
            const d = describeTrigger(r.monitor), files = filesOf(r).filter((f) => inView(r, f));
            return [r, whole || hit(d.title, d.sub) ? files : files.filter((f) => hit(fileName(f)))];
          }).filter(([, files]) => files.length),
          files: g.files.filter((f) => whole || hit(fileName(f))) };
      }).filter((g) => g.rules.length || g.files.length);
    boxes = [];
    lastRow = null;
    const open = (g) => Boolean(q) || unfolded.has(g.key) || groups.length === 1;
    list.replaceChildren(...(!groups.length ? [h("p", { class: "hint" }, "Nothing matches.")]
      : grouped ? groups.map((g) => groupEl(g, open(g)))
        : groups.flatMap((g) => [...g.rules.flatMap(([r, files]) => ruleLine(r, files)), ...g.files.map((f) => soundRow(null, f))])));
    boxes.push({ box: all, count: allCount, units: [...new Set(boxes.flatMap((b) => b.units))] });
    sync();
  };
  all.addEventListener("change", () => choose(boxes.find((b) => b.box === all).units, all.checked));
  groupBy.addEventListener("change", () => { S.listPrefs.pickGroup = groupBy.value; saveListPrefs(); unfolded.clear(); fill(); });
  search.addEventListener("input", fill);
  show.addEventListener("change", fill);

  const saveIt = async () => {
    const title = name.value.trim();
    if (!title) { name.focus(); toast("Give the pack a name.", "err"); return; }
    if (p && !p.mine && !picked.size) { close(); return; } // looked at a friend's pack, added nothing
    const next = { rules: new Map(), loose: new Set(loose.filter((f) => picked.has(unit(null, f)))) };
    for (const r of rules) next.rules.set(r.id, new Set(filesOf(r).filter((f) => picked.has(unit(r, f)))));
    try {
      const key = await saveShare(p, next, title, emoji.value.trim());
      if (S.tab === "packs") S.packOpen = S.packs.some((x) => x.key === key) ? key : null;
      S.picking = null;
      close();
      toast(`Saved ${title}`, "ok");
      render();
    } catch (e) { toast(`Couldn't save the pack: ${e.message}`, "err"); }
  };
  const deleteIt = async () => {
    if (!confirm(`Delete ${p.name}?\n\n${theirs.size || p.triggers.length ? "Your rules leave the pack; your friends' stay in it." : "Its rules and sounds stay."}`)) return;
    try {
      await packCall("DELETE", "", { key: p.key });
      close();
      toast(`Deleted ${p.name}`, "ok");
      render();
    } catch (e) { toast(`Couldn't delete the pack: ${e.message}`, "err"); }
  };

  const backdrop = h("div", { class: "modal-backdrop", onmousedown: (e) => { if (e.target === backdrop) close(); } },
    h("div", { class: "modal pack-editor", role: "dialog", "aria-modal": "true", "aria-label": p ? `Edit ${p.name}` : "New pack" },
      h("div", { class: "modal-head" }, h("h2", {}, p ? (p.mine ? "Edit pack" : `Add to ${p.name}`) : "New pack"), h("button", { class: "btn btn-ghost btn-sm", "aria-label": "Close", onclick: close }, "✕")),
      h("div", { class: "sb-fields" },
        h("label", { class: "field" }, h("span", { class: "lbl" }, "Name"), name),
        h("div", { class: "field" }, h("span", { class: "lbl" }, "Emoji"), emoji, pickEmoji), emojiSlot,
        h("div", { class: "pack-filter" }, search, show, groupBy),
        h("label", { class: "pick-all" }, all, h("span", { class: "n" }, "Select all shown"), allCount, h("span", { class: "u pick-tip" }, "Shift-click ticks a range")), list),
      h("div", { class: "modal-foot" },
        p?.mine ? h("button", { class: "btn btn-ghost btn-danger", onclick: deleteIt }, "Delete") : null,
        total, h("span", { style: { flex: 1 } }),
        h("button", { class: "btn btn-ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn btn-gold", onclick: saveIt }, icon("save"), "Save"))));
  document.body.append(backdrop);
  document.addEventListener("keydown", onKey);
  fill();
  if (!p) { name.focus(); name.select(); }
}

// Put the rules ticked in All rules into a pack: one you have, or a new one
function openAddToPack(rules) {
  const what = plural(rules.length, "rule");
  const close = () => { backdrop.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const add = async (p) => {
    const share = myShare(p);
    for (const r of rules) share.rules.set(r.id, new Set(soundClips(r).map((c) => c.file)));
    try {
      await saveShare(p, share);
      close();
      S.picking = null;
      toast(`Added ${what} to ${p.name}`, "ok");
      render();
    } catch (e) { toast(`Couldn't add them: ${e.message}`, "err"); }
  };
  const backdrop = h("div", { class: "modal-backdrop", onmousedown: (e) => { if (e.target === backdrop) close(); } },
    h("div", { class: "modal add-to-pack", role: "dialog", "aria-modal": "true", "aria-label": "Add to pack" },
      h("div", { class: "modal-head" }, h("h2", {}, `Add ${what} to…`), h("button", { class: "btn btn-ghost btn-sm", "aria-label": "Close", onclick: close }, "✕")),
      h("div", { class: "sb-fields" },
        S.packs.map((p) => h("button", { class: "pack-card", onclick: () => add(p) }, h("span", { class: "pack-emoji" }, p.emoji || "❖"),
          h("span", { class: "pack-text" }, h("div", { class: "t" }, p.name), h("div", { class: "s" }, plural(packRules(p).length, "rule"))))),
        h("button", { class: "btn btn-gold", onclick: () => { close(); openPackEditor(null, { rules }); } }, icon("plus"), "New pack"))));
  document.body.append(backdrop);
  document.addEventListener("keydown", onKey);
}

// The Packs row when adding or editing a sound. save(file) applies the choices once the sound exists.
function clipPackField(file) {
  const inPack = (p) => p.sounds.find((s) => s.file === file);
  const chosen = new Set(S.packs.filter((p) => inPack(p)?.mine).map((p) => p.key));
  const before = new Set(chosen);
  const fresh = []; // names of packs to create
  const row = h("div", { class: "pack-chips" });
  const newName = h("input", { type: "text", maxlength: 32, placeholder: "New pack…", "aria-label": "New pack name", class: "pack-new" });
  const addNew = () => {
    const name = newName.value.trim().split(/\s+/).join(" ");
    const key = name.toLowerCase();
    if (!name) return;
    newName.value = "";
    if (S.packs.some((p) => p.key === key)) chosen.add(key);
    else if (!fresh.some((n) => n.toLowerCase() === key)) fresh.push(name);
    fill();
  };
  newName.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addNew(); } });
  newName.addEventListener("change", addNew);
  const fill = () => row.replaceChildren(
    ...S.packs.map((p) => {
      const friendOnly = inPack(p) && !inPack(p).mine;
      const on = chosen.has(p.key) || friendOnly;
      return h("button", { type: "button", class: `chip pack-chip ${on ? "on" : ""}`, "aria-pressed": String(!!on), disabled: friendOnly, title: friendOnly ? `Added by ${inPack(p).by.join(", ")}` : null,
        onclick: () => { if (chosen.has(p.key)) chosen.delete(p.key); else chosen.add(p.key); fill(); } }, packLabel(p));
    }),
    ...fresh.map((n) => h("button", { type: "button", class: "chip pack-chip on", title: "New pack; click to remove", onclick: () => { fresh.splice(fresh.indexOf(n), 1); fill(); } }, `❖ ${n}`)),
    newName);
  fill();
  return {
    el: h("div", { class: "field" }, h("span", { class: "lbl" }, "Packs"), row),
    async save(saved) {
      addNew();
      if (saved !== file) await loadPacks(); // a rename also renamed it in its packs
      for (const key of new Set([...before, ...chosen])) {
        const p = S.packs.find((x) => x.key === key);
        if (!p || (before.has(key) === chosen.has(key) && saved === file)) continue;
        const share = myShare(p);
        // On its own, so it counts for every rule that plays it, also ones made later
        if (chosen.has(key)) share.loose.add(saved);
        else for (const files of [share.loose, ...share.rules.values()]) { files.delete(file); files.delete(saved); }
        await saveShare(p, share);
      }
      for (const n of fresh) await saveShare(null, { rules: new Map(), loose: new Set([saved]) }, n, "");
    },
  };
}

// ---- Board ----

function render() {
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("active", b.dataset.tab === S.tab);
  const board = $("#board");
  const scroll = board.scrollTop;
  // The soundboard, Friends, Sound packs, Stats and Live tabs don't use the inspector, so they get its width too
  $(".layout").classList.toggle("no-inspector", ["soundboard", "friends", "packs", "stats", "live"].includes(S.tab));
  board.dataset.tab = S.tab; // lets a tab tune its own text size
  board.replaceChildren(...[({ rules: renderRules, items: renderItems, heroes: renderHeroes, events: renderEvents, buffs: renderBuffs, sounds: renderSounds, soundboard: renderSoundboard, packs: renderPacks, friends: renderFriends, stats: renderStats, live: renderLive }[S.tab])()].flat().filter(Boolean));
  board.scrollTop = scroll;
  renderInspector();
}

function select(selection) {
  S.selection = selection;
  S.activeEvent = selection.event || null;
  render();
}

function slot({ img, label, cost, cls = "", count = 0, selected, onclick, title, tip }) {
  const el = h("button", {
    class: `slot ${cls} ${count ? "has-rules" : ""} ${selected ? "selected" : ""}`,
    // A styled tooltip (see showTip) replaces the browser one when `tip` is given
    title: tip ? null : title, "aria-label": title || label, onclick,
    "data-tip-title": tip ? title : null, "data-tip": tip || null,
    style: img ? { backgroundImage: `url("${img}")` } : null,
  },
  count ? h("span", { class: "badge" }, count) : null,
  label ? h("span", { class: "label" }, label) : null,
  cost ? h("span", { class: "cost" }, cost) : null);
  return el;
}

const RULE_KINDS = [["", "All triggers"], ["item", "Items"], ["ability", "Abilities"], ["game", "Game events"], ["buff", "Permanent buffs"], ["reminder", "Reminders"]];
const RULE_ACTIONS = [["", "Any action"], ["play_sound", "Plays a sound"], ["light", "Sets a light"], ["webhook", "Calls a webhook"], ["missing", "Missing sound file"]];
const RULE_SORTS = [["default", "File order"], ["newest", "Newest first"], ["oldest", "Oldest first"], ["name", "Name A–Z"], ["name-desc", "Name Z–A"], ["actions", "Most actions"]];
const FRIEND_SORTS = [["newest", "Newest first"], ["oldest", "Oldest first"], ["new", "New to you first"], ["name", "Name A–Z"]];
const RULE_GROUPS = [["hero", "By hero & type"], ["type", "By type"], ["pack", "By sound pack"], ["none", "No groups"]];

const ruleKind = (m) => (["item", "blink", "midas"].includes(m.type) ? "item" : m.type === "ability" ? "ability" : m.type === "hero_buff" ? "buff" : isReminder(m) ? "reminder" : "game");

function visibleRules() {
  const q = S.ruleQuery.trim().toLowerCase();
  const rules = S.config.rules.filter((r) => {
    if (S.ruleKind && ruleKind(r.monitor) !== S.ruleKind) return false;
    if (S.ruleAction === "missing" && !brokenRule(r)) return false;
    if (S.ruleAction && S.ruleAction !== "missing" && !r.actions.some((a) => a.type === S.ruleAction)) return false;
    if (!q) return true;
    const d = describeTrigger(r.monitor);
    const text = [r.id, d.title, d.sub, ...packsOfRule(r).map((p) => p.name), ...r.actions.flatMap((a) => (a.type === "play_sound" ? a.clips.map((c) => fileName(c.file)) : a.type === "webhook" ? a.endpoints.map((e) => e.url) : []))];
    return text.some((t) => t && t.toLowerCase().includes(q));
  });
  return sortRules(rules, S.listPrefs.ruleSort);
}

// Newest = latest saved change. Rules from before changes were timed count as older, in file
// order (new rules are added at the end of the file).
function sortRules(rules, sort) {
  const title = (r) => describeTrigger(r.monitor).title.toLowerCase();
  const pos = new Map(rules.map((r, i) => [r, i]));
  const newest = (a, b) => (Date.parse(b.updated) || 0) - (Date.parse(a.updated) || 0) || pos.get(b) - pos.get(a);
  const sorts = {
    newest,
    oldest: (a, b) => newest(b, a),
    new: (a, b) => haveRule(a) - haveRule(b) || newest(a, b),
    name: (a, b) => title(a).localeCompare(title(b)),
    "name-desc": (a, b) => title(b).localeCompare(title(a)),
    actions: (a, b) => activeActions(b).length - activeActions(a).length || title(a).localeCompare(title(b)),
  };
  return sorts[sort] ? [...rules].sort(sorts[sort]) : rules;
}

const KIND_GROUPS = { item: ["Items", 0], game: ["Game events", 1], buff: ["Permanent buffs", 2], reminder: ["Reminders", 3], ability: ["Heroes", 4] };

// Rules (already sorted) as [{ key, name, img, rules }]. Sorted by time, the group holding the
// first rule comes first, so a hero someone just made rules for is on top; otherwise the few
// non-hero groups come first (they'd be lost below 100 heroes), then heroes A–Z.
// For packs: `friend` is whose rules these are (default yours), `except` a pack to leave out.
function groupRules(rules, mode, sort, { friend, except } = {}) {
  if (mode === "none") return [{ key: "all", rules }];
  if (mode === "pack") return groupByPack(rules, sort, friend, except);
  const groups = new Map();
  for (const r of rules) {
    const kind = ruleKind(r.monitor);
    const hero = mode === "hero" && kind === "ability" ? lookup.abilities.get(r.monitor.target)?.hero : null;
    const [name, rank] = KIND_GROUPS[kind];
    const key = hero ? `hero:${hero.key}` : kind;
    if (!groups.has(key)) groups.set(key, { key, rank: mode === "hero" && kind === "ability" && !hero ? rank + 1 : rank, name: hero ? hero.name : mode === "hero" && kind === "ability" ? "Other abilities" : name, img: hero ? heroImg(hero.key) : null, rules: [] });
    groups.get(key).rules.push(r);
  }
  const list = [...groups.values()];
  return ["newest", "oldest", "new"].includes(sort) ? list : list.sort((a, b) => a.rank - b.rank || a.name.localeCompare(b.name));
}

// A rule with sounds from two packs is listed under both
function groupByPack(rules, sort, friend, except) {
  const groups = new Map();
  const rest = [];
  for (const r of rules) {
    const packs = packsOfRule(r, friend).filter((p) => p.key !== except?.key);
    if (!packs.length) rest.push(r);
    for (const p of packs) {
      if (!groups.has(p.key)) groups.set(p.key, { key: `pack:${p.key}`, name: packLabel(p), sortName: p.name, rules: [] });
      groups.get(p.key).rules.push(r);
    }
  }
  const list = [...groups.values()];
  if (!["newest", "oldest", "new"].includes(sort)) list.sort((a, b) => a.sortName.localeCompare(b.sortName));
  return rest.length ? [...list, { key: "pack:", name: "Not in a pack", rules: rest }] : list;
}

const closedGroups = new Set(); // groups the user folded, so a re-render doesn't unfold them

// One list of rules, split into foldable groups. `extra(group)` and `lead(group)` add something to the
// end and start of a group's heading; `friend` is whose rules they are.
function ruleGroups(id, rules, mode, sort, row, { extra, lead, friend } = {}) {
  return groupRules(rules, mode, sort, { friend }).map((g) => {
    const list = h("div", { class: "rule-list" }, g.rules.map(row));
    if (mode === "none") return list;
    const key = `${id}|${g.key}`;
    return h("details", { class: "rule-group", open: !closedGroups.has(key),
      ontoggle: (e) => { if (e.target.open) closedGroups.delete(key); else closedGroups.add(key); } },
    h("summary", {}, lead?.(g),
      g.img ? h("span", { class: "group-img", style: { backgroundImage: `url("${g.img}")` } }) : null,
      h("span", { class: "group-name" }, g.name), h("span", { class: "count" }, g.rules.length), extra?.(g)),
    list);
  });
}

// Group and sort choices, remembered in this browser
const LIST_PREFS_KEY = "soundbo.lists";
function loadListPrefs() {
  const prefs = { ruleGroup: "hero", ruleSort: "name", friendGroup: "hero", friendSort: "newest", pickGroup: "hero" };
  const options = { ruleGroup: RULE_GROUPS, ruleSort: RULE_SORTS, friendGroup: RULE_GROUPS, friendSort: FRIEND_SORTS, pickGroup: PICK_GROUPS };
  try {
    const saved = JSON.parse(localStorage.getItem(LIST_PREFS_KEY)) || {};
    for (const key of Object.keys(prefs)) if (options[key].some(([v]) => v === saved[key])) prefs[key] = saved[key];
  } catch { /* storage unavailable */ }
  return prefs;
}
function saveListPrefs() {
  try { localStorage.setItem(LIST_PREFS_KEY, JSON.stringify(S.listPrefs)); } catch { /* storage unavailable */ }
}
function listPick(key, options, label) {
  return h("label", { class: "list-pick" }, label,
    h("select", { "aria-label": label, onchange: (e) => {
      S.listPrefs[key] = e.target.value;
      saveListPrefs();
      render();
    } }, options.map(([v, text]) => h("option", { value: v, selected: S.listPrefs[key] === v }, text))));
}

function ruleToolbar() {
  const search = h("input", { type: "search", placeholder: "Search rules, heroes, sounds…", value: S.ruleQuery, "aria-label": "Search rules" });
  search.addEventListener("input", (e) => { S.ruleQuery = e.target.value; rerenderKeepFocus(search); });
  const pick = (key, options, label) => {
    const sel = h("select", { "aria-label": label, onchange: (e) => { S[key] = e.target.value; render(); } },
      options.map(([v, text]) => h("option", { value: v, selected: S[key] === v }, text)));
    return sel;
  };
  const filtered = S.ruleQuery || S.ruleKind || S.ruleAction;
  return h("div", { class: "rule-toolbar" }, search,
    pick("ruleKind", RULE_KINDS, "Filter by trigger"),
    pick("ruleAction", RULE_ACTIONS, "Filter by action"),
    filtered ? h("button", { class: "btn btn-sm", onclick: () => { S.ruleQuery = S.ruleKind = S.ruleAction = ""; render(); } }, "Clear") : null,
    h("div", { class: "list-picks" }, listPick("ruleGroup", RULE_GROUPS, "Group"), listPick("ruleSort", RULE_SORTS, "Sort")));
}

// One chip per sound; a rule with several shows each one's odds. `rule` is given for your own rules,
// and `pack` to fade the sounds of it that aren't in that pack.
const soundChips = (a, rule, pack) => a.clips.map((c) => {
  const ok = hasMedia(c.file);
  const packs = rule ? membersOf(rule).filter((m) => m.file === c.file).map((m) => m.pack) : [];
  const off = packs.filter((p) => !p.on).map((p) => p.name);
  return h("span", { class: `chip ${a.enabled === false ? "off" : ""} ${ok ? "" : "missing"} ${off.length ? "muted" : ""} ${pack && !packs.includes(pack) ? "outside" : ""}`, title: off.length ? `Not playing: ${off.join(" and ")} ${off.length === 1 ? "is" : "are"} switched off` : c.file },
    ok ? playButton(c.file, () => c.volume) : "♪ ", a.clips.length > 1 ? `${fileName(c.file)} · ${c.probability}%` : `${fileName(c.file)} · ${c.volume}%`);
});

function ruleRow(r, pack) {
  const d = describeTrigger(r.monitor);
  const acts = r.actions.flatMap((a) => {
    const off = a.enabled === false ? "off" : "";
    if (a.type === "play_sound") return soundChips(a, r, pack);
    if (a.type === "light") return [h("span", { class: `chip ${off}` }, h("span", { class: "swatch", style: { background: hex(a) } }), a.priority ? `prio ${a.priority}` : "baseline")];
    return [h("span", { class: `chip ${off}`, title: a.endpoints.map((e) => e.url).join("\n") }, a.endpoints.length > 1 ? `⇢ ${a.endpoints.length} webhooks` : "⇢ webhook")];
  });
  // While selecting rules for a pack, a click ticks the rule instead of opening it
  const picking = S.tab === "rules" && S.picking;
  const open = (e) => (picking ? pickRule(r, e.shiftKey) : jumpTo(r.monitor, r));
  // A div, not a button: the sound chips hold their own preview buttons
  return h("div", {
    class: `rule-row ${activeActions(r).length ? "" : "inactive"} ${picking ? "picking" : ""} ${picking && S.picking.has(r.id) ? "picked" : ""}`,
    role: picking ? "checkbox" : "button", tabindex: "0", "aria-checked": picking ? String(S.picking.has(r.id)) : null,
    onclick: open,
    onkeydown: (e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(e); } },
  },
  picking ? h("input", { type: "checkbox", tabindex: "-1", "aria-hidden": "true", checked: S.picking.has(r.id), disabled: !soundClips(r).length }) : null,
  h("span", { class: `thumb ${d.square ? "square" : ""}`, style: d.img ? { backgroundImage: `url("${d.img}")` } : null }, d.glyph || ""),
  h("span", { class: "trig" }, h("div", { class: "t" }, d.title), h("div", { class: "s" }, d.sub)),
  h("span", { class: "acts" }, acts.length ? acts : h("span", { class: "hint" }, "No actions")),
  h("span", { class: "arrow" }, "›"));
}

// ---- Selecting rules for a pack ----

let lastPicked = null, pickOrder = []; // for shift-click: the rule ticked last, and the rules as listed

function pickRules(rules, on) {
  for (const r of rules) if (soundClips(r).length) { if (on) S.picking.add(r.id); else S.picking.delete(r.id); }
  render();
}
function pickRule(r, range) {
  if (!soundClips(r).length) { toast("Packs are for sounds, and this rule has none.", "err"); return; }
  const on = !S.picking.has(r.id);
  const from = pickOrder.indexOf(lastPicked), to = pickOrder.indexOf(r.id);
  const ids = range && from >= 0 && to >= 0 ? pickOrder.slice(Math.min(from, to), Math.max(from, to) + 1) : [r.id];
  lastPicked = r.id;
  if (range) getSelection()?.removeAllRanges();
  pickRules(S.config.rules.filter((x) => ids.includes(x.id)), on);
}

// A tick box for several rules at once
function pickBox(rules, label) {
  const some = rules.filter((r) => soundClips(r).length);
  const n = some.filter((r) => S.picking.has(r.id)).length;
  const box = h("input", { type: "checkbox", "aria-label": label, checked: some.length > 0 && n === some.length, disabled: !some.length,
    onclick: (e) => e.stopPropagation(), onchange: (e) => pickRules(some, e.target.checked) });
  box.indeterminate = n > 0 && n < some.length;
  return box;
}

function renderPickBar(shown) {
  const chosen = soundRules().filter((r) => S.picking.has(r.id));
  return h("div", { class: "pick-bar" },
    h("label", {}, pickBox(shown, "Select all shown"), "Select all shown"),
    h("span", { class: "hint" }, chosen.length ? `${plural(chosen.length, "rule")} selected` : "Shift-click selects a range"),
    h("span", { style: { flex: 1 } }),
    h("button", { class: "btn btn-sm btn-ghost", onclick: () => { S.picking = null; render(); } }, "Cancel"),
    h("button", { class: "btn btn-sm btn-gold", disabled: !chosen.length, onclick: () => (S.packs.length ? openAddToPack(chosen) : openPackEditor(null, { rules: chosen })) }, icon("plus"), "Add to pack"));
}

function renderRules() {
  const rules = visibleRules();
  const live = rules.filter((r) => activeActions(r).length);
  const idle = rules.filter((r) => !activeActions(r).length);
  const mode = S.listPrefs.ruleGroup;
  const makePack = (g) => {
    const some = g.rules.filter((r) => soundClips(r).length);
    return mode !== "pack" && some.length > 1 ? h("span", { class: "group-copy" }, h("button", { class: "btn btn-sm btn-ghost", title: `Make a sound pack from these ${some.length} rules`,
      onclick: (e) => { e.preventDefault(); openPackEditor(null, { name: g.name, rules: some }); } }, "❖ Make pack")) : null;
  };
  const heading = S.picking ? { lead: (g) => pickBox(g.rules, `All of ${g.name}`) } : { extra: makePack };
  const list = (id, some) => {
    pickOrder.push(...new Set(groupRules(some, mode, S.listPrefs.ruleSort).flatMap((g) => g.rules.map((r) => r.id))));
    return ruleGroups(id, some, mode, S.listPrefs.ruleSort, (r) => ruleRow(r), heading);
  };
  pickOrder = [];
  return [
    h("div", { class: "board-head" }, h("h1", {}, "All rules"),
      S.picking ? null : h("button", { class: "btn btn-sm", title: "Select rules to put in a sound pack", onclick: () => { S.picking = new Set(); lastPicked = null; render(); } }, "☑ Select for a pack")),
    h("p", { class: "hint" }, "Every trigger that does something. Click one to edit it, or browse Items, Heroes and Game events to add new ones."),
    ruleToolbar(),
    S.picking ? renderPickBar(rules) : null,
    !rules.length ? h("p", { class: "hint" }, S.config.rules.length ? "No rules match." : "No rules yet.") : null,
    live.length ? h("div", { class: "section-title" }, "Active", h("span", { class: "count" }, live.length)) : null,
    ...(live.length ? list("live", live) : []),
    idle.length ? h("div", { class: "section-title" }, "Doing nothing yet", h("span", { class: "count" }, idle.length)) : null,
    ...(idle.length ? list("idle", idle) : []),
  ];
}

function jumpTo(monitor, rule) {
  if (monitor.type === "item" || monitor.type === "blink") {
    S.tab = "items";
    select({ kind: "item", key: monitorTarget(monitor), event: monitor.event });
  } else if (monitor.type === "ability") {
    S.tab = "heroes";
    S.heroKey = lookup.abilities.get(monitor.target)?.hero.key || S.heroKey;
    select({ kind: "ability", key: monitor.target, event: monitor.event });
  } else if (monitor.type === "hero_buff") {
    S.tab = "buffs";
    select({ kind: "buff", key: monitor.buff, event: monitor.event });
  } else if (isReminder(monitor)) {
    S.tab = "events";
    select({ kind: "reminder", key: (rule || rulesFor(monitor)[0])?.id });
  } else {
    S.tab = "events";
    select({ kind: "game", key: `${monitor.type}:${monitor.event}` });
  }
}

const HIDDEN_ITEMS = new Set([
  "item_ultimate_scepter", "item_ultimate_scepter_2", "item_ultimate_scepter_roshan",
  "item_aghanims_shard", "item_aghanims_shard_roshan",
]);

function renderItems() {
  const q = S.itemQuery.toLowerCase();
  const items = S.catalog.items.filter((i) => !HIDDEN_ITEMS.has(i.key)).filter((i) => !q || i.name.toLowerCase().includes(q) || i.key.includes(q));
  const groups = ["Basics", "Upgrades", "Consumables", "Secret Shop", "Neutral"];
  const search = h("input", { type: "search", placeholder: "Search items…", value: S.itemQuery, "aria-label": "Search items" });
  search.addEventListener("input", (e) => { S.itemQuery = e.target.value; rerenderKeepFocus(search); });

  const used = S.config.rules.filter((r) => ["item", "blink", "midas"].includes(r.monitor.type)).map((r) => monitorTarget(r.monitor));
  const unknown = [...new Set(used)].filter((k) => S.catalog.items.length && !lookup.items.has(k));

  const out = [h("div", { class: "board-head" }, h("h1", {}, "Items"), search)];
  if (!S.catalog.items.length) {
    out.push(h("p", { class: "hint" }, S.catalog.offline ? "Item list unavailable offline." : "Loading the shop…"));
  }
  for (const g of groups) {
    const list = items.filter((i) => i.group === g);
    if (!list.length) continue;
    out.push(h("div", { class: "section-title" }, g, h("span", { class: "count" }, list.length)));
    out.push(h("div", { class: "icon-grid" }, list.map((i) => slot({
      img: itemImg(i.img),
      title: i.name,
      cost: i.cost || null,
      count: rulesForTarget(i.key).length,
      selected: S.selection?.kind === "item" && S.selection.key === i.key,
      onclick: () => select({ kind: "item", key: i.key }),
    }))));
  }
  if (unknown.length) {
    out.push(h("div", { class: "section-title" }, "Other"));
    out.push(h("div", { class: "icon-grid" }, unknown.map((k) => slot({ cls: "no-img", label: k, count: rulesForTarget(k).length, onclick: () => select({ kind: "item", key: k }) }))));
  }
  return out;
}

function rerenderKeepFocus(input) {
  const pos = input.selectionStart;
  render();
  const again = $(`#board input[type=search]`);
  again?.focus();
  again?.setSelectionRange(pos, pos);
}

function renderHeroes() {
  const q = S.heroQuery.toLowerCase();
  const heroes = S.catalog.heroes.filter((x) => (!q || x.name.toLowerCase().includes(q)) && (!S.heroAttr || x.attr === S.heroAttr));
  const search = h("input", { type: "search", placeholder: "Search heroes…", value: S.heroQuery, "aria-label": "Search heroes" });
  search.addEventListener("input", (e) => { S.heroQuery = e.target.value; rerenderKeepFocus(search); });
  const attrs = [["str", "var(--str)", "Strength"], ["agi", "var(--agi)", "Agility"], ["int", "var(--int)", "Intelligence"], ["all", "var(--uni)", "Universal"]];
  const attrBar = h("div", { class: "attr-bar" }, attrs.map(([a, c, name]) => h("button", {
    class: S.heroAttr === a ? "on" : "", title: name, "aria-label": name, "aria-pressed": String(S.heroAttr === a),
    onclick: () => { S.heroAttr = S.heroAttr === a ? null : a; render(); },
  }, h("span", { class: "attr-dot", style: { background: c } }))));

  const out = [h("div", { class: "board-head" }, h("h1", {}, "Heroes"), attrBar, search)];
  const hero = S.catalog.heroes.find((x) => x.key === S.heroKey);
  if (hero) out.push(renderHeroDetail(hero));
  if (!S.catalog.heroes.length) out.push(h("p", { class: "hint" }, S.catalog.offline ? "Hero list unavailable offline." : "Loading heroes…"));

  const heroCount = (x) => x.abilities.reduce((n, ab) => n + rulesForTarget(ab.key).length, 0);
  if (heroes.length) out.push(h("div", { class: "icon-grid heroes" }, heroes.map((x) => slot({
    img: heroImg(x.key), cls: "hero", label: x.name, title: x.name,
    count: heroCount(x),
    selected: x.key === S.heroKey,
    onclick: () => { S.heroKey = x.key; S.selection = null; render(); $("#board").scrollTop = 0; },
  }))));
  return out;
}

function renderHeroDetail(hero) {
  return h("section", { class: "hero-detail" },
    h("div", { class: "hero-portrait", style: { backgroundImage: `url("${heroImg(hero.key)}")` }, role: "img", "aria-label": hero.name }),
    h("div", {},
      h("h2", {}, hero.name),
      h("div", { class: "hint" }, "Click an ability to play something when you cast it. Passives never trigger."),
      h("div", { class: "ability-row" }, hero.abilities.map((ab) => h("div", { class: `ability-cell ${ab.has_cd ? "" : "passive"}` },
        slot({
          img: abilityImg(ab.key), cls: "ability", title: ab.name,
          count: rulesForTarget(ab.key).length,
          selected: S.selection?.kind === "ability" && S.selection.key === ab.key,
          onclick: () => select({ kind: "ability", key: ab.key }),
        }),
        h("div", { class: "name" }, ab.name))))));
}

function renderBuffs() {
  const used = [...new Set(S.config.rules.filter((r) => r.monitor.type === "hero_buff").map((r) => r.monitor.buff))];
  const unknown = used.filter((k) => !BUFFS.some((b) => b.key === k));
  const count = (key) => S.config.rules.filter((r) => r.monitor.type === "hero_buff" && r.monitor.buff === key && activeActions(r).length).length;
  const pick = (key) => select({ kind: "buff", key });
  const isSel = (key) => S.selection?.kind === "buff" && S.selection.key === key;
  const out = [h("div", { class: "board-head" }, h("h1", {}, "Permanent buffs"))];
  if (!BUFFS.length && !unknown.length) out.push(h("p", { class: "hint" }, "No permanent buffs listed. Add them to permanent_buffs.json."));
  out.push(h("div", { class: "icon-grid" }, BUFFS.map((b) => slot({
    img: buffIcon(b), title: b.name, tip: b.tooltip, count: count(b.key), selected: isSel(b.key), onclick: () => pick(b.key),
  }))));
  if (unknown.length) {
    out.push(h("div", { class: "section-title" }, "Other"));
    out.push(h("div", { class: "icon-grid" }, unknown.map((k) => slot({ cls: "no-img", label: k, count: count(k), selected: isSel(k), onclick: () => pick(k) }))));
  }
  return out;
}

function renderEvents() {
  const reminders = S.config.rules.filter((r) => isReminder(r.monitor));
  const card = ({ key, glyph, label, sub, n, onclick }) => h("button", {
    class: `event-card ${n ? "has-rules" : ""} ${S.selection?.kind === "reminder" && S.selection.key === key ? "selected" : ""}`, onclick,
  }, h("span", { class: "glyph" }, glyph), h("span", {}, h("div", { class: "t" }, label), h("div", { class: "s" }, sub)), n ? h("span", { class: "badge" }, `${n} ⚡`) : null);
  const reminderSection = [
    h("div", { class: "section-title" }, "Reminders", h("span", { class: "count" }, reminders.length)),
    h("p", { class: "hint" }, "Play a sound on the game clock: stack camps, runes, lotus, or your own timer, repeating or just once."),
    reminders.length ? h("div", { class: "event-grid" }, reminders.map((r) => {
      const d = describeTrigger(r.monitor);
      return card({ key: r.id, glyph: d.glyph, label: d.title.replace(/^Reminder · /, ""), sub: d.sub, n: activeActions(r).length, onclick: () => select({ kind: "reminder", key: r.id }) });
    })) : null,
    h("div", { class: "reminder-add" }, h("span", { class: "hint" }, "Add:"),
      REMINDER_PRESETS.filter((p) => !reminders.some((r) => sameMonitor(r.monitor, { type: "periodic", ...p.monitor })))
        .map((p) => h("button", { class: "btn btn-sm", title: p.sub, onclick: () => addReminder(p) }, `${p.glyph} ${p.label}`)),
      h("button", { class: "btn btn-sm", onclick: () => addReminder(null) }, "⏰ Custom timer")),
  ];
  return [
    h("div", { class: "board-head" }, h("h1", {}, "Game events")),
    h("div", { class: "event-grid" }, GAME_EVENTS.map((g) => {
      const n = rulesFor({ type: g.type, event: g.event, ...g.monitor }).filter((r) => activeActions(r).length).reduce((s, r) => s + activeActions(r).length, 0);
      const key = `${g.type}:${g.event}`;
      return h("button", {
        class: `event-card ${n ? "has-rules" : ""} ${S.selection?.kind === "game" && S.selection.key === key ? "selected" : ""}`,
        onclick: () => select({ kind: "game", key }),
      },
      h("span", { class: "glyph", style: g.img ? { backgroundImage: `url("${g.img}")` } : null }, g.img ? "" : g.glyph),
      h("span", {}, h("div", { class: "t" }, g.label), h("div", { class: "s" }, g.sub)),
      n ? h("span", { class: "badge" }, `${n} ⚡`) : null);
    })),
    ...reminderSection,
  ];
}

function renderSounds() {
  const usage = new Map();
  for (const r of S.config.rules) for (const c of soundClips(r)) usage.set(c.file, (usage.get(c.file) || 0) + 1);
  const input = h("input", { type: "file", accept: ".mp3,.wav,.ogg,audio/*", multiple: true, id: "upload-input" });
  input.addEventListener("change", async () => { for (const f of input.files) await uploadFile(f); render(); });
  const zone = h("div", { class: "dropzone" }, "Drop .mp3 / .wav / .ogg clips here, or ", h("label", { for: "upload-input" }, "browse"), input);
  makeDropTarget(zone, async (files) => { for (const f of files) await uploadFile(f); render(); });

  const missing = [...usage.keys()].filter((f) => !hasMedia(f));
  return [
    h("div", { class: "board-head" }, h("h1", {}, "Sounds")),
    zone,
    missing.length ? h("div", { class: "section-title" }, "Wanted (used by rules, not on disk)", h("span", { class: "count" }, missing.length)) : null,
    missing.length ? h("div", { class: "sound-list" }, missing.map((f) => {
      const row = h("div", { class: "sound-row" },
        h("span", { class: "play missing" }, "!"),
        h("span", { class: "n", title: f }, fileName(f)),
        h("span", { class: "u" }, "drop a clip here"));
      makeDropTarget(row, async ([file]) => {
        // Keep the expected name but the dropped file's real extension
        const path = await uploadFile(file, fileName(f) + file.name.slice(file.name.lastIndexOf(".")));
        if (!path) return;
        for (const r of S.config.rules) for (const a of r.actions) if (a.type === "play_sound" && a.clips.some((c) => c.file === f)) {
          for (const c of a.clips) if (c.file === f) c.file = path;
          a.enabled = true;
        }
        markDirty();
        render();
      });
      return row;
    })) : null,
    h("div", { class: "section-title" }, "Library", h("span", { class: "count" }, S.media.length)),
    h("div", { class: "sound-list" }, S.media.map((m) => h("div", { class: "sound-row" },
      playButton(m.file),
      h("span", { class: "n", title: mediaLabel(m) }, mediaLabel(m)),
      h("span", { class: "u" }, [...(packsOf.get(m.file) || []).map((p) => p.name), usage.get(m.file) ? `used ×${usage.get(m.file)}` : "unused"].join(" · "))))),
  ];
}

function makeDropTarget(el, onFiles, accept = (f) => /\.(mp3|wav|ogg)$/i.test(f.name)) {
  el.addEventListener("dragover", (e) => { e.preventDefault(); el.classList.add(el.classList.contains("action") ? "drop-over" : "over"); });
  el.addEventListener("dragleave", () => el.classList.remove("over", "drop-over"));
  el.addEventListener("drop", (e) => {
    e.preventDefault();
    el.classList.remove("over", "drop-over");
    const files = [...e.dataTransfer.files].filter(accept);
    if (files.length) onFiles(files);
  });
}

// ---- Soundboard ----

const CLIP_ACCEPT = "audio/*,video/*,.mp3,.wav,.ogg,.m4a,.aac,.flac,.opus,.mp4,.mov,.webm,.mkv";
const isClipSource = (f) => /^(audio|video)\//.test(f.type) || /\.(mp3|wav|ogg|m4a|aac|flac|opus|mp4|mov|webm|mkv)$/i.test(f.name);
const EMOJI_PICKS = ["🔊", "😂", "💀", "🔥", "😱", "🤡", "👀", "💩", "📢", "🎺", "🥁", "💥", "⚡", "🧊", "👑", "🐐", "🐶"];

// Every emoji (EMOJI_GROUPS from emoji.js) with search and a jump row per group; built when opened
let emojiIndex = null;
function emojiEntries() {
  emojiIndex ||= EMOJI_GROUPS.flatMap(([label, lines]) => lines.split("\n").map((line) => {
    const [e, name, keywords = ""] = line.split("|");
    return { e, name, label, nameWords: name.toLowerCase().split(/[\s:,.’'-]+/).filter(Boolean), keyWords: keywords.split(/\s+/).filter(Boolean) };
  }));
  return emojiIndex;
}

// Every search word must match the start of a word in the name or keywords; whole-word and name matches rank first
function emojiScore(entry, terms, query) {
  if (entry.e === query) return 1000;
  let score = entry.name.toLowerCase() === query ? 500 : 0;
  for (const t of terms) {
    const best = entry.nameWords.includes(t) ? 100
      : entry.keyWords.includes(t) ? 70
      : entry.nameWords.some((w) => w.startsWith(t)) ? 50
      : entry.keyWords.some((w) => w.startsWith(t)) ? 30
      : t.length >= 3 && entry.name.toLowerCase().includes(t) ? 10 : 0;
    if (!best) return 0;
    score += best;
  }
  return score - entry.nameWords.length; // shorter names are usually the plain emoji (dog before guide dog)
}

function emojiBrowser(onPick) {
  const entries = emojiEntries();
  const search = h("input", { type: "search", placeholder: "Search, like dog, lol, rage or money", "aria-label": "Search emoji" });
  const body = h("div", { class: "emoji-scroll" });
  const grid = (list) => h("div", { class: "emoji-grid" }, list.map((x) => h("button", { type: "button", title: x.name, "aria-label": x.name, "data-emoji": x.e }, x.e)));
  const fill = () => {
    const query = search.value.trim().toLowerCase();
    if (!query) {
      const groups = [...new Set(entries.map((x) => x.label))];
      body.replaceChildren(...groups.flatMap((label) => [h("div", { class: "emoji-group", "data-group": label }, label), grid(entries.filter((x) => x.label === label))]));
    } else {
      const terms = query.split(/[\s,]+/).filter(Boolean);
      const hits = entries.map((x, i) => ({ x, i, s: emojiScore(x, terms, query) })).filter((r) => r.s > 0).sort((a, b) => b.s - a.s || a.i - b.i).map((r) => r.x);
      body.replaceChildren(...(hits.length
        ? [h("div", { class: "emoji-group" }, `${hits.length} ${hits.length === 1 ? "match" : "matches"}`), grid(hits)]
        : [h("p", { class: "hint" }, "No emoji matches that.")]));
    }
    body.scrollTop = 0;
  };
  body.addEventListener("click", (e) => { const b = e.target.closest("button[data-emoji]"); if (b) onPick(b.dataset.emoji); });
  search.addEventListener("input", fill);
  search.addEventListener("keydown", (e) => {
    // Enter picks the best match
    if (e.key === "Enter") { e.preventDefault(); const first = body.querySelector("button[data-emoji]"); if (first && search.value.trim()) onPick(first.dataset.emoji); }
  });
  const labels = [...new Set(entries.map((x) => x.label))];
  const jumps = h("div", { class: "emoji-jumps" }, labels.map((label) => h("button", { type: "button", title: label, "aria-label": label,
    onclick: () => {
      if (search.value) { search.value = ""; fill(); }
      body.querySelector(`[data-group="${label}"]`)?.scrollIntoView({ block: "start" });
    } }, entries.find((x) => x.label === label).e)));
  fill();
  setTimeout(() => search.focus());
  return h("div", { class: "emoji-browser" }, search, jumps, body);
}
// The trim view shows at most this much audio; longer sources also get an overview strip
const TRIM_VIEW_SECONDS = 15;
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const fmtTime = (t) => `${Math.floor(t / 60)}:${(t % 60).toFixed(2).padStart(5, "0")}`;

async function refreshClips() {
  // Clips are files in media/, so the rule sound pickers need the new list too
  const [board, media] = await Promise.all([api("/api/soundboard"), api("/api/media")]);
  S.clips = board.clips;
  S.media = media;
}

const ruleUses = (file) => S.config.rules.filter((r) => soundClips(r).some((c) => c.file === file)).length;

// The server already rewrote rules.json for a renamed (to) or deleted (to = null) clip.
// Mirror that in the editor's copy and its saved snapshot so unsaved edits and undo stay intact.
function applyClipFileChange(from, to) {
  const fix = (cfg) => {
    for (const r of cfg.rules) {
      r.actions = r.actions.filter((a) => {
        if (a.type !== "play_sound" || !a.clips.some((c) => c.file === from)) return true;
        if (to) { for (const c of a.clips) if (c.file === from) c.file = to; return true; }
        const kept = a.clips.filter((c) => c.file !== from);
        if (!kept.length) return false;
        // Same as the server: the first remaining sound takes the deleted one's odds
        kept[0].probability += a.clips.filter((c) => c.file === from).reduce((sum, c) => sum + c.probability, 0);
        a.clips = kept;
        return true;
      });
    }
  };
  fix(S.config);
  const fixed = (json) => { const cfg = JSON.parse(json); fix(cfg); return JSON.stringify(cfg); };
  S.saved = fixed(S.saved);
  S.mark = fixed(S.mark);
  for (const step of undoSteps) Object.assign(step, { before: fixed(step.before), after: fixed(step.after) });
  renderStatus();
}

// Each sound can't be started again until it has finished (spam clicks and held keys are ignored).
// Keyed by file, so the lock survives re-renders and covers a friend's tile for the same sound.
const playingUntil = new Map();
function claimPlay(file, seconds) {
  const now = Date.now();
  if ((playingUntil.get(file) || 0) > now) return false;
  playingUntil.set(file, now + Math.max(seconds || 0, 0.3) * 1000);
  return true;
}

async function playClip(clip, tile) {
  if (!claimPlay(clip.file, clip.duration)) return;
  try {
    await api(`/api/soundboard/${clip.id}/play`, { method: "POST" });
  } catch (e) {
    playingUntil.delete(clip.file);
    toast(`Couldn't play ${clip.name}: ${e.message}`, "err");
    return;
  }
  tile.classList.remove("playing");
  void tile.offsetWidth; // restart the progress animation
  tile.style.setProperty("--dur", `${clip.duration}s`);
  tile.classList.add("playing");
  clearTimeout(tile._done);
  tile._done = setTimeout(() => tile.classList.remove("playing"), clip.duration * 1000);
}

function renderSoundboard() {
  const q = S.clipQuery.trim().toLowerCase();
  const clips = S.clips.filter((c) => !q || c.name.toLowerCase().includes(q));
  const search = h("input", { type: "search", placeholder: "Search sounds…", value: S.clipQuery, "aria-label": "Search sounds" });
  search.addEventListener("input", (e) => { S.clipQuery = e.target.value; rerenderKeepFocus(search); });

  const tile = (c) => {
    const el = h("div", {
      class: "sb-tile", role: "button", tabindex: "0",
      title: `Play ${c.name} on this PC\n${fileName(c.file)}${ruleUses(c.file) ? ` · used by ${ruleUses(c.file)} rule(s)` : ""}`,
      onclick: () => playClip(c, el),
      onkeydown: (e) => { if (e.target === el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); playClip(c, el); } },
    },
    h("span", { class: "sb-emoji" }, c.emoji || "🔊"),
    h("span", { class: "sb-name" }, c.name),
    h("span", { class: "sb-tools" },
      playButton(c.file, () => c.volume),
      h("button", { class: "sb-tool", title: "Edit", "aria-label": `Edit ${c.name}`, onclick: (e) => { e.stopPropagation(); openClipEditor({ clip: c }); } }, "✎")));
    return el;
  };

  const grid = h("div", { class: "sb-grid" },
    clips.map(tile),
    q ? null : h("button", { class: "sb-tile sb-add", onclick: () => openClipEditor() }, h("span", { class: "sb-emoji" }, "+"), h("span", { class: "sb-name" }, "Add sound")));
  makeDropTarget(grid, ([file]) => openClipEditor({ file }), isClipSource);

  return [
    h("div", { class: "board-head" }, h("h1", {}, "Soundboard"), search,
      h("button", { class: "btn btn-sm", title: "Stop every sound playing on this PC", onclick: () => { playingUntil.clear(); api("/api/soundboard/stop", { method: "POST" }); } }, "■ Stop all"),
      h("button", { class: "btn btn-gold btn-sm", onclick: () => openClipEditor() }, icon("plus"), "Add sound")),
    h("p", { class: "hint" }, `Click a sound to play it on this PC's speakers. ▶ previews it in the browser only. Clips can be up to ${S.maxClip} seconds, cut from an audio file, a video, or a YouTube link. Each clip is saved as an MP3 named after it, so you can also pick it as the sound for items, abilities and game events.`),
    grid,
    !S.clips.length ? h("p", { class: "hint sb-empty" }, "No sounds yet. Drop an audio or video file on the board, or click Add sound.") : null,
    ...(q ? [] : renderFriendClips()),
    q && !clips.length ? h("p", { class: "hint" }, `No sounds match “${S.clipQuery}”.`) : null,
  ];
}

function drawWave(canvas, buffer, t0, t1) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, ht = canvas.clientHeight;
  canvas.width = w * dpr;
  canvas.height = ht * dpr;
  const g = canvas.getContext("2d");
  g.scale(dpr, dpr);
  g.fillStyle = getComputedStyle(canvas).color;
  const chans = Array.from({ length: Math.min(2, buffer.numberOfChannels) }, (_, c) => buffer.getChannelData(c));
  const sr = buffer.sampleRate, s0 = Math.floor(t0 * sr), s1 = Math.floor(t1 * sr);
  const per = (s1 - s0) / w, mid = ht / 2;
  for (let x = 0; x < w; x++) {
    const a = s0 + Math.floor(x * per), b = Math.min(s1, s0 + Math.floor((x + 1) * per));
    let peak = 0;
    for (const d of chans) for (let i = a; i < b; i++) { const v = Math.abs(d[i]); if (v > peak) peak = v; }
    const bar = Math.max(1, peak * mid * 0.95);
    g.fillRect(x, mid - bar, 1, bar * 2);
  }
}

// 16-bit PCM WAV of [start, end), with a 5 ms fade at each edge so cuts don't click
function encodeWav(buffer, start, end) {
  const sr = buffer.sampleRate, ch = Math.min(2, buffer.numberOfChannels);
  const s0 = Math.floor(start * sr), n = Math.max(1, Math.floor(end * sr) - s0);
  const fade = Math.min(Math.floor(sr * 0.005), Math.floor(n / 2));
  const bytes = n * ch * 2;
  const out = new DataView(new ArrayBuffer(44 + bytes));
  const str = (o, txt) => { for (let i = 0; i < txt.length; i++) out.setUint8(o + i, txt.charCodeAt(i)); };
  str(0, "RIFF"); out.setUint32(4, 36 + bytes, true); str(8, "WAVE");
  str(12, "fmt "); out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, ch, true);
  out.setUint32(24, sr, true); out.setUint32(28, sr * ch * 2, true); out.setUint16(32, ch * 2, true); out.setUint16(34, 16, true);
  str(36, "data"); out.setUint32(40, bytes, true);
  const chans = Array.from({ length: ch }, (_, c) => buffer.getChannelData(c));
  for (let i = 0, o = 44; i < n; i++) {
    const gain = i < fade ? i / fade : i >= n - fade ? (n - i) / fade : 1;
    for (const d of chans) {
      const v = clamp((d[s0 + i] || 0) * gain, -1, 1);
      out.setInt16(o, v < 0 ? v * 0x8000 : v * 0x7fff, true);
      o += 2;
    }
  }
  return new Blob([out], { type: "audio/wav" });
}

function openClipEditor({ clip, file } = {}) {
  let ctx = null, buffer = null, preview = null, playheadEl = null;
  let sel = { start: 0, end: 0 }, view = { start: 0, end: 0 };
  const redraws = [];

  const name = h("input", { type: "text", maxlength: 32, placeholder: "Name your sound", value: clip?.name || "", "aria-label": "Sound name" });
  const emoji = h("input", { type: "text", class: "sb-emoji-input", maxlength: 16, placeholder: "🔊", value: clip?.emoji || "", "aria-label": "Emoji" });
  const vol = h("input", { type: "range", min: 0, max: 100, value: clip?.volume ?? 100, "aria-label": "Volume" });
  const volOut = h("output", {}, `${vol.value}%`);
  vol.addEventListener("input", () => {
    volOut.value = `${vol.value}%`;
    if (preview) preview.gain.gain.value = vol.value / 100;
  });
  const browserSlot = h("div");
  const moreEmoji = h("button", { type: "button", class: "sb-more", title: "All emoji", "aria-expanded": "false", onclick: () => {
    const open = !browserSlot.firstChild;
    browserSlot.replaceChildren(...(open ? [emojiBrowser((e) => { emoji.value = e; browserSlot.replaceChildren(); moreEmoji.setAttribute("aria-expanded", "false"); })] : []));
    moreEmoji.setAttribute("aria-expanded", String(open));
  } }, "More…");
  const picks = h("div", { class: "sb-picks" }, EMOJI_PICKS.map((e) => h("button", { type: "button", onclick: () => { emoji.value = e; } }, e)), moreEmoji);

  const packField = clipPackField(clip?.file);
  const source = h("div", { class: "sb-source" });
  const submit = h("button", { class: "btn btn-gold", disabled: !clip, onclick: onSubmit }, clip ? "Save" : "Add to soundboard");
  const playBtn = h("button", { class: "play", title: "Preview (Space)", "aria-label": "Preview selection", onclick: () => (preview ? stopPreview() : startPreview()) }, "▶");

  const onKey = (e) => {
    if (e.key === "Escape") close();
    if (e.key === " " && buffer && !["INPUT", "BUTTON"].includes(e.target.tagName)) { e.preventDefault(); playBtn.click(); }
  };
  const onResize = () => redraws.forEach((f) => f());
  const close = () => {
    stopPreview();
    if (recorder) { recorder.onstop = null; recorder.stream.getTracks().forEach((t) => t.stop()); recorder.stop(); recorder = null; }
    ctx?.close();
    backdrop.remove();
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("resize", onResize);
  };

  const backdrop = h("div", { class: "modal-backdrop", onmousedown: (e) => { if (e.target === backdrop) close(); } },
    h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": clip ? "Edit sound" : "Add a sound" },
      h("div", { class: "modal-head" }, h("h2", {}, clip ? "Edit sound" : "Add a sound"), h("button", { class: "btn btn-ghost btn-sm", "aria-label": "Close", onclick: () => close() }, "✕")),
      source,
      h("div", { class: "sb-fields" },
        h("label", { class: "field" }, h("span", { class: "lbl" }, "Name"), name),
        h("div", { class: "field" }, h("span", { class: "lbl" }, "Emoji"), emoji, picks),
        browserSlot,
        h("label", { class: "field" }, h("span", { class: "lbl" }, "Volume"), vol, volOut),
        packField.el),
      h("div", { class: "modal-foot" },
        clip ? h("button", { class: "btn btn-ghost btn-danger", onclick: onDelete }, "Delete") : null,
        h("span", { style: { flex: 1 } }),
        h("button", { class: "btn btn-ghost", onclick: () => close() }, "Cancel"),
        submit)));
  document.body.append(backdrop);
  document.addEventListener("keydown", onKey);
  window.addEventListener("resize", onResize);

  if (clip) loadClip();
  else if (file) loadFile(file);
  else showPicker();

  function showPicker() {
    buffer = null;
    submit.disabled = true;
    const input = h("input", { type: "file", accept: CLIP_ACCEPT, id: "sb-file" });
    input.addEventListener("change", () => input.files[0] && loadFile(input.files[0]));
    const zone = h("div", { class: "dropzone" }, "Drop an audio or video file here, or ", h("label", { for: "sb-file" }, "browse"), input);
    makeDropTarget(zone, ([f]) => loadFile(f), isClipSource);
    const link = h("input", { type: "url", placeholder: "https://www.youtube.com/watch?v=…", "aria-label": "Video link" });
    const fetchBtn = h("button", { class: "btn", onclick: () => fetchLink(link.value, fetchBtn) }, "Get audio");
    link.addEventListener("keydown", (e) => { if (e.key === "Enter") fetchBtn.click(); });
    const recBtn = h("button", { class: "btn", onclick: () => recordMic(recBtn) }, "🎙 Record with microphone");
    source.replaceChildren(zone, h("div", { class: "sb-or" }, "or paste a link"), h("div", { class: "sb-link" }, link, fetchBtn),
      h("p", { class: "hint" }, "YouTube, Twitch clips, TikTok, X and most other video sites work."),
      h("div", { class: "sb-or" }, "or record yourself"), h("div", { class: "sb-link" }, recBtn));
    setTimeout(() => link.focus());
  }

  let recorder = null;
  async function recordMic(btn) {
    if (recorder) { recorder.stop(); return; }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      toast(`Couldn't use the microphone: ${e.message || e.name}`, "err", 6000);
      return;
    }
    const chunks = [];
    const rec = new MediaRecorder(stream);
    recorder = rec;
    const t0 = Date.now();
    const tick = setInterval(() => { btn.textContent = `⏹ Stop (${((Date.now() - t0) / 1000).toFixed(1)} s)`; }, 100);
    btn.textContent = "⏹ Stop (0.0 s)";
    rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    rec.onstop = async () => {
      clearInterval(tick);
      stream.getTracks().forEach((t) => t.stop());
      recorder = null;
      if (!chunks.length) { btn.textContent = "🎙 Record with microphone"; return; }
      await loadFile(new File([new Blob(chunks, { type: rec.mimeType })], "Recording"));
    };
    rec.start();
  }

  async function fetchLink(url, btn) {
    if (!url.trim()) return;
    btn.disabled = true;
    btn.textContent = "Downloading…";
    try {
      const res = await fetch("/api/soundboard/fetch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: url.trim() }) });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || res.statusText);
      const title = decodeURIComponent(res.headers.get("X-Title") || "clip");
      await loadFile(new File([await res.arrayBuffer()], title));
    } catch (e) {
      toast(`Couldn't get audio from that link: ${e.message}`, "err", 8000);
      btn.disabled = false;
      btn.textContent = "Get audio";
    }
  }

  async function decode(data) {
    // 44.1 kHz whatever the device's rate, so the server's MP3 encoder always accepts it
    ctx ??= new AudioContext({ sampleRate: 44100 });
    return ctx.decodeAudioData(data);
  }

  async function loadFile(f) {
    source.replaceChildren(h("p", { class: "hint sb-loading" }, `Reading ${f.name}…`));
    try {
      buffer = await decode(await f.arrayBuffer());
    } catch {
      toast(`Couldn't read the audio in ${f.name}. Try an .mp3, .wav, .ogg or .mp4 file.`, "err", 6000);
      showPicker();
      return;
    }
    if (!name.value) name.value = f.name.replace(/\.[^.]+$/, "").replace(/[_]+/g, " ").trim().slice(0, 32);
    sel = { start: 0, end: Math.min(buffer.duration, S.maxClip) };
    view = { start: 0, end: Math.min(buffer.duration, TRIM_VIEW_SECONDS) };
    submit.disabled = false;
    showTrimmer(f.name);
  }

  async function loadClip() {
    source.replaceChildren(h("p", { class: "hint sb-loading" }, "Loading…"));
    try {
      buffer = await decode(await (await fetch(mediaUrl(clip.file))).arrayBuffer());
    } catch {
      source.replaceChildren(h("p", { class: "missing-note" }, "The audio file for this sound is missing."));
      return;
    }
    sel = { start: 0, end: buffer.duration };
    view = { ...sel };
    const canvas = h("canvas", { class: "sb-wave" });
    const playhead = h("div", { class: "sb-playhead" });
    source.replaceChildren(h("div", { class: "sb-detail sb-static" }, canvas, playhead),
      h("div", { class: "sb-times" }, playBtn, h("span", {}, `${buffer.duration.toFixed(2)} s`)));
    playheadEl = playhead;
    redraws.push(() => drawWave(canvas, buffer, 0, buffer.duration));
    requestAnimationFrame(onResize);
  }

  function showTrimmer(label) {
    const D = buffer.duration, M = S.maxClip, MIN = 0.1;
    const long = D > TRIM_VIEW_SECONDS;
    const pct = (t) => `${((t - view.start) / (view.end - view.start)) * 100}%`;

    const canvas = h("canvas", { class: "sb-wave" });
    const selEl = h("div", { class: "sb-sel" }, h("span", { class: "sb-handle l", "aria-label": "Trim start" }), h("span", { class: "sb-handle r", "aria-label": "Trim end" }));
    const playhead = h("div", { class: "sb-playhead" });
    playheadEl = playhead;
    const detail = h("div", { class: "sb-detail" }, canvas, selEl, playhead);

    const ovCanvas = h("canvas", { class: "sb-wave" });
    const ovView = h("div", { class: "sb-ov-view" });
    const ovSel = h("div", { class: "sb-ov-sel" });
    const overview = long ? h("div", { class: "sb-overview", title: "Click to jump to that part" }, ovCanvas, ovView, ovSel) : null;

    const times = h("span", { class: "sb-time-text" });
    const update = () => {
      selEl.style.left = pct(sel.start);
      selEl.style.width = `${((sel.end - sel.start) / (view.end - view.start)) * 100}%`;
      if (long) {
        Object.assign(ovView.style, { left: `${(view.start / D) * 100}%`, width: `${((view.end - view.start) / D) * 100}%` });
        Object.assign(ovSel.style, { left: `${(sel.start / D) * 100}%`, width: `${Math.max(0.3, ((sel.end - sel.start) / D) * 100)}%` });
      }
      const len = sel.end - sel.start;
      times.replaceChildren(fmtTime(sel.start), " → ", fmtTime(sel.end), h("strong", { class: len >= M - 0.01 ? "at-max" : "" }, ` ${len.toFixed(2)} s`), ` / ${M} s max`);
    };
    const drawDetail = () => drawWave(canvas, buffer, view.start, view.end);
    // Keep the selection comfortably inside the visible window
    const follow = (force) => {
      const V = view.end - view.start, pad = V * 0.08;
      if (!force && sel.start >= view.start + pad && sel.end <= view.end - pad) return;
      const s = clamp((sel.start + sel.end) / 2 - V / 2, 0, D - V);
      if (s === view.start) return;
      view = { start: s, end: s + V };
      drawDetail();
    };

    const timeAt = (e, el, t0, t1) => {
      const r = el.getBoundingClientRect();
      return t0 + clamp((e.clientX - r.left) / r.width, 0, 1) * (t1 - t0);
    };
    detail.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      stopPreview();
      let mode = e.target.classList.contains("l") ? "l" : e.target.classList.contains("r") ? "r" : "move";
      const t = timeAt(e, detail, view.start, view.end);
      if (mode === "move" && e.target !== selEl) {
        // Clicked outside the selection: move it to start there
        const len = sel.end - sel.start;
        sel.start = clamp(t, 0, D - len);
        sel.end = sel.start + len;
        update();
      }
      const base = { ...sel }, t0 = timeAt(e, detail, view.start, view.end);
      detail.setPointerCapture(e.pointerId);
      detail.classList.add("dragging");
      const move = (ev) => {
        const dt = timeAt(ev, detail, view.start, view.end) - t0;
        if (mode === "move") {
          const len = base.end - base.start;
          sel.start = clamp(base.start + dt, 0, D - len);
          sel.end = sel.start + len;
        } else if (mode === "l") {
          sel.start = clamp(base.start + dt, Math.max(0, base.end - M), base.end - MIN);
        } else {
          sel.end = clamp(base.end + dt, base.start + MIN, Math.min(D, base.start + M));
        }
        update();
      };
      const up = () => {
        detail.removeEventListener("pointermove", move);
        detail.removeEventListener("pointerup", up);
        detail.removeEventListener("pointercancel", up);
        detail.classList.remove("dragging");
        follow(false);
        update();
        startPreview();
      };
      detail.addEventListener("pointermove", move);
      detail.addEventListener("pointerup", up);
      detail.addEventListener("pointercancel", up);
    });

    overview?.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      stopPreview();
      const jump = (ev) => {
        const len = sel.end - sel.start;
        sel.start = clamp(timeAt(ev, overview, 0, D) - len / 2, 0, D - len);
        sel.end = sel.start + len;
        follow(true);
        update();
      };
      jump(e);
      overview.setPointerCapture(e.pointerId);
      overview.addEventListener("pointermove", jump);
      overview.addEventListener("pointerup", () => { overview.removeEventListener("pointermove", jump); startPreview(); }, { once: true });
    });

    const nudge = (which, d) => () => {
      stopPreview();
      if (which === "start") sel.start = clamp(sel.start + d, Math.max(0, sel.end - M), sel.end - MIN);
      else sel.end = clamp(sel.end + d, sel.start + MIN, Math.min(D, sel.start + M));
      follow(false);
      update();
    };
    const nudgeBtns = (which) => h("span", { class: "sb-nudge" },
      h("button", { class: "btn btn-sm btn-ghost", title: `${which} −0.05 s`, onclick: nudge(which, -0.05) }, "‹"),
      h("button", { class: "btn btn-sm btn-ghost", title: `${which} +0.05 s`, onclick: nudge(which, 0.05) }, "›"));

    source.replaceChildren(
      h("div", { class: "sb-src-row" }, h("span", { class: "sb-src-name", title: label }, "♪ ", label, ` · ${fmtTime(D)}`),
        h("button", { class: "btn btn-sm btn-ghost", onclick: () => { stopPreview(); showPicker(); } }, "Change")),
      overview,
      detail,
      h("div", { class: "sb-times" }, playBtn, nudgeBtns("start"), times, nudgeBtns("end")),
      h("p", { class: "hint" }, "Drag the gold edges to trim, or drag the middle to slide the clip.", long ? " Click the strip above to jump to another part." : ""));

    redraws.length = 0;
    redraws.push(drawDetail, () => long && drawWave(ovCanvas, buffer, 0, D));
    update();
    requestAnimationFrame(onResize);
  }

  function startPreview() {
    if (!buffer) return;
    stopPreview();
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    const gain = ctx.createGain();
    gain.gain.value = vol.value / 100;
    src.connect(gain).connect(ctx.destination);
    src.start(0, sel.start, sel.end - sel.start);
    preview = { src, gain, at: ctx.currentTime, from: sel.start };
    src.onended = () => { if (preview?.src === src) stopPreview(); };
    playBtn.textContent = "■";
    playBtn.classList.add("playing");
    const tick = () => {
      if (preview?.src !== src || !playheadEl) return;
      const t = preview.from + (ctx.currentTime - preview.at);
      playheadEl.style.left = `${((t - view.start) / (view.end - view.start)) * 100}%`;
      playheadEl.style.display = "block";
      requestAnimationFrame(tick);
    };
    tick();
  }

  function stopPreview() {
    if (!preview) return;
    const { src } = preview;
    preview = null;
    try { src.stop(); } catch { /* already ended */ }
    playBtn.textContent = "▶";
    playBtn.classList.remove("playing");
    if (playheadEl) playheadEl.style.display = "none";
  }

  async function onSubmit() {
    const meta = { name: name.value.trim(), emoji: emoji.value.trim(), volume: +vol.value };
    if (!meta.name) { name.focus(); toast("Give your sound a name.", "err"); return; }
    submit.disabled = true;
    try {
      let saved;
      if (clip) {
        const res = await api(`/api/soundboard/${clip.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(meta) });
        if (res.renamed) applyClipFileChange(res.renamed.from, res.renamed.to);
        saved = res.clip;
      } else {
        const form = new FormData();
        form.append("meta", JSON.stringify(meta));
        form.append("file", encodeWav(buffer, sel.start, sel.end), "clip.wav");
        saved = (await api("/api/soundboard", { method: "POST", body: form })).clip;
      }
      // The sound itself is saved by now, so a pack problem only warns
      await packField.save(saved.file).catch((e) => toast(`Couldn't update its packs: ${e.message}`, "err"));
      await refreshClips();
      close();
      toast(clip ? `Saved ${meta.name}` : `Added ${meta.name} to the soundboard`, "ok");
      render();
    } catch (e) {
      submit.disabled = false;
      const errors = e.body?.errors?.map((er) => `${er.loc.join(" ")}: ${er.msg}`) || [e.message];
      toast(`Couldn't save: ${errors.join("; ")}`, "err", 7000);
    }
  }

  async function onDelete() {
    const uses = ruleUses(clip.file);
    const note = uses ? `\n\nIt's the sound for ${uses} rule(s). It will be removed from those rules.` : "";
    if (!confirm(`Delete “${clip.name}” from the soundboard? The file ${fileName(clip.file)} stays in your Sounds library.${note}`)) return;
    try {
      await api(`/api/soundboard/${clip.id}`, { method: "DELETE" });
      applyClipFileChange(clip.file, null);
      await refreshClips();
      close();
      toast(`Deleted ${clip.name}`, "ok");
      render();
    } catch (e) {
      toast(`Couldn't delete: ${e.message}`, "err");
    }
  }
}

// ---- Friends (shared folder) ----

async function loadSharing() {
  try {
    S.sharing = await api("/api/sharing");
  } catch (e) {
    S.sharing = { enabled: false, people: [], error: e.message };
  }
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function ago(iso) {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso)) / 1000;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

const soundClips = (r) => r.actions.filter((a) => a.type === "play_sound").flatMap((a) => a.clips);
const soundFiles = (r) => soundClips(r).map((c) => c.file).sort().join("|");
// A sound the shared folder doesn't have: the rule can't be copied
const brokenRule = (r) => soundClips(r).some((c) => !hasMedia(c.file));
const hasSound = (r) => r.actions.some((a) => a.type === "play_sound" && a.enabled !== false);
const haveRule = (rule) => S.config.rules.some((r) => sameMonitor(r.monitor, rule.monitor) && soundFiles(r) === soundFiles(rule));
// One of your rules already plays a different sound on this trigger
const clashingRules = (rule) => S.config.rules.filter((r) => sameMonitor(r.monitor, rule.monitor) && hasSound(r) && soundFiles(r) !== soundFiles(rule));

// replaceAll: make your triggers match theirs, swapping sounds where you have one and copying the rest
function copyFriendRules(friend, rules, { replace = false, merge: asVariant = false, replaceAll = false } = {}) {
  // All or nothing: a rule whose sound isn't in your library could never play
  const missing = [...new Set(rules.flatMap((r) => soundClips(r).filter((c) => !hasMedia(c.file)).map((c) => fileName(c.file))))];
  if (missing.length) {
    toast(`Nothing copied: ${friend.name}'s sound${missing.length === 1 ? "" : "s"} ${missing.join(", ")} ${missing.length === 1 ? "isn't" : "aren't"} in the shared folder. Ask them to re-upload ${missing.length === 1 ? "it" : "them"}.`, "err");
    return;
  }
  recordUndo(); // earlier edits are their own step
  const swaps = new Set(replace ? rules : replaceAll ? rules.filter((r) => clashingRules(r).length) : []);
  for (const rule of rules) {
    const copy = structuredClone(rule);
    if (swaps.has(rule)) {
      // Swap only the sounds; your lights and webhooks on that trigger stay
      const mine = clashingRules(rule);
      for (const r of mine) r.actions = r.actions.filter((a) => a.type !== "play_sound");
      mine[0].actions.unshift(...copy.actions.filter((a) => a.type === "play_sound"));
      continue;
    }
    if (asVariant) {
      // Keep your sound and add theirs to it as variants (one action holds every sound of a trigger)
      const mine = clashingRules(rule)[0].actions.find((a) => a.type === "play_sound" && a.enabled !== false);
      for (const clip of soundClips(copy)) {
        if (mine.clips.some((c) => c.file === clip.file)) continue;
        addClipVariant(mine.clips);
        Object.assign(mine.clips[mine.clips.length - 1], { file: clip.file, volume: clip.volume });
      }
      continue;
    }
    // Prefixed with the friend's name so it never clashes with a rule of yours
    const base = `${friend.name}/${rule.id}`;
    let id = base;
    for (let n = 2; S.config.rules.some((r) => r.id === id); n++) id = `${base}_${n}`;
    copy.id = id;
    // Light priorities must stay unique across your own rules
    let prio = nextPriority();
    for (const a of copy.actions) if (a.type === "light" && a.priority != null) a.priority = prio++;
    S.config.rules.push(copy);
  }
  const step = recordUndo();
  markDirty();
  render();
  if (replaceAll) {
    const added = rules.length - swaps.size;
    const did = [swaps.size ? `replaced ${plural(swaps.size, "sound")}` : "", added ? `copied ${plural(added, "new rule")}` : ""].filter(Boolean).join(" and ");
    toastUndo(`${did[0].toUpperCase()}${did.slice(1)} from ${friend.name}.`, step);
    return;
  }
  const what = rules.length === 1 ? describeTrigger(rules[0].monitor).title : `${rules.length} rules`;
  toastUndo(`${replace ? "Replaced your sound for" : asVariant ? "Added variants to" : "Copied"} ${what} from ${friend.name}.`, step);
}

function renderFriends() {
  const packInput = h("input", { type: "file", accept: ".zip,application/zip", id: "pack-input", hidden: true });
  packInput.addEventListener("change", () => packInput.files[0] && lookAtPack({ file: packInput.files[0] }));
  const head = h("div", { class: "board-head" }, h("h1", {}, "Friends"),
    h("a", { class: "btn btn-sm", href: "/api/pack/export", download: "", title: "Download your rules, soundboard clips and their sounds as one .zip" }, "⇩ Export everything"),
    h("label", { class: "btn btn-sm", for: "pack-input", title: "Add a .zip a friend exported, to copy rules from" }, icon("upload"), "Import"), packInput,
    S.sharing?.enabled ? h("button", { class: "btn btn-sm", title: "Check the shared folder for changes", onclick: async () => { await Promise.all([loadSharing(), refreshClips()]); render(); } }, "↻ Refresh") : null);
  if (!S.sharing) return [head, h("p", { class: "hint" }, "Loading…")];
  if (S.shareSetup) return [head, renderShareSetup()];

  const sh = S.sharing;
  const out = [head];

  // One box for every kind of invite: a library or pack link, or a shared folder link
  const link = h("input", { type: "url", placeholder: "Paste the invite link a friend sent you", "aria-label": "Invite link", value: S.join?.link || "" });
  const addBtn = h("button", { class: "btn btn-gold", onclick: () => useInviteLink(link.value, addBtn) }, "Join");
  link.addEventListener("keydown", (e) => { if (e.key === "Enter") addBtn.click(); });
  const packBar = h("div", { class: "pack-bar" }, link, addBtn);
  makeDropTarget(packBar, ([f]) => lookAtPack({ file: f }), (f) => /\.zip$/i.test(f.name));
  out.push(h("div", { class: "section-title" }, "Libraries & exports", h("span", { class: "count" }, sh.packs.length)));
  out.push(packBar);
  if (S.join) out.push(renderJoin());
  else out.push(h("p", { class: "hint" }, "Got a link from a friend? Paste it here. A library link needs nothing else installed and stays up to date by itself. You can also drop a .zip they exported on this box."));
  for (const p of sh.packs) out.push(renderFriend(p));

  // Shared folder: automatic two-way sync for people running Google Drive for desktop
  out.push(h("div", { class: "section-title" }, "Shared folder", sh.enabled ? h("span", { class: "count" }, sh.people.length) : null));
  if (!sh.enabled) {
    out.push(h("div", { class: "share-card" },
      h("div", { class: "share-who" },
        h("div", {}, h("strong", {}, "Sync automatically"), " with friends who use Google Drive for desktop (or Dropbox, OneDrive, iCloud)."),
        h("div", { class: "hint" }, "Everyone's rules and sounds stay up to date both ways, with no exporting.")),
      h("button", { class: "btn btn-sm", onclick: () => { S.shareSetup = { name: sh.name, browse: null }; render(); } }, "Set up")));
    return out;
  }
  out.push(h("div", { class: "share-card" },
    h("div", { class: "share-who" },
      h("div", {}, "Sharing as ", h("strong", {}, sh.name)),
      h("div", { class: "hint", title: sh.folder }, "Folder: ", h("code", {}, sh.folder))),
    h("button", { class: "btn btn-sm btn-gold", onclick: openInvite }, icon("invite"), "Invite friends"),
    h("button", { class: "btn btn-sm", onclick: () => { S.shareSetup = { name: sh.name, browse: null }; render(); } }, "Change"),
    h("button", { class: "btn btn-sm btn-ghost btn-danger", onclick: turnOffSharing }, "Stop sharing")));
  if (S.invite) out.push(renderInvite());
  if (!sh.available) {
    out.push(h("p", { class: "insp-warn" }, "The shared folder isn't reachable right now (is Google Drive running?). Sounds play from this PC's own copies until it's back."));
  }
  if (!sh.people.length) {
    out.push(h("p", { class: "hint share-empty" }, "No friends here yet. Share this folder with them. Once they turn on sharing and pick the same folder, their rules and clips show up here."));
  }
  for (const f of sh.people) out.push(renderFriend(f));
  return out;
}

// A .zip of someone's whole setup, or a group's library: listed in the Friends tab, to copy rules from
async function importOldPack({ file, url }) {
  const body = new FormData();
  if (file) body.append("file", file);
  S.tab = "friends";
  await finishPackImport(api("/api/packs", { method: "POST", ...(file ? { body } : { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) }) }));
}

const isFolderLink = (url) => /\/folders\//.test(url);

async function useInviteLink(url, btn) {
  url = url.trim();
  if (!url) return;
  if (!isFolderLink(url)) {
    S.join = null;
    return lookAtPack({ url }, btn);
  }
  S.join = { link: url, name: S.join?.name ?? S.sharing.name, status: "checking" };
  render();
  await tryJoin();
}

// Joining a shared folder waits on things done outside the app (installing Drive, adding
// the folder to it), so keep checking until they're done.
async function tryJoin() {
  const j = S.join;
  if (!j) return;
  clearTimeout(j.timer);
  try {
    const res = await api("/api/sharing/join", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ link: j.link, name: j.name }) });
    if (S.join !== j) return;
    Object.assign(j, { status: res.status, openUrl: res.open_url, downloadUrl: res.download_url, error: null });
    if (res.status === "joined") {
      S.sharing = res;
      S.join = null;
      await refreshClips();
      toast(`You're in! Everyone's rules and clips are below.${res.copied ? ` Copied ${res.copied} of your sounds in.` : ""}`, "ok", 6000);
    } else if (S.tab === "friends") {
      j.timer = setTimeout(tryJoin, 4000);
    }
  } catch (e) {
    if (S.join !== j) return;
    Object.assign(j, { status: "error", error: e.message });
  }
  if (S.tab === "friends" && !document.activeElement?.closest?.(".join-card")) render();
}

function renderJoin() {
  const j = S.join;
  const name = h("input", { type: "text", maxlength: 24, value: j.name, "aria-label": "Your name", oninput: (e) => { j.name = e.target.value; } });
  const step = (n, done, active, ...body) => h("li", { class: `${done ? "done" : ""} ${active ? "active" : ""}` }, h("span", { class: "step-n" }, done ? "✓" : n), h("div", {}, ...body));
  const noDrive = j.status === "no_drive";
  const notAdded = j.status === "not_added";
  return h("div", { class: "share-card join-card" },
    h("div", { class: "share-who" },
      h("div", {}, h("strong", {}, "This is a shared folder link"), " for people who add sounds (admins). Just want to play the sounds? Ask for the ", h("em", {}, "library link"), " instead; it needs nothing installed."),
      j.status === "error" ? h("p", { class: "insp-warn" }, j.error) : null,
      h("ol", { class: "join-steps" },
        step(1, !noDrive && j.status !== "checking", noDrive, h("strong", {}, "Install Google Drive for desktop"), " and sign in with the Google account the folder was shared with. ",
          noDrive ? h("a", { class: "btn btn-sm", href: j.downloadUrl, target: "_blank", rel: "noopener" }, "Download Drive") : null),
        step(2, false, notAdded, h("strong", {}, "Add the folder to your Drive: "), "open it, click the folder name at the top → ", h("strong", {}, "Organize → Add shortcut → My Drive"), ". ",
          notAdded ? h("a", { class: "btn btn-sm", href: j.openUrl, target: "_blank", rel: "noopener" }, "Open the folder") : null),
        step(3, false, false, "Your name for friends: ", name)),
      h("div", { class: "hint" }, j.status === "checking" ? "Checking…" : "Waiting… this joins by itself as soon as the folder shows up on this computer.")),
    h("button", { class: "btn btn-sm btn-ghost", onclick: () => { clearTimeout(j.timer); S.join = null; render(); } }, "Cancel"));
}

async function openInvite() {
  S.invite = { loading: true };
  render();
  try {
    S.invite = await api("/api/sharing/invite");
  } catch (e) {
    S.invite = { error: e.message };
  }
  render();
}

function copyText(text, what) {
  navigator.clipboard.writeText(text).then(() => toast(`Copied ${what}.`, "ok"), () => toast("Couldn't copy; select the text and copy it yourself.", "err"));
}

function renderInvite() {
  const inv = S.invite;
  const close = h("button", { class: "btn btn-sm btn-ghost", onclick: () => { S.invite = null; render(); } }, "Close");
  if (inv.loading) return h("div", { class: "share-card invite" }, h("div", { class: "share-who" }, "Preparing invite links…"), close);
  if (inv.error) return h("div", { class: "share-card invite" }, h("p", { class: "insp-warn" }, inv.error), close);
  const linkRow = (url, what) => h("div", { class: "invite-link" }, h("code", {}, url), h("button", { class: "btn btn-sm", onclick: () => copyText(url, what) }, "Copy"));
  const message = (url) => `Join our Dota sounds in Soundbo: open the app → Friends → paste this link → Join.\n${url}`;
  const reader = inv.library_link
    ? [linkRow(inv.library_link, "the library link"),
      inv.library_public
        ? h("p", { class: "hint ok-note" }, "✓ Anyone with this link can join. Their copy updates by itself when you add sounds.")
        : h("p", { class: "insp-warn" }, "Only you can open it so far. Do this once: ",
          h("a", { href: inv.library_link, target: "_blank", rel: "noopener" }, "open it in Drive"), " → ", h("strong", {}, "Share → General access → Anyone with the link (Viewer)"), ". ",
          h("button", { class: "linkish", onclick: openInvite }, "Check again")),
      h("button", { class: "btn btn-sm", onclick: () => copyText(message(inv.library_link), "the invite message") }, "Copy invite message")]
    : [h("p", { class: "hint" }, "Google Drive is still uploading the library. ", h("button", { class: "linkish", onclick: openInvite }, "Check again"), " in a minute.")];
  return h("div", { class: "share-card invite" },
    h("div", { class: "share-who" },
      h("div", {}, h("strong", {}, "Friends who play the sounds"), h("span", { class: "hint" }, " · no install, read-only")),
      ...reader,
      h("div", { class: "invite-admin" }, h("strong", {}, "Admins who add sounds"), h("span", { class: "hint" }, " · need Google Drive for desktop")),
      inv.folder_link
        ? [h("p", { class: "hint" }, "Share the folder with them in Drive as ", h("strong", {}, "Editor"), ", then send them this link to paste into the app:"),
          linkRow(inv.folder_link, "the folder link"),
          h("a", { class: "btn btn-sm", href: inv.folder_link, target: "_blank", rel: "noopener" }, "Open the folder in Drive")]
        : h("p", { class: "hint" }, "Share the shared folder with them as Editor; they pick it under Set up.")),
    close);
}

async function finishPackImport(request) {
  try {
    const res = await request;
    S.sharing = res;
    await refreshClips();
    toast(`Added ${res.pack.name}. Copy the rules you like.${res.pack.library ? " It updates by itself." : ""}`, "ok", 6000);
  } catch (e) {
    toast(e.message, "err", 8000);
  }
  render();
}

async function packAction(p, action) {
  try {
    if (action === "remove") {
      if (!confirm(`Remove the pack "${p.name}"?\n\nIts sounds stay, so rules you copied from it keep working.`)) return;
      S.sharing = await api(`/api/packs/${p.id}`, { method: "DELETE" });
    } else {
      const res = await api(`/api/packs/${p.id}/refresh`, { method: "POST" });
      S.sharing = res;
      await refreshClips();
      toast(res.changed ? `Updated ${p.name}.` : `${p.name} is already up to date.`, "ok");
    }
  } catch (e) {
    toast(e.message, "err", 7000);
  }
  render();
}

// Whether each friend's rule list is expanded, so copying a rule (which re-renders) doesn't collapse it
const rulesOpen = new Map();

function renderFriend(f) {
  const isPack = f.kind === "pack";
  // One of their rules with a sound per trigger: several would play over each other
  const onePerTrigger = (rules) => rules.filter((r, i) => !hasSound(r) || !rules.slice(0, i).some((x) => hasSound(x) && sameMonitor(x.monitor, r.monitor)));
  const fresh = onePerTrigger(f.rules.filter((r) => !haveRule(r) && !clashingRules(r).length && !brokenRule(r)));
  // "Different" = same trigger and same sound files in your rules; volume and odds don't count
  const shown = S.onlyDiff ? f.rules.filter((r) => !haveRule(r)) : f.rules;
  const row = (r) => {
    const d = describeTrigger(r.monitor);
    const clash = !haveRule(r) && clashingRules(r).length > 0;
    const broken = brokenRule(r);
    const why = broken ? "Its sound is missing from the shared folder" : null;
    return h("div", { class: "rule-row friend-rule" },
      h("span", { class: `thumb ${d.square ? "square" : ""}`, style: d.img ? { backgroundImage: `url("${d.img}")` } : null }, d.glyph || ""),
      h("span", { class: "trig" }, h("div", { class: "t" }, d.title),
        h("div", { class: "s" }, clash ? `You already have: ${clashingRules(r).flatMap((m) => soundClips(m).map((c) => fileName(c.file))).join(", ")}` : d.sub, r.updated ? h("span", { class: "when", title: new Date(r.updated).toLocaleString() }, ` · ${ago(r.updated)}`) : null)),
      h("span", { class: "acts" }, r.actions.flatMap((a) => {
        const off = a.enabled === false ? "off" : "";
        if (a.type === "play_sound") return soundChips(a);
        return h("span", { class: `chip ${off}` }, h("span", { class: "swatch", style: { background: hex(a) } }), "light");
      })),
      haveRule(r) ? h("span", { class: "have" }, "✓ In yours")
        : clash ? h("span", { class: "copy-choice" },
          h("button", { class: "btn btn-sm", disabled: broken, title: why || "Use their sound instead of yours (your lights stay)", onclick: () => copyFriendRules(f, [r], { replace: true }) }, icon("swap"), "Replace mine"),
          h("button", { class: "btn btn-sm btn-ghost", disabled: broken, title: why || "Keep yours and add theirs as a variant; one is picked at random", onclick: () => copyFriendRules(f, [r], { merge: true }) }, icon("plus"), "Add as variant"))
        : h("button", { class: "btn btn-sm", disabled: broken, title: why, onclick: () => copyFriendRules(f, [r]) }, icon("copy"), "Copy"));
  };
  // For one hero, type or pack: copy what "Copy new" would, or also swap your sounds for theirs
  const copyGroup = (g) => {
    const some = g.rules.filter((r) => fresh.includes(r));
    const matched = f.rules.filter(haveRule); // a trigger where you already have one of theirs needs no swap
    const swaps = onePerTrigger(f.rules.filter((r) => g.rules.includes(r) && hasSound(r) && !brokenRule(r) && clashingRules(r).length
      && !matched.some((m) => sameMonitor(m.monitor, r.monitor))));
    const all = g.rules.filter((r) => some.includes(r) || swaps.includes(r));
    if (!all.length) return null;
    const copy = some.length ? h("button", { class: "btn btn-sm", title: `Copy ${plural(some.length, "rule")} you don't have yet from ${g.name}`,
      onclick: (e) => { e.preventDefault(); copyFriendRules(f, some); } }, icon("copy"), some.length === 1 ? "Copy 1" : `Copy all ${some.length}`) : null;
    const replace = swaps.length ? h("button", { class: "btn btn-sm btn-ghost",
      title: `Use ${f.name}'s sounds on ${plural(swaps.length, "trigger")} you already have${some.length ? `, and copy the ${some.length} you don't` : ""}. Your lights stay.`,
      onclick: (e) => { e.preventDefault(); copyFriendRules(f, all, { replaceAll: true }); } }, icon("swap"), all.length === 1 ? "Replace 1" : "Replace all") : null;
    return h("span", { class: "group-copy" }, copy, replace);
  };
  const diff = h("label", { class: "toggle", title: "Hide rules where you already have the same sound on the same trigger (volume is ignored)" },
    h("input", { type: "checkbox", checked: S.onlyDiff, onchange: (e) => { S.onlyDiff = e.target.checked; render(); } }),
    h("span", { class: "toggle-track" }), h("span", {}, "Only differences"));
  const source = isPack ? (f.source ? "from a link" : "from a file") : "";
  return h("section", { class: `friend ${isPack ? "pack" : ""}` },
    h("div", { class: "friend-head" },
      h("div", { class: "friend-avatar" }, isPack ? "📦" : f.name.slice(0, 1).toUpperCase()),
      h("div", { class: "friend-name" }, h("strong", {}, f.name),
        h("div", { class: "hint" }, [`${plural(f.rules.length, "rule")}`, `${plural(f.soundboard.length, "soundboard clip")}`, source, `updated ${ago(f.updated)}`].filter(Boolean).join(" · "))),
      diff,
      fresh.length ? h("button", { class: "btn btn-sm btn-gold", title: "Copy the rules for triggers you don't have yet", onclick: () => copyFriendRules(f, fresh) }, icon("copy"), `Copy new (${fresh.length})`) : null,
      isPack && f.source ? h("button", { class: "btn btn-sm btn-ghost", title: "Check the link for a newer version", onclick: () => packAction(f, "refresh") }, "↻") : null,
      isPack ? h("button", { class: "btn btn-sm btn-ghost btn-danger", title: "Remove this pack", onclick: () => packAction(f, "remove") }, "✕") : null),
    !f.rules.length ? h("p", { class: "hint" }, "No rules yet.")
      : !shown.length ? h("p", { class: "hint" }, "No differences: you have a sound for every trigger they do.")
      : h("details", { class: "friend-rules", open: rulesOpen.get(f.key) ?? shown.length <= 6, ontoggle: (e) => rulesOpen.set(f.key, e.target.open) },
        h("summary", {}, (isPack ? "Rules in this pack" : "Their rules") + (shown.length < f.rules.length ? ` (${shown.length} different)` : "")),
        h("div", { class: "list-picks" }, listPick("friendGroup", RULE_GROUPS, "Group"), listPick("friendSort", FRIEND_SORTS, "Sort")),
        ...ruleGroups(f.key, sortRules(shown, S.listPrefs.friendSort), S.listPrefs.friendGroup, S.listPrefs.friendSort, row, { extra: copyGroup, friend: isPack ? null : f.name })));
}

async function turnOffSharing() {
  if (!confirm("Stop sharing?\n\nShared sounds are copied back to this PC so your rules keep working. Your friends will no longer see your rules.")) return;
  try {
    const res = await api("/api/sharing", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ folder: null, name: S.sharing.name }) });
    S.sharing = res;
    await refreshClips();
    toast(`Sharing is off.${res.copied ? ` Copied ${res.copied} sounds back to this PC.` : ""}`, "ok");
  } catch (e) {
    toast(`Couldn't turn off sharing: ${e.message}`, "err");
  }
  render();
}

async function browseTo(path) {
  try {
    S.shareSetup.browse = await api(`/api/sharing/browse${path ? `?path=${encodeURIComponent(path)}` : ""}`);
  } catch (e) {
    toast(e.message, "err");
  }
  render();
}

function renderShareSetup() {
  const sh = S.sharing;
  S.shareSetup ??= { name: sh.name, browse: null };
  const st = S.shareSetup;
  if (!st.browse) {
    if (!st.loading) { st.loading = true; browseTo(null); }
    return h("p", { class: "hint" }, "Looking for Google Drive…");
  }
  const b = st.browse;

  const nameInput = h("input", { type: "text", maxlength: 24, value: st.name, "aria-label": "Your name", oninput: (e) => { st.name = e.target.value; } });
  const newFolder = h("input", { type: "text", value: st.newFolder ?? "Dota Sounds", "aria-label": "New folder name", oninput: (e) => { st.newFolder = e.target.value; } });

  const choose = async (folder, create = false) => {
    try {
      const res = await api("/api/sharing", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ folder, name: st.name, create }) });
      S.sharing = res;
      S.shareSetup = null;
      await refreshClips();
      toast(`Sharing is on.${res.copied ? ` Copied ${res.copied} of your sounds into the shared folder.` : ""}`, "ok", 6000);
    } catch (e) {
      toast(e.message, "err", 7000);
    }
    render();
  };

  const picker = b.path == null
    ? h("div", { class: "folder-list" }, b.suggestions.map((s) =>
      h("button", { class: "folder", onclick: () => browseTo(s.path) }, h("span", { class: "folder-ico" }, "☁"), h("span", {}, s.label), h("code", {}, s.path))))
    : h("div", {},
      h("div", { class: "folder-path" },
        h("button", { class: "btn btn-sm btn-ghost", onclick: () => browseTo(null) }, "☁ Places"),
        b.parent ? h("button", { class: "btn btn-sm btn-ghost", onclick: () => browseTo(b.parent) }, "↑ Up") : null,
        h("code", {}, b.path)),
      h("div", { class: "folder-list" },
        b.dirs.length ? b.dirs.map((d) => h("button", { class: `folder ${d.shared ? "shared" : ""}`, onclick: () => browseTo(d.path) },
          h("span", { class: "folder-ico" }, "▸"), h("span", {}, d.name), d.shared ? h("span", { class: "chip" }, "has friends' files") : null))
          : h("p", { class: "hint" }, "No folders inside.")),
      h("div", { class: "folder-actions" },
        h("button", { class: `btn ${b.shared ? "btn-gold" : ""}`, onclick: () => choose(b.path) }, b.shared ? "Join this shared folder" : "Use this folder"),
        h("span", { class: "hint" }, "or make a new one here:"), newFolder,
        h("button", { class: "btn", onclick: () => choose(`${b.path.replace(/[\\/]+$/, "")}${b.path.includes("\\") ? "\\" : "/"}${(st.newFolder ?? "Dota Sounds").trim()}`, true) }, "Create & use")));

  return h("div", { class: "share-setup" },
    h("p", {}, "Share sounds, soundboard clips and rules with friends through a folder you all sync, like Google Drive. Everyone keeps their own rules; you can copy theirs. Lights and webhooks stay private."),
    h("ol", { class: "share-steps" },
      h("li", {}, "Everyone installs ", h("strong", {}, "Google Drive for desktop"), "."),
      h("li", {}, "One person makes a folder (e.g. ", h("em", {}, "Dota Sounds"), ") and shares it with the others as ", h("strong", {}, "Editor"), "."),
      h("li", {}, "Friends open it under ", h("em", {}, "Shared with me"), " → right-click → ", h("strong", {}, "Organize → Add shortcut"), " → My Drive, so it syncs to their computer."),
      h("li", {}, "In Drive for desktop settings, choose ", h("strong", {}, "Mirror files"), ", or right-click the folder → ", h("strong", {}, "Available offline"), ", so sounds play instantly in-game."),
      h("li", {}, "Then everyone picks that folder below.")),
    h("label", { class: "field" }, h("span", { class: "lbl" }, "Your name"), nameInput),
    sh.enabled ? h("button", { class: "btn", title: "Keep the current shared folder and just change your name", onclick: () => choose(sh.folder) }, "Save name") : null,
    h("div", { class: "section-title" }, "Shared folder"),
    picker,
    h("button", { class: "btn btn-ghost", onclick: () => { S.shareSetup = null; render(); } }, "Cancel"));
}

function renderFriendClips() {
  const people = [...(S.sharing?.people || []), ...(S.sharing?.packs || [])].filter((f) => f.soundboard.length);
  return people.flatMap((f) => [
    h("div", { class: "section-title" }, `${f.name}'s sounds`, h("span", { class: "count" }, f.soundboard.length)),
    h("div", { class: "sb-grid friend-clips" }, f.soundboard.map((c) => {
      const el = h("div", {
        class: `sb-tile ${hasMedia(c.file) ? "" : "unsynced"}`, role: "button", tabindex: "0",
        title: hasMedia(c.file) ? `Play ${c.name} on this PC` : `${fileName(c.file)} hasn't synced to this PC yet`,
        onclick: () => playFriendClip(c, el),
        onkeydown: (e) => { if (e.target === el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); playFriendClip(c, el); } },
      },
      h("span", { class: "sb-emoji" }, c.emoji || "🔊"),
      h("span", { class: "sb-name" }, c.name),
      hasMedia(c.file) ? h("span", { class: "sb-tools" }, playButton(c.file, () => c.volume)) : null);
      return el;
    })),
  ]);
}

async function playFriendClip(c, tile) {
  if (!hasMedia(c.file) || !claimPlay(c.file, c.duration)) return;
  try {
    await api("/api/play", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ file: c.file, volume: c.volume }) });
  } catch (e) {
    playingUntil.delete(c.file);
    toast(`Couldn't play ${c.name}: ${e.message}`, "err");
    return;
  }
  tile.classList.remove("playing");
  void tile.offsetWidth;
  tile.style.setProperty("--dur", `${c.duration}s`);
  tile.classList.add("playing");
  clearTimeout(tile._done);
  tile._done = setTimeout(() => tile.classList.remove("playing"), c.duration * 1000);
}

// ---- Inspector ----

// ---- Stats tab ----

const STAT_KINDS = [
  { kind: "ability", title: "Spells", total: "Spell casts", units: ["cast", "casts"], empty: "No spells cast yet." },
  { kind: "item", title: "Items", total: "Item uses", units: ["use", "uses"], empty: "No items used yet." },
  { kind: "clip", title: "Sounds", total: "Sounds played", units: ["play", "plays"], empty: "No sounds played yet." },
];
const unitWord = (n, [one, many]) => (n === 1 ? one : many);
const STAT_TOP = 10; // rows a list shows until "Show all"

async function loadStats() {
  try {
    S.stats = (await api("/api/stats")).matches;
    for (const m of S.stats) if (m.opendota) S.openDota.set(m.matchid, m.opendota);
  } catch {
    S.stats = S.stats || [];
    toast("Couldn't load the stats.", "err");
  }
  if (S.tab === "stats") render();
  lookUpOlderMatches();
}

// Matches nobody opened yet have no result from OpenDota, so the list can't say won or lost: get the newest ones
async function lookUpOlderMatches() {
  const missing = S.stats.slice(0, 20).filter((m) => !S.openDota.has(m.matchid));
  for (const m of missing) if (!S.openDota.has(m.matchid)) await loadOpenDota(m.matchid);
  if (missing.length && S.tab === "stats" && !S.statsMatch) render();
}

const npcHero = (npc) => {
  const key = (npc || "").replace(/^npc_dota_hero_/, "");
  return { key, name: S.catalog.heroes.find((x) => x.key === key)?.name || key.replace(/_/g, " ") || "Unknown hero" };
};

// When the match ended, from Unix seconds (the game's clock)
const statDate = (seconds) => new Date(seconds * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

// The match on OpenDota, in a new tab. Clicking it doesn't also pick the match in the list.
const openDotaLink = (matchid) => h("a", {
  class: "stat-od", href: `https://www.opendota.com/matches/${encodeURIComponent(matchid)}`,
  target: "_blank", rel: "noopener noreferrer", title: "Open this match on OpenDota",
  onclick: (e) => e.stopPropagation(),
}, "OpenDota ↗");

// Display name, picture and subtitle for one counted thing
function statLabel(kind, key) {
  if (kind === "ability") {
    const ab = lookup.abilities.get(key);
    return { name: ab?.name || key, sub: ab?.hero.name, img: abilityImg(key), square: true };
  }
  if (kind === "item") {
    const item = lookup.items.get(key);
    return { name: item?.name || key, img: itemImg(item?.img || key.replace(/^item_/, "")) };
  }
  return { name: fileName(key), glyph: "♪" };
}

// Counts of one kind over the given matches, and in how many matches each was used
function statTotals(matches, kind) {
  const totals = new Map();
  for (const m of matches) {
    for (const [key, n] of Object.entries(m[kind] || {})) {
      const t = totals.get(key) || { n: 0, matches: 0 };
      t.n += n;
      t.matches += 1;
      totals.set(key, t);
    }
  }
  return [...totals].sort((a, b) => b[1].n - a[1].n || a[0].localeCompare(b[0]));
}

const sumCounts = (counts) => Object.values(counts || {}).reduce((a, b) => a + b, 0);

function statTile(label, value) {
  return h("div", { class: "stat-tile" }, h("div", { class: "stat-tile-label" }, label), h("div", { class: "stat-tile-value" }, value.toLocaleString()));
}

// Ranked bars, largest first: one hue, the name and count on every row
function statBars({ kind, title, units, empty }, rows, perMatch) {
  const open = S.statsOpen.has(kind);
  const shown = open ? rows : rows.slice(0, STAT_TOP);
  const max = rows[0]?.[1].n || 1;
  return h("section", { class: "stat-panel" },
    h("div", { class: "stat-panel-head" }, h("h2", {}, title), h("span", { class: "count" }, rows.length)),
    !rows.length ? h("p", { class: "hint" }, empty) : null,
    h("div", { class: "stat-rows" }, shown.map(([key, t]) => {
      const l = statLabel(kind, key);
      const tip = `${t.n} ${unitWord(t.n, units)}${perMatch ? "" : ` in ${t.matches} ${unitWord(t.matches, ["match", "matches"])}`}`;
      return h("div", { class: "stat-row", "data-tip-title": l.name, "data-tip": tip },
        kind === "clip" && hasMedia(key)
          ? h("span", { class: "stat-ico glyph" }, playButton(key, () => 100))
          : l.img
            // Some sub-abilities have no picture on Valve's CDN: show a placeholder instead of a blank
            ? h("img", { class: `stat-ico ${l.square ? "square" : ""}`, src: l.img, alt: "", loading: "lazy",
              onerror: (e) => e.target.replaceWith(h("span", { class: "stat-ico glyph" }, "✦")) })
            : h("span", { class: "stat-ico glyph" }, l.glyph),
        h("span", { class: "stat-name" }, h("span", { class: "t" }, l.name), l.sub ? h("span", { class: "s" }, l.sub) : null),
        h("span", { class: "stat-bar", "aria-hidden": "true" }, h("span", { class: "stat-fill", style: { width: `${(t.n / max) * 100}%` } })),
        h("span", { class: "stat-n" }, t.n.toLocaleString()));
    })),
    rows.length > STAT_TOP ? h("button", { class: "btn btn-sm stat-more", onclick: () => {
      if (open) S.statsOpen.delete(kind); else S.statsOpen.add(kind);
      render();
    } }, open ? "Show top 10" : `Show all ${rows.length}`) : null);
}

function statMatchRow(m) {
  const hero = npcHero(m.hero), r = matchResult(m);
  const won = r?.player.team_name && r.map.win_team ? r.map.win_team === r.player.team_name : null;
  const pick = () => { S.statsMatch = m.matchid; S.statsOpen.clear(); render(); };
  // A div, not a button: it holds the OpenDota link
  return h("div", {
    class: `stat-match ${S.statsMatch === m.matchid ? "selected" : ""}`, role: "button", tabindex: "0", onclick: pick,
    onkeydown: (e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); pick(); } },
  },
    h("span", { class: "stat-match-img", style: m.hero ? { backgroundImage: `url("${heroImg(hero.key)}")` } : null }),
    h("span", { class: "stat-name" }, h("span", { class: "t" }, hero.name,
        won !== null ? h("span", { class: won ? "live-above" : "live-below" }, won ? "Won" : "Lost") : null,
        r?.player.kills != null ? h("span", { class: "kda" }, `${r.player.kills} / ${r.player.deaths} / ${r.player.assists}`) : null),
      h("span", { class: "s" }, `${statDate(m.ended_at)} · match ${m.matchid} · `, openDotaLink(m.matchid))),
    h("span", { class: "stat-match-sums" }, STAT_KINDS.map((k) => {
      const n = sumCounts(m[k.kind]);
      return h("span", {}, h("strong", {}, n.toLocaleString()), ` ${unitWord(n, k.units)}`);
    })));
}

// Everyone's hero, name and result, from OpenDota (the server saves it once found)
async function loadOpenDota(matchid) {
  S.openDota.set(matchid, "loading");
  const match = await api(`/api/stats/${encodeURIComponent(matchid)}/players`).catch(() => null); // shown as missing, with a retry
  S.openDota.set(matchid, match?.players ? match : null);
  if (S.tab === "stats" && S.statsMatch === matchid) render();
}
const openDotaMatch = (matchid) => {
  const match = S.openDota.get(matchid);
  return match === "loading" ? null : match;
};

const CHAT_CHANNELS = { 11: "All", 12: "Team" };

// The match's chat, in order: game clock, who (hero), channel, message
// { hero, name } from a player as /api/stats/<id>/players lists them
const opendotaPlayer = (p) => ({ hero: p && S.catalog.heroes.find((x) => x.id === p.hero_id), name: p?.name });

// The player's hero and Steam name, with the hero and side on hover. Until they're known, their colour in Dota.
function chatWho(pid, { hero, name }) {
  const team = pid < 5 ? "radiant" : "dire";
  const [colour, hex] = PLAYER_COLOURS[pid] || [`Player ${pid}`, null];
  return h("span", { class: `stat-chat-who ${team}`, title: `${hero?.name || colour} (${team === "radiant" ? "Radiant" : "Dire"})${hero ? "" : ". Dota doesn't share names and heroes during a match."}` },
    hero ? h("img", { class: "stat-ico", src: heroImg(hero.key), alt: "", loading: "lazy" })
      : h("span", { class: "stat-ico glyph", style: hex ? { color: hex } : {} }, "●"),
    h("span", { class: "t" }, name || hero?.name || colour));
}

function statChat(match) {
  const players = openDotaMatch(match.matchid)?.players;
  return h("section", { class: "stat-panel stat-chat" },
    h("div", { class: "stat-panel-head" }, h("h2", {}, "Chat"), h("span", { class: "count" }, match.chat.length)),
    !match.chat.length ? h("p", { class: "hint" }, "Nobody said anything.") : null,
    h("div", { class: "stat-chat-rows" }, match.chat.map((c) => {
      return h("div", { class: "stat-chat-row" },
        h("span", { class: "stat-chat-time" }, c.clock_time === null ? "–" : clock(c.clock_time)),
        chatWho(c.player_id, opendotaPlayer(players?.[c.player_id])),
        h("span", { class: "stat-chat-channel" }, CHAT_CHANNELS[c.channel] || `Channel ${c.channel}`),
        chatText(c));
    })));
}

// How a finished match ended, shaped like the Live tab's match so its panels can show it. From what Soundbo saw
// (`details`), filled in by OpenDota; matches from before Soundbo kept the result have only OpenDota's.
function matchResult(match) {
  const od = openDotaMatch(match.matchid), details = match.details;
  if (!details && od?.duration == null) return null;
  const me = details?.me ?? Object.keys(od.players).map(Number).find((pid) => opendotaPlayer(od.players[pid]).hero?.key === npcHero(match.hero).key);
  const mine = od?.players[me];
  return {
    me, mine,
    map: details?.map || { matchid: match.matchid, game_state: "DOTA_GAMERULES_STATE_POST_GAME", clock_time: od.duration,
      radiant_score: od.radiant_score, dire_score: od.dire_score, win_team: od.radiant_win ? "radiant" : "dire" },
    player: { ...mine, ...details?.player, team_name: me === undefined ? undefined : me < 5 ? "radiant" : "dire" },
    hero: { name: match.hero, level: mine?.level, ...details?.hero },
    items: details?.items || [], history: details?.history || [],
  };
}

const SCORE_COLUMNS = [["K / D / A", (p) => `${p.kills} / ${p.deaths} / ${p.assists}`], ["LH / DN", (p) => `${p.last_hits} / ${p.denies}`],
  ["GPM", (p) => p.gpm], ["XPM", (p) => p.xpm], ["Net worth", (p) => p.net_worth], ["Towers", (p) => p.tower_damage], ["Healing", (p) => p.hero_healing]];
const hasDamage = (od) => !!od && Object.values(od.players).some((p) => p.hero_damage != null);

// Everyone's result, both teams by damage to heroes
function scoreboard(od, me) {
  const players = Object.entries(od.players).map(([pid, p]) => ({ ...p, pid: +pid }));
  const most = Math.max(...players.map((p) => p.hero_damage || 0), 1);
  const number = (n) => (n == null ? "–" : n.toLocaleString());
  const team = (key, name) => h("tbody", { class: key },
    h("tr", {}, h("th", { colspan: SCORE_COLUMNS.length + 2, scope: "rowgroup" }, name, (od.radiant_win ? "radiant" : "dire") === key ? h("span", { class: "won" }, "won") : null)),
    players.filter((p) => (p.pid < 5) === (key === "radiant")).sort((a, b) => b.hero_damage - a.hero_damage).map((p) => h("tr", { class: p.pid === me ? "you" : "" },
      h("td", {}, chatWho(p.pid, opendotaPlayer(p))),
      h("td", { class: "dmg" }, h("span", { class: "stat-bar", "aria-hidden": "true" }, h("span", { class: "stat-fill", style: { width: `${((p.hero_damage || 0) / most) * 100}%` } })), h("strong", {}, number(p.hero_damage))),
      SCORE_COLUMNS.map(([, value]) => h("td", {}, number(value(p)))))));
  return h("section", { class: "stat-panel scoreboard" },
    h("div", { class: "stat-panel-head" }, h("h2", {}, "Damage and results")),
    h("div", { class: "scoreboard-scroll", tabindex: "0", role: "region", "aria-label": "Everyone's results" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Player", "Hero damage", ...SCORE_COLUMNS.map(([name]) => name)].map((name) => h("th", { scope: "col" }, name)))),
      team("radiant", "Radiant"), team("dire", "Dire"))));
}

// "more than 94% of Invokers": against recent matches on the same hero, by OpenDota
const rankNote = (p, stat, hero) => p.ranks?.[stat] != null && p[stat] > 0 ? `more than ${p.ranks[stat]}% of ${npcHero(hero).name} players` : null;

function statMatch(match) {
  if (!S.openDota.has(match.matchid)) loadOpenDota(match.matchid);
  const state = S.openDota.get(match.matchid), od = openDotaMatch(match.matchid), r = matchResult(match);
  const missing = state === "loading" ? h("p", { class: "hint" }, "Getting everyone's results from OpenDota…")
    : !od ? h("p", { class: "hint" }, "OpenDota doesn't have this match yet, so there's no damage and players show by colour. It usually takes a few minutes. ",
      h("button", { class: "btn btn-sm", onclick: () => { loadOpenDota(match.matchid); render(); } }, "Try again")) : null;
  const uses = STAT_KINDS.map((k) => statTile(k.total, sumCounts(match[k.kind])));
  const bars = STAT_KINDS.map((k) => statBars(k, statTotals([match], k.kind), true));
  if (!r) return [missing, h("div", { class: "stat-tiles" }, uses), h("div", { class: "stat-panels" }, bars), statChat(match)];
  const p = r.player, gold = goldSources(p);
  const amount = (label, stat) => p[stat] ? liveTile(label, p[stat].toLocaleString(), rankNote(p, stat, match.hero)) : null;
  return h("div", { class: "stat-result" },
    liveScore(r.map, p),
    missing,
    h("div", { class: "stat-tiles" },
      p.kills != null ? [statTile("K / D / A", `${p.kills} / ${p.deaths} / ${p.assists}`), statTile("Kill participation", `${killShare(p, r.map)}%`)] : null,
      amount("Hero damage", "hero_damage"), amount("Tower damage", "tower_damage"), amount("Healing", "hero_healing"),
      p.net_worth ? statTile("Net worth", p.net_worth) : null, uses),
    p.gpm != null ? farmPanel(r.hero, p, expectedStats(r.hero, r.map.clock_time), null) : null,
    hasDamage(od) ? scoreboard(od, r.me) : null,
    r.history.length > 1 ? liveChart(r.history) : null,
    h("div", { class: "stat-panels" },
      gold.length ? liveBars("Where your gold came from", gold) : null,
      Object.keys(p.kill_list || {}).length ? liveKills(r) : null,
      r.items.length ? liveItems(r.items.map((i) => ({ ...i, cooldown: 0 })), "Final items") : null,
      bars),
    statChat(match));
}

function renderStats() {
  const head = h("div", { class: "board-head" }, h("h1", {}, "Stats"));
  if (S.stats === null) {
    loadStats();
    return [head, h("p", { class: "hint" }, "Loading…")];
  }
  if (!S.stats.length) {
    return [head, h("p", { class: "hint" }, "No matches yet. Play a match and every spell you cast, item you use and sound that plays is counted here once it ends. Demo mode and hero practice aren't counted.")];
  }
  const match = S.stats.find((m) => m.matchid === S.statsMatch);
  if (!match) S.statsMatch = "";
  head.append(h("select", { "aria-label": "Show stats for", onchange: (e) => { S.statsMatch = e.target.value; S.statsOpen.clear(); render(); } },
    h("option", { value: "", selected: !match }, `All matches (${S.stats.length})`),
    S.stats.map((m) => h("option", { value: m.matchid, selected: m === match }, `${npcHero(m.hero).name} · ${statDate(m.ended_at)}`))));
  if (match) head.append(h("button", { class: "btn btn-sm", onclick: () => { S.statsMatch = ""; S.statsOpen.clear(); render(); } }, "All matches"));
  return [
    head,
    match ? h("p", { class: "hint" }, `${npcHero(match.hero).name} · ${statDate(match.ended_at)} · match ${match.matchid} · `, openDotaLink(match.matchid)) : h("p", { class: "hint" }, "Every spell cast, item used and sound played, over all your finished matches. Pick a match below to see how it went."),
    match ? statMatch(match) : [
      h("div", { class: "stat-tiles" }, statTile("Matches", S.stats.length),
        STAT_KINDS.map((k) => statTile(k.total, S.stats.reduce((a, m) => a + sumCounts(m[k.kind]), 0)))),
      h("div", { class: "stat-panels" }, STAT_KINDS.map((k) => statBars(k, statTotals(S.stats, k.kind), false)))],
    h("div", { class: "section-title" }, "Matches", h("span", { class: "count" }, S.stats.length)),
    h("div", { class: "stat-matches" }, S.stats.map(statMatchRow)),
  ].flat();
}

// ---- Live tab ----
// The match going on now, asked for every second while the tab is open. Each part is rebuilt only when
// its own data changes, so hovering, selecting text and scrolling the chat aren't disturbed.

const LIVE_EVERY = 1000; // ms
const live = { data: null, error: null, timer: null, parts: new Map(), shown: null, benchmarks: null }; // shown: the last match id this tab was opened for

// Dota's player colours by player id: how players know each other before names and heroes
const PLAYER_COLOURS = [["Blue", "#3375ff"], ["Teal", "#66ffbf"], ["Purple", "#bf00bf"], ["Yellow", "#f3f00b"], ["Orange", "#ff6b00"],
  ["Pink", "#fe86c2"], ["Olive", "#a1b447"], ["Light blue", "#65d9f7"], ["Dark green", "#008321"], ["Brown", "#a46900"]];
const LANGUAGES = { ru: "Russian", es: "Spanish", tl: "Tagalog", zh: "Chinese" };
const languageName = (code) => LANGUAGES[code] || code;

// The editor opens on this tab during a match, and switches to it when you come back to the page after one
// started. Once per match, so it never pulls you away again. Demo mode (match 0) doesn't count: there you're
// trying out rules.
function isNewMatch(d) {
  const map = d?.match?.map;
  if (!map || !d.in_match || d.age > 30 || map.matchid === "0" || map.game_state?.endsWith("POST_GAME")) return false;
  const isNew = live.shown !== map.matchid;
  live.shown = map.matchid;
  return isNew;
}

async function showNewMatch() {
  if (!S.config || S.tab === "live") return;
  const tab = S.tab;
  const d = await api("/api/live").catch(() => null);
  const busy = S.tab !== tab || S.selection || isDirty() || $(".modal-backdrop");
  if (busy || !isNewMatch(d)) return;
  live.data = d;
  S.tab = "live";
  render();
  pollLive();
}

async function pollLive() {
  clearTimeout(live.timer);
  if (S.tab !== "live") return;
  if (!document.hidden) {
    try {
      live.data = await api("/api/live");
      live.error = null;
    } catch (e) {
      // 404: the app was started before this tab existed
      live.error = e.body ? "Restart Soundbo to see live matches here." : "Soundbo isn't answering. Is it still running?";
    }
    if (S.tab !== "live") return;
    isNewMatch(live.data); // seen, so leaving this tab is final
    lookUpLivePlayers();
    const page = $("#board .live");
    if (page) updateLive(page);
  }
  clearTimeout(live.timer);
  live.timer = setTimeout(pollLive, LIVE_EVERY);
}

const livePhase = (m) => m.map.game_state?.replace("DOTA_GAMERULES_STATE_", "");
const liveFinished = (m) => livePhase(m) === "POST_GAME" && m.map.matchid !== "0"; // and so saved in Stats

// Dota only tells us who you are. OpenDota knows everyone a minute or two after the match, so ask until it does.
const LIVE_LOOKUP_EVERY = 20_000, LIVE_LOOKUPS = 45; // 15 minutes
const lookups = { match: null, tries: 0, at: 0 };

async function lookUpLivePlayers() {
  const m = live.data?.match;
  if (!m || !liveFinished(m)) return;
  const id = m.map.matchid;
  if (lookups.match !== id) Object.assign(lookups, { match: id, tries: 0, at: 0 });
  if (openDotaMatch(id) || lookups.tries >= LIVE_LOOKUPS || Date.now() - lookups.at < LIVE_LOOKUP_EVERY) return;
  lookups.tries += 1;
  lookups.at = Date.now();
  const match = await api(`/api/stats/${id}/players`).catch(() => null);
  if (match?.players) S.openDota.set(id, match); // the next update shows them
}

function livePlayer(m, pid) {
  const players = openDotaMatch(m.map.matchid)?.players;
  if (players?.[pid]) return opendotaPlayer(players[pid]);
  if (pid !== m.me) return {};
  return { hero: m.hero.name && npcHero(m.hero.name), name: m.player.name };
}

function showLiveInStats(matchid) {
  S.statsMatch = matchid;
  S.statsOpen.clear();
  S.stats = null; // load again: this match was saved just now
  S.tab = "stats";
  render();
}

function renderLive() {
  if (!live.timer) live.timer = setTimeout(pollLive, 0);
  live.parts.clear();
  const page = h("div", { class: "live" });
  updateLive(page);
  return [page];
}

// Put the parts in order, replacing only those whose data changed
function updateLive(page) {
  const parts = liveParts();
  const names = new Set(parts.map((p) => p.name));
  for (const [name, part] of live.parts) if (!names.has(name)) { part.el.remove(); live.parts.delete(name); }
  const filled = new Map(); // column -> the last part placed in it
  for (const { name, data, build, into, after } of parts) {
    const key = JSON.stringify(data);
    const old = live.parts.get(name);
    if (old?.key === key) { filled.set(into, old.el); continue; }
    const el = build();
    if (old) old.el.replaceWith(el);
    else {
      let column = into ? $(`:scope > .${into}`, page) : page;
      if (!column) { column = h("div", { class: into }); page.append(column); }
      // A part can turn up later than the ones below it (the chart needs a minute)
      if (filled.has(into)) filled.get(into).after(el); else column.prepend(el);
    }
    filled.set(into, el);
    live.parts.set(name, { key, el });
    after?.(el, old?.el);
  }
  for (const column of page.querySelectorAll(":scope > .live-main:empty, :scope > .live-side:empty")) column.remove();
}

function liveParts() {
  const d = live.data, m = d?.match;
  const status = liveStatus(d);
  const done = m && liveFinished(m);
  const parts = [{ name: "head", data: [status, done && m.map.matchid], build: () => h("div", { class: "board-head" }, h("h1", {}, "Live"),
    h("span", { class: `live-status ${status.tone}` }, status.text),
    done ? h("button", { class: "btn btn-gold", onclick: () => showLiveInStats(m.map.matchid) }, "See match stats") : null) }];
  if (live.error && !m) return parts;
  if (!m) return [...parts, { name: "empty", data: 0, build: () => h("p", { class: "hint" }, d
    ? "No match yet. Start one, or a demo, and your hero, gold and XP, chat and translations show up here by themselves."
    : "Loading…") }];

  const names = S.catalog.heroes.length; // rebuild once the hero and item names arrive
  const { map, player, hero } = m;
  const od = openDotaMatch(map.matchid); // once the match is over
  const expected = expectedStats(hero, map.clock_time), recent = recentRates(m);
  const gameClock = map.clock_time - map.game_time; // add to a game time to get the clock
  parts.push({ name: "score", data: [map.matchid, map.game_state, map.clock_time, map.daytime, map.nightstalker_night, map.radiant_score, map.dire_score, map.win_team, player.team_name], build: () => liveScore(map, player) });
  const main = (part) => parts.push({ ...part, into: "live-main" });
  if (hero.name && hero.level) main({ name: "hero", data: [hero, names, player.gold >= hero.buyback_cost, hero.buyback_cooldown > map.game_time && map.game_time], build: () => liveHero(hero, player, map, gameClock) });
  if ("kills" in player) main({ name: "tiles", data: [player, map.radiant_score, map.dire_score, m.ability, m.item, m.clip], build: () => liveTiles(player, map, m) });
  if ("gpm" in player) main({ name: "farm", data: [player.last_hits, player.denies, player.gpm, player.xpm, expected, recent, names], build: () => farmPanel(hero, player, expected, recent) });
  if (hasDamage(od)) main({ name: "scoreboard", data: [map.matchid, names], build: () => scoreboard(od, m.me) });
  else if (done && !od) main({ name: "scoreboard", data: 0, build: () => h("p", { class: "hint live-wait" }, "Everyone's damage shows up here once OpenDota has the match, usually a few minutes after it ends.") });
  if (m.sounds?.length) main({ name: "sounds", data: [m.sounds, names, m.sounds.map((s) => liveRule(s[2])?.monitor)], build: () => liveSounds(m.sounds) });
  if (m.history.length > 1) main({ name: "chart", data: m.history, build: () => liveChart(m.history) });
  if (m.items.length) main({ name: "items", data: [m.items, names], build: () => liveItems(m.items) });
  const gold = goldSources(player);
  if (gold.length) main({ name: "gold", data: gold, build: () => liveBars("Where your gold came from", gold) });
  if (Object.keys(player.kill_list || {}).length) main({ name: "kills", data: [player.kill_list, !!od, names], build: () => liveKills(m) });
  for (let k of STAT_KINDS) {
    const counts = statTotals([m], k.kind);
    if (k.kind === "clip") k = { ...k, title: "Sounds by plays" };
    if (counts.length) main({ name: k.kind, data: [counts, S.statsOpen.has(k.kind), names], build: () => statBars(k, counts, true) });
  }
  parts.push({ name: "chat", into: "live-side", data: [m.chat, m.me, d.downloading, hero.name, player.name, !!od, names], build: () => liveChat(m, d.downloading),
    after: (el, old) => {
      // Follow new messages, unless you scrolled up to read
      const list = $(".live-chat-rows", el), was = old && $(".live-chat-rows", old);
      if (!list) return;
      const follow = !was || was.scrollHeight - was.scrollTop - was.clientHeight < 40;
      requestAnimationFrame(() => { list.scrollTop = follow ? list.scrollHeight : was.liveScroll ?? 0; });
      list.addEventListener("scroll", () => { list.liveScroll = list.scrollTop; });
    } });
  return parts;
}

function liveStatus(d) {
  if (live.error) return { text: live.error, tone: "warn" };
  const m = d?.match;
  if (!m) return { text: !d ? "" : d.age === null ? "Dota hasn't sent anything yet" : "In the menu", tone: "" };
  const phase = livePhase(m);
  if (phase === "POST_GAME") return { text: "Match over", tone: "" };
  if (!d.in_match) return { text: "Last match", tone: "" };
  if (d.age > 10) return { text: "Nothing from the game for a while", tone: "warn" };
  if (m.map.paused) return { text: "Paused", tone: "warn" };
  if (phase === "GAME_IN_PROGRESS") return { text: "Live", tone: "on" };
  return { text: phase === "PRE_GAME" ? "Before the horn" : phase === "HERO_SELECTION" ? "Picking heroes" : "Getting ready", tone: "on" };
}

function liveScore(map, player) {
  const phase = map.game_state?.replace("DOTA_GAMERULES_STATE_", "");
  const timed = ["GAME_IN_PROGRESS", "PRE_GAME", "POST_GAME"].includes(phase);
  const night = !map.daytime || map.nightstalker_night;
  const side = (team, name, score) => h("div", { class: `live-team ${team}` },
    h("span", { class: "live-team-name" }, name, player.team_name === team ? h("span", { class: "live-you" }, "you") : null),
    h("strong", {}, score ?? 0));
  const won = { radiant: "Radiant won", dire: "Dire won" }[map.win_team];
  return h("section", { class: "stat-panel live-score" },
    side("radiant", "Radiant", map.radiant_score),
    h("div", { class: "live-clock" }, h("strong", {}, timed ? clock(map.clock_time) : "–:––"),
      h("span", {}, won || (timed ? (night ? "☾ Night" : "☀ Day") : ""))),
    side("dire", "Dire", map.dire_score));
}

function liveBar(label, value, max, cls) {
  return h("div", { class: "live-bar", role: "img", "aria-label": `${label} ${value} of ${max}` },
    h("span", { class: `live-bar-fill ${cls}`, style: { width: `${max ? Math.min(100, (value / max) * 100) : 0}%` } }),
    h("span", { class: "live-bar-text" }, `${value} / ${max}`));
}

function liveHero(hero, player, map, gameClock) {
  const who = npcHero(hero.name);
  // buyback_cooldown is the game time it's ready again, not seconds left
  const wait = (hero.buyback_cooldown || 0) - map.game_time;
  const short = hero.buyback_cost - player.gold;
  const buyback = wait > 0 ? `Buyback at ${clock(hero.buyback_cooldown + gameClock)}`
    : short > 0 ? `Buyback: ${short.toLocaleString()} gold short` : `Buyback ready (${hero.buyback_cost?.toLocaleString()})`;
  const upgrades = [hero.aghanims_scepter && "Scepter", hero.aghanims_shard && "Shard"].filter(Boolean);
  return h("section", { class: `stat-panel live-hero ${hero.alive === false ? "dead" : ""}` },
    h("img", { class: "live-portrait", src: heroImg(who.key), alt: "" }),
    h("div", { class: "live-hero-text" },
      h("div", { class: "live-hero-name" }, h("strong", {}, who.name), h("span", {}, `Level ${hero.level}`), upgrades.length ? h("span", {}, upgrades.join(" · ")) : null),
      hero.alive === false ? h("div", { class: "live-dead" }, hero.respawn_seconds ? `Dead, back in ${hero.respawn_seconds} s` : "Dead")
        : [liveBar("Health", hero.health, hero.max_health, "hp"), liveBar("Mana", hero.mana, hero.max_mana, "mp")]),
    hero.buyback_cost != null ? h("div", { class: `live-buyback ${wait <= 0 && short <= 0 ? "ready" : ""}` }, buyback) : null);
}

// What to expect from a hero at this minute (benchmarks.json, made by tools/build_benchmarks.py): cores and
// supports have their own standard. Starts as the hero's usual role; your choice is kept in this browser.
const EXPECT_FROM = 120; // seconds: before that the numbers say nothing
const rolePicks = (() => { try { return JSON.parse(localStorage.getItem("soundbo.roles")) || {}; } catch { return {}; } })();

function expectedStats(hero, clockTime) {
  const key = hero.name?.replace("npc_dota_hero_", "");
  const entry = live.benchmarks?.heroes[key];
  if (!entry || !(clockTime >= EXPECT_FROM)) return null;
  const role = rolePicks[key] || entry.role;
  const { minutes } = live.benchmarks;
  const at = Math.min(clockTime / 60, minutes.at(-1));
  const i = Math.max(1, minutes.findIndex((x) => x >= at));
  const part = (at - minutes[i - 1]) / (minutes[i] - minutes[i - 1]);
  const value = (stat) => Math.round(entry[role][stat][i - 1] + part * (entry[role][stat][i] - entry[role][stat][i - 1]));
  return { key, role, lh: value("lh"), dn: value("dn"), gpm: value("gpm"), xpm: value("xpm") };
}

// Gold and XP per minute over the last 5 minutes. The game only sends the average over the match, which times
// the clock is everything earned so far. Null until there are 5 minutes to look at.
const RECENT = 300; // seconds
function recentRates(m) {
  const now = m.map.clock_time, before = m.history.findLast((p) => p[0] <= now - RECENT);
  if (!before) return null;
  const [then, gpm, xpm] = before;
  const rate = (avgNow, avgThen) => Math.max(0, Math.round((avgNow * now - avgThen * then) / (now - then)));
  const e = expectedStats(m.hero, now), was = expectedStats(m.hero, then);
  const expected = e && was;
  return { gpm: rate(m.player.gpm, gpm), xpm: rate(m.player.xpm, xpm),
    expectedGpm: expected ? rate(e.gpm, was.gpm) : undefined, expectedXpm: expected ? rate(e.xpm, was.xpm) : undefined };
}

function liveTile(label, value, sub) {
  return h("div", { class: "stat-tile" }, h("div", { class: "stat-tile-label" }, label), h("div", { class: "stat-tile-value" }, value),
    sub ? h("div", { class: "live-tile-sub" }, sub) : null);
}

const ROLES = [["core", "Core"], ["support", "Support"]];

// Last hits, denies, gold and XP, each beside what an average player of the hero has by now: the bar grows right
// of the middle line when you're ahead, left when behind. `recent` (last 5 minutes) is only there during a match.
function farmPanel(hero, p, e, recent) {
  const row = (label, n, average, sub) => {
    const off = average === undefined ? null : n - average;
    return h("div", { class: `farm-row ${sub ? "sub" : ""} ${off === null ? "" : off < 0 ? "behind" : "ahead"}` },
      h("span", { class: "farm-label" }, label), h("strong", {}, n.toLocaleString()),
      off === null ? null : [
        h("span", { class: "farm-meter", "aria-hidden": "true" }, h("span", { style: { width: `${Math.min(1, Math.abs(off) / (average || 1)) * 50}%` } })),
        h("span", { class: "farm-off" }, off === 0 ? "level" : `${off < 0 ? "−" : "+"}${Math.abs(off).toLocaleString()}`),
        h("span", { class: "farm-average" }, `avg ${average.toLocaleString()}`)]);
  };
  const pick = (role) => {
    rolePicks[e.key] = role;
    try { localStorage.setItem("soundbo.roles", JSON.stringify(rolePicks)); } catch { /* not kept */ }
    const page = $("#board .live");
    if (page) updateLive(page); else render();
  };
  return h("section", { class: "stat-panel farm" },
    h("div", { class: "stat-panel-head" }, h("h2", {}, "Farm"),
      e ? h("span", { class: "farm-versus" }, `against an average ${npcHero(hero.name).name}`,
        h("span", { class: "farm-roles", role: "group", "aria-label": "Your role" }, ROLES.map(([role, name]) =>
          h("button", { "aria-pressed": String(e.role === role), onclick: () => pick(role) }, name)))) : null),
    h("div", { class: `farm-rows ${e ? "" : "plain"}` },
      row("Last hits", p.last_hits ?? 0, e?.lh), row("Denies", p.denies ?? 0, e?.dn),
      row("Gold / min", p.gpm, e?.gpm), recent ? row("last 5 min", recent.gpm, recent.expectedGpm, true) : null,
      row("XP / min", p.xpm ?? 0, e?.xpm), recent ? row("last 5 min", recent.xpm, recent.expectedXpm, true) : null));
}

// The share of your team's kills you had a part in
function killShare(p, map) {
  const teamKills = p.team_name === "dire" ? map.dire_score : map.radiant_score;
  return teamKills ? Math.min(100, Math.round(((p.kills + p.assists) / teamKills) * 100)) : 0;
}

function liveTiles(p, map, m) {
  return h("div", { class: "stat-tiles" },
    statTile("K / D / A", `${p.kills} / ${p.deaths} / ${p.assists}`),
    liveTile("Gold", (p.gold ?? 0).toLocaleString(), p.gold_reliable != null && `${p.gold_reliable.toLocaleString()} reliable`),
    statTile("Kill participation", `${killShare(p, map)}%`), statTile("Kill streak", p.kill_streak ?? 0),
    STAT_KINDS.map((k) => statTile(k.total, sumCounts(m[k.kind]))));
}

function liveRule(id) {
  if (!id.startsWith("pack:")) return S.config.rules.find((r) => r.id === id);
  // "pack:<id>/<rule>" from an added pack, "pack:<friend>:<pack>/<rule>" from a friend's
  const slash = id.indexOf("/"), from = id.slice(5, slash), rule = id.slice(slash + 1);
  return S.installed.find((p) => p.id === from)?.rules.find((r) => r.id === rule)
    || S.packs.flatMap((p) => p.triggers.filter((t) => `${t.by}:${p.key.replaceAll("/", "_")}` === from && t.id === rule))[0];
}

// The latest sounds, newest first, with what set each off
function liveSounds(sounds) {
  return h("section", { class: "stat-panel" },
    h("div", { class: "stat-panel-head" }, h("h2", {}, "Sounds played")),
    h("div", { class: "live-sounds", tabindex: "0", "aria-label": "Sounds played" }, sounds.slice().reverse().map(([at, file, ruleId]) => {
      const rule = liveRule(ruleId);
      const t = rule && describeTrigger(rule.monitor);
      return h("div", { class: "live-sound" },
        h("span", { class: "stat-chat-time" }, at === null ? "" : clock(at)),
        hasMedia(file) ? playButton(file, () => 100) : h("span", {}, "♪"),
        h("span", { class: "live-sound-name" }, fileName(file)),
        h("span", { class: "live-sound-why" }, t ? t.title : "Rule since removed"));
    })));
}

// gold_from_hero_kills includes gold_from_shared (the part split between everyone near the kill), so take it out
const GOLD_SOURCES = [["Creeps", (p) => p.gold_from_creep_kills], ["Passive income", (p) => p.gold_from_income],
  ["Hero kills, your last hits", (p) => p.gold_from_hero_kills - (p.gold_from_shared || 0)], ["Hero kills, shared", (p) => p.gold_from_shared],
  ["Summons", (p) => p.gold_from_summon_kills]];
const goldSources = (p) => GOLD_SOURCES.map(([name, gold]) => ({ name, n: gold(p) || 0 })).filter((r) => r.n > 0).sort((a, b) => b.n - a.n);

const liveBars = (title, rows) => h("section", { class: "stat-panel" },
  h("div", { class: "stat-panel-head" }, h("h2", {}, title)),
  h("div", { class: "stat-rows" }, rows.map(({ name, n, who }) => h("div", { class: "stat-row live-plain" },
    who || h("span", { class: "stat-name" }, h("span", { class: "t" }, name)),
    h("span", { class: "stat-bar" }, h("span", { class: "stat-fill", style: { width: `${(n / Math.max(...rows.map((r) => r.n))) * 100}%` } })),
    h("span", { class: "stat-n" }, n.toLocaleString())))));


// { victimid_7: 2 }: the number is the player id, as in the chat
const liveKills = (m) => liveBars("Who you killed", Object.entries(m.player.kill_list).map(([key, n]) => {
  const pid = +key.replace("victimid_", "");
  return { who: chatWho(pid, livePlayer(m, pid)), n };
}).sort((a, b) => b.n - a.n));

const LIVE_SERIES = [{ name: "Gold per minute", cls: "gold", at: 1 }, { name: "XP per minute", cls: "xp", at: 2 }];

// Both are "per minute", so they share one axis. Hovering shows the numbers at that time in the legend.
function liveChart(history) {
  const W = 640, H = 170, left = 40, right = 8, top = 8, bottom = 22;
  const first = history[0][0], last = history.at(-1)[0];
  const highest = Math.max(...history.flatMap((p) => [p[1], p[2]]), 100);
  const step = [50, 100, 200, 250, 500, 1000, 2500].find((s) => highest / s <= 4) || 5000;
  const max = Math.ceil(highest / step) * step;
  const x = (t) => left + ((t - first) / (last - first || 1)) * (W - left - right);
  const y = (v) => H - bottom - (v / max) * (H - top - bottom);
  const minutes = (last - first) / 60;
  const every = [1, 2, 5, 10, 15, 30].find((n) => minutes / n <= 7) || 60;
  const ticks = [];
  for (let t = Math.ceil(first / 60 / every) * every * 60; t <= last; t += every * 60) ticks.push(t);
  const levels = Array.from({ length: max / step + 1 }, (_, i) => i * step);
  const path = (at) => history.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[at]).toFixed(1)}`).join("");

  // Only numbers go into this markup
  const plot = h("div", { class: "live-plot" });
  plot.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img">
    ${levels.map((v) => `<line class="grid" x1="${left}" x2="${W - right}" y1="${y(v)}" y2="${y(v)}"/><text x="${left - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`).join("")}
    ${ticks.map((t) => `<text x="${x(t)}" y="${H - 5}" text-anchor="${x(t) > W - 28 ? "end" : "middle"}">${clock(t)}</text>`).join("")}
    ${LIVE_SERIES.map((s) => `<path class="line ${s.cls}" d="${path(s.at)}"/>`).join("")}
    <g class="cross" visibility="hidden"><line y1="${top}" y2="${H - bottom}"/>${LIVE_SERIES.map((s) => `<circle class="${s.cls}" r="4"/>`).join("")}</g></svg>`;
  const svg = plot.firstElementChild, cross = $(".cross", svg);
  svg.setAttribute("aria-label", `Over the match. Now: ${LIVE_SERIES.map((s) => `${s.name} ${history.at(-1)[s.at]}`).join(", ")}`);
  const when = h("span", { class: "live-when" });
  const values = LIVE_SERIES.map(() => h("strong", {}));
  const show = (p, hover) => {
    when.textContent = hover ? `At ${clock(p[0])}` : "";
    LIVE_SERIES.forEach((s, i) => { values[i].textContent = hover ? p[s.at].toLocaleString() : ""; });
    cross.setAttribute("visibility", hover ? "visible" : "hidden");
    if (!hover) return;
    const line = $("line", cross);
    for (const a of ["x1", "x2"]) line.setAttribute(a, x(p[0]));
    cross.querySelectorAll("circle").forEach((c, i) => { c.setAttribute("cx", x(p[0])); c.setAttribute("cy", y(p[LIVE_SERIES[i].at])); });
  };
  svg.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect();
    const t = first + (((e.clientX - box.left) / box.width) * W - left) / (W - left - right) * (last - first);
    show(history.reduce((a, b) => (Math.abs(b[0] - t) < Math.abs(a[0] - t) ? b : a)), true);
  });
  svg.addEventListener("pointerleave", () => show(null, false));
  return h("section", { class: "stat-panel" },
    h("div", { class: "stat-panel-head" }, h("h2", {}, "Gold and XP")),
    h("div", { class: "live-legend" }, LIVE_SERIES.map((s, i) => h("span", {}, h("span", { class: `live-key ${s.cls}` }), `${s.name} `, values[i])), when),
    plot);
}

function liveItems(items, title = "Carrying") {
  const tile = (i) => {
    const l = statLabel("item", i.name);
    return h("div", { class: `live-item ${i.cooldown ? "cooling" : ""}`, "data-tip": i.cooldown ? `${l.name}: ready in ${i.cooldown} s` : l.name },
      h("img", { src: l.img, alt: l.name }), i.cooldown ? h("strong", {}, i.cooldown) : null, i.charges ? h("span", {}, i.charges) : null);
  };
  const backpack = (i) => ["slot6", "slot7", "slot8"].includes(i.slot);
  const packed = items.filter(backpack);
  return h("section", { class: "stat-panel" },
    h("div", { class: "stat-panel-head" }, h("h2", {}, title)),
    h("div", { class: "live-items" }, items.filter((i) => !backpack(i)).map(tile),
      packed.length ? [h("span", { class: "hint" }, "Backpack"), ...packed.map(tile)] : null));
}

// What was said, with its English translation under it
const chatText = (c) => h("span", { class: "stat-chat-msg" }, c.message,
  c.translation ? h("span", { class: "chat-translation" }, h("span", { class: "chat-language" }, `${languageName(c.language)}:`), ` ${c.translation}`) : null);

function liveChat(m, downloading) {
  // Messages sent one after the other share one name
  const groups = [];
  for (const c of m.chat) {
    const last = groups.at(-1)?.at(-1);
    const follows = last && last.player_id === c.player_id && last.channel === c.channel && c.clock_time - last.clock_time <= 60;
    if (follows) groups.at(-1).push(c); else groups.push([c]);
  }
  const row = (group) => {
    const c = group[0];
    return h("div", { class: "live-chat-row" },
      h("div", { class: "live-chat-meta" },
        chatWho(c.player_id, livePlayer(m, c.player_id)),
        c.player_id === m.me ? h("span", {}, "(you)") : null,
        h("span", {}, CHAT_CHANNELS[c.channel] || `Channel ${c.channel}`),
        h("span", { class: "live-chat-time" }, c.clock_time === null ? "" : clock(c.clock_time))),
      group.map(chatText));
  };
  return h("section", { class: "stat-panel live-chat" },
    h("div", { class: "stat-panel-head" }, h("h2", {}, "Chat"), h("span", { class: "count" }, m.chat.length)),
    downloading.length ? h("p", { class: "hint" }, `Getting ${downloading.map(languageName).join(" and ")} translation ready (about 150 MB, once).`) : null,
    m.chat.length && liveFinished(m) && !openDotaMatch(m.map.matchid)
      ? h("p", { class: "hint" }, "Getting everyone's names and heroes from OpenDota. It can take a few minutes.") : null,
    m.chat.length ? h("div", { class: "live-chat-rows", tabindex: "0", "aria-label": "Chat" }, groups.map(row))
      : h("p", { class: "hint" }, "Nobody has said anything yet. Russian, Spanish, Tagalog and Chinese messages are translated to English."));
}

function renderInspector() {
  const insp = $("#inspector");
  const sel = S.selection;
  if (!sel) {
    insp.replaceChildren(h("div", { class: "inspector-empty" },
      h("div", { class: "inspector-empty-glyph" }, "◈"),
      h("p", {}, "Pick an item, ability, game event or reminder to choose what happens when it triggers.")));
    return;
  }

  let head, events, warn, timing;
  if (sel.kind === "reminder") {
    const rule = S.config.rules.find((r) => r.id === sel.key);
    if (!rule) { S.selection = null; renderInspector(); return; }
    const d = describeTrigger(rule.monitor);
    head = { title: d.title.replace(/^Reminder · /, ""), glyph: d.glyph, sub: "Reminder" };
    // Each reminder is its own rule (the compiler keys periodic monitors per rule), even on a shared schedule
    events = [{ event: "TICK", label: "Timer", desc: rule.monitor.type === "once" ? "When the game clock reaches this time, this plays." : "Each time the timer comes round, this plays.", monitor: rule.monitor, rule }];
    timing = renderReminderTiming(rule);
  } else if (sel.kind === "item") {
    const item = lookup.items.get(sel.key);
    head = { title: item?.name || sel.key, img: itemImg(item?.img || sel.key.replace(/^item_/, "")) };
    events = ITEM_EVENTS.map((e) => ({ ...e, monitor: { type: "item", target: sel.key, event: e.event } }));
    if (sel.key === "item_hand_of_midas") events.push(...MIDAS_EVENTS.map((e) => ({ ...e, monitor: { type: "midas", event: e.event } })));
    if (item && !item.has_cd) warn = "This item has no active, so Used and Ready never fire. Bought and Lost still work.";
  } else if (sel.kind === "ability") {
    const ab = lookup.abilities.get(sel.key);
    head = { title: ab?.name || sel.key, img: abilityImg(sel.key), square: true, sub: ab?.hero.name, desc: ab?.desc };
    events = ABILITY_EVENTS.map((e) => ({ ...e, monitor: { type: "ability", target: sel.key, event: e.event } }));
    if (ab && !ab.has_cd) warn = "This looks like a passive (no cooldown), so it will never trigger.";
  } else if (sel.kind === "buff") {
    const b = BUFFS.find((x) => x.key === sel.key);
    head = { title: b?.name || sel.key, img: b ? buffIcon(b) : null, glyph: b ? "" : "✚", desc: b?.description };
    // A buff missing from the data file still shows its saved rules, with both events since its kind is unknown
    events = buffEvents(sel.key, b?.kind ?? "bidirectional");
  } else {
    const [type, event] = sel.key.split(":");
    const g = GAME_EVENTS.find((x) => x.type === type && x.event === event);
    head = { title: g.label, img: g.img, glyph: g.glyph, sub: g.sub };
    events = [{ event, label: g.label, desc: g.sub, monitor: { type, event, ...g.monitor } }];
    if (g.baseline) warn = "Lights set here become the room's baseline colour until the next day/night change.";
  }

  const current = events.find((e) => e.event === S.activeEvent) || events[0];
  S.activeEvent = current.event;

  insp.replaceChildren(...[
    h("div", { class: "insp-head" },
      h("div", { class: `insp-icon ${head.square ? "square" : ""}`, style: head.img ? { backgroundImage: `url("${head.img}")` } : null }, head.glyph || ""),
      h("div", {}, h("h2", {}, head.title), h("code", {}, head.sub ? `${head.sub} · ` : "", sel.key))),
    head.desc ? h("p", { class: "insp-desc" }, head.desc) : null,
    warn ? h("div", { class: "insp-warn" }, warn) : null,
    timing || null,
    events.length > 1 ? h("div", { class: "event-tabs", role: "tablist" }, events.map((e) => {
      const live = rulesFor(e.monitor).some((r) => activeActions(r).length);
      return h("button", {
        role: "tab", "aria-selected": String(e === current), class: e === current ? "active" : "",
        onclick: () => { S.activeEvent = e.event; renderInspector(); },
      }, e.label, live ? h("span", { class: "dot" }) : null);
    })) : h("div", { style: { height: "14px" } }),
    renderEventBody(current),
  ].filter(Boolean));
}

// New variant takes an even share; the others shrink in proportion
function addClipVariant(clips) {
  const share = Math.floor(100 / (clips.length + 1));
  const rest = 100 - share;
  const scaled = clips.map((c) => (c.probability * rest) / 100);
  const floors = scaled.map(Math.floor);
  let left = rest - floors.reduce((s, v) => s + v, 0);
  scaled.map((v, i) => [v - floors[i], i]).sort((x, y) => y[0] - x[0]).forEach(([, i]) => { if (left > 0) { floors[i]++; left--; } });
  clips.forEach((c, i) => { c.probability = floors[i]; });
  const pick = S.media.find((m) => !clips.some((c) => c.file === m.file)) || S.media[0];
  clips.push({ file: pick.file, probability: share, volume: clips[clips.length - 1].volume });
}

const newEndpoint = () => ({ url: "https://", api_key: null, auth_type: null, timeout: 2, cooldown: 0 });

// If the trigger already plays a sound, "Sound" adds a variant to that action instead of a second one
const addSoundButton = (add, existing) => h("button", { class: "btn btn-sm", disabled: !S.media[0],
  title: existing ? "Add another sound to this one as a variant" : "Play a sound",
  onclick: () => existing ? add(null, () => addClipVariant(existing.clips)) : add({ type: "play_sound", enabled: true, clips: [{ file: S.media[0].file, probability: 100, volume: 50 }] }) }, icon("sound"), existing ? "Sound (variant)" : "Sound");

// The schedule a reminder had before Repeats was flipped, so flipping it back restores it
const otherSchedule = new Map();

function renderReminderTiming(rule) {
  const m = rule.monitor;
  const changed = () => { markDirty(); render(); };
  const repeats = h("label", { class: "toggle" },
    h("input", { type: "checkbox", checked: m.type === "periodic", onchange: (e) => {
      const fallback = e.target.checked
        ? { type: "periodic", period: 300, offset: 0, min_time: 0, max_time: null }
        : { type: "once", time: reminderTimes(m).find((t) => t > 0) ?? 300 };
      const next = otherSchedule.get(rule.id) || fallback;
      otherSchedule.set(rule.id, m);
      rule.monitor = next;
      changed();
    } }),
    h("span", { class: "toggle-track" }), h("span", {}, "Repeats"));
  if (m.type === "once") {
    return h("div", { class: "reminder-timing" }, repeats,
      h("div", { class: "field" }, h("span", { class: "lbl" }, "At"),
        h("input", { type: "text", inputmode: "numeric", placeholder: "m:ss", value: clock(m.time), "aria-label": "Game time", class: "clock-input",
          onchange: (e) => {
            const v = parseClock(e.target.value);
            if (v == null) { toast("At: use minutes:seconds, like 12:30", "err"); render(); return; }
            m.time = v;
            changed();
          } }),
        h("span", { class: "hint" }, "game clock")),
      h("p", { class: "hint" }, `Plays once at ${clock(m.time)}, each match.`));
  }
  const clockInput = (label, key, { required = false, hint } = {}) => h("div", { class: "field" }, h("span", { class: "lbl" }, label),
    h("input", { type: "text", inputmode: "numeric", placeholder: required ? "m:ss" : "any", value: m[key] == null ? "" : clock(m[key]), "aria-label": label, class: "clock-input",
      onchange: (e) => {
        const v = parseClock(e.target.value);
        if (v === undefined || (required && (v == null || v < 1))) { toast(`${label}: use minutes:seconds, like 2:00`, "err"); render(); return; }
        if (key !== "period" && v != null && ((key === "min_time" && m.max_time != null && v > m.max_time) || (key === "max_time" && m.min_time != null && v < m.min_time))) {
          toast("“From” has to be before “Until”", "err"); render(); return;
        }
        m[key] = v;
        changed();
      } }),
    hint ? h("span", { class: "hint" }, hint) : null);
  const off = m.offset ?? 0;
  const secs = h("input", { type: "number", min: 0, max: 59, value: Math.abs(off), "aria-label": "Seconds",
    onchange: (e) => { const n = Math.max(0, Math.min(59, Math.round(+e.target.value || 0))); m.offset = dir.value === "late" ? n : -n; changed(); } });
  const dir = h("select", { "aria-label": "Early or late", onchange: () => { const n = Math.abs(m.offset ?? 0); m.offset = dir.value === "late" ? n : -n; changed(); } },
    h("option", { value: "early", selected: off <= 0 }, "s early"), h("option", { value: "late", selected: off > 0 }, "s late"));
  const times = reminderTimes(m);
  return h("div", { class: "reminder-timing" }, repeats,
    clockInput("Every", "period", { required: true }),
    h("div", { class: "field", title: "Shift each reminder so you have time to act (up to 59 s)" }, h("span", { class: "lbl" }, "Shift"), secs, dir),
    clockInput("From", "min_time", { hint: "game clock, blank = from the start" }),
    clockInput("Until", "max_time", { hint: "blank = all game" }),
    h("p", { class: "hint" }, times.length ? `Plays at ${times.map(clock).join(", ")}${m.max_time == null || times.length === 4 ? "…" : ""}` : "This range never fires."));
}

function renderEventBody(ev) {
  const monitor = ev.monitor;
  // A stack change is a moment, so a light would flash for one update; permanent buffs offer sound and webhook only
  const noLight = monitor.type === "hero_buff";
  const rules = ev.rule ? [ev.rule] : rulesFor(monitor);
  const actions = rules.flatMap((r) => r.actions.map((a) => ({ rule: r, action: a })));
  const changed = () => { markDirty(); render(); };

  const existing = (type) => actions.map((x) => x.action).find((a) => a.type === type);
  const add = (action, mutate) => { if (mutate) mutate(); else (ev.rule || ensureRule(monitor)).actions.push(action); changed(); };
  const what = ev.rule ? "reminder" : rules.length > 1 ? `${rules.length} rules` : "rule";
  // Only rules change here and it can be undone, so no confirm box
  const removeRules = () => {
    recordUndo();
    for (const r of rules) {
      S.config.rules.splice(S.config.rules.indexOf(r), 1);
      S.newRuleIds.delete(r.id);
      otherSchedule.delete(r.id);
    }
    if (ev.rule) S.selection = null; // a reminder's panel has nothing left to show
    const step = recordUndo();
    changed();
    if (step) toastUndo(`Deleted ${describeTrigger(monitor).title}.`, step);
  };

  return h("div", { class: "event-body" },
    h("p", { class: "event-desc" }, ev.desc),
    actions.length ? actions.map(({ rule, action }) => renderAction(rule, action, monitor, changed)) : h("p", { class: "hint" }, noLight ? "Nothing happens yet. Add a sound:" : "Nothing happens yet. Add a sound or a light:"),
    h("div", { class: "add-row" },
      addSoundButton(add, existing("play_sound")),
      existing("light") || noLight ? null : h("button", { class: "btn btn-sm", onclick: () => add({ type: "light", enabled: true, r: 255, g: 0, b: 0, priority: isBaseline(monitor) ? null : nextPriority() }) }, icon("light"), "Light"),
      h("button", { class: "btn btn-sm btn-ghost", title: existing("webhook") ? "Add another endpoint to this webhook" : "Call a URL",
        onclick: () => existing("webhook") ? add(null, () => existing("webhook").endpoints.push(newEndpoint())) : add({ type: "webhook", enabled: true, endpoints: [newEndpoint()] }) },
      icon("webhook"), existing("webhook") ? "Webhook (endpoint)" : "Webhook")),
    rules.length ? h("button", { class: "btn btn-sm btn-delete", onclick: removeRules }, icon("trash"), `Delete ${what}`) : null,
  );
}

const clipEmoji = (file) => [...S.clips, ...[...(S.sharing?.people || []), ...(S.sharing?.packs || [])].flatMap((f) => f.soundboard)].find((c) => c.file === file)?.emoji || "🔊";

// Discord-style soundboard grid for choosing a rule's sound
function openSoundPicker(anchor, selected, onPick) {
  let query = "";
  const grid = h("div", { class: "sb-grid sp-grid" });
  const search = h("input", { type: "search", placeholder: "Search sounds…", "aria-label": "Search sounds" });
  const close = () => {
    pop.remove();
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("mousedown", onOutside, true);
    window.removeEventListener("resize", close);
  };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const onOutside = (e) => { if (!pop.contains(e.target) && !anchor.contains(e.target)) close(); };

  const fill = () => {
    const q = query.trim().toLowerCase();
    const items = S.media.filter((m) => !q || mediaLabel(m).toLowerCase().includes(q));
    grid.replaceChildren(...(items.length ? items.map((m) => {
      const pick = () => { close(); onPick(m.file); };
      const clip = S.clips.find((c) => c.file === m.file);
      return h("div", {
        class: `sb-tile ${m.file === selected ? "selected" : ""}`, role: "button", tabindex: "0", title: fileName(m.file),
        onclick: pick,
        onkeydown: (e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); pick(); } },
      },
      h("span", { class: "sb-emoji" }, clipEmoji(m.file)),
      h("span", { class: "sb-name" }, mediaLabel(m)),
      h("span", { class: "sb-tools" }, playButton(m.file, () => clip?.volume ?? 100)));
    }) : [h("p", { class: "hint" }, S.media.length ? "No sounds match." : "No sounds yet. Add some in the Soundboard tab.")]));
  };
  search.addEventListener("input", (e) => { query = e.target.value; fill(); });
  fill();

  const pop = h("div", { class: "sp-pop", role: "dialog", "aria-label": "Choose a sound" }, search, grid);
  document.body.append(pop);
  const r = anchor.getBoundingClientRect();
  const width = Math.min(460, window.innerWidth - 16);
  const left = Math.max(8, Math.min(r.left, window.innerWidth - width - 8));
  const below = window.innerHeight - r.bottom, above = r.top;
  const up = below < 280 && above > below;
  Object.assign(pop.style, { width: `${width}px`, left: `${left}px` });
  if (up) pop.style.bottom = `${window.innerHeight - r.top + 6}px`; else pop.style.top = `${r.bottom + 6}px`;
  grid.style.maxHeight = `${Math.max(140, Math.min(360, (up ? above : below) - 80))}px`;
  document.addEventListener("keydown", onKey);
  document.addEventListener("mousedown", onOutside, true);
  window.addEventListener("resize", close);
  search.focus();
}

function renderAction(rule, a, monitor, changed) {
  const remove = () => { rule.actions.splice(rule.actions.indexOf(a), 1); changed(); };
  const enabled = h("label", { class: "toggle", title: "On / off" },
    h("input", { type: "checkbox", checked: a.enabled !== false, onchange: (e) => { a.enabled = e.target.checked; changed(); } }),
    h("span", { class: "toggle-track" }));
  const del = h("button", { class: "btn btn-sm btn-ghost btn-danger", title: "Remove", "aria-label": "Remove action", onclick: remove }, "✕");
  const cls = `action ${a.type === "play_sound" ? "sound" : a.type} ${a.enabled === false ? "disabled" : ""}`;

  if (a.type === "play_sound") {
    const clips = a.clips;
    const multi = clips.length > 1;
    const color = (i) => CLIP_COLOURS[i % CLIP_COLOURS.length];

    // Distribution bar: one segment per clip, drag the handle between two segments to move the odds from one to the other
    const segs = clips.map((c, i) => h("div", { class: "dist-seg", style: { flexGrow: String(c.probability), background: color(i) } }, h("span", {}, `${c.probability}%`)));
    const refresh = () => clips.forEach((c, i) => {
      segs[i].style.flexGrow = String(c.probability);
      segs[i].firstChild.textContent = `${c.probability}%`;
      segs[i].classList.toggle("zero", c.probability === 0);
      pcts[i].value = `${c.probability}%`;
    });
    const move = (i, to) => { // boundary between clip i and i+1 so that clip i holds `to`
      const total = clips[i].probability + clips[i + 1].probability;
      clips[i].probability = Math.max(0, Math.min(total, to));
      clips[i + 1].probability = total - clips[i].probability;
      refresh(); markDirty();
    };
    const parts = [];
    clips.forEach((c, i) => {
      parts.push(segs[i]);
      if (i === clips.length - 1) return;
      const handle = h("div", { class: "dist-handle", role: "slider", tabindex: "0", "aria-label": `Odds between variant ${i + 1} and ${i + 2}`,
        "aria-valuemin": 0, "aria-valuemax": 100,
        onkeydown: (e) => {
          const step = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
          if (step) { e.preventDefault(); move(i, clips[i].probability + (e.shiftKey ? 5 : 1) * step); }
        },
        onpointerdown: (e) => {
          e.preventDefault();
          handle.setPointerCapture(e.pointerId);
          const bar = handle.parentElement.getBoundingClientRect();
          const startX = e.clientX, startP = clips[i].probability;
          const onMove = (ev) => {
            let to = startP + Math.round(((ev.clientX - startX) / bar.width) * 100);
            if (ev.shiftKey) to = Math.round(to / 5) * 5;
            move(i, to);
          };
          const onUp = () => { handle.removeEventListener("pointermove", onMove); handle.removeEventListener("pointerup", onUp); handle.removeEventListener("pointercancel", onUp); };
          handle.addEventListener("pointermove", onMove);
          handle.addEventListener("pointerup", onUp);
          handle.addEventListener("pointercancel", onUp);
        } });
      parts.push(handle);
    });
    const bar = h("div", { class: "dist-bar", title: "Drag the handles to set how likely each sound is. Hold Shift to snap to 5%." }, parts);

    const pcts = clips.map(() => h("output", { class: "clip-pct" }));
    const rows = clips.map((c, i) => {
      const known = hasMedia(c.file);
      const current = S.media.find((m) => m.file === c.file);
      const sel = h("button", { class: `sound-pick ${known ? "" : "missing"}`, type: "button", title: "Choose a sound", "aria-label": "Choose sound",
        onclick: () => openSoundPicker(sel, c.file, (file) => { c.file = file; changed(); }) },
        h("span", { class: "sb-emoji" }, known ? clipEmoji(c.file) : "⚠"),
        h("span", { class: "sb-name" }, known ? mediaLabel(current) : `${fileName(c.file)} (missing)`),
        h("span", { class: "sound-pick-caret" }, "▾"));
      const out = h("output", {}, `${c.volume}%`);
      const vol = h("input", { type: "range", min: 0, max: 100, value: c.volume, "aria-label": "Volume",
        oninput: (e) => { c.volume = +e.target.value; out.value = `${c.volume}%`; markDirty(); } });
      const test = h("button", { class: "btn btn-sm btn-ghost", title: "Play it through the app, like in-game", disabled: !known,
        onclick: () => api("/api/play", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ file: c.file, volume: c.volume }) }).catch((e) => toast(e.message, "err")) }, "🔊");
      const drop = multi ? h("button", { class: "btn btn-sm btn-ghost btn-danger", title: "Remove this variant", "aria-label": "Remove variant",
        onclick: () => { // its share goes to the neighbour
          const give = clips[i - 1] || clips[i + 1];
          give.probability += c.probability;
          clips.splice(i, 1); changed();
        } }, "✕") : null;
      pcts[i].value = `${c.probability}%`;
      return h("div", { class: "clip-row" },
        h("div", { class: "field" },
          multi ? h("span", { class: "clip-swatch", style: { background: color(i) } }) : null,
          known ? playButton(c.file, () => c.volume) : h("span", { class: "play missing" }, "!"), sel,
          multi ? pcts[i] : null, test, drop),
        h("div", { class: "field" }, h("span", { class: "lbl" }, "Volume"), vol, out),
        known ? null : h("div", { class: "missing-note" }, "This file isn't in media/ yet. Drop a clip onto this card to add it."));
    });

    const addVariant = () => { addClipVariant(clips); changed(); };
    const equalize = () => {
      const base = Math.floor(100 / clips.length), extra = 100 - base * clips.length;
      clips.forEach((c, i) => { c.probability = base + (i < extra ? 1 : 0); });
      changed();
    };

    const card = h("div", { class: cls },
      h("div", { class: "action-head" }, h("span", { class: "kind" }, multi ? `♪ Play one of ${clips.length} sounds` : "♪ Play sound"), enabled, del),
      multi ? bar : null,
      rows,
      h("div", { class: "add-row" },
        h("button", { class: "btn btn-sm", disabled: !S.media[0], title: "Add another sound; each time this fires, one is picked at random by the odds above", onclick: addVariant }, icon("shuffle"), "Variant"),
        multi ? h("button", { class: "btn btn-sm btn-ghost", title: "Give every variant the same odds", onclick: equalize }, "Even split") : null));
    makeDropTarget(card, async ([file]) => {
      const path = await uploadFile(file);
      if (!path) return;
      if (multi) { addVariant(); clips[clips.length - 1].file = path; } else clips[0].file = path;
      a.enabled = true; changed();
    });
    return card;
  }

  if (a.type === "light") {
    const color = h("input", { type: "color", value: hex(a), "aria-label": "Light colour",
      oninput: (e) => { Object.assign(a, rgb(e.target.value)); markDirty(); } });
    const presets = h("div", { class: "light-presets" }, LIGHT_PRESETS.map((c) => h("button", {
      style: { background: c }, title: c, "aria-label": `Set colour ${c}`,
      onclick: () => { Object.assign(a, rgb(c)); changed(); },
    })));
    return h("div", { class: cls },
      h("div", { class: "action-head" }, h("span", { class: "kind" }, "💡 Set light"), enabled, del),
      h("div", { class: "field" }, h("span", { class: "lbl" }, "Colour"), color, presets),
      isBaseline(monitor)
        ? h("div", { class: "field" }, h("span", { class: "lbl" }, "Priority"), h("span", { class: "hint" }, "Baseline (lowest)"))
        : h("div", { class: "field", title: "When two lights want to be on, the higher number wins. Each must be different." },
          h("span", { class: "lbl" }, "Priority"),
          h("input", { type: "number", min: 1, value: a.priority ?? "", "aria-label": "Priority", onchange: (e) => { a.priority = e.target.value ? +e.target.value : null; changed(); } }),
          h("span", { class: "hint" }, "higher wins")),
    );
  }

  // webhook: one card, one block per endpoint
  const endpoints = a.endpoints;
  const field = (e, label, key, type = "text", parse = (v) => v || null) => h("div", { class: "field" }, h("span", { class: "lbl" }, label),
    h("input", { type, value: e[key] ?? "", "aria-label": label, onchange: (ev) => { e[key] = parse(ev.target.value); changed(); } }));
  return h("div", { class: cls },
    h("div", { class: "action-head" }, h("span", { class: "kind" }, endpoints.length > 1 ? `⇢ Webhook (${endpoints.length} endpoints)` : "⇢ Webhook"), enabled, del),
    endpoints.map((e, i) => h("div", { class: "clip-row" },
      field(e, "URL", "url", "url", (v) => v),
      field(e, "API key", "api_key", "password"),
      h("div", { class: "field" }, h("span", { class: "lbl" }, "Auth"),
        h("select", { "aria-label": "Auth type", onchange: (ev) => { e.auth_type = ev.target.value || null; changed(); } },
          ["", "bearer", "header", "query"].map((v) => h("option", { value: v, selected: (e.auth_type || "") === v }, v || "none")))),
      field(e, "Cooldown", "cooldown", "number", (v) => +v || 0),
      endpoints.length > 1 ? h("button", { class: "btn btn-sm btn-ghost btn-danger", title: "Remove this endpoint", "aria-label": "Remove endpoint",
        onclick: () => { endpoints.splice(i, 1); changed(); } }, "✕") : null)));
}

loadAll().catch((e) => toast(`Couldn't load config: ${e.message}`, "err", 10000));
