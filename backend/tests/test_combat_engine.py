from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.rules.character_options import CharacterRulesError
from app.rules.class_resources import validate_dodge, validate_rage
from app.rules.combat import (
    action_available,
    apply_damage,
    apply_heal,
    attack_outcome,
    choose_advantage_d20,
    concentration_save_dc,
    creature_state_from_statblock,
    creature_uses_from_statblock,
    damage_kills_instantly,
    death_save_failures_from_damage,
    grant_temp_hp,
    initiative_order_entry,
    monster_action_candidates,
    monster_best_attack,
    monster_save_action,
    parse_dice_expression,
    resolve_concentration_save,
    resolve_death_save,
    roll_damage,
    scaled_cantrip_dice,
    sort_initiative_order,
    upcast_bonus_expression,
)
from app.rules.combat_events import (
    AttackEvent,
    CombatEvent,
    DamageRoll,
    DeathSaveFailureEvent,
)
from app.rules.conditions import (
    aggregate_flags,
    attacks_against_mode,
    condition_roll_mode,
    crit_on_hit,
    dies_from_exhaustion,
    effective_speed,
    perception_auto_fail,
    remove_combat_durations,
    remove_condition,
    remove_until_damage,
    save_auto_fail,
    tick_durations,
    upsert_condition,
    validate_duration,
)
from app.rules.rests import resolve_long_rest, resolve_short_rest
from app.services.combat import (
    _execute_attack,
    _prepare_attack,
    _tick_rage_rounds,
    _TurnAttackState,
    attack_candidates,
    match_creature,
)
from tests.fakes import FixedRollGenerator


class SeqRolls:
    def __init__(self, values: list[int]) -> None:
        self.values = list(values)

    def roll_die(self, sides: int) -> int:
        return self.values.pop(0)


def test_parse_dice_expression() -> None:
    assert parse_dice_expression("2d6") == (2, 6, 0)
    assert parse_dice_expression("2d6 + 5") == (2, 6, 5)
    assert parse_dice_expression("1d8-2") == (1, 8, -2)
    with pytest.raises(CharacterRulesError):
        parse_dice_expression("d6")
    with pytest.raises(CharacterRulesError):
        parse_dice_expression("2d1")
    with pytest.raises(CharacterRulesError):
        parse_dice_expression("0d6")


def test_roll_damage_and_critical() -> None:
    generator = SeqRolls([3, 4])
    roll = roll_damage(generator, "2d6+1")
    assert roll.amount == 8
    assert roll.critical is False

    generator = SeqRolls([3, 4, 3, 4])
    roll = roll_damage(generator, "2d6+1", critical=True)
    assert roll.amount == 15
    assert roll.critical is True


def test_roll_damage_die_minimum_applies_to_each_die_and_crit() -> None:
    roll = roll_damage(SeqRolls([1, 2, 3, 4]), "4d6+2", die_minimum=3)
    assert roll.amount == 15
    assert roll.dice == "4d6+2"
    critical = roll_damage(
        SeqRolls([1, 2, 1, 2]), "2d6", critical=True, die_minimum=3
    )
    assert critical.amount == 12
    assert critical.critical is True
    with pytest.raises(CharacterRulesError):
        roll_damage(SeqRolls([1]), "1d6", die_minimum=0)


def test_damage_roll_payload_optional_feat_fields() -> None:
    plain = DamageRoll("1d8", 4, "Slashing")
    assert plain.to_payload() == {
        "dice": "1d8",
        "amount": 4,
        "type": "Slashing",
        "critical": False,
    }
    enhanced = DamageRoll(
        "1d8",
        6,
        "Slashing",
        applied_feats=["Great Weapon Fighting", "Savage Attacker"],
        alternate_amount=3,
    )
    assert enhanced.to_payload() == {
        "dice": "1d8",
        "amount": 6,
        "type": "Slashing",
        "critical": False,
        "applied_feats": ["Great Weapon Fighting", "Savage Attacker"],
        "alternate_amount": 3,
    }
    with_feature = DamageRoll(
        "2d6", 7, "Piercing", feature="Sneak Attack"
    )
    assert with_feature.to_payload() == {
        "dice": "2d6",
        "amount": 7,
        "type": "Piercing",
        "critical": False,
        "feature": "Sneak Attack",
    }


def test_attack_candidates_mark_manual_and_unarmed_non_weapons() -> None:
    character = SimpleNamespace(
        name="Ariel",
        level=5,
        strength=16,
        dexterity=14,
        intelligence=10,
        wisdom=10,
        charisma=10,
        data={
            "ability_modifiers": {
                "strength": 3,
                "dexterity": 2,
                "intelligence": 0,
                "wisdom": 0,
                "charisma": 0,
            },
            "proficiency_bonus": 3,
            "passive_effects": {
                "feat_effects": {"ranged_weapon_attack_bonus": 2}
            },
            "class_resources": {"martial_arts": {"die": "1d8"}},
        },
    )
    manual = SimpleNamespace(
        name="Кинжал", attack_bonus=5, damage="1d4+3 Piercing"
    )
    candidates = attack_candidates(character, [], [], [manual])
    by_name = {item["name"]: item for item in candidates}
    assert by_name["Кинжал"]["attack_bonus"] == 5
    assert by_name["Кинжал"]["is_weapon"] is False
    assert by_name["Кинжал"]["applied_feats"] == []
    assert by_name["Безоружный удар"]["attack_bonus"] == 5
    assert by_name["Безоружный удар"]["is_weapon"] is False
    assert by_name["Безоружный удар"]["applied_feats"] == []


def test_savage_attacker_once_per_turn_and_miss_does_not_consume() -> None:
    character = SimpleNamespace(
        name="Ariel",
        data={
            "passive_effects": {
                "feat_effects": {
                    "weapon_damage_reroll_once_per_turn": True
                }
            },
            "rage": None,
        },
    )
    attack = {
        "name": "Greatsword",
        "attack_bonus": 5,
        "damage": "2d6 Slashing",
        "ability": "strength",
        "kind": "weapon",
        "ranged": False,
        "is_weapon": True,
        "weapon_traits": ["Two-Handed"],
        "versatile_damage": None,
        "applied_feats": [],
    }
    creature = {
        "name": "Гоблин",
        "hp": 80,
        "max_hp": 80,
        "temp_hp": 0,
        "is_monster": True,
        "conditions": {},
        "ac": 10,
    }
    state = {"creatures": {"goblin-1": creature}}
    generator = FixedRollGenerator(
        d20_sequence=[1, 10, 10, 10],
        die_sequence=[2, 2, 5, 5, 1, 1, 3, 3, 4, 4],
    )
    events: list = []
    turn_state = _TurnAttackState()

    def strike(current_state: _TurnAttackState) -> AttackEvent:
        _execute_attack(
            character,
            attack=attack,
            creature_id="goblin-1",
            creature=state["creatures"]["goblin-1"],
            state=state,
            generator=generator,
            events=events,
            character_flags={},
            effects={},
            turn_state=current_state,
        )
        return [
            event for event in events if isinstance(event, AttackEvent)
        ][-1]

    miss = strike(turn_state)
    assert miss.hit is False
    assert generator.die_sequence == [2, 2, 5, 5, 1, 1, 3, 3, 4, 4]
    first_hit = strike(turn_state)
    assert first_hit.damage[0].amount == 10
    assert first_hit.damage[0].alternate_amount == 4
    assert first_hit.damage[0].applied_feats == ["Savage Attacker"]
    second_hit = strike(turn_state)
    assert second_hit.damage[0].amount == 2
    assert second_hit.damage[0].alternate_amount is None
    assert second_hit.damage[0].applied_feats == []

    next_turn = strike(_TurnAttackState())
    assert next_turn.damage[0].amount == 8
    assert next_turn.damage[0].alternate_amount == 6
    assert next_turn.damage[0].applied_feats == ["Savage Attacker"]


def _rogue_character(
    *,
    character_class: str = "Rogue",
    dice: str = "2d6",
    feat_effects: dict | None = None,
    rage: dict | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        name="Rogue",
        character_class=character_class,
        data={
            "class_resources": {"sneak_attack": {"dice": dice}},
            "passive_effects": {"feat_effects": feat_effects or {}},
            "rage": rage,
        },
    )


def _sneak_creature() -> dict:
    return {
        "name": "Гоблин",
        "hp": 100,
        "max_hp": 100,
        "temp_hp": 0,
        "is_monster": True,
        "conditions": {},
        "ac": 10,
    }


def _sneak_attack(
    *,
    name: str = "Dagger",
    damage: str = "1d4 Piercing",
    ability: str = "dexterity",
    ranged: bool = False,
    traits: list[str] | None = None,
    is_weapon: bool = True,
    kind: str = "weapon",
) -> dict:
    return {
        "name": name,
        "attack_bonus": 5,
        "damage": damage,
        "ability": ability,
        "kind": kind,
        "ranged": ranged,
        "is_weapon": is_weapon,
        "weapon_traits": list(traits if traits is not None else ["Finesse"]),
        "versatile_damage": None,
        "applied_feats": [],
    }


def _run_sneak_strike(
    character: SimpleNamespace,
    generator: FixedRollGenerator,
    turn_state: _TurnAttackState | None,
    *,
    flags: dict | None = None,
    effects: dict | None = None,
    attack: dict | None = None,
    sneak_attack_dice: str | None = "2d6",
    die_minimum: int | None = None,
    creature: dict | None = None,
    state: dict | None = None,
) -> tuple[dict, list]:
    chosen_attack = attack or _sneak_attack()
    if state is None:
        state = {"creatures": {"goblin-1": creature or _sneak_creature()}}
    events: list = []
    _execute_attack(
        character,
        attack=chosen_attack,
        creature_id="goblin-1",
        creature=state["creatures"]["goblin-1"],
        state=state,
        generator=generator,
        events=events,
        character_flags=flags,
        effects=effects,
        die_minimum=die_minimum,
        is_weapon=chosen_attack.get("is_weapon") is True,
        sneak_attack_dice=sneak_attack_dice,
        turn_state=turn_state,
    )
    return state, events


def _attack_event(events: list) -> AttackEvent:
    return next(event for event in events if isinstance(event, AttackEvent))


def test_prepare_attack_sneak_suitability() -> None:
    state = {"creatures": {"goblin-1": _sneak_creature()}}

    def prepared_dice(
        attack: dict,
        *,
        character_class: str = "Rogue",
        dice: str = "2d6",
    ) -> str | None:
        prepared, reason = _prepare_attack(
            "атакую гоблина",
            attacks=[attack],
            state=state,
            monsters=[],
            character=_rogue_character(
                character_class=character_class, dice=dice
            ),
        )
        assert reason is None
        assert prepared is not None
        return prepared.sneak_attack_dice

    assert prepared_dice(_sneak_attack(ability="strength")) == "2d6"
    assert prepared_dice(_sneak_attack(ability="dexterity")) == "2d6"
    assert (
        prepared_dice(
            _sneak_attack(
                name="Shortbow",
                damage="1d6 Piercing",
                ability="dexterity",
                ranged=True,
                traits=["Two-Handed"],
            )
        )
        == "2d6"
    )
    assert (
        prepared_dice(_sneak_attack(traits=[]))
        is None
    )
    assert (
        prepared_dice(
            _sneak_attack(
                name="Fire Bolt",
                damage="1d10 Fire",
                ranged=True,
                traits=[],
                is_weapon=False,
                kind="spell",
            )
        )
        is None
    )
    assert (
        prepared_dice(_sneak_attack(is_weapon=False, traits=["Finesse"]))
        is None
    )
    assert (
        prepared_dice(_sneak_attack(is_weapon=False, traits=[])) is None
    )
    assert (
        prepared_dice(_sneak_attack(), character_class="Fighter") is None
    )
    assert prepared_dice(_sneak_attack(), dice="99d20") is None
    assert prepared_dice(_sneak_attack(), dice="bad") is None


def test_sneak_attack_requires_advantage_and_weapon() -> None:
    character = _rogue_character()
    cases = [
        ({}, {"conditions": {}, "effects": {}}, [10], [2]),
        (
            {"disadvantage_on": ["attack_roll"]},
            {"conditions": {}, "effects": {}},
            [10, 8],
            [2],
        ),
        (
            {"advantage_on": ["attack_roll"], "disadvantage_on": ["attack_roll"]},
            {"conditions": {}, "effects": {}},
            [10],
            [2],
        ),
        (
            {"advantage_on": ["attack_roll"]},
            {
                "conditions": {"Invisible": {}},
                "effects": {
                    "Invisible": {"attacks_against_disadvantage": True}
                },
            },
            [10],
            [2],
        ),
    ]
    for flags, target, d20s, dice in cases:
        generator = FixedRollGenerator(
            d20_sequence=list(d20s), die_sequence=list(dice)
        )
        creature = _sneak_creature()
        creature["conditions"] = target["conditions"]
        turn_state = _TurnAttackState()
        _state, events = _run_sneak_strike(
            character,
            generator,
            turn_state,
            flags=flags,
            effects=target["effects"],
            creature=creature,
        )
        attack = _attack_event(events)
        assert attack.hit is True
        assert len(attack.damage) == 1
        assert attack.damage[0].feature is None
        assert turn_state.sneak_attack_used is False

    generator = FixedRollGenerator(
        d20_sequence=[10, 5], die_sequence=[2, 3, 4]
    )
    turn_state = _TurnAttackState()
    _state, events = _run_sneak_strike(
        character,
        generator,
        turn_state,
        flags={"advantage_on": ["attack_roll"]},
    )
    attack = _attack_event(events)
    assert [roll.amount for roll in attack.damage] == [2, 7]
    sneak = attack.damage[1]
    assert sneak.dice == "2d6"
    assert sneak.damage_type == "Piercing"
    assert sneak.feature == "Sneak Attack"
    assert sneak.applied_feats == []
    assert turn_state.sneak_attack_used is True
    damage_event = next(
        event for event in events if getattr(event, "type", None) == "damage"
    )
    assert damage_event.damage_amount == 9

    no_weapon = _sneak_attack(is_weapon=False, traits=["Finesse"])
    generator = FixedRollGenerator(
        d20_sequence=[10, 5], die_sequence=[2]
    )
    _state, events = _run_sneak_strike(
        character,
        generator,
        _TurnAttackState(),
        flags={"advantage_on": ["attack_roll"]},
        attack=no_weapon,
    )
    assert len(_attack_event(events).damage) == 1


def test_sneak_attack_miss_and_once_per_turn() -> None:
    character = _rogue_character()
    generator = FixedRollGenerator(
        d20_sequence=[1, 2, 10, 5, 12, 8, 11, 6],
        die_sequence=[2, 3, 4, 4, 1, 1, 2],
    )
    state = {"creatures": {"goblin-1": _sneak_creature()}}
    turn_state = _TurnAttackState()
    flags = {"advantage_on": ["attack_roll"]}

    _state, miss_events = _run_sneak_strike(
        character, generator, turn_state, flags=flags, state=state
    )
    miss = _attack_event(miss_events)
    assert miss.hit is False
    assert miss.damage == ()
    assert turn_state.sneak_attack_used is False

    _state, first_events = _run_sneak_strike(
        character, generator, turn_state, flags=flags, state=state
    )
    first = _attack_event(first_events)
    assert [roll.amount for roll in first.damage] == [2, 7]
    assert first.damage[1].feature == "Sneak Attack"
    assert turn_state.sneak_attack_used is True

    _state, second_events = _run_sneak_strike(
        character, generator, turn_state, flags=flags, state=state
    )
    second = _attack_event(second_events)
    assert [roll.amount for roll in second.damage] == [4]
    assert second.damage[0].feature is None

    _state, next_events = _run_sneak_strike(
        character,
        generator,
        _TurnAttackState(),
        flags=flags,
        state=state,
    )
    next_turn = _attack_event(next_events)
    assert [roll.amount for roll in next_turn.damage] == [1, 3]
    assert next_turn.damage[1].feature == "Sneak Attack"
    assert generator.die_sequence == []


def test_sneak_attack_critical_doubles_both_pools() -> None:
    character = _rogue_character()
    generator = FixedRollGenerator(
        d20_sequence=[20, 2], die_sequence=[1, 2, 1, 1, 2, 2]
    )
    _state, events = _run_sneak_strike(
        character,
        generator,
        _TurnAttackState(),
        flags={"advantage_on": ["attack_roll"]},
    )
    attack = _attack_event(events)
    assert attack.critical is True
    assert attack.damage[0].dice == "1d4"
    assert attack.damage[0].amount == 3
    sneak = attack.damage[1]
    assert sneak.dice == "2d6"
    assert sneak.amount == 6
    assert sneak.critical is True
    assert sneak.feature == "Sneak Attack"


def test_sneak_attack_with_savage_attacker_rerolls_only_weapon() -> None:
    character = _rogue_character(
        feat_effects={"weapon_damage_reroll_once_per_turn": True}
    )
    generator = FixedRollGenerator(
        d20_sequence=[10, 5], die_sequence=[1, 4, 2, 3]
    )
    _state, events = _run_sneak_strike(
        character,
        generator,
        _TurnAttackState(),
        flags={"advantage_on": ["attack_roll"]},
    )
    attack = _attack_event(events)
    base = attack.damage[0]
    assert base.amount == 4
    assert base.alternate_amount == 1
    assert base.applied_feats == ["Savage Attacker"]
    sneak = attack.damage[1]
    assert sneak.amount == 5
    assert sneak.dice == "2d6"
    assert sneak.feature == "Sneak Attack"
    assert sneak.applied_feats == []
    assert generator.die_sequence == []


def test_sneak_attack_ignores_gwf_and_rage_adds_flat_once() -> None:
    character = _rogue_character(rage={"damage_bonus": 2})
    generator = FixedRollGenerator(
        d20_sequence=[10, 5], die_sequence=[1, 1, 2]
    )
    _state, events = _run_sneak_strike(
        character,
        generator,
        _TurnAttackState(),
        flags={"advantage_on": ["attack_roll"]},
        attack=_sneak_attack(ability="strength"),
        die_minimum=3,
    )
    attack = _attack_event(events)
    base, sneak, rage = attack.damage
    assert base.amount == 3
    assert base.applied_feats == ["Great Weapon Fighting"]
    assert sneak.dice == "2d6"
    assert sneak.amount == 3
    assert sneak.feature == "Sneak Attack"
    assert rage.dice == "+2"
    assert rage.amount == 2
    assert rage.feature is None


def test_sneak_attack_invalid_dice_never_rolls_extra() -> None:
    character = _rogue_character(dice="99d20")
    generator = FixedRollGenerator(
        d20_sequence=[10, 5], die_sequence=[2]
    )
    _state, events = _run_sneak_strike(
        character,
        generator,
        _TurnAttackState(),
        flags={"advantage_on": ["attack_roll"]},
        sneak_attack_dice="99d20",
    )
    attack = _attack_event(events)
    assert len(attack.damage) == 1
    assert attack.damage[0].feature is None
    assert generator.die_sequence == []


def test_scaled_cantrip_dice_follows_character_level() -> None:
    structured = {
        "dice": "1d10",
        "type": "Fire",
        "cantrip_scaling": [
            {"level": 5, "dice": "2d10"},
            {"level": 11, "dice": "3d10"},
            {"level": 17, "dice": "4d10"},
        ],
    }
    assert scaled_cantrip_dice(structured, character_level=1) == "1d10"
    assert scaled_cantrip_dice(structured, character_level=4) == "1d10"
    assert scaled_cantrip_dice(structured, character_level=5) == "2d10"
    assert scaled_cantrip_dice(structured, character_level=10) == "2d10"
    assert scaled_cantrip_dice(structured, character_level=11) == "3d10"
    assert scaled_cantrip_dice(structured, character_level=20) == "4d10"
    assert scaled_cantrip_dice({"dice": "3d6"}, character_level=20) == "3d6"
    assert scaled_cantrip_dice({}, character_level=20) == ""
    assert scaled_cantrip_dice(
        {"dice": "1d8", "cantrip_scaling": "broken"},
        character_level=20,
    ) == "1d8"


def test_upcast_bonus_expression_counts_slot_steps() -> None:
    structured = {
        "dice": "3d6",
        "upcast_dice_per_slot": {"dice": "1d6", "above_level": 1},
    }
    assert upcast_bonus_expression(structured, effective_level=1) is None
    assert (
        upcast_bonus_expression(structured, effective_level=0) is None
    )
    assert upcast_bonus_expression(structured, effective_level=2) == "1d6"
    assert upcast_bonus_expression(structured, effective_level=3) == "2d6"
    assert upcast_bonus_expression(structured, effective_level=9) == "8d6"
    assert (
        upcast_bonus_expression({"dice": "2d8"}, effective_level=9) is None
    )
    assert upcast_bonus_expression(
        {
            "upcast_dice_per_slot": {
                "dice": "2d8",
                "above_level": 1,
            }
        },
        effective_level=3,
    ) == "4d8"
    assert upcast_bonus_expression(
        {
            "upcast_dice_per_slot": {
                "dice": "сломано",
                "above_level": 1,
            }
        },
        effective_level=3,
    ) is None
    assert upcast_bonus_expression(
        {
            "upcast_dice_per_slot": {
                "dice": "2d8",
                "above_level": "много",
            }
        },
        effective_level=3,
    ) is None


def test_attack_outcome_natural_rolls() -> None:
    crit = attack_outcome(5, 20, 25)
    assert crit["hit"] is True
    assert crit["critical"] is True

    miss = attack_outcome(5, 1, 2)
    assert miss["hit"] is False

    hit = attack_outcome(5, 10, 15)
    assert hit["hit"] is True
    assert hit["critical"] is False

    miss = attack_outcome(5, 10, 16)
    assert miss["hit"] is False

    monster = attack_outcome(5, 20, 25, critical_on_nat20=False)
    assert monster["hit"] is True
    assert monster["critical"] is False

    with pytest.raises(CharacterRulesError):
        attack_outcome(5, 10, 15, mode="weird")
    with pytest.raises(CharacterRulesError):
        attack_outcome(5, 21, 15)


def test_attack_event_payload() -> None:
    event = AttackEvent(
        attacker="Гоблин",
        target="Ариэль",
        attack_bonus=4,
        d20=15,
        dice=(15,),
        mode="normal",
        target_ac=12,
        hit=True,
        critical=False,
        attack_total=19,
        damage=(DamageRoll("1d6+2", 6, "Slashing"),),
    )
    payload = event.to_payload()
    assert payload["type"] == "attack"
    assert payload["damage"][0]["dice"] == "1d6+2"
    assert payload["damage"][0]["amount"] == 6


def test_apply_damage_uses_temp_hp_first() -> None:
    target = {"name": "Ариэль", "hp": 10, "max_hp": 10, "temp_hp": 5}
    updated, event = apply_damage(target, 7, damage_type="Fire")
    assert updated["hp"] == 8
    assert updated["temp_hp"] == 0
    assert event.temp_hp_before == 5
    assert event.knocked_out is False
    assert event.dead is False


def test_apply_damage_floors_at_zero() -> None:
    target = {"name": "Ариэль", "hp": 3, "max_hp": 10, "temp_hp": 0}
    updated, event = apply_damage(target, 10, damage_type="Slashing")
    assert updated["hp"] == 0
    assert event.knocked_out is True
    assert event.dead is False


def test_apply_damage_kills_monsters() -> None:
    target = {"name": "Гоблин", "hp": 4, "max_hp": 10, "is_monster": True}
    updated, event = apply_damage(target, 9, damage_type="Piercing")
    assert updated["hp"] == 0
    assert updated["dead"] is True
    assert event.knocked_out is False
    assert event.dead is True


def test_heal_and_temp_hp() -> None:
    target = {"name": "Ариэль", "hp": 5, "max_hp": 10}
    updated, event = apply_heal(target, 8)
    assert updated["hp"] == 10
    assert event.amount == 5

    updated, event = grant_temp_hp({"name": "Ариэль", "temp_hp": 3}, 5)
    assert updated["temp_hp"] == 5
    assert event.amount == 2

    updated, event = grant_temp_hp({"name": "Ариэль", "temp_hp": 7}, 3)
    assert updated["temp_hp"] == 7
    assert event.amount == 0

    with pytest.raises(CharacterRulesError):
        grant_temp_hp({"name": "Ариэль", "temp_hp": 0}, 0)


def test_death_save_canon() -> None:
    state, event = resolve_death_save(
        d20=20, successes=2, failures=0, stable=False, dead=False
    )
    assert state == {
        "successes": 0,
        "failures": 0,
        "stable": False,
        "dead": False,
    }
    assert event.outcome == "critical_success"
    assert event.hp_regained == 1

    state, event = resolve_death_save(
        d20=1, successes=0, failures=1, stable=False, dead=False
    )
    assert state["dead"] is True
    assert event.outcome == "critical_failure"

    state, event = resolve_death_save(
        d20=10, successes=2, failures=2, stable=False, dead=False
    )
    assert state["stable"] is True
    assert event.outcome == "stabilized"

    state, event = resolve_death_save(
        d20=9, successes=0, failures=2, stable=False, dead=False
    )
    assert state["dead"] is True
    assert event.outcome == "dead"

    with pytest.raises(CharacterRulesError):
        resolve_death_save(
            d20=10, successes=0, failures=0, stable=True, dead=False
        )


def test_concentration_save() -> None:
    assert concentration_save_dc(10) == 10
    assert concentration_save_dc(22) == 11
    assert concentration_save_dc(100) == 30
    assert resolve_concentration_save(
        d20=10, modifier=3, damage_amount=22
    )
    assert not resolve_concentration_save(
        d20=7, modifier=3, damage_amount=22
    )


def test_monster_best_attack_prefers_strongest_melee() -> None:
    properties = {
        "actions": [
            {
                "name": "Weak Slap",
                "kind": "melee",
                "damage": [{"dice": "1d4", "type": "Bludgeoning"}],
            },
            {
                "name": "Big Axe",
                "kind": "melee",
                "damage": [{"dice": "2d6+3", "type": "Slashing"}],
            },
            {
                "name": "Bow",
                "kind": "ranged",
                "damage": [{"dice": "1d8+2", "type": "Piercing"}],
            },
        ]
    }
    assert monster_best_attack(properties)["name"] == "Big Axe"

    ranged_only = {
        "actions": [
            {
                "name": "Bow",
                "kind": "ranged",
                "damage": [{"dice": "1d8+2", "type": "Piercing"}],
            }
        ]
    }
    assert monster_best_attack(ranged_only)["name"] == "Bow"

    save_only = {
        "actions": [
            {
                "name": "Stare",
                "kind": "save",
                "dc": 14,
                "damage": [{"dice": "3d6", "type": "Psychic"}],
            }
        ]
    }
    assert monster_best_attack(save_only) is None


def test_creature_state_from_statblock() -> None:
    statblock = {
        "key": "Goblin Warrior",
        "name": "Goblin Warrior",
        "ac": 15,
        "hp": {"average": 10, "dice": "3d6"},
        "initiative": 2,
    }
    state = creature_state_from_statblock(
        statblock, instance_id="goblin-1", display_name="Гоблин"
    )
    assert state == {
        "id": "goblin-1",
        "key": "Goblin Warrior",
        "name": "Гоблин",
        "is_monster": True,
        "ac": 15,
        "hp": 10,
        "max_hp": 10,
        "temp_hp": 0,
        "initiative_bonus": 2,
        "conditions": {},
        "uses_left": {},
    }


def test_upsert_condition_and_exhaustion() -> None:
    active: dict = {}
    active, created = upsert_condition(
        active, condition_key="grappled", source="Гоблин (Tentacle)"
    )
    assert created is True
    assert "Grappled" in active

    active, created = upsert_condition(
        active, condition_key="Exhaustion", source="Голод", level=1
    )
    assert created is True
    assert active["Exhaustion"]["level"] == 1

    active, created = upsert_condition(
        active, condition_key="Exhaustion", source="Голод", level=1
    )
    assert created is False
    assert active["Exhaustion"]["level"] == 2

    with pytest.raises(ValueError):
        upsert_condition(active, condition_key="Паника", source="X")
    with pytest.raises(ValueError):
        upsert_condition(active, condition_key="Exhaustion", source="", level=1)
    with pytest.raises(ValueError):
        upsert_condition(active, condition_key="Exhaustion", source="X", level=7)

    active, removed = remove_condition(active, "grappled")
    assert removed is True
    _, removed = remove_condition(active, "Grappled")
    assert removed is False


def test_aggregate_flags_and_speed() -> None:
    effects = {
        "Blinded": {"disadvantage_on": ["attack_roll"], "auto_fail": ["sight_checks"]},
        "Grappled": {"speed_multiplier": 0},
        "Poisoned": {"disadvantage_on": ["ability_checks", "attack_roll"]},
        "Exhaustion": {
            "d20_penalty_per_level": 2,
            "speed_penalty_per_level": 5,
            "death_at_level": 6,
        },
    }
    active = {
        "Blinded": {"source": "X", "level": None, "duration": None, "applied_sequence": 1},
        "Grappled": {"source": "Y", "level": None, "duration": None, "applied_sequence": 2},
        "Poisoned": {"source": "Z", "level": None, "duration": None, "applied_sequence": 3},
        "Exhaustion": {"source": "W", "level": 2, "duration": None, "applied_sequence": 4},
    }
    flags = aggregate_flags(active, effects)
    assert flags["disadvantage_on"] == ["ability_checks", "attack_roll"]
    assert flags["auto_fail"] == ["sight_checks"]
    assert flags["speed_multiplier"] == 0
    assert flags["d20_penalty"] == 4
    assert flags["speed_penalty"] == 10
    assert effective_speed(30, flags) == 0

    only_exhaustion = aggregate_flags(
        {"Exhaustion": {"source": "W", "level": 1}}, effects
    )
    assert effective_speed(30, only_exhaustion) == 25


def test_short_rest_canon() -> None:
    result = resolve_short_rest(
        hp=5,
        max_hp=20,
        hit_dice_remaining=3,
        hit_die=8,
        constitution_modifier=-1,
        dice=[2, 1],
    )
    assert result["hp"] == 7
    assert result["healed"] == 2
    assert result["hit_dice_spent"] == 2
    assert result["hit_dice_remaining"] == 1
    assert result["event"].to_payload()["type"] == "short_rest"

    with pytest.raises(CharacterRulesError):
        resolve_short_rest(
            hp=0,
            max_hp=20,
            hit_dice_remaining=3,
            hit_die=8,
            constitution_modifier=0,
            dice=[5],
        )
    with pytest.raises(CharacterRulesError):
        resolve_short_rest(
            hp=5,
            max_hp=20,
            hit_dice_remaining=1,
            hit_die=8,
            constitution_modifier=0,
            dice=[5, 5],
        )


def test_long_rest_canon() -> None:
    result = resolve_long_rest(
        hp=4,
        max_hp=20,
        hit_dice_total=5,
        temp_hp=6,
    )
    assert result["hp"] == 20
    assert result["hit_dice_remaining"] == 5
    assert result["temp_hp"] == 0
    assert result["event"].temp_hp_removed == 6
    assert result["event"].to_payload()["type"] == "long_rest"

    with pytest.raises(CharacterRulesError):
        resolve_long_rest(hp=0, max_hp=20, hit_dice_total=5, temp_hp=0)


def test_fixed_roll_generator_custom_dice() -> None:
    generator = FixedRollGenerator(die_sequence=[7, 3])
    assert generator.roll_die(8) == 7
    assert generator.roll_die(6) == 3
    assert generator.calls == 2


def test_initiative_order_entry_and_sort() -> None:
    character = initiative_order_entry(
        entity_id="character",
        kind="character",
        name="Ariel",
        d20=14,
        bonus=2,
    )
    goblin = initiative_order_entry(
        entity_id="c-1",
        kind="creature",
        name="Гоблин",
        d20=16,
        bonus=2,
    )
    ogre = initiative_order_entry(
        entity_id="c-2",
        kind="creature",
        name="Огр",
        d20=14,
        bonus=3,
    )
    assert character["total"] == 16
    order = sort_initiative_order([character, goblin, ogre])
    assert [entry["name"] for entry in order] == ["Гоблин", "Огр", "Ariel"]

    tied_a = initiative_order_entry(
        entity_id="c-3",
        kind="creature",
        name="Бета",
        d20=10,
        bonus=5,
    )
    tied_b = initiative_order_entry(
        entity_id="c-4",
        kind="creature",
        name="Альфа",
        d20=12,
        bonus=3,
    )
    order = sort_initiative_order([tied_a, tied_b])
    assert [entry["name"] for entry in order] == ["Бета", "Альфа"]

    with pytest.raises(CharacterRulesError):
        initiative_order_entry(
            entity_id="x",
            kind="npc",
            name="X",
            d20=10,
            bonus=0,
        )
    with pytest.raises(CharacterRulesError):
        initiative_order_entry(
            entity_id="x",
            kind="creature",
            name="X",
            d20=21,
            bonus=0,
        )


def test_choose_advantage_d20() -> None:
    assert choose_advantage_d20(3, 17) == 17
    assert choose_advantage_d20(20, 2) == 20
    with pytest.raises(CharacterRulesError):
        choose_advantage_d20(0, 10)
    with pytest.raises(CharacterRulesError):
        choose_advantage_d20(10, 21)


def test_damage_kills_instantly() -> None:
    assert damage_kills_instantly(
        hp_before=5, damage_amount=25, temp_hp_before=0, max_hp=15
    )
    assert not damage_kills_instantly(
        hp_before=5, damage_amount=25, temp_hp_before=0, max_hp=30
    )
    assert not damage_kills_instantly(
        hp_before=5, damage_amount=5, temp_hp_before=0, max_hp=6
    )
    assert not damage_kills_instantly(
        hp_before=5, damage_amount=10, temp_hp_before=6, max_hp=6
    )
    assert damage_kills_instantly(
        hp_before=0, damage_amount=15, temp_hp_before=0, max_hp=15
    )
    assert not damage_kills_instantly(
        hp_before=0, damage_amount=14, temp_hp_before=0, max_hp=15
    )


def test_death_save_failures_from_damage() -> None:
    state, added = death_save_failures_from_damage(
        damage_critical=False,
        successes=1,
        failures=0,
        stable=False,
        dead=False,
    )
    assert added == 1
    assert state == {
        "successes": 1,
        "failures": 1,
        "stable": False,
        "dead": False,
    }

    state, added = death_save_failures_from_damage(
        damage_critical=True,
        successes=0,
        failures=2,
        stable=False,
        dead=False,
    )
    assert added == 2
    assert state == {
        "successes": 0,
        "failures": 0,
        "stable": False,
        "dead": True,
    }

    state, added = death_save_failures_from_damage(
        damage_critical=False,
        successes=3,
        failures=0,
        stable=True,
        dead=False,
    )
    assert added == 1
    assert state == {
        "successes": 0,
        "failures": 1,
        "stable": False,
        "dead": False,
    }

    state, added = death_save_failures_from_damage(
        damage_critical=True,
        successes=0,
        failures=0,
        stable=False,
        dead=True,
    )
    assert added == 0
    assert state["dead"] is True


def test_death_save_failure_event_payload() -> None:
    event = DeathSaveFailureEvent(
        actor="Ariel",
        source="Гоблин (Scimitar)",
        failures_added=2,
        successes=0,
        failures=0,
        dead=True,
    )
    payload = event.to_payload()
    assert payload["type"] == "death_save_failure"
    assert payload["failures_added"] == 2
    assert payload["dead"] is True


def test_combat_event_payload_round_and_combat_over() -> None:
    payload = CombatEvent(events=(), round=2, combat_over=True).to_payload()
    assert payload["round"] == 2
    assert payload["combat_over"] is True

    legacy = CombatEvent(events=()).to_payload()
    assert "round" not in legacy
    assert "combat_over" not in legacy

    finished = CombatEvent(
        events=(),
        note="Кошка пропускает ход: нет разбираемой атаки",
        round=1,
        combat_over=True,
    ).to_payload()
    assert finished["note"] == "Кошка пропускает ход: нет разбираемой атаки"


def test_aggregate_flags_extends_roll_and_attack_keys() -> None:
    effects = {
        'Prone': {
            'attacks_against_melee_advantage': True,
            'attacks_against_ranged_disadvantage': True,
            'disadvantage_on': ['attack_roll'],
        },
        'Paralyzed': {
            'attacks_against_advantage': True,
            'auto_fail': ['str_saves', 'dex_saves'],
            'crit_melee_within_5ft': True,
            'incapacitated': True,
            'no_actions': True,
            'breaks_concentration': True,
        },
        'Charmed': {'attack_source_restriction': 'charmer'},
        'Exhaustion': {'death_at_level': 6},
    }
    flags = aggregate_flags(
        {
            'Prone': {'source': 'падение'},
            'Paralyzed': {'source': 'заклинание'},
            'Charmed': {'source': 'нимфа'},
            'Exhaustion': {'source': 'голод', 'level': 2},
        },
        effects,
    )
    assert flags['attacks_against_melee_advantage'] is True
    assert flags['attacks_against_ranged_disadvantage'] is True
    assert flags['attacks_against_advantage'] is True
    assert flags['crit_melee_within_5ft'] is True
    assert flags['attack_source_restrictions'] == ['charmer']
    assert flags['death_at_level'] == 6
    assert flags['d20_penalty'] == 4
    assert flags['no_actions'] is True


def test_condition_roll_mode_categories() -> None:
    blinded = {'disadvantage_on': ['attack_roll']}
    assert condition_roll_mode(blinded, kind='attack_roll') == 'disadvantage'
    assert condition_roll_mode(blinded, kind='check') is None
    poisoned = {'disadvantage_on': ['ability_checks']}
    assert condition_roll_mode(poisoned, kind='check') == 'disadvantage'
    assert condition_roll_mode(poisoned, kind='save', ability='dexterity') is None
    restrained = {'disadvantage_on': ['saves_dex']}
    assert (
        condition_roll_mode(restrained, kind='save', ability='dexterity')
        == 'disadvantage'
    )
    assert condition_roll_mode(restrained, kind='save', ability='strength') is None
    invisible = {'advantage_on': ['attack_roll']}
    assert condition_roll_mode(invisible, kind='attack_roll') == 'advantage'
    both = {'advantage_on': ['attack_roll'], 'disadvantage_on': ['attack_roll']}
    assert condition_roll_mode(both, kind='attack_roll') == 'normal'


def test_save_and_perception_auto_fail() -> None:
    paralyzed = {'auto_fail': ['str_saves', 'dex_saves']}
    assert save_auto_fail(paralyzed, 'strength') is True
    assert save_auto_fail(paralyzed, 'dexterity') is True
    assert save_auto_fail(paralyzed, 'wisdom') is False
    blinded = {'auto_fail': ['sight_checks']}
    assert perception_auto_fail(blinded) is True
    deafened = {'auto_fail': ['hearing_checks']}
    assert perception_auto_fail(deafened) is True
    assert perception_auto_fail({}) is False


def test_attacks_against_mode_prone_and_invisible() -> None:
    prone = {
        'attacks_against_melee_advantage': True,
        'attacks_against_ranged_disadvantage': True,
    }
    assert attacks_against_mode(prone, attack_kind='melee') == 'advantage'
    assert attacks_against_mode(prone, attack_kind='ranged') == 'disadvantage'
    paralyzed = {'attacks_against_advantage': True}
    assert attacks_against_mode(paralyzed, attack_kind='ranged') == 'advantage'
    invisible = {'attacks_against_disadvantage': True}
    assert attacks_against_mode(invisible, attack_kind='melee') == 'disadvantage'
    combined = {**prone, 'attacks_against_disadvantage': True}
    assert attacks_against_mode(combined, attack_kind='melee') == 'normal'


def test_crit_on_hit_only_melee() -> None:
    flags = {'crit_melee_within_5ft': True}
    assert crit_on_hit(flags, attack_kind='melee') is True
    assert crit_on_hit(flags, attack_kind='ranged') is False
    assert crit_on_hit({}, attack_kind='melee') is False


def test_exhaustion_death_helpers() -> None:
    assert dies_from_exhaustion({}) is False
    assert dies_from_exhaustion({'Exhaustion': {'level': 1}}) is False
    assert dies_from_exhaustion({'Exhaustion': {'level': 6}}) is True


def test_validate_duration_canon_forms() -> None:
    assert validate_duration(None) is None
    assert validate_duration({"kind": "combat"}) == {"kind": "combat"}
    assert validate_duration({"kind": "rounds", "rounds": 10}) == {
        "kind": "rounds",
        "rounds": 10,
    }
    assert validate_duration(
        {"kind": "end_of_next_turn", "applied_round": 3}
    ) == {"kind": "end_of_next_turn", "applied_round": 3}
    assert validate_duration({"kind": "end_of_next_turn"}) == {
        "kind": "end_of_next_turn",
    }
    assert validate_duration(
        {"kind": "save_ends", "ability": "Constitution", "dc": 14}
    ) == {"kind": "save_ends", "ability": "constitution", "dc": 14}
    assert validate_duration({"kind": "until_damage"}) == {
        "kind": "until_damage",
    }
    assert validate_duration(
        {"kind": "until_damage", "rounds": 10}
    ) == {"kind": "until_damage", "rounds": 10}
    with pytest.raises(TypeError):
        validate_duration("rounds")
    with pytest.raises(ValueError):
        validate_duration({"kind": "unknown"})
    with pytest.raises(ValueError):
        validate_duration({"kind": "rounds", "rounds": 0})
    with pytest.raises(ValueError):
        validate_duration({"kind": "save_ends", "ability": "luck", "dc": 14})
    with pytest.raises(ValueError):
        validate_duration({"kind": "save_ends", "ability": "wisdom", "dc": 99})


def test_tick_durations_decrements_and_expires() -> None:
    active = {
        "Frightened": {
            "source": "изгнание нежити",
            "duration": {"kind": "rounds", "rounds": 2},
        },
        "Stunned": {
            "source": "оглушающий удар",
            "duration": {
                "kind": "end_of_next_turn",
                "applied_round": 1,
            },
        },
        "Exhaustion": {"source": "голод", "level": 1, "duration": None},
        "Charmed": {
            "source": "заклинание",
            "duration": {"kind": "combat"},
        },
    }
    updated, removed = tick_durations(active, round_now=1)
    assert removed == []
    assert updated["Frightened"]["duration"] == {
        "kind": "rounds",
        "rounds": 1,
    }
    assert "Stunned" in updated
    assert "Exhaustion" in updated
    assert "Charmed" in updated

    updated, removed = tick_durations(updated, round_now=2)
    assert removed == ["Frightened", "Stunned"]
    assert "Frightened" not in updated
    assert "Stunned" not in updated
    assert "Exhaustion" in updated
    assert "Charmed" in updated


def test_remove_until_damage_and_combat_durations() -> None:
    active = {
        "Frightened": {
            "source": "изгнание нежити",
            "duration": {"kind": "until_damage", "rounds": 10},
        },
        "Charmed": {
            "source": "заклинание",
            "duration": {"kind": "combat"},
        },
        "Exhaustion": {"source": "голод", "duration": None},
    }
    updated, removed = remove_until_damage(active)
    assert removed == ["Frightened"]
    assert "Frightened" not in updated

    updated, removed = remove_combat_durations(active)
    assert removed == ["Frightened", "Charmed"]
    assert "Exhaustion" in updated
    assert "Charmed" not in updated


def test_monster_action_candidates_policy() -> None:
    slam = {
        "name": "Slam",
        "kind": "melee",
        "attack_bonus": 5,
        "damage": [{"dice": "1d6+2", "type": "Bludgeoning"}],
    }
    tail = {
        "name": "Tail",
        "kind": "melee",
        "attack_bonus": 6,
        "damage": [{"dice": "2d6", "type": "Slashing"}],
    }
    breath = {
        "name": "Breath",
        "kind": "save",
        "ability": "Dexterity",
        "dc": 13,
        "damage": [{"dice": "4d6", "type": "Acid"}],
        "save_effect": "half",
    }
    properties = {
        "actions": [
            {
                "name": "Multiattack",
                "kind": "multiattack",
                "attacks": [
                    {"name": "Slam", "count": 1},
                    {"name": "Tail", "count": 1},
                ],
            },
            slam,
            tail,
            breath,
        ]
    }
    candidates = monster_action_candidates(properties)
    assert candidates[0] == {"plan": "attacks", "actions": [slam, tail]}
    assert candidates[1] == {"plan": "attack", "action": tail}
    assert candidates[2] == {"plan": "save", "action": breath}

    broken = {
        "actions": [
            {
                "name": "Multiattack",
                "kind": "multiattack",
                "attacks": [{"name": "Missing", "count": 1}],
            },
            slam,
        ]
    }
    assert monster_action_candidates(broken) == [
        {"plan": "attack", "action": slam}
    ]

    save_only = {"actions": [breath]}
    assert monster_action_candidates(save_only) == [
        {"plan": "save", "action": breath}
    ]
    assert monster_best_attack(save_only) is None
    assert monster_save_action(save_only) is breath


def test_action_available_recharge_and_uses() -> None:
    breath = {"name": "Breath", "recharge": [5, 6]}
    assert action_available(breath, recharge_value=5) is True
    assert action_available(breath, recharge_value=4) is False
    assert action_available(breath, recharge_value=None) is False

    spendable = {"name": "Roar", "uses_per_day": 3}
    assert action_available(spendable, uses_left=2) is True
    assert action_available(spendable, uses_left=0) is False
    assert action_available(spendable, uses_left=None) is False
    assert action_available({"name": "Bite"}) is True


def test_creature_uses_from_statblock() -> None:
    statblock = {
        "actions": [
            {"name": "Roar", "uses_per_day": 3},
            {"name": "Bite"},
            {"name": "  ", "uses_per_day": 2},
        ]
    }
    assert creature_uses_from_statblock(statblock) == {"Roar": 3}


def test_limited_save_action_tried_before_attacks() -> None:
    slam = {
        "name": "Slam",
        "kind": "melee",
        "attack_bonus": 5,
        "damage": [{"dice": "1d6+2", "type": "Bludgeoning"}],
    }
    limited_breath = {
        "name": "Breath",
        "kind": "save",
        "ability": "Dexterity",
        "dc": 15,
        "damage": [{"dice": "6d6", "type": "Acid"}],
        "save_effect": "half",
        "recharge": [5, 6],
    }
    properties = {
        "actions": [
            {
                "name": "Multiattack",
                "kind": "multiattack",
                "attacks": [{"name": "Slam", "count": 2}],
            },
            slam,
            limited_breath,
        ]
    }
    candidates = monster_action_candidates(properties)
    assert candidates[0] == {"plan": "save", "action": limited_breath}
    assert candidates[1] == {"plan": "attacks", "actions": [slam, slam]}
    assert candidates[2] == {"plan": "attack", "action": slam}


def test_validate_rage_and_dodge_shapes() -> None:
    assert validate_rage(
        {"rounds_left": 10, "damage_bonus": 2}
    ) == {
        "rounds_left": 10,
        "damage_bonus": 2,
        "attacked": False,
        "damaged": False,
    }
    assert validate_rage(
        {
            "rounds_left": 10,
            "damage_bonus": 2,
            "attacked": True,
            "damaged": False,
        }
    ) == {
        "rounds_left": 10,
        "damage_bonus": 2,
        "attacked": True,
        "damaged": False,
    }
    assert validate_rage({"rounds_left": 0, "damage_bonus": 2}) is None
    assert validate_rage(None) is None

    assert validate_dodge(
        {"until": "start_of_next_turn", "round": 3}
    ) == {"until": "start_of_next_turn", "round": 3}
    assert validate_dodge({"round": 3}) is None
    assert validate_dodge({"until": "start_of_next_turn"}) is None
    assert validate_dodge({"until": "forever", "round": 3}) is None


def test_tick_rage_rounds_early_end() -> None:
    character = SimpleNamespace(
        name="Грог",
        data={
            "rage": {
                "rounds_left": 5,
                "damage_bonus": 2,
                "attacked": False,
                "damaged": False,
            }
        },
    )
    events = []
    _tick_rage_rounds(character, events=events)
    assert character.data["rage"] is None
    assert events[0].type == "rage"
    assert events[0].state == "end"
    assert "угасла" in events[0].reason

    active = SimpleNamespace(
        name="Грог",
        data={
            "rage": {
                "rounds_left": 5,
                "damage_bonus": 2,
                "attacked": True,
                "damaged": False,
            }
        },
    )
    events = []
    _tick_rage_rounds(active, events=events)
    assert active.data["rage"] == {
        "rounds_left": 4,
        "damage_bonus": 2,
        "attacked": False,
        "damaged": False,
    }
    assert events == []


def test_match_creature_number_forms() -> None:
    creatures = {
        "c-1": {"name": "Гоблин", "dead": False},
        "c-2": {"name": "Гоблин", "dead": False},
    }
    assert match_creature(
        "я атакую гоблина 2", creatures=creatures, monsters=[]
    )[0] == "c-2"
    assert match_creature(
        "я атакую гоблина №2", creatures=creatures, monsters=[]
    )[0] == "c-2"
    assert match_creature(
        "я атакую номер 2 гоблина", creatures=creatures, monsters=[]
    )[0] == "c-2"
    _id, _creature, _statblock, ambiguous = match_creature(
        "я атакую гоблина", creatures=creatures, monsters=[]
    )
    assert ambiguous is not None
    assert "1-й, 2-й" in ambiguous
