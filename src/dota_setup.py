"""Point Dota 2 at this app by writing its Game State Integration config, so nobody has to.

Dota reads every cfg/gamestate_integration/gamestate_integration_*.cfg at launch and POSTs
game state to each one's "uri". Steam can keep games in several library folders, listed
in steamapps/libraryfolders.vdf.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from src import osutil

logger = logging.getLogger(__name__)

CFG_NAME = "gamestate_integration_soundbo.cfg"
# Names this cfg has had (the README once said to create `myapp` by hand). Dota posts to every
# cfg in the folder, so a leftover would duplicate each frame; and since it targets our port it
# would otherwise pass for another tool's and never be upgraded.
OLD_CFG_NAMES = (
    "gamestate_integration_myapp.cfg",
    "gamestate_integration_rule_forge.cfg",
    "gamestate_integration_juke.cfg",
)
DOTA_CFG = Path("steamapps", "common", "dota 2 beta", "game", "dota", "cfg")

CFG_TEMPLATE = """"soundbo"
{{
    "uri"           "http://127.0.0.1:{port}/"
    "timeout"       "5.0"
    "buffer"        "0.1"
    "throttle"      "0.1"
    "heartbeat"     "30.0"
    "data"
    {{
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
    }}
}}
"""


def _libraries(root: Path) -> list[Path]:
    libs = [root]
    try:
        vdf = (root / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
        libs += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', vdf)]
    except OSError:
        pass
    return libs


def dota_cfg_dirs() -> list[Path]:
    seen: set[Path] = set()
    out = []
    for root in osutil.steam_roots():
        for lib in _libraries(root):
            cfg = lib / DOTA_CFG
            key = cfg.resolve() if cfg.exists() else cfg
            if key not in seen and cfg.is_dir():
                seen.add(key)
                out.append(cfg)
    return out


def install_gsi_config(port: int) -> list[Path]:
    """Keep our cfg in every Dota install current, and add one where nothing sends to this port.

    Our own file is rewritten whenever it differs from the template (new topics, new port).
    Other tools' cfgs are never touched; if one already sends to this port, we add nothing.
    """
    content = CFG_TEMPLATE.format(port=port)
    written = []
    for cfg in dota_cfg_dirs():
        folder = cfg / "gamestate_integration"
        try:
            folder.mkdir(exist_ok=True)
            target = folder / CFG_NAME
            old = [f for f in (folder / n for n in OLD_CFG_NAMES) if f.exists()]
            existed = target.exists() or bool(old)
            for f in old:
                f.unlink()
                logger.info(f"Replacing old Dota 2 game state config {f.name} with {CFG_NAME}")
            if target.exists():
                if target.read_text(encoding="utf-8") == content:
                    continue
            elif not old:
                ours = re.compile(rf"(127\.0\.0\.1|localhost):{port}(?!\d)")
                if any(ours.search(f.read_text(encoding="utf-8", errors="replace")) for f in folder.glob("gamestate_integration_*.cfg")):
                    continue
            target.write_text(content, encoding="utf-8")
            written.append(target)
            logger.info(f"{'Upgraded' if existed else 'Set up'} Dota 2 game state config: {target} (restart Dota if it's running)")
        except OSError as e:
            logger.warning(f"Could not write the Dota 2 config in {folder}: {e}")
    return written
