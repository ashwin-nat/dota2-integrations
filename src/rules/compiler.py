from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from src.rules.actions import ActionBinding, ActionExecutor
from src.rules.bus import EventBus
from src.rules.config import ActionType, Rule
from src.rules.monitor_base import EdgeMonitor, StateSnapshot
from src.rules.uses_monitor import UsesMonitor

logger = logging.getLogger(__name__)


@dataclass
class CompiledRules:
    """Every monitor built from rules.json, one per rule, in rule order, then the built-in ones."""
    monitors: list[EdgeMonitor] = field(default_factory=list)
    builtin: list[UsesMonitor] = field(default_factory=list)  # not from a rule (the stats' uses monitor)

    def evaluate_all(self, prev: StateSnapshot | None, curr: StateSnapshot) -> None:
        """Run every monitor against one update and the one before it (None at the start of a match)."""
        for monitor in (*self.monitors, *self.builtin):
            monitor.run(prev, curr)

    def evaluate_before_horn(self, prev: StateSnapshot | None, curr: StateSnapshot) -> None:
        """Run only the monitors that care about the pre-game clock."""
        for monitor in self.monitors:
            if monitor.runs_before_horn:
                monitor.run(prev, curr)

    def evaluate_after_game(self, prev: StateSnapshot | None, curr: StateSnapshot) -> None:
        """Run only the monitors that care about the match's result."""
        for monitor in self.monitors:
            if monitor.runs_after_game:
                monitor.run(prev, curr)

    def counts(self) -> dict[str, int]:
        """Number of monitors per monitor type, for the startup log."""
        return dict(Counter(m.type.value for m in self.monitors))


def compile_rules(
    rules: list[Rule],
    bus: EventBus,
    executors: Mapping[ActionType, ActionExecutor[Any]],
) -> CompiledRules:
    """Build one monitor per rule, register its enabled actions on the executors, and subscribe them.
    The built-in uses monitor (stats) is always added, in `builtin`.

    Every rule publishes under its trigger's event key, so each key has exactly one monitor and
    one list of actions. `RulesConfig` rejects two rules on one trigger, but rules built in code
    skip that check, so a repeated trigger is skipped here with a warning (the first rule wins).
    """
    compiled = CompiledRules()
    seen_keys: set[str] = set()

    for rule in rules:
        m = rule.monitor
        actions = [a for a in rule.actions if a.enabled]
        if not actions:
            continue
        key = m.event_key
        if key in seen_keys:
            logger.warning(f"Skipping a second rule on {key}: only the first rule on a trigger is used")
            continue
        seen_keys.add(key)
        monitor = m.build(bus, rule)
        compiled.monitors.append(monitor)
        for action in actions:
            executors[action.type].register(
                key, ActionBinding(key, m.type, m.event, action)
            )

    # Built in, for the stats: publishes every spell and item use (no actions, not in rules.json)
    compiled.builtin.append(UsesMonitor(bus))

    for executor in executors.values():
        for key in executor.keys():
            bus.subscribe(key, executor.on_event)

    return compiled
