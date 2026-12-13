import json
from pathlib import Path

import pytest

from tools.build_benchmarks import percentile, share_below

FILE = Path(__file__).parent.parent / "src" / "config_ui" / "static" / "benchmarks.json"
SPREAD = [{"percentile": 0.1, "value": 1.0}, {"percentile": 0.5, "value": 3.0}, {"percentile": 0.99, "value": 10.0}]


def test_percentiles_are_read_between_the_listed_ones():
    assert percentile(SPREAD, 0.3) == pytest.approx(2.0)
    assert percentile(SPREAD, 0.01) == 1.0 and percentile(SPREAD, 1.0) == 10.0
    assert share_below(SPREAD, 2.0) == pytest.approx(0.3)
    assert share_below(SPREAD, 99) == 1.0


def test_every_hero_has_a_standard_for_both_roles():
    data = json.loads(FILE.read_text())
    assert data["minutes"] == sorted(data["minutes"]) and len(data["heroes"]) > 120
    for hero, entry in data["heroes"].items():
        assert entry["role"] in ("core", "support")
        for role in ("core", "support"):
            assert {len(v) for v in entry[role].values()} == {len(data["minutes"])}, hero
            assert entry[role]["lh"] == sorted(entry[role]["lh"]), hero  # never fewer last hits later on
        assert entry["core"]["lh"][-1] > entry["support"]["lh"][-1], hero
