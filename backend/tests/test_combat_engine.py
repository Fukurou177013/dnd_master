from __future__ import annotations

import pytest

from app.rules.character_options import CharacterRulesError
from app.rules.combat import (
    apply_damage,
    apply_heal,
    attack_outcome,
    concentration_save_dc,
    creature_state_from_statblock,
    grant_temp_hp,
    monster_best_attack,
    parse_dice_expression,
    resolve_concentration_save,
    resolve_death_save,
    roll_damage,
)
from app.rules.combat_events import AttackEvent, DamageRoll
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
