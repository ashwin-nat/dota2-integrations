from src.live import LiveMatch
from src.rules.actions.sound import ClipPlayed
from src.rules.bus import Event, EventType
from src.rules.uses_monitor import ABILITY, Use
from src.state.events import ChatChannel, ChatMessage, ChatTranslated

OFFSET = 200  # game_time minus the in-game clock


def _payload(clock, matchid="42", state="GAME_IN_PROGRESS", team="dire", **player):
    return {
        "map": {"matchid": matchid, "game_state": f"DOTA_GAMERULES_STATE_{state}", "clock_time": clock,
                "game_time": clock + OFFSET, "radiant_score": 1, "dire_score": 2},
        "player": {"steamid": "765", "name": "me", "team_name": team, "team_slot": 2, "gpm": 400, "xpm": 500, "kills": 1, **player},
        "hero": {"name": "npc_dota_hero_axe", "level": 3},
        "items": {"slot0": {"name": "item_dc_blink", "cooldown": 4}, "slot1": {"name": "empty"}, "stash0": {"name": "item_tango"}},
    }


def _event(payload, match_id="42", initial=False):
    return Event("k", EventType.STARTED, 1, 1, payload=payload, initial=initial, match_id=match_id)


def test_nothing_to_show_before_a_match():
    live = LiveMatch()
    assert live.view() == {"age": None, "in_match": False, "downloading": [], "match": None}
    live.update({"provider": {"name": "Dota 2"}})  # the menu
    assert live.view()["age"] is not None and live.view()["match"] is None


def test_shows_the_current_match_without_account_details():
    live = LiveMatch()
    live.update(_payload(90))
    live.on_use(_event(Use(ABILITY, "axe_berserkers_call", "axe")))
    live.on_use(_event(Use(ABILITY, "axe_berserkers_call", "axe"), initial=True))
    live.on_clip_played(_event(ClipPlayed("media/a.mp3", "r")))
    match = live.view()["match"]
    assert match["me"] == 7  # third on Dire
    assert match["items"] == [{"slot": "slot0", "name": "item_blink", "cooldown": 4, "charges": None}]
    assert match["ability"] == {"axe_berserkers_call": 1} and match["clip"] == {"media/a.mp3": 1}
    assert match["sounds"] == [(1, "media/a.mp3", "r")]
    assert "steamid" not in match["player"] and match["player"]["name"] == "me"


def test_the_last_match_stays_until_the_next_one():
    live = LiveMatch()
    live.update(_payload(90))
    live.update({})
    view = live.view()
    assert not view["in_match"] and view["match"]["map"]["matchid"] == "42"
    live.on_chat(_event(ChatMessage(5, 1, ChatChannel.ALL, "glhf"), match_id="43"))  # arrives just before its first update
    live.update(_payload(-60, matchid="43", state="PRE_GAME"))
    match = live.view()["match"]
    assert match["map"]["matchid"] == "43" and match["ability"] == {} and match["history"] == []
    assert [c["message"] for c in match["chat"]] == ["glhf"]


def test_a_new_demo_session_starts_over():
    live = LiveMatch()
    live.update(_payload(500, matchid="0"))
    live.on_use(_event(Use(ABILITY, "axe_berserkers_call", "axe"), match_id="0"))
    live.update(_payload(1, matchid="0"))
    assert live.view()["match"]["ability"] == {}


def test_chart_points_are_spaced_out_and_skip_the_first_minute():
    live = LiveMatch()
    for clock in range(0, 121):
        live.update(_payload(clock))
    assert [p[0] for p in live.view()["match"]["history"]] == [60, 75, 90, 105, 120]


def test_translation_joins_its_message():
    live = LiveMatch(lambda: ["es"])
    live.update(_payload(100))
    said = ChatMessage(OFFSET + 95, 1, ChatChannel.ALL, "привет всем")
    live.on_chat(_event(said))
    line = {"clock_time": 95, "player_id": 1, "channel": 11, "message": "привет всем"}
    assert live.view()["match"]["chat"] == [line | {"language": None, "translation": None}]
    live.on_chat_translated(_event(ChatTranslated(said, "ru", "hello everyone")))
    assert live.view()["match"]["chat"] == [line | {"language": "ru", "translation": "hello everyone"}]
    assert live.view()["downloading"] == ["es"]


def test_your_end_result_is_handed_over_once_at_post_game():
    ended = []
    live = LiveMatch(on_ended=ended.append)
    live.update(_payload(60))
    assert ended == []
    live.update(_payload(1800, state="POST_GAME", last_hits=200))
    live.update(_payload(1800, state="POST_GAME", last_hits=200))
    (details,) = ended
    assert details.matchid == "42" and details.data["player"]["last_hits"] == 200 and details.data["me"] == 7
    assert details.data["history"] == [(60, 400, 500)]
