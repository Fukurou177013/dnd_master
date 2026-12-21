from __future__ import annotations

import pytest

from app.rules.character_options import CharacterRulesError
from app.rules.combat import (
    apply_damage,
    apply_heal,
    attack_outcome,
    choose_advantage_d20,
    concentration_save_dc,
    creature_state_from_statblock,
    damage_kills_instantly,
    death_save_failures_from_damage,
    grant_temp_hp,
    initiative_order_entry,
    monster_best_attack,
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
    effective_speed,
    remove_condition,
    upsert_condition,
)
from app.rules.rests import resolve_long_rest, resolve_short_rest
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
