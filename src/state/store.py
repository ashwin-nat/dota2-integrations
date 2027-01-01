import logging

from src.rules.bus import EventBus
from src.rules.compiler import CompiledRules
from src.rules.monitor_base import StateSnapshot
from .abilities import Abilities, parse_abilities
from .events import GAME_ENDED_KEY, EventProcessor, GameEnded
from .hero import HeroState, parse_hero
from .items import Items, parse_items
from .map import MapState, parse_map

logger = logging.getLogger(__name__)


def _is_spectator_feed(hero: dict | None) -> bool:
    return bool(hero) and ("team2" in hero or "team3" in hero)


def _team(player: dict | None) -> str | None:
    """Your team; None when spectating or when the update has no player."""
    return (player or {}).get("team_name")


class GameState:
    def __init__(self, compiled_rules: CompiledRules, bus: EventBus):
        self._warned_spectator = False
        self._last_ignored_state: str | None = None  # log a skipped game state once, not per frame
        self._version: int = 0
        self.raw: dict | None = None  # latest payload as received, for the /state debug endpoint
        self.items: Items | None = None
        self.abilities: Abilities | None = None
        self.map: MapState | None = None
        self.hero: HeroState | None = None

        self._compiled_rules = compiled_rules
        self._bus = bus  # stamped with game/clock time so emitted events carry it
        self._abilities_logged: bool = False
        self._last: StateSnapshot | None = None  # the last update the monitors saw
        self.event_processor = EventProcessor(bus)
        self._events_match_id: str | None = None
        self._ended_match_id: str | None = None  # GAME_ENDED_KEY already published for this match

    @property
    def latest_events(self) -> list[dict]:
        """Raw `events` of the most recent frame."""
        return self.event_processor.latest

    def update(self, data: dict):
        # This method is synchronous. Only CPU-bound operations (parsing, diffing,
        # state comparisons) belong here. For I/O-bound work
        # (playing sounds), monitors must emit an event onto the EventBus and
        # let the action executors handle it (their workers run the async parts).
        self._version += 1
        self.raw = data

        # Events (chat etc.) also happen outside a running game, e.g. in hero selection
        match_id = (data.get("map") or {}).get("matchid")
        if match_id is not None and match_id != self._events_match_id:
            old_id, self._events_match_id = self._events_match_id, match_id
            self.event_processor.reset(f"Match ID changed from {old_id} to {match_id}")
            # Events from hero selection on (chat) belong to this match. Its clock isn't known until pre-game.
            self._bus.match_id = match_id
            self._bus.game_time = self._bus.clock_time = None
        self.event_processor.process(data.get("events") or [])

        items = data.get("items")
        abilities = data.get("abilities")
        hero = data.get("hero")
        map = data.get("map")

        if not map:
            return

        game_state = map.get("game_state")
        if game_state == "DOTA_GAMERULES_STATE_PRE_GAME":
            self._update_before_horn(map)
            return
        if game_state == "DOTA_GAMERULES_STATE_POST_GAME":
            self._publish_game_ended(map, data.get("provider") or {})
            self._update_after_game(map, data.get("player"))
            return
        if game_state != "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS":
            if game_state != self._last_ignored_state:
                logger.info(f"Ignoring updates: game state is {game_state}")
                self._last_ignored_state = game_state
            return
        self._last_ignored_state = None

        # Spectator / replay feeds nest every player under team2 / team3 instead of describing one hero
        if _is_spectator_feed(hero):
            if not self._warned_spectator:
                logger.info("Ignoring updates: spectator feed (all players, no own hero)")
                self._warned_spectator = True
            return
        self._warned_spectator = False

        self.items = parse_items(items) if items else None
        self.abilities = parse_abilities(abilities) if abilities else None
        self.hero = parse_hero(hero) if hero else None
        new_map = parse_map(map)
        self.map = new_map
        self._bus.game_time = new_map.game_time
        self._bus.clock_time = new_map.clock_time
        self._bus.match_id = new_map.matchid
        snap = StateSnapshot(items=self.items, abilities=self.abilities, hero=self.hero, map=self.map,
                             team=_team(data.get("player")))
        prev = self._advance(snap)
        self._log_abilities_once()
        self._compiled_rules.evaluate_all(prev, snap)

    def _update_before_horn(self, map: dict) -> None:
        """Pre-game: the clock counts up to the horn, so only timers run. Heroes and items wait for the horn."""
        new_map = parse_map(map)
        self.map = new_map
        self._bus.game_time = new_map.game_time
        self._bus.clock_time = new_map.clock_time
        self._bus.match_id = new_map.matchid
        snap = StateSnapshot(None, None, None, new_map)
        self._compiled_rules.evaluate_before_horn(self._advance(snap), snap)

    def _update_after_game(self, map: dict, player: dict | None) -> None:
        """Post-game: only the match result is read; items, abilities and timers stopped with the game.
        The winner usually first shows up here, so the last in-progress update is the previous one."""
        snap = StateSnapshot(None, None, None, parse_map(map), team=_team(player))
        self._compiled_rules.evaluate_after_game(self._advance(snap), snap)

    def _advance(self, curr: StateSnapshot) -> StateSnapshot | None:
        """Make `curr` the last update and return the one before it, or None if there is none from
        this match (startup, a new match). Updates the monitors don't see (other game states) are
        never the last update."""
        prev, self._last = self._last, curr
        old_id = prev.map.matchid if prev is not None else None  # every update here has a map
        if old_id != curr.map.matchid:
            self._abilities_logged = False
            logger.info(f"Match changed from {old_id} to {curr.map.matchid}")
            return None
        return prev

    def _publish_game_ended(self, map: dict, provider: dict) -> None:
        """Publish GAME_ENDED_KEY once per match; post-game lasts about 8-17 updates."""
        match_id = map.get("matchid")
        if match_id is None or match_id == self._ended_match_id:
            return
        self._ended_match_id = match_id
        self._bus.emit(GAME_ENDED_KEY, GameEnded(match_id, provider.get("timestamp")))

    def set_compiled_rules(self, compiled_rules: CompiledRules) -> None:
        """Swap in freshly compiled rules (config reload). Monitors hold no state, so the next update
        is compared with the last one as usual."""
        self._compiled_rules = compiled_rules

    def version(self) -> int:
        return self._version

    def events(self) -> dict:
        """Debug view of the bus: total events published and, in --debug mode, the most recent ones (oldest first)."""
        return {
            "enabled": self._bus.history is not None,
            "published": self._bus.published,
            "recent": [
                {"key": e.key, "game_time": e.game_time, "clock_time": e.clock_time}
                for e in (self._bus.history or ())
            ],
        }

    def _log_abilities_once(self) -> None:
        if self._abilities_logged or not self.abilities:
            return
        lines = "\n".join(f"  {a.raw_name}" for a in self.abilities)
        logger.info(f"Hero abilities:\n{lines}")
        self._abilities_logged = True
