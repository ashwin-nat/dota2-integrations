import pytest
from types import SimpleNamespace

from src.rules import compile_rules
from src.rules.actions import SoundExecutor, WebhookExecutor
from src.rules.bus import EventBus
from src.rules.config import ActionType
from src.rules.monitor_base import StateSnapshot
from src.state.items import parse_items
from tests.helpers import Probe, feed, new_match, sound, validate_rules


def _webhook(enabled=True):
    return {"type": "webhook", "endpoints": [{"url": "http://localhost/x"}], "enabled": enabled}


def _executors():
    return {
        ActionType.PLAY_SOUND: SoundExecutor(sound=None, bus=EventBus()),
        ActionType.WEBHOOK: WebhookExecutor(),
    }


def _setup(rules):
    """Compile the rules; the probe records what every rule publishes."""
    executors = _executors()
    bus = EventBus()
    config = validate_rules(rules)
    compiled = compile_rules(config.rules, bus, executors)
    return compiled, bus, Probe(bus, [r.id for r in config.rules]), executors


def _hero_rule(rule_id, event, actions):
    return {"id": rule_id, "monitor": {"type": "hero", "event": event}, "actions": actions}


def _hero_snap(alive):
    return StateSnapshot(None, None, SimpleNamespace(alive=alive), None)


def test_one_monitor_per_rule_and_actions_on_the_right_executors():
    compiled, _, _, executors = _setup([
        _hero_rule("killed", "HERO_KILLED", [sound(), _webhook()]),
        _hero_rule("respawned", "HERO_RESPAWNED", [sound()]),
    ])
    assert len(compiled.monitors) == 2
    assert compiled.counts() == {"hero": 2}
    assert sorted(executors[ActionType.PLAY_SOUND].keys()) == ["killed", "respawned"]
    assert list(executors[ActionType.WEBHOOK].keys()) == ["killed"]


def test_rules_without_enabled_actions_are_skipped():
    compiled, _, _, executors = _setup([
        _hero_rule("off", "HERO_KILLED", [sound(enabled=False)]),
        _hero_rule("empty", "HERO_RESPAWNED", []),
    ])
    assert compiled.monitors == []
    assert list(executors[ActionType.PLAY_SOUND].keys()) == []


def test_disabled_actions_are_not_registered():
    _, _, _, executors = _setup([_hero_rule("mixed", "HERO_KILLED", [sound(enabled=False), _webhook()])])
    assert list(executors[ActionType.PLAY_SOUND].keys()) == []
    assert list(executors[ActionType.WEBHOOK].keys()) == ["mixed"]


def test_end_to_end_a_rule_fires_once():
    compiled, bus, probe, _ = _setup([_hero_rule("killed", "HERO_KILLED", [sound()])])
    feed(compiled, _hero_snap(True))   # first look: only records
    feed(compiled, _hero_snap(False))  # dies
    feed(compiled, _hero_snap(True))   # respawns
    assert probe.count == 1


def test_a_new_match_has_no_previous_update():
    compiled, _, probe, _ = _setup([_hero_rule("killed", "HERO_KILLED", [sound()])])
    feed(compiled, _hero_snap(True))
    new_match(compiled)
    feed(compiled, _hero_snap(False))  # nothing to compare with: no fire
    assert probe.count == 0


def test_every_monitor_does_nothing_when_its_snapshot_part_is_missing():
    rules = [
        {"id": "i", "monitor": {"type": "item", "target": "item_bkb", "event": "COOLDOWN_READY"}, "actions": [sound()]},
        {"id": "bkb", "monitor": {"type": "item", "target": "item_black_king_bar", "event": "COOLDOWN_STARTED"}, "actions": [sound()]},
        {"id": "ib", "monitor": {"type": "item", "target": "item_blink", "event": "ITEM_LOST"}, "actions": [sound()]},
        {"id": "w", "monitor": {"type": "item", "target": "item_ward_sentry", "event": "COOLDOWN_STARTED"}, "actions": [sound()]},
        {"id": "m", "monitor": {"type": "midas", "event": "CHARGED"}, "actions": [sound()]},
        {"id": "mo", "monitor": {"type": "midas", "event": "OVERCHARGED"}, "actions": [sound()]},
        {"id": "b", "monitor": {"type": "blink", "event": "COOLDOWN_STARTED"}, "actions": [sound()]},
        {"id": "h", "monitor": {"type": "hero", "event": "HERO_KILLED"}, "actions": [sound()]},
        {"id": "a", "monitor": {"type": "ability", "target": "x", "event": "COOLDOWN_STARTED"}, "actions": [sound()]},
        {"id": "p", "monitor": {"type": "periodic", "period": 30}, "actions": [sound()]},
        {"id": "hi", "monitor": {"type": "hero_int", "field": "buyback_cooldown"}, "actions": [sound()]},
        {"id": "hb", "monitor": {"type": "hero_buff", "buff": "modifier_x", "event": "STACK_LOST"}, "actions": [sound()]},
        {"id": "mp", "monitor": {"type": "map", "event": "PAUSED"}, "actions": [sound()]},
    ]
    compiled, bus, probe, _ = _setup(rules)
    assert len(compiled.monitors) == len(rules)
    feed(compiled, StateSnapshot(None, None, None, None))
    assert probe.count == 0


def test_two_rules_on_the_same_trigger_each_fire_their_own_actions_once():
    compiled, _, probe, _ = _setup([
        _hero_rule("first", "HERO_KILLED", [sound()]),
        _hero_rule("second", "HERO_KILLED", [sound()]),
    ])
    assert len(compiled.monitors) == 2
    feed(compiled, _hero_snap(True))
    feed(compiled, _hero_snap(False))
    assert sorted(probe.keys) == ["first", "second"]


def test_compile_skips_a_repeated_rule_id_and_keeps_the_first(caplog):
    # Rules built in code skip RulesConfig's duplicate-id check
    first = validate_rules([_hero_rule("same", "HERO_KILLED", [sound()])]).rules
    second = validate_rules([_hero_rule("same", "HERO_RESPAWNED", [sound()])]).rules
    bus = EventBus()
    with caplog.at_level("WARNING"):
        compiled = compile_rules(first + second, bus, _executors())
    probe = Probe(bus, ["same"])
    assert len(compiled.monitors) == 1
    assert "Skipping rule 'same'" in caplog.text
    feed(compiled, _hero_snap(True))
    feed(compiled, _hero_snap(False))  # the first rule (HERO_KILLED) is the one that was kept
    assert probe.count == 1


def _clock_snap(clock):
    return StateSnapshot(None, None, None, SimpleNamespace(clock_time=clock))


def _once_rule(time):
    return {"id": "once", "monitor": {"type": "once", "time": time}, "actions": [sound()]}


def test_once_fires_a_single_time_when_the_clock_reaches_it():
    compiled, _, probe, _ = _setup([_once_rule(300)])
    for clock in (298, 299, 300, 301, 302):
        feed(compiled, _clock_snap(clock))
    assert probe.count == 1


def test_once_fires_when_a_gap_in_updates_skips_past_it():
    compiled, _, probe, _ = _setup([_once_rule(300)])
    feed(compiled, _clock_snap(290))
    feed(compiled, _clock_snap(310))
    assert probe.count == 1


def test_once_can_target_before_the_horn():
    compiled, _, probe, _ = _setup([_once_rule(-30)])
    feed(compiled, _clock_snap(-31))
    feed(compiled, _clock_snap(-30))
    assert probe.count == 1


def test_once_does_not_fire_when_joining_after_its_time():
    compiled, _, probe, _ = _setup([_once_rule(300)])
    feed(compiled, _clock_snap(300))
    feed(compiled, _clock_snap(301))
    assert probe.count == 0


def test_once_fires_again_in_the_next_match():
    compiled, _, probe, _ = _setup([_once_rule(300)])
    feed(compiled, _clock_snap(299))
    feed(compiled, _clock_snap(300))
    new_match(compiled)
    probe.keys.clear()
    feed(compiled, _clock_snap(299))
    feed(compiled, _clock_snap(300))
    assert probe.count == 1


def _ability_snap(cooldown):
    from src.state.abilities import Abilities, Ability

    ability = Ability("ability1", "bristleback_quill_spray", "bristleback_quill_spray", 4, cooldown == 0, False, False,
                      cooldown, 0, False)
    return StateSnapshot(None, Abilities({"ability1": ability}), None, None)


def test_ability_recast_fires_without_a_zero_cooldown_frame():
    # Frames ~1 s apart and a 3 s cooldown: recasting at once reads 1 -> 3, never 0.
    compiled, bus, _, _ = _setup([
        {"id": "q", "monitor": {"type": "ability", "target": "bristleback_quill_spray",
                                "event": "COOLDOWN_STARTED"}, "actions": [sound()]},
    ])
    published = []
    bus.subscribe("q", lambda event: published.append(event))
    for cooldown in (0, 3, 2, 1, 3, 2, 1, 3):
        feed(compiled, _ability_snap(cooldown))
    assert len(published) == 3


def test_charge_of_darkness_fires_once_on_cast_not_on_arrival():
    # recordings/charge_trigger_twice_bug.jsonl: the cast reads 22, the arrival restarts the
    # running cooldown (16 -> 22). That rise is not a cast. Short charge: 22 -> 22, no rise.
    from src.state.abilities import Abilities, Ability

    def frame(cooldown):
        a = Ability("ability0", "spirit_breaker_charge_of_darkness", "spirit_breaker_charge_of_darkness", 1, cooldown == 0, False, True,
                    cooldown, 23, False)
        return StateSnapshot(None, Abilities({"ability0": a}), None, None)

    target = ["spirit_breaker_charge_of_darkness"]
    long = [0, 22, 21, 20, 19, 18, 16, 22, 21, 20, 0, 22]
    assert _ability_starts(target, [frame(c) for c in long]) == {target[0]: 2}
    short = [0, 22, 22, 21, 19]
    assert _ability_starts(target, [frame(c) for c in short]) == {target[0]: 1}


def test_charge_based_ability_fires_when_a_charge_is_spent():
    # Shrapnel keeps cooldown at 0; casting only lowers `charges`, regen raises them.
    from src.state.abilities import Abilities, ChargeAbility

    def frame(charges):
        a = ChargeAbility("ability0", "sniper_shrapnel", "sniper_shrapnel", 4, charges > 0, False, True, 0, 0, False,
                    charges, 3, 0 if charges == 3 else 20)
        return StateSnapshot(None, Abilities({"ability0": a}), None, None)

    frames = [frame(c) for c in (3, 3, 2, 2, 1, 2, 2, 3, 3, 2)]
    assert _ability_starts(["sniper_shrapnel"], frames) == {"sniper_shrapnel": 3}


def _slots_snap(*slots):
    """One frame of abilities from (name, cooldown) or (name, cooldown, max_cooldown), in slot order."""
    from src.state.abilities import parse_abilities

    return StateSnapshot(None, parse_abilities({
        f"ability{i}": dict(name=slot[0], level=1, can_cast=slot[1] == 0, passive=False, ability_active=True,
                            cooldown=slot[1], max_cooldown=slot[2] if len(slot) > 2 else 0, ultimate=False)
        for i, slot in enumerate(slots)
    }), None, None)


def _laguna_snap(level, cooldown, max_cooldown=70):
    """One frame with Lina's Laguna Blade at a level and cooldown."""
    from src.state.abilities import parse_abilities

    return StateSnapshot(None, parse_abilities({"ability5": dict(
        name="lina_laguna_blade", level=level, can_cast=level > 0 and cooldown == 0, passive=False,
        ability_active=True, cooldown=cooldown, max_cooldown=max_cooldown, ultimate=True)}), None, None)


def test_an_ability_learned_and_cast_between_two_updates_fires():
    # Lina reaches 6, learns Laguna Blade and casts it before the next update: it is first seen
    # learned and already on its full cooldown
    frames = [_laguna_snap(0, 0), _laguna_snap(1, 70), _laguna_snap(1, 69), _laguna_snap(1, 68)]
    assert _ability_starts(["lina_laguna_blade"], frames) == {"lina_laguna_blade": 1}


def test_an_ability_learned_without_a_cast_does_not_fire():
    frames = [_laguna_snap(0, 0), _laguna_snap(1, 0), _laguna_snap(1, 0)]
    assert _ability_starts(["lina_laguna_blade"], frames) == {"lina_laguna_blade": 0}


def _ability_starts(targets, frames):
    """Run ability monitors for each target over the frames; return how often each fired."""
    compiled, bus, _, _ = _setup([
        {"id": t, "monitor": {"type": "ability", "target": t, "event": "COOLDOWN_STARTED"},
         "actions": [sound()]}
        for i, t in enumerate(targets)
    ])
    counts = dict.fromkeys(targets, 0)
    for t in targets:
        bus.subscribe(t, lambda e, t=t: counts.__setitem__(t, counts[t] + 1))
    for frame in frames:
        feed(compiled, frame)
    return counts


def test_invoker_eviction_does_not_fire_the_evicted_spell():
    # Invoked spells enter slot 3 and shift to slot 4; a third invoke evicts the oldest.
    orbs = [("invoker_quas", 0), ("invoker_wex", 0), ("invoker_exort", 0)]
    frames = [
        _slots_snap(*orbs, ("invoker_empty1", 0), ("invoker_empty2", 0), ("invoker_invoke", 0)),
        _slots_snap(*orbs, ("invoker_tornado", 0), ("invoker_empty1", 0), ("invoker_invoke", 0)),
        _slots_snap(*orbs, ("invoker_chaos_meteor", 0), ("invoker_tornado", 0), ("invoker_invoke", 0)),
        _slots_snap(*orbs, ("invoker_deafening_blast", 0), ("invoker_chaos_meteor", 0), ("invoker_invoke", 0)),
        _slots_snap(*orbs, ("invoker_ice_wall", 0), ("invoker_deafening_blast", 0), ("invoker_invoke", 0)),
    ]
    counts = _ability_starts(["invoker_tornado", "invoker_chaos_meteor", "invoker_deafening_blast"], frames)
    assert counts == {"invoker_tornado": 0, "invoker_chaos_meteor": 0, "invoker_deafening_blast": 0}


def test_invoker_spell_still_fires_when_cast_after_shifting_slots():
    orbs = [("invoker_quas", 0), ("invoker_wex", 0), ("invoker_exort", 0)]
    frames = [
        _slots_snap(*orbs, ("invoker_tornado", 0), ("invoker_empty1", 0)),
        _slots_snap(*orbs, ("invoker_chaos_meteor", 0), ("invoker_tornado", 0)),
        _slots_snap(*orbs, ("invoker_chaos_meteor", 0), ("invoker_tornado", 30)),
    ]
    assert _ability_starts(["invoker_tornado"], frames) == {"invoker_tornado": 1}


def _invoker_frame(clock, *spells):
    """Invoker's slots at a game clock time; spells are (name, cooldown, max_cooldown)."""
    from src.state.abilities import Abilities, Ability

    slots = [("invoker_quas", 0, 0), ("invoker_wex", 0, 0), ("invoker_exort", 0, 0), *spells]
    return StateSnapshot(None, Abilities({
        f"ability{i}": Ability(f"ability{i}", name, name, 1, cd == 0, False, True, cd, max_cd, False)
        for i, (name, cd, max_cd) in enumerate(slots)
    }), None, SimpleNamespace(clock_time=clock, matchid="1"))


def test_invoker_spell_invoked_and_cast_between_frames_fires():
    # Alacrity is invoked and cast within one ~1 s gap: it first shows up already on cooldown
    frames = [
        _invoker_frame(91, ("invoker_sun_strike", 22, 24), ("invoker_cold_snap", 10, 14)),
        _invoker_frame(92, ("invoker_alacrity", 15, 16), ("invoker_sun_strike", 21, 24)),
        _invoker_frame(93, ("invoker_alacrity", 14, 16), ("invoker_sun_strike", 19, 24)),
    ]
    assert _ability_starts(["invoker_alacrity"], frames) == {"invoker_alacrity": 1}


def test_reinvoking_a_spell_still_on_cooldown_does_not_fire():
    frames = [
        _invoker_frame(100, ("invoker_tornado", 0, 0), ("invoker_emp", 0, 0)),
        _invoker_frame(110, ("invoker_emp", 0, 0), ("invoker_alacrity", 0, 0)),
        _invoker_frame(111, ("invoker_tornado", 7, 28), ("invoker_emp", 0, 0)),  # cast long ago
    ]
    assert _ability_starts(["invoker_tornado"], frames) == {"invoker_tornado": 0}


def test_reinvoking_right_after_casting_does_not_fire_twice():
    frames = [
        _invoker_frame(200, ("invoker_sun_strike", 0, 0), ("invoker_emp", 0, 0)),
        _invoker_frame(201, ("invoker_sun_strike", 23, 24), ("invoker_emp", 0, 0)),  # cast
        _invoker_frame(202, ("invoker_emp", 0, 0), ("invoker_alacrity", 0, 0)),  # evicted
        _invoker_frame(203, ("invoker_sun_strike", 22, 24), ("invoker_emp", 0, 0)),  # back, same cooldown
    ]
    assert _ability_starts(["invoker_sun_strike"], frames) == {"invoker_sun_strike": 1}


def test_spell_already_on_cooldown_in_the_first_frame_does_not_fire():
    # The app was started, or joined, while the spell was cooling down
    frames = [_invoker_frame(300, ("invoker_alacrity", 15, 16), ("invoker_emp", 0, 0))]
    assert _ability_starts(["invoker_alacrity"], frames) == {"invoker_alacrity": 0}


KEZ_KATANA = [("kez_echo_slash", 0), ("kez_grappling_claw", 0), ("kez_kazurai_katana", 0),
              ("kez_switch_weapons", 0), ("kez_raptor_dance", 0)]
KEZ_SAI = [("kez_falcon_rush", 0), ("kez_talon_toss", 0), ("kez_shodo_sai", 0),
           ("kez_switch_weapons", 0), ("kez_ravens_veil", 0)]


def test_kez_stance_switch_does_not_fire_hidden_abilities():
    # Switching stance renames four slots at once; none of those are casts.
    frames = [_slots_snap(*KEZ_KATANA), _slots_snap(*KEZ_SAI), _slots_snap(*KEZ_KATANA)]
    counts = _ability_starts(["kez_raptor_dance", "kez_ravens_veil", "kez_echo_slash", "kez_falcon_rush"], frames)
    assert not any(counts.values())


def test_kez_cast_in_stance_fires_once():
    cast = [("kez_echo_slash", 0), ("kez_grappling_claw", 0), ("kez_kazurai_katana", 6),
            ("kez_switch_weapons", 0), ("kez_raptor_dance", 0)]
    frames = [_slots_snap(*KEZ_KATANA), _slots_snap(*cast), _slots_snap(*KEZ_SAI)]
    counts = _ability_starts(["kez_kazurai_katana", "kez_raptor_dance"], frames)
    assert counts == {"kez_kazurai_katana": 1, "kez_raptor_dance": 0}


def test_in_place_transform_fires_once_and_the_revert_does_not():
    ready = [("centaur_work_horse", 0), ("centaur_stomp", 0)]
    mounted = [("centaur_mount", 0), ("centaur_stomp", 0)]
    cooling = [("centaur_work_horse", 20), ("centaur_stomp", 0)]
    frames = [_slots_snap(*ready), _slots_snap(*mounted), _slots_snap(*mounted),
              _slots_snap(*cooling), _slots_snap(*cooling)]
    assert _ability_starts(["centaur_work_horse"], frames) == {"centaur_work_horse": 1}


def test_a_transform_lasting_one_update_fires_once_even_back_at_full_cooldown():
    # recordings/centaur_demo_test.jsonl: mounted for one update, then Work Horse is back at 35/36.
    # Coming back near its full cooldown looks like Invoker invoking a spell already cast.
    frames = [_slots_snap(("centaur_stomp", 0, 0), ("centaur_work_horse", 0, 36)),
              _slots_snap(("centaur_stomp", 0, 0), ("centaur_mount", 0, 0)),
              _slots_snap(("centaur_stomp", 0, 0), ("centaur_work_horse", 35, 36)),
              _slots_snap(("centaur_stomp", 0, 0), ("centaur_work_horse", 34, 36))]
    assert _ability_starts(["centaur_work_horse"], frames) == {"centaur_work_horse": 1}


def test_work_horse_restarting_its_cooldown_when_it_ends_does_not_fire():
    # recordings/centaur_demo_test.jsonl: cast at clock 124 (slot shows centaur_mount), and the
    # cooldown restarts 30 -> 35 when the effect ends at 131. That rise is not a cast.
    frames = [_slots_snap(("centaur_work_horse", 0)), _slots_snap(("centaur_mount", 0))]
    frames += [_slots_snap(("centaur_work_horse", cd)) for cd in (35, 34, 33, 32, 31, 30, 35, 34, 0)]
    frames += [_slots_snap(("centaur_mount", 0)), _slots_snap(("centaur_work_horse", 35))]
    assert _ability_starts(["centaur_work_horse"], frames) == {"centaur_work_horse": 2}


LARGO_NORMAL = [("largo_catchy_lick", 0), ("largo_frogstomp", 0), ("largo_croak_of_genius", 0),
                ("largo_amphibian_rhapsody", 0)]
LARGO_SONGS = [("largo_song_fight_song", 0), ("largo_song_double_time", 0),
               ("largo_song_good_vibrations", 0), ("largo_amphibian_rhapsody", 0)]


def test_largo_song_mode_switch_does_not_fire_hidden_abilities():
    # Amphibian Rhapsody renames three slots at once, and back again.
    frames = [_slots_snap(*LARGO_NORMAL), _slots_snap(*LARGO_SONGS), _slots_snap(*LARGO_NORMAL)]
    counts = _ability_starts(
        ["largo_catchy_lick", "largo_frogstomp", "largo_croak_of_genius",
         "largo_song_fight_song", "largo_song_double_time", "largo_song_good_vibrations"],
        frames,
    )
    assert not any(counts.values())


def test_largo_songs_share_a_cooldown_and_each_fires_once():
    on_cooldown = [(name, 1) for name, _ in LARGO_SONGS[:3]] + [LARGO_SONGS[3]]
    frames = [_slots_snap(*LARGO_NORMAL), _slots_snap(*LARGO_SONGS), _slots_snap(*on_cooldown),
              _slots_snap(*on_cooldown), _slots_snap(*LARGO_SONGS)]
    songs = [name for name, _ in LARGO_SONGS[:3]]
    assert _ability_starts(songs, frames) == dict.fromkeys(songs, 1)


def test_largo_rhapsody_fires_when_it_reverts_onto_cooldown():
    reverted = LARGO_NORMAL[:3] + [("largo_amphibian_rhapsody", 2)]
    frames = [_slots_snap(*LARGO_NORMAL), _slots_snap(*LARGO_SONGS), _slots_snap(*reverted)]
    assert _ability_starts(["largo_amphibian_rhapsody"], frames) == {"largo_amphibian_rhapsody": 1}
def _stun_rule(value=True):
    return {"id": "s", "monitor": {"type": "hero_bool", "field": "stunned", "value": value}, "actions": [sound()]}


def _flag_snap(stunned):
    return StateSnapshot(None, None, SimpleNamespace(stunned=stunned), None)


def test_hero_bool_is_active_from_the_change_until_it_changes_back():
    compiled, _, probe, _ = _setup([_stun_rule()])
    feed(compiled, _flag_snap(True))    # first look: only records
    feed(compiled, _flag_snap(False))
    feed(compiled, _flag_snap(True))    # becomes stunned
    feed(compiled, _flag_snap(False))   # ends
    assert probe.count == 1
def test_hero_bool_rejects_unknown_and_alive_fields():
    for bad in ("alive", "health", "nope"):
        rule = {"id": "s", "monitor": {"type": "hero_bool", "field": bad}, "actions": [sound()]}
        try:
            validate_rules([rule])
        except ValueError:
            continue
        raise AssertionError(f"{bad} was accepted")


def test_hero_bool_event_is_serialized_for_the_editor():
    rule = {"id": "s", "monitor": {"type": "hero_bool", "field": "aghanims_shard", "value": True}, "actions": [sound()]}
    dumped = validate_rules([rule]).model_dump(mode="json")["rules"][0]["monitor"]
    assert dumped["event"] == "AGHANIMS_SHARD_TRUE"
    # the editor sends `event` back along with field/value; it is accepted and recomputed
    validate_rules([{**rule, "monitor": dumped}])


def _buyback_rule():
    return {"id": "bb", "monitor": {"type": "hero_int", "field": "buyback_cooldown"}, "actions": [sound()]}


def _bb_snap(cooldown):
    return StateSnapshot(None, None, SimpleNamespace(buyback_cooldown=cooldown), None)


def test_hero_int_buyback_fires_once_on_the_rise_and_ends_next_frame():
    # Real Huskar and Vishnu games: buyback_cooldown went 0 -> 3066 / 3079 (a game-time stamp, not a
    # countdown) in the frame the buyback was bought, and then stayed at that value.
    compiled, _, probe, _ = _setup([_buyback_rule()])
    for cooldown in (0, 0, 0, 3066, 3066, 3066):
        feed(compiled, _bb_snap(cooldown))
    assert probe.count == 1
def test_hero_int_does_not_fire_on_first_frame_or_when_value_falls():
    compiled, _, probe, _ = _setup([_buyback_rule()])
    feed(compiled, _bb_snap(3066))   # joined with the buyback already used: only records
    feed(compiled, _bb_snap(3066))
    feed(compiled, _bb_snap(0))      # cooldown over
    assert probe.count == 0


def test_hero_int_does_not_fire_across_a_missing_hero_or_field():
    compiled, _, probe, _ = _setup([_buyback_rule()])
    feed(compiled, _bb_snap(0))
    feed(compiled, _bb_snap(None))
    feed(compiled, StateSnapshot(None, None, None, None))
    feed(compiled, _bb_snap(3066))   # the update before had no hero: the comparison is lost
    assert probe.count == 0


def test_hero_int_does_not_compare_across_matches():
    compiled, _, probe, _ = _setup([_buyback_rule()])
    feed(compiled, _bb_snap(0))
    new_match(compiled)
    feed(compiled, _bb_snap(3066))   # first frame of a new match: nothing to compare with
    assert probe.count == 0


def test_hero_int_rejects_non_number_fields_and_serializes_its_event():
    for bad in ("stunned", "name", "nope"):
        rule = {"id": "s", "monitor": {"type": "hero_int", "field": bad}, "actions": [sound()]}
        try:
            validate_rules([rule])
        except ValueError:
            continue
        raise AssertionError(f"{bad} was accepted")
    dumped = validate_rules([_buyback_rule()]).model_dump(mode="json")["rules"][0]["monitor"]
    assert dumped["event"] == "BUYBACK_COOLDOWN_RISES"
    validate_rules([{**_buyback_rule(), "monitor": dumped}])


def _buff_rule(buff, event="STACK_GAINED"):
    return {"id": "hb", "monitor": {"type": "hero_buff", "buff": buff, "event": event}, "actions": [sound()]}


def _buff_snap(buffs):
    return StateSnapshot(None, None, SimpleNamespace(permanent_buffs=buffs), None)


def _buff_calls(rule, frames):
    compiled, _, probe, _ = _setup([rule])
    for buffs in frames:
        feed(compiled, _buff_snap(buffs))
    return probe.count


_TIDE = "modifier_tidehunter_leviathans_catch_counter"
_MUERTA = "modifier_muerta_supernatural"


def test_hero_buff_tidehunter_fires_on_each_new_stack_and_not_on_the_reset():
    # vishnu_test: {} -> 1 at 1837 s, 1 -> 2 at 2069 s, then {} again at the next match
    # (the key vanishes, so a drop to 0), then 1 again in that match.
    frames = [{}, {}, {_TIDE: 1}, {_TIDE: 1}, {_TIDE: 2}, {_TIDE: 2}, {}, {_TIDE: 1}]
    calls = _buff_calls(_buff_rule(_TIDE), frames)
    assert calls == 3


def test_hero_buff_muerta_gained_and_lost_are_separate_rules():
    # muerta recording: 0 -> 1 -> 2 -> 1 (665 s) ... 4 -> 2 (1206 s) ... 4 -> 6 (1763 s)
    frames = [{_MUERTA: 0}, {_MUERTA: 1}, {_MUERTA: 2}, {_MUERTA: 1}, {_MUERTA: 4}, {_MUERTA: 2}, {_MUERTA: 6}]
    gained = _buff_calls(_buff_rule(_MUERTA), frames)
    lost = _buff_calls(_buff_rule(_MUERTA, "STACK_LOST"), frames)
    assert gained == 4   # 0>1, 1>2, 1>4, 2>6
    assert lost == 2     # 2>1, 4>2


def test_hero_buff_first_frame_missing_hero_and_other_buffs_do_not_fire():
    rule = _buff_rule(_MUERTA)
    assert _buff_calls(rule, [{_MUERTA: 15}, {_MUERTA: 15}]) == 0        # joined mid-match
    assert _buff_calls(rule, [{}, {_TIDE: 3}]) == 0                      # a different buff
    compiled, _, probe, _ = _setup([rule])
    feed(compiled, _buff_snap({_MUERTA: 1}))
    feed(compiled, StateSnapshot(None, None, None, None))
    feed(compiled, _buff_snap({_MUERTA: 2}))                       # comparison lost across the gap
    assert probe.count == 0


def test_hero_buff_does_not_compare_across_matches():
    compiled, _, probe, _ = _setup([_buff_rule(_MUERTA)])
    feed(compiled, _buff_snap({_MUERTA: 1}))
    new_match(compiled)
    feed(compiled, _buff_snap({_MUERTA: 5}))   # first frame of a new match: nothing to compare with
    assert probe.count == 0


def test_hero_buff_config_round_trips_and_needs_a_buff():
    good = _buff_rule(_MUERTA, "STACK_LOST")
    dumped = validate_rules([good]).model_dump(mode="json")["rules"][0]["monitor"]
    assert dumped == good["monitor"]
    bad = {**good, "monitor": {"type": "hero_buff", "event": "STACK_LOST"}}
    try:
        validate_rules([bad])
    except ValueError:
        return
    raise AssertionError("a hero_buff rule without a buff was accepted")


# Real ward frames (enemy_torm_ad t=1113-1121, ad_snap_buyback t=446-450, soundbo.log 2026-11-22):
# a use shows cooldown 1 / max_cooldown 1 for a frame or two, then max_cooldown stays 1 at
# cooldown 0 for as long as the ward is held. The generic item monitor read that as a cast on
# every frame.
def _ward_snap(name, cooldown, max_cooldown, charges=1, present=True):
    from src.state.items import SingleChargeItem
    item = SingleChargeItem(
        slot_id="slot0", name=name, purchaser=0, item_level=1, can_cast=cooldown == 0,
        cooldown=cooldown, max_cooldown=max_cooldown, passive=False, item_charges=charges, charges=charges,
    )
    items = SimpleNamespace(find=lambda n: item if present and n == name else None)
    return StateSnapshot(items, None, None, None)


def _ward_starts(name, frames):
    compiled, _, probe, _ = _setup([
        {"id": "w", "monitor": {"type": "item", "target": name, "event": "COOLDOWN_STARTED"}, "actions": [sound()]},
    ])
    for frame in frames:
        feed(compiled, frame)
    return probe.count


def test_ward_fires_once_on_use_and_not_every_frame_after():
    for name in ("item_ward_observer", "item_ward_sentry", "item_ward_dispenser"):
        frames = [_ward_snap(name, 0, 0, 2)] * 3 + [
            _ward_snap(name, 1, 1, 1),   # placed
            _ward_snap(name, 0, 1, 1),   # max_cooldown stays 1 from here on
        ] + [_ward_snap(name, 0, 1, 1)] * 10
        assert _ward_starts(name, frames) == 1, name


def test_ward_stuck_max_cooldown_alone_never_fires():
    # Joined mid-match holding a ward in the 0 / 1 state (the 2026-11-22 loop)
    assert _ward_starts("item_ward_observer", [_ward_snap("item_ward_observer", 0, 1)] * 20) == 0


def test_last_charge_ward_fires_once_even_though_charges_do_not_drop():
    name = "item_ward_observer"
    frames = [_ward_snap(name, 0, 0)] * 2 + [_ward_snap(name, 1, 1)] * 2 + [
        _ward_snap(name, 0, 0), _ward_snap(name, 0, 0, present=False)]
    assert _ward_starts(name, frames) == 1


def test_ward_fires_again_for_the_next_use():
    name = "item_ward_observer"
    frames = [_ward_snap(name, 0, 0, 2), _ward_snap(name, 1, 1, 1), _ward_snap(name, 0, 1, 1),
              _ward_snap(name, 1, 1, 0), _ward_snap(name, 0, 1, 0)]
    assert _ward_starts(name, frames) == 2


def test_parse_hero_reads_permanent_buffs_stack_counts():
    from src.state.hero import parse_hero
    base = {"id": 1, "name": "npc_dota_hero_muerta"}
    assert parse_hero(base).permanent_buffs == {}
    raw = {**base, "permanent_buffs": {_MUERTA: {"stack_count": 3}, "modifier_item_aghanims_shard": {"stack_count": 0}}}
    assert parse_hero(raw).permanent_buffs == {_MUERTA: 3, "modifier_item_aghanims_shard": 0}


def _item_frame(name, cooldown, max_cooldown):
    """One frame with a single item in slot 0 (no charges)."""
    from src.state.items import parse_items

    return StateSnapshot(parse_items({"slot0": {
        "name": name, "purchaser": 0, "item_level": 1, "can_cast": cooldown == 0,
        "cooldown": cooldown, "max_cooldown": max_cooldown, "passive": False,
    }}), None, None, None)


def _item_uses(target, frames):
    compiled, _, probe, _ = _setup([
        {"id": "use", "monitor": {"type": "item", "target": target, "event": "COOLDOWN_STARTED"}, "actions": [sound()]},
    ])
    for frame in frames:
        feed(compiled, frame)
    return probe.count


@pytest.mark.parametrize("cooldown", [24, 23, 22])
def test_item_use_counts_when_the_first_update_is_up_to_two_seconds_late(cooldown):
    # Right after a use the game shows max_cooldown - 1, but the next update can land a second
    # later (max - 2), and some items show the full max (Meteor Hammer 24/24)
    frames = [_item_frame("item_meteor_hammer", 0, 0), _item_frame("item_meteor_hammer", cooldown, 24)]
    assert _item_uses("item_meteor_hammer", frames) == 1


def test_a_short_item_cooldown_that_is_not_a_use_does_not_fire():
    # e.g. the penalty for moving an item out of the backpack
    frames = [_item_frame("item_manta", 0, 0), _item_frame("item_manta", 6, 46)]
    assert _item_uses("item_manta", frames) == 0


def test_item_used_again_the_moment_it_is_ready_fires_without_a_zero_frame():
    # recordings/ad_snap_buyback.jsonl, frame 2501: Arcane Boots 1 -> 55 (max 56), no 0 between
    frames = [_item_frame("item_arcane_boots", c, 56) for c in (0, 55, 30, 1, 55, 54)]
    assert _item_uses("item_arcane_boots", frames) == 2


def test_a_short_rise_partway_through_an_item_cooldown_does_not_fire():
    # Only a rise to (nearly) the full cooldown is a use
    frames = [_item_frame("item_manta", c, 46) for c in (0, 45, 3, 6, 5)]
    assert _item_uses("item_manta", frames) == 1


def test_an_item_that_stays_ready_never_fires():
    frames = [_item_frame("item_power_treads", 0, 0) for _ in range(5)]
    assert _item_uses("item_power_treads", frames) == 0


def test_item_lookup_matches_a_seasonal_tag():
    # Some seasons item names carry a tag (item_dc_boots_of_bearing); rules keep the base name.

    data = {"slot0": {"name": "item_dc_boots_of_bearing", "purchaser": 0, "item_level": 1,
                      "can_cast": True, "cooldown": 0, "max_cooldown": 0, "passive": False}}
    items = parse_items(data)
    assert items.find("item_boots_of_bearing").slot_id == "slot0"
    assert items.find("item_dc_boots_of_bearing") is None


def test_ability_lookup_matches_a_seasonal_suffix():
    # Some seasons every ability name gets a suffix (axe_berserkers_call_dc); rules keep the base name.
    abilities = _slots_snap(("wisp_tether_break_dc", 0), ("wisp_tether_dc", 0),
                            ("axe_culling_blade_ad", 0)).abilities
    assert abilities.find("wisp_tether").slot_id == "ability1"
    assert abilities.find("wisp_tether_break").slot_id == "ability0"
    assert abilities.find("axe_culling_blade").slot_id == "ability2"
    # The tag can also sit in the middle of the name.
    mid = _slots_snap(("largo_dc_catchy_lick", 0), ("foo_adrenaline", 0)).abilities
    assert mid.find("largo_catchy_lick").slot_id == "ability0"
    assert mid.find("foo") is None
    # Only known suffixes: an ability that turns into `<name>_break` in place must not match it.
    assert _slots_snap(("wisp_tether_break", 0)).abilities.find("wisp_tether") is None


def test_ability_monitor_fires_on_a_suffixed_name():
    frames = [_slots_snap(("axe_berserkers_call_dc", cd)) for cd in (0, 0, 12, 11, 0, 12)]
    assert _ability_starts(["axe_berserkers_call"], frames) == {"axe_berserkers_call": 2}


def _midas_frame(charges):
    """One frame with Hand of Midas at `charges` (None: no Midas)."""
    if charges is None:
        return StateSnapshot(parse_items({"slot0": {"name": "empty"}}), None, None, None)
    return StateSnapshot(parse_items({"slot0": {
        "name": "item_hand_of_midas", "purchaser": 0, "item_level": 1, "can_cast": charges > 0,
        "cooldown": 0, "max_cooldown": 0, "passive": False, "item_charges": charges,
        "ability_charges": charges, "max_charges": 2, "charge_cooldown": 0, "charges": charges,
    }}), None, None, None)


def test_midas_fires_once_on_reaching_each_charge_count():
    # Bought (shows up with 1), charges to 2, spends one, spends the last, charges again
    frames = [None, 1, 1, 2, 2, 1, 1, 0, 1]
    for event, fired in (("CHARGED", 3), ("OVERCHARGED", 1)):
        compiled, _, probe, _ = _setup([{"id": "m", "monitor": {"type": "midas", "event": event}, "actions": [sound()]}])
        for charges in frames:
            feed(compiled, _midas_frame(charges))
        assert probe.count == fired, event


def _no_items_frame():
    return StateSnapshot(parse_items({"slot0": {"name": "empty"}}), None, None, None)


def _map_frame(**fields):
    return StateSnapshot(None, None, None, SimpleNamespace(**fields))


# Each pair of events on one signal: (rising monitor, falling monitor, signal-true update, signal-false update).
# Cooldown ready has no rising event ("on cooldown" rising is not a use; see CooldownStartedMonitor).
_SIGNAL_PAIRS = {
    "item held": ({"type": "item", "target": "item_blink", "event": "ITEM_ACQUIRED"},
                  {"type": "item", "target": "item_blink", "event": "ITEM_LOST"},
                  _item_frame("item_blink", 0, 0), _no_items_frame()),
    "on cooldown": (None,
                    {"type": "item", "target": "item_black_king_bar", "event": "COOLDOWN_READY"},
                    _item_frame("item_black_king_bar", 60, 61), _item_frame("item_black_king_bar", 0, 61)),
    "daytime": ({"type": "map", "event": "DAYTIME_STARTED"}, {"type": "map", "event": "NIGHTTIME_STARTED"},
                _map_frame(daytime=True), _map_frame(daytime=False)),
    "paused": ({"type": "map", "event": "PAUSED"}, {"type": "map", "event": "UNPAUSED"},
               _map_frame(paused=True), _map_frame(paused=False)),
    "alive": ({"type": "hero", "event": "HERO_RESPAWNED"}, {"type": "hero", "event": "HERO_KILLED"},
              _hero_snap(True), _hero_snap(False)),
    "hero flag": ({"type": "hero_bool", "field": "stunned", "value": True},
                  {"type": "hero_bool", "field": "stunned", "value": False},
                  _flag_snap(True), _flag_snap(False)),
}


@pytest.mark.parametrize("signal", list(_SIGNAL_PAIRS))
def test_each_event_of_a_pair_fires_only_on_its_own_edge(signal):
    rising, falling, on, off = _SIGNAL_PAIRS[signal]
    rules = [{"id": "fall", "monitor": falling, "actions": [sound()]}]
    if rising is not None:
        rules.append({"id": "rise", "monitor": rising, "actions": [sound()]})
    compiled, _, probe, _ = _setup(rules)
    fired_per_update = []
    for snap in (off, on, on, off, off, on):
        before = len(probe.keys)
        feed(compiled, snap)
        fired_per_update.append(sorted(probe.keys[before:]))
    expected_rise = ["rise"] if rising is not None else []
    # first look, rises, stays, falls, stays, rises
    assert fired_per_update == [[], expected_rise, [], ["fall"], [], expected_rise]


def test_an_edge_monitor_fires_only_with_a_previous_update():
    from src.rules.bus import EventBus
    from src.rules.config import Rule
    from src.rules.monitor_base import EdgeMonitor

    class Rises(EdgeMonitor):
        def should_fire(self, prev, curr):
            return curr.map.clock_time > prev.map.clock_time

    bus = EventBus()
    rule = Rule.model_validate({"id": "r", "monitor": {"type": "once", "time": 0}, "actions": [sound()]},
                               context={"allow_missing_sounds": True})
    probe = Probe(bus, ["r"])
    monitor = Rises(rule, bus)
    monitor.run(None, _clock_snap(5))           # no previous update: nothing fires
    monitor.run(_clock_snap(5), _clock_snap(6))
    monitor.run(_clock_snap(6), _clock_snap(6))
    assert probe.count == 1


def test_a_level_monitor_fires_when_its_condition_becomes_true():
    from src.rules.bus import EventBus
    from src.rules.config import Rule
    from src.rules.monitor_base import Edge, LevelMonitor

    class Late(LevelMonitor):
        edge = Edge.RISING

        def get_level(self, snap):
            return None if snap.map is None else snap.map.clock_time >= 10

    bus = EventBus()
    rule = Rule.model_validate({"id": "r", "monitor": {"type": "once", "time": 0}, "actions": [sound()]},
                               context={"allow_missing_sounds": True})
    probe = Probe(bus, ["r"])
    monitor = Late(rule, bus)
    gap = StateSnapshot(None, None, None, None)
    for prev, curr in [(None, _clock_snap(12)),          # true from the start: no change seen
                       (_clock_snap(12), _clock_snap(5)),  # becomes false: nothing
                       (_clock_snap(5), gap),              # level unknown: nothing
                       (gap, _clock_snap(11)),             # unknown -> true: nothing
                       (_clock_snap(5), _clock_snap(11))]: # false -> true: fires
        monitor.run(prev, curr)
    assert probe.count == 1
    assert monitor.get_level(_clock_snap(15)) is True


def test_a_falling_edge_level_monitor_fires_when_its_signal_becomes_false():
    from src.rules.bus import EventBus
    from src.rules.config import Rule
    from src.rules.monitor_base import Edge, LevelMonitor

    class Early(LevelMonitor):
        edge = Edge.FALLING

        def get_level(self, snap):
            return None if snap.map is None else snap.map.clock_time < 10

    bus = EventBus()
    rule = Rule.model_validate({"id": "r", "monitor": {"type": "once", "time": 0}, "actions": [sound()]},
                               context={"allow_missing_sounds": True})
    probe = Probe(bus, ["r"])
    monitor = Early(rule, bus)
    gap = StateSnapshot(None, None, None, None)
    for prev, curr in [(None, _clock_snap(12)),           # no previous update: nothing
                       (_clock_snap(12), _clock_snap(5)),  # false -> true: nothing (wrong edge)
                       (_clock_snap(5), gap),              # level unknown: nothing
                       (gap, _clock_snap(11)),             # unknown -> false: nothing
                       (_clock_snap(5), _clock_snap(11))]: # true -> false: fires
        monitor.run(prev, curr)
    assert probe.count == 1
