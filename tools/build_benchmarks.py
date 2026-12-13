"""Write src/config_ui/static/benchmarks.json: the last hits, denies, GPM and XPM to expect from each hero at
each minute, for the Live tab. Run it again after a big patch:

    uv run python tools/build_benchmarks.py

Two OpenDota sources are combined, since neither is enough alone:
- /api/benchmarks: each hero's spread of whole-match, per-minute results in recent matches. This sets the level.
- pro matches (the explorer): the minute-by-minute curves. Only their shape is used, scaled to that level at the
  length of an average match, because pros farm more than everyone else.

Heroes played in two roles would get a standard that fits neither, so each has one for core and one for support.
The benchmarks don't know roles, so anyone below SUPPORT_LH last hits a minute is taken to be a support; a role's
standard is the middle of its part of the hero's spread.
"""
import json
import ssl
import time
import urllib.parse
import urllib.request
from pathlib import Path

import certifi

OUT = Path(__file__).parent.parent / "src" / "config_ui" / "static" / "benchmarks.json"
API = "https://api.opendota.com/api"
DAYS = 180
MINUTES = [0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 35, 40, 50, 60]
AVERAGE_MATCH = 40  # minutes, All Pick (OpenDota public_matches)
SUPPORT_LH = 3.0  # last hits a minute over a whole match
LATE = 40  # few matches go on longer: from here on, all heroes' curve is used
TRUST = 20  # matches at which a hero's own curve counts as much as its role's
STATS = {  # name -> (benchmark, per-minute array, whether the array is a total shown per minute)
    "lh": ("last_hits_per_min", "lh_t", False),
    "dn": ("denies_per_min", "dn_t", False),
    "gpm": ("gold_per_min", "gold_t", True),
    "xpm": ("xp_per_min", "xp_t", True),
}


def get(path: str) -> dict:
    context = ssl.create_default_context(cafile=certifi.where())
    request = urllib.request.Request(API + path, headers={"User-Agent": "soundbo"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, context=context, timeout=120) as resp:
                return json.load(resp)
        except OSError:
            if attempt == 4:
                raise
            time.sleep(15)  # over the rate limit
    raise AssertionError


def pro_curves() -> dict[tuple[int, str], dict]:
    """(hero id, role) -> its average per-minute totals. Cores are the top three of their team in last hits."""
    averages = ", ".join(f"avg({array}[{m + 1}]) as {name}_{m}" for name, (_, array, _) in STATS.items() for m in MINUTES)
    sql = f"""with r as (
        select pm.hero_id, lh_t, dn_t, gold_t, xp_t,
            rank() over (partition by pm.match_id, pm.player_slot < 128 order by pm.last_hits desc) as place
        from player_matches pm join matches m using (match_id)
        where m.start_time > extract(epoch from now()) - 86400 * {DAYS} and lh_t is not null and m.duration > 1200
    ) select hero_id, case when place <= 3 then 'core' else 'support' end as role, count(*) as n, {averages} from r group by 1, 2"""
    data = get("/explorer?" + urllib.parse.urlencode({"sql": sql}))
    if not data.get("rows"):
        raise SystemExit(f"No pro matches from OpenDota: {data.get('err')}")
    return {(row["hero_id"], row["role"]): row for row in data["rows"]}


def curve(row: dict, stat: str) -> list[float | None]:
    return [None if row[f"{stat}_{m}"] is None else float(row[f"{stat}_{m}"]) for m in MINUTES]


def shape(points: list[float]) -> list[float]:
    """A curve as a share of its value at the length of an average match, never going down."""
    top = points[MINUTES.index(AVERAGE_MATCH)]
    out: list[float] = []
    for p in points:
        out.append(max(p / top, out[-1] if out else 0.0))
    return out


def percentile(spread: list[dict], p: float) -> float:
    """The value at a percentile, between the listed ones (which start at 0.1)."""
    points = [(x["percentile"], x["value"]) for x in spread]
    if p <= points[0][0]:
        return points[0][1]
    for (p0, v0), (p1, v1) in zip(points, points[1:]):
        if p <= p1:
            return v0 + (v1 - v0) * (p - p0) / (p1 - p0)
    return points[-1][1]


def share_below(spread: list[dict], value: float) -> float:
    """The share of matches with less than `value`."""
    points = [(0.0, 0.0)] + [(x["value"], x["percentile"]) for x in spread]
    for (v0, p0), (v1, p1) in zip(points, points[1:]):
        if value < v1:
            return p0 + (p1 - p0) * (value - v0) / (v1 - v0)
    return 1.0


def main() -> None:
    rows = pro_curves()
    typical: dict[tuple[str, str], list[float]] = {}  # (role, stat) -> all heroes' shape
    for role in ("core", "support"):
        for stat in STATS:
            totals = []
            for i in range(len(MINUTES)):
                seen = [(int(r["n"]), curve(r, stat)[i]) for (_, r_role), r in rows.items() if r_role == role]
                seen = [(n, v) for n, v in seen if v is not None]
                totals.append(sum(n * v for n, v in seen) / sum(n for n, _ in seen))
            typical[role, stat] = shape(totals)

    heroes = {}
    for hero in get("/constants/heroes").values():
        spreads = get(f"/benchmarks?hero_id={hero['id']}")["result"]
        time.sleep(1.1)  # 60 requests a minute
        supports = share_below(spreads["last_hits_per_min"], SUPPORT_LH)
        entry: dict = {"role": "support" if supports > 0.5 else "core"}
        for role, at in (("core", supports + (1 - supports) / 2), ("support", supports / 2)):
            row = rows.get((hero["id"], role))
            entry[role] = {}
            for stat, (benchmark, _, per_minute) in STATS.items():
                usual = typical[role, stat]
                own = curve(row, stat) if row else [None]
                if None in own[:MINUTES.index(LATE) + 1] or not own[MINUTES.index(LATE)]:
                    mixed = usual
                else:
                    weight = int(row["n"]) / (int(row["n"]) + TRUST)
                    ours = shape([v or 0.0 for v in own])
                    mixed = [weight * o + (1 - weight) * u if m <= LATE else u for m, o, u in zip(MINUTES, ours, usual)]
                total = percentile(spreads[benchmark], at) * AVERAGE_MATCH
                entry[role][stat] = [
                    round(total * s / (max(m, 1) if per_minute else 1), 1 if stat == "dn" else None)
                    for m, s in zip(MINUTES, mixed)
                ]
        heroes[hero["name"].removeprefix("npc_dota_hero_")] = entry
    OUT.write_text(json.dumps({"made": time.strftime("%Y-%m-%d"), "minutes": MINUTES, "heroes": heroes}, separators=(",", ":")) + "\n")
    print(f"{len(heroes)} heroes, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
