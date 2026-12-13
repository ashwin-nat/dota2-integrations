"""Saving rules from the editor (/api/config)."""
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from src import sharing
from src.config_ui import setup_config_ui
from src.live import LiveMatch
from src.sound import SoundManager
from src.stats import StatsStore

RELOADS = web.AppKey("reloads", list)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sharing, "_settings", sharing.SharingSettings(name="Me"))
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"rules": [_rule("a")]}))
    app = web.Application()
    reloads: list = []
    app[RELOADS] = reloads
    setup_config_ui(app, rules, lambda config: bool(reloads.append(config)), SoundManager.__new__(SoundManager), StatsStore(), LiveMatch())
    return app


def _rule(id, event="HERO_KILLED", **action):
    return {"id": id, "monitor": {"type": "hero", "event": event}, "actions": [action] if action else []}


@pytest.mark.asyncio
async def test_a_save_returns_what_was_written_and_its_version(app, tmp_path):
    async with TestClient(TestServer(app)) as client:
        version = (await client.get("/api/config")).headers["ETag"]
        r = await client.put("/api/config", json={"rules": [_rule("a"), _rule("b")]}, headers={"If-Match": version})
        body = await r.json()
        assert r.status == 200 and len(app[RELOADS]) == 1
        assert body["config"] == json.loads((tmp_path / "rules.json").read_text())
        again = await client.get("/api/config")
        assert body["version"] == again.headers["ETag"] != version
        assert await again.json() == body["config"]


@pytest.mark.asyncio
async def test_a_save_from_an_outdated_tab_is_refused_with_the_newer_rules(app, tmp_path):
    async with TestClient(TestServer(app)) as client:
        old = (await client.get("/api/config")).headers["ETag"]
        newer = await (await client.put("/api/config", json={"rules": [_rule("a"), _rule("b")]})).json()
        r = await client.put("/api/config", json={"rules": [_rule("c")]}, headers={"If-Match": old})
        body = await r.json()
        assert r.status == 409
        assert body["config"] == newer["config"] and body["version"] == newer["version"]
        assert [x["id"] for x in json.loads((tmp_path / "rules.json").read_text())["rules"]] == ["a", "b"]
        assert len(app[RELOADS]) == 1


@pytest.mark.asyncio
async def test_a_bad_rule_is_named_by_its_position(app):
    """The editor uses it to save the other rules without it."""
    async with TestClient(TestServer(app)) as client:
        bad = _rule("b", type="webhook", endpoints=[{"url": "https://"}])
        r = await client.put("/api/config", json={"rules": [_rule("a"), bad]})
        assert r.status == 422
        assert [e["loc"][:2] for e in (await r.json())["errors"]] == [["rules", 1]]
        assert app[RELOADS] == []
