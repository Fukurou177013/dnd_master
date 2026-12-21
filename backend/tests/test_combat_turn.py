from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models import (
    CampaignMessage,
    CampaignSceneState,
    CatalogItem,
    Character,
    CharacterCondition,
)
from app.scripts.import_catalog import load_catalog
from app.scripts.import_monsters import load_monsters
from app.scripts.parse_catalog import CatalogRow
from app.scripts.parse_monsters import MONSTERS_FILE, load_monsters_file
from app.services.game_master import _has_fabricated_mechanics
from tests.fakes import FixedRollGenerator

PASSWORD = "correct horse battery staple"


def character_payload(**overrides: object) -> dict:
    payload: dict = {
        "name": "Ariel",
        "level": 1,
        "species": "Elf",
        "character_class": "Wizard",
        "background": "Sage",
        "ability_score_method": "manual",
        "background_ability_bonus": {"constitution": 2, "intelligence": 1},
        "strength": 8,
        "dexterity": 14,
        "constitution": 12,
        "intelligence": 16,
        "wisdom": 10,
        "charisma": 10,
        "data": {"skills": ["Arcana", "History"]},
    }
    payload.update(overrides)
    return payload


def warlock_payload(**overrides: object) -> dict:
    payload: dict = {
        "name": "Corwin",
        "level": 1,
        "species": "Elf",
        "character_class": "Warlock",
        "background": "Sage",
        "ability_score_method": "manual",
        "background_ability_bonus": {"constitution": 2, "intelligence": 1},
        "strength": 8,
        "dexterity": 14,
        "constitution": 12,
        "intelligence": 10,
        "wisdom": 10,
        "charisma": 16,
        "data": {},
    }
    payload.update(overrides)
    return payload


async def register_and_login(client: AsyncClient, email: str) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": PASSWORD,
            "display_name": "Test User",
        },
    )
    assert response.status_code == 201, response.text
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text


async def setup_campaign(
    client: AsyncClient,
    email: str = "combat@example.com",
    **payload_overrides: object,
) -> tuple[str, str]:
    await register_and_login(client, email)
    response = await client.post(
        "/api/v1/characters", json=character_payload(**payload_overrides)
    )
    assert response.status_code == 201, response.text
    character_id = response.json()["id"]
    response = await client.post(
        "/api/v1/campaigns",
        json={"name": "Lost Mine", "character_id": character_id},
    )
    assert response.status_code == 201, response.text
    return character_id, response.json()["id"]


async def setup_warlock_campaign(
    client: AsyncClient,
    email: str,
    **payload_overrides: object,
) -> tuple[str, str]:
    await register_and_login(client, email)
    response = await client.post(
        "/api/v1/characters", json=warlock_payload(**payload_overrides)
    )
    assert response.status_code == 201, response.text
    character_id = response.json()["id"]
    response = await client.post(
        "/api/v1/campaigns",
        json={"name": "Pact Hollow", "character_id": character_id},
    )
    assert response.status_code == 201, response.text
    return character_id, response.json()["id"]


async def seed_monsters(db_session) -> None:
    await load_monsters(db_session, load_monsters_file(MONSTERS_FILE))


async def add_sheet_attack(
    client: AsyncClient,
    character_id: str,
    *,
    name: str,
    attack_bonus: int,
    damage: str,
) -> None:
    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "attacks": [
                {"name": name, "attack_bonus": attack_bonus, "damage": damage}
            ]
        },
    )
    assert response.status_code == 200, response.text


async def load_catalog_rows(
    db_session,
    rows: list[CatalogRow],
) -> dict[str, CatalogItem]:
    await load_catalog(db_session, rows)
    items: dict[str, CatalogItem] = {}
    for row in rows:
        item = await db_session.scalar(
            select(CatalogItem).where(CatalogItem.name == row.name)
        )
        assert item is not None
        items[row.name] = item
    return items


async def add_sheet_spell(
    client: AsyncClient,
    character_id: str,
    *,
    name: str,
    level: int,
    catalog_item_id: str,
) -> None:
    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "spells": [
                {
                    "name": name,
                    "level": level,
                    "catalog_item_id": catalog_item_id,
                }
            ]
        },
    )
    assert response.status_code == 200, response.text


def burning_hands_row() -> CatalogRow:
    return CatalogRow(
        category="spell",
        name="Burning Hands",
        level=1,
        school="Evocation",
        properties={
            "requires_attack_roll": False,
            "attack_type": None,
            "saving_throw": "dexterity",
            "save_effect": "half",
            "damage": "3d6 Fire",
            "damage_structured": {
                "dice": "3d6",
                "type": "Fire",
                "upcast_dice_per_slot": {"dice": "1d6", "above_level": 1},
            },
        },
    )


def cure_wounds_row() -> CatalogRow:
    return CatalogRow(
        category="spell",
        name="Cure Wounds",
        level=1,
        school="Abjuration",
        properties={
            "healing_structured": {
                "dice": "2d8",
                "upcast_dice_per_slot": {"dice": "2d8", "above_level": 1},
            },
        },
    )


def fire_bolt_scaled_row() -> CatalogRow:
    return CatalogRow(
        category="spell",
        name="Fire Bolt",
        level=0,
        school="Evocation",
        properties={
            "requires_attack_roll": True,
            "attack_type": "ranged",
            "damage": "1d10 Fire",
            "damage_structured": {
                "dice": "1d10",
                "type": "Fire",
                "cantrip_scaling": [
                    {"level": 5, "dice": "2d10"},
                    {"level": 11, "dice": "3d10"},
                    {"level": 17, "dice": "4d10"},
                ],
            },
        },
    )


async def get_character_row(db_session, character_id: str) -> Character:
    row = await db_session.get(Character, UUID(str(character_id)))
    assert row is not None
    return row


async def get_scene(db_session, campaign_id: str) -> dict:
    row = await db_session.scalar(
        select(CampaignSceneState).where(
            CampaignSceneState.campaign_id == UUID(str(campaign_id))
        )
    )
    assert row is not None
    return row.state


async def last_user_message(db_session, campaign_id: str) -> CampaignMessage:
    row = await db_session.scalar(
        select(CampaignMessage)
        .where(
            CampaignMessage.campaign_id == UUID(str(campaign_id)),
            CampaignMessage.role == "user",
        )
        .order_by(CampaignMessage.sequence.desc())
    )
    assert row is not None
    return row


async def send_turn(
    client: AsyncClient,
    campaign_id: str,
    content: str,
    client_message_id: str | None = None,
) -> dict:
    payload: dict = {"content": content}
    if client_message_id is not None:
        payload["client_message_id"] = client_message_id
    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_weapon_attack_runs_full_combat_round(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(client)
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]

    exchange = await send_turn(
        client, campaign_id, "Я атакую гоблина кинжалом."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["round"] == 1
    assert "combat_over" not in combat
    assert combat["initiative"] == [
        {"combatant": "Гоблин", "bonus": 2, "d20": 16, "total": 18},
        {"combatant": "Ariel", "bonus": 2, "d20": 14, "total": 16},
    ]
    monster_attack, damage_one, damage_two, attack, goblin_damage = combat[
        "events"
    ]
    assert monster_attack["type"] == "monster_attack"
    assert monster_attack["attacker"] == "Гоблин"
    assert monster_attack["action"] == "Scimitar"
    assert monster_attack["target"] == "Ariel"
    assert monster_attack["attack_bonus"] == 4
    assert monster_attack["d20"] == 12
    assert monster_attack["dice"] == [12]
    assert monster_attack["mode"] == "normal"
    assert monster_attack["target_ac"] == 12
    assert monster_attack["hit"] is True
    assert monster_attack["critical"] is False
    assert monster_attack["attack_total"] == 16
    assert monster_attack["damage"] == [
        {"dice": "1d6+2", "amount": 3, "type": "Slashing", "critical": False},
        {"dice": "1d4", "amount": 1, "type": "Slashing", "critical": False},
    ]
    assert damage_one["type"] == "damage"
    assert damage_one["target"] == "Ariel"
    assert damage_one["hp_before"] == 7
    assert damage_one["hp_after"] == 4
    assert damage_two["hp_before"] == 4
    assert damage_two["hp_after"] == 3
    assert attack["type"] == "attack"
    assert attack["attacker"] == "Ariel"
    assert attack["target"] == "Гоблин"
    assert attack["attack_bonus"] == 5
    assert attack["d20"] == 18
    assert attack["attack_total"] == 23
    assert attack["target_ac"] == 15
    assert attack["hit"] is True
    assert attack["damage"] == [
        {"dice": "1d4+3", "amount": 6, "type": "Piercing", "critical": False}
    ]
    assert goblin_damage["hp_before"] == 10
    assert goblin_damage["hp_after"] == 4
    assert goblin_damage["dead"] is False

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 3

    state = await get_scene(db_session, campaign_id)
    creatures = state["creatures"]
    assert len(creatures) == 1
    creature = next(iter(creatures.values()))
    assert creature["name"] == "Гоблин"
    assert creature["hp"] == 4
    assert not creature.get("dead")
    assert state["combat"]["round"] == 2
    assert [entry["name"] for entry in state["combat"]["order"]] == [
        "Гоблин",
        "Ariel",
    ]

    roll_generator.d20_sequence = [5, 15]
    roll_generator.die_sequence = [4]

    second = await send_turn(
        client, campaign_id, "Снова атакую гоблина кинжалом."
    )
    second_combat = second["user_message"]["combat"]
    assert second_combat["round"] == 2
    assert second_combat["combat_over"] is True
    assert second_combat["initiative"] == []
    miss, final_attack, final_damage = second_combat["events"]
    assert miss["type"] == "monster_attack"
    assert miss["hit"] is False
    assert final_attack["type"] == "attack"
    assert final_attack["d20"] == 15
    assert final_attack["attack_total"] == 20
    assert final_damage["hp_after"] == 0
    assert final_damage["dead"] is True

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 3
    state = await get_scene(db_session, campaign_id)
    assert state["creatures"] == {}
    assert state["combat"] is None


async def test_attack_with_unknown_target_defers(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    _, campaign_id = await setup_campaign(client, "defer@example.com")

    exchange = await send_turn(
        client, campaign_id, "Я атакую ближайшего грузчика."
    )
    assert exchange["user_message"]["combat"] is None
    assert exchange["user_message"]["roll"] is None
    assert roll_generator.calls == 0


async def test_fire_bolt_cast_against_goblin(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "firebolt@example.com"
    )
    fire_bolt = CatalogRow(
        category="spell",
        name="Fire Bolt",
        level=0,
        school="Evocation",
        properties={
            "requires_attack_roll": True,
            "attack_type": "ranged",
            "damage": "1d10 Fire",
            "damage_structured": {"dice": "1d10", "type": "Fire"},
        },
    )
    await load_catalog(db_session, [fire_bolt])
    catalog_item = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Fire Bolt")
    )
    assert catalog_item is not None
    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "spells": [
                {
                    "name": "Fire Bolt",
                    "level": 0,
                    "catalog_item_id": str(catalog_item.id),
                }
            ]
        },
    )
    assert response.status_code == 200, response.text

    roll_generator.d20_sequence = [14, 16, 2, 18]
    roll_generator.die_sequence = [7]

    exchange = await send_turn(
        client, campaign_id, "Кастую огненный снаряд в гоблина."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["round"] == 1
    monster_attack, attack_event, damage_event = combat["events"]
    assert monster_attack["type"] == "monster_attack"
    assert monster_attack["attacker"] == "Гоблин"
    assert monster_attack["hit"] is False
    assert monster_attack["damage"] == []
    assert attack_event["type"] == "attack"
    assert attack_event["attack_bonus"] == 5
    assert attack_event["d20"] == 18
    assert attack_event["attack_total"] == 23
    assert attack_event["hit"] is True
    assert attack_event["damage"] == [
        {"dice": "1d10", "amount": 7, "type": "Fire", "critical": False}
    ]
    assert damage_event["hp_after"] == 3

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == character.max_hp

    state = await get_scene(db_session, campaign_id)
    assert state["combat"]["round"] == 2


async def test_short_rest_spends_hit_die(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "shortrest@example.com"
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 3
    await db_session.commit()

    roll_generator.die_sequence = [1]

    exchange = await send_turn(client, campaign_id, "Делаю короткий отдых.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "short_rest"
    assert event["hp_before"] == 3
    assert event["hp_after"] == 5
    assert event["hit_dice_spent"] == 1
    assert event["hit_dice_remaining"] == 0

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 5
    assert character.data["hit_dice"]["remaining"] == 0


async def test_long_rest_restores_everything(
    client: AsyncClient,
    db_session,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "longrest@example.com"
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 2
    character.temp_hp = 5
    character.data = {
        **character.data,
        "hit_dice": {**character.data["hit_dice"], "remaining": 0},
    }
    await db_session.commit()

    exchange = await send_turn(client, campaign_id, "Устраиваем долгий отдых.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "long_rest"
    assert event["hp_before"] == 2
    assert event["hp_after"] == character.max_hp
    assert event["temp_hp_removed"] == 5
    assert event["hit_dice_restored"] == 1

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == character.max_hp
    assert character.temp_hp == 0
    assert character.data["hit_dice"]["remaining"] == 1
    assert character.data["hit_dice"]["total"] == 1


async def test_death_save_nat20_regains_one_hp(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "deathsave@example.com"
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 0
    await db_session.commit()

    roll_generator.d20_sequence = [20]

    exchange = await send_turn(
        client, campaign_id, "Делаю спасбросок от смерти."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert "round" not in combat
    event = combat["events"][0]
    assert event["type"] == "death_save"
    assert event["d20"] == 20
    assert event["outcome"] == "critical_success"
    assert event["hp_regained"] == 1

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 1
    assert character.data["death_saves"]["successes"] == 0


async def test_death_save_in_active_combat_advances_round(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "deathround@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]
    await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    character = await get_character_row(db_session, character_id)
    character.current_hp = 0
    character.data = {
        **character.data,
        "death_saves": {
            "successes": 0,
            "failures": 0,
            "stable": False,
            "dead": False,
        },
    }
    await db_session.commit()

    roll_generator.d20_sequence = [3, 2, 12]
    roll_generator.die_sequence = []

    exchange = await send_turn(
        client, campaign_id, "Делаю спасбросок от смерти."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["round"] == 2
    assert "combat_over" not in combat
    monster_attack, save_event = combat["events"]
    assert monster_attack["type"] == "monster_attack"
    assert monster_attack["mode"] == "advantage"
    assert monster_attack["dice"] == [3, 2]
    assert monster_attack["d20"] == 3
    assert monster_attack["hit"] is False
    assert save_event["type"] == "death_save"
    assert save_event["d20"] == 12
    assert save_event["outcome"] == "success"
    assert save_event["successes"] == 1
    assert save_event["failures"] == 0

    character = await get_character_row(db_session, character_id)
    assert character.data["death_saves"]["successes"] == 1
    state = await get_scene(db_session, campaign_id)
    assert state["combat"]["round"] == 3


async def test_monster_crit_kills_character_and_ends_combat(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "critdeath@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 16, 20]
    roll_generator.die_sequence = [6, 6, 4, 4]

    exchange = await send_turn(
        client, campaign_id, "Я атакую гоблина кинжалом."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["round"] == 1
    assert combat["combat_over"] is True
    monster_attack, damage_one, damage_two, failure_event = combat["events"]
    assert monster_attack["critical"] is True
    assert monster_attack["damage"] == [
        {"dice": "1d6+2", "amount": 14, "type": "Slashing", "critical": True},
        {"dice": "1d4", "amount": 8, "type": "Slashing", "critical": True},
    ]
    assert damage_one["hp_before"] == 7
    assert damage_one["hp_after"] == 0
    assert damage_two["hp_before"] == 0
    assert damage_two["hp_after"] == 0
    assert failure_event["type"] == "death_save_failure"
    assert failure_event["failures_added"] == 0
    assert failure_event["dead"] is True
    assert failure_event["source"] == "Гоблин (Scimitar): массивный урон"

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 0
    assert character.data["death_saves"]["dead"] is True
    state = await get_scene(db_session, campaign_id)
    assert state["creatures"] == {}
    assert state["combat"] is None

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "персонаж погиб до своего хода, действие пропущено"
    )


async def test_attack_at_zero_hp_defers_without_advancing_round(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "zerohp@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]
    await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    character = await get_character_row(db_session, character_id)
    character.current_hp = 0
    await db_session.commit()

    calls = roll_generator.calls
    scene_before = await get_scene(db_session, campaign_id)
    exchange = await send_turn(
        client, campaign_id, "Снова атакую гоблина кинжалом."
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == calls
    assert await get_scene(db_session, campaign_id) == scene_before

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "персонаж без сознания или мёртв: боевые действия недоступны"
    )


async def test_rest_blocked_in_active_combat(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "restcombat@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]
    await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    calls = roll_generator.calls
    scene_before = await get_scene(db_session, campaign_id)
    exchange = await send_turn(client, campaign_id, "Делаю короткий отдых.")
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == calls
    assert await get_scene(db_session, campaign_id) == scene_before

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "нельзя отдыхать в активном бою"
    )


async def test_monster_condition_on_hit_written(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "wolfcond@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 18, 15, 20]
    roll_generator.die_sequence = [1, 3, 2]

    exchange = await send_turn(client, campaign_id, "Я атакую волка кинжалом.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    monster_attack, _damage_event, condition_event, attack, wolf_damage = (
        combat["events"]
    )
    assert monster_attack["attacker"] == "Волк"
    assert monster_attack["action"] == "Bite"
    assert monster_attack["hit"] is True
    assert condition_event["type"] == "condition"
    assert condition_event["target"] == "Ariel"
    assert condition_event["condition"] == "Prone"
    assert condition_event["source"] == "Волк (Bite)"
    assert attack["critical"] is True
    assert attack["damage"] == [
        {"dice": "1d4+3", "amount": 8, "type": "Piercing", "critical": True}
    ]
    assert wolf_damage["hp_after"] == 3

    condition_rows = list(
        await db_session.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == UUID(str(character_id))
            )
        )
    )
    assert [(row.condition_key, row.source) for row in condition_rows] == [
        ("Prone", "Волк (Bite)")
    ]
    assert condition_rows[0].applied_sequence == 2

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 4
    state = await get_scene(db_session, campaign_id)
    assert state["combat"]["round"] == 2


async def test_monster_damage_breaks_concentration(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "concent@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    character = await get_character_row(db_session, character_id)
    character.data = {
        **character.data,
        "concentration": {
            "catalog_item_id": "00000000-0000-0000-0000-000000000000",
            "name": "Hold Person",
        },
    }
    await db_session.commit()

    roll_generator.d20_sequence = [14, 16, 10, 5, 18]
    roll_generator.die_sequence = [1, 1, 3]

    exchange = await send_turn(
        client, campaign_id, "Я атакую гоблина кинжалом."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event_types = [event["type"] for event in combat["events"]]
    assert "concentration_save" in event_types
    assert "concentration_break" in event_types
    save_event = combat["events"][3]
    assert save_event["type"] == "concentration_save"
    assert save_event["ability"] == "constitution"
    assert save_event["d20"] == 5
    assert save_event["modifier"] == 1
    assert save_event["total"] == 6
    assert save_event["dc"] == 10
    assert save_event["success"] is False
    break_event = combat["events"][4]
    assert break_event["type"] == "concentration_break"
    assert break_event["spell"] == "Hold Person"

    character = await get_character_row(db_session, character_id)
    assert character.data["concentration"] is None
    assert character.current_hp == 3


async def test_monster_without_parseable_attack_skips_with_note(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "catnote@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 19, 15]
    roll_generator.die_sequence = [4]

    exchange = await send_turn(client, campaign_id, "Я атакую кота кинжалом.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["note"] == "Кот пропускает ход: нет разбираемой атаки"
    assert combat["round"] == 1
    assert combat["combat_over"] is True
    attack, damage_event = combat["events"]
    assert attack["type"] == "attack"
    assert attack["target"] == "Кот"
    assert damage_event["hp_after"] == 0
    assert damage_event["dead"] is True

    state = await get_scene(db_session, campaign_id)
    assert state["creatures"] == {}
    assert state["combat"] is None


async def test_new_monster_joins_active_combat(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "joincombat@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]
    await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    roll_generator.d20_sequence = [5, 2, 15, 3]
    roll_generator.die_sequence = [4]

    exchange = await send_turn(client, campaign_id, "Я атакую волка кинжалом.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["round"] == 2
    assert combat["initiative"] == [
        {"combatant": "Волк", "bonus": 2, "d20": 5, "total": 7}
    ]
    goblin_miss, attack, wolf_damage, wolf_miss = combat["events"]
    assert goblin_miss["type"] == "monster_attack"
    assert goblin_miss["attacker"] == "Гоблин"
    assert goblin_miss["hit"] is False
    assert attack["type"] == "attack"
    assert attack["target"] == "Волк"
    assert wolf_damage["hp_after"] == 4
    assert wolf_miss["type"] == "monster_attack"
    assert wolf_miss["attacker"] == "Волк"
    assert wolf_miss["hit"] is False

    state = await get_scene(db_session, campaign_id)
    assert state["combat"]["round"] == 3
    assert [entry["name"] for entry in state["combat"]["order"]] == [
        "Гоблин",
        "Ariel",
        "Волк",
    ]
    creatures = {
        creature["name"]: creature
        for creature in state["creatures"].values()
    }
    assert creatures["Гоблин"]["hp"] == 4
    assert creatures["Волк"]["hp"] == 4


async def test_knocked_out_character_skips_action_but_round_completes(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "knockout@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]
    await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    roll_generator.d20_sequence = [5, 2, 15, 3]
    roll_generator.die_sequence = [4]
    await send_turn(client, campaign_id, "Я атакую волка кинжалом.")

    roll_generator.d20_sequence = [10, 15, 8]
    roll_generator.die_sequence = [2, 2, 1, 1]

    exchange = await send_turn(
        client, campaign_id, "Снова атакую гоблина кинжалом."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["round"] == 3
    assert "combat_over" not in combat
    (
        goblin_hit,
        damage_one,
        damage_two,
        wolf_hit,
        wolf_damage,
        failure_event,
        condition_event,
    ) = combat["events"]
    assert goblin_hit["type"] == "monster_attack"
    assert goblin_hit["hit"] is True
    assert damage_one["hp_before"] == 3
    assert damage_one["hp_after"] == 0
    assert damage_one["knocked_out"] is True
    assert damage_two["hp_before"] == 0
    assert damage_two["hp_after"] == 0
    assert wolf_hit["type"] == "monster_attack"
    assert wolf_hit["attacker"] == "Волк"
    assert wolf_hit["mode"] == "advantage"
    assert wolf_hit["dice"] == [15, 8]
    assert wolf_hit["hit"] is True
    assert wolf_hit["critical"] is True
    assert wolf_damage["hp_after"] == 0
    assert failure_event["type"] == "death_save_failure"
    assert failure_event["failures_added"] == 2
    assert failure_event["failures"] == 2
    assert failure_event["dead"] is False
    assert failure_event["source"] == "Волк (Bite)"
    assert condition_event["type"] == "condition"
    assert condition_event["condition"] == "Prone"
    assert condition_event["source"] == "Волк (Bite)"

    condition_rows = list(
        await db_session.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == UUID(str(character_id))
            )
        )
    )
    assert [(row.condition_key, row.source) for row in condition_rows] == [
        ("Prone", "Волк (Bite)")
    ]

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 0
    assert character.data["death_saves"]["failures"] == 2
    assert character.data["death_saves"]["dead"] is False

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "персонаж без сознания, действие пропущено"
    )

    state = await get_scene(db_session, campaign_id)
    assert state["combat"]["round"] == 4
    assert len(state["creatures"]) == 2


async def test_replay_reuses_combat_without_reroll(
    client: AsyncClient,
    db_session,
    fake_chat,
    roll_generator: FixedRollGenerator,
) -> None:
    from app.services.llm import ProviderUnavailableError

    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(client, "replay@example.com")
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]

    fake_chat.fail_next = ProviderUnavailableError("провайдер недоступен")
    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я атакую гоблина кинжалом.",
            "client_message_id": "replay-1",
        },
    )
    assert response.status_code == 503
    calls_after_first = roll_generator.calls
    assert calls_after_first > 0
    scene_before = await get_scene(db_session, campaign_id)
    condition_rows_before = len(
        list(
            await db_session.scalars(
                select(CharacterCondition).where(
                    CharacterCondition.character_id == UUID(str(character_id))
                )
            )
        )
    )

    exchange = await send_turn(
        client,
        campaign_id,
        "Я атакую гоблина кинжалом.",
        client_message_id="replay-1",
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    player_attack = combat["events"][3]
    assert player_attack["type"] == "attack"
    assert player_attack["d20"] == 18
    assert roll_generator.calls == calls_after_first
    assert await get_scene(db_session, campaign_id) == scene_before
    condition_rows_after = len(
        list(
            await db_session.scalars(
                select(CharacterCondition).where(
                    CharacterCondition.character_id == UUID(str(character_id))
                )
            )
        )
    )
    assert condition_rows_after == condition_rows_before


async def test_cast_without_known_spell_defers(
    client: AsyncClient,
    db_session,
) -> None:
    await seed_monsters(db_session)
    _, campaign_id = await setup_campaign(client, "unknown-spell@example.com")
    exchange = await send_turn(
        client, campaign_id, "Кастую неведомое заклинание тьмы."
    )
    assert exchange["user_message"]["combat"] is None


def test_cast_heal_resets_death_saves_above_zero() -> None:
    from app.services.combat import _execute_cast_heal

    character = SimpleNamespace(
        name="Ariel",
        current_hp=0,
        max_hp=7,
        temp_hp=0,
        data={
            "death_saves": {
                "successes": 1,
                "failures": 2,
                "stable": False,
                "dead": False,
            }
        },
    )
    events: list[Any] = []
    generator = FixedRollGenerator(die_sequence=[4, 4])
    _execute_cast_heal(
        character,
        catalog_name="Healing Word",
        spell_mod=3,
        generator=generator,
        healing_structured=None,
        slot_level=None,
        events=events,
    )
    assert character.current_hp == 7
    assert character.data["death_saves"] == {
        "successes": 0,
        "failures": 0,
        "stable": False,
        "dead": False,
    }
    assert events[0].type == "heal"
    assert events[0].hp_after == 7


def test_guard_allows_numbers_from_events() -> None:
    combat = {
        "version": 1,
        "kind": "combat",
        "round": 2,
        "initiative": [],
        "events": [
            {
                "type": "attack",
                "attacker": "Ariel",
                "target": "Goblin",
                "attack_bonus": 5,
                "d20": 16,
                "dice": [16],
                "mode": "normal",
                "target_ac": 15,
                "hit": True,
                "critical": False,
                "attack_total": 21,
                "damage": [
                    {"dice": "1d4+3", "amount": 6, "type": "Piercing", "critical": False}
                ],
            },
            {
                "type": "damage",
                "target": "Goblin",
                "hp_before": 10,
                "hp_after": 4,
                "temp_hp_before": 0,
                "temp_hp_after": 0,
                "amount": 6,
                "damage_type": "Piercing",
                "knocked_out": False,
                "dead": False,
            },
        ],
    }
    assert not _has_fabricated_mechanics(
        "Кинжал находит цель: итог атаки 21 против AC 15, урон 6, раунд 2.",
        None,
        combat,
    )
    assert _has_fabricated_mechanics(
        "Урон составил 99, итог атаки 30.",
        None,
        combat,
    )
    assert _has_fabricated_mechanics(
        "Урон составил 6.",
        None,
        None,
    )


def test_guard_still_bans_numbers_without_events() -> None:
    assert _has_fabricated_mechanics("Итог атаки 18 против AC 15.")
    assert _has_fabricated_mechanics("d20 показал 17.", None, None)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("Спокойная сцена без чисел.", False),
        ("Урон 5 пробивает защиту.", True),
    ],
)
def test_guard_behaviour_without_combat(content: str, expected: bool) -> None:
    assert _has_fabricated_mechanics(content, None, None) is expected


async def test_cast_save_success_halves_damage(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "bh-half@example.com"
    )
    items = await load_catalog_rows(db_session, [burning_hands_row()])
    await add_sheet_spell(
        client,
        character_id,
        name="Burning Hands",
        level=1,
        catalog_item_id=str(items["Burning Hands"].id),
    )

    roll_generator.d20_sequence = [14, 16, 2, 15]
    roll_generator.die_sequence = [2, 2, 2]

    exchange = await send_turn(
        client, campaign_id, "Накладываю горящие руки на гоблина."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    monster_attack, damage_event, save_event = combat["events"]
    assert monster_attack["type"] == "monster_attack"
    assert monster_attack["hit"] is False
    assert damage_event["type"] == "damage"
    assert damage_event["target"] == "Гоблин"
    assert damage_event["hp_before"] == 10
    assert damage_event["hp_after"] == 7
    assert save_event["type"] == "save"
    assert save_event["actor"] == "Гоблин"
    assert save_event["ability"] == "dexterity"
    assert save_event["dc"] == 13
    assert save_event["d20"] == 15
    assert save_event["modifier"] == 2
    assert save_event["total"] == 17
    assert save_event["success"] is True
    assert save_event["save_effect"] == "half"
    assert save_event["slot_level"] == 1
    assert save_event["damage"] == [
        {"dice": "3d6", "amount": 3, "type": "Fire", "critical": False}
    ]

    character = await get_character_row(db_session, character_id)
    assert character.data["spell_slots"]["slots"]["1"]["remaining"] == 1
    state = await get_scene(db_session, campaign_id)
    assert state["combat"]["round"] == 2


async def test_cast_save_failure_deals_full_damage(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "bh-full@example.com"
    )
    items = await load_catalog_rows(db_session, [burning_hands_row()])
    await add_sheet_spell(
        client,
        character_id,
        name="Burning Hands",
        level=1,
        catalog_item_id=str(items["Burning Hands"].id),
    )

    roll_generator.d20_sequence = [14, 16, 2, 5]
    roll_generator.die_sequence = [2, 2, 2]

    exchange = await send_turn(
        client, campaign_id, "Накладываю горящие руки на гоблина."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    _monster_attack, damage_event, save_event = combat["events"]
    assert save_event["success"] is False
    assert save_event["damage"] == [
        {"dice": "3d6", "amount": 6, "type": "Fire", "critical": False}
    ]
    assert damage_event["hp_before"] == 10
    assert damage_event["hp_after"] == 4

    character = await get_character_row(db_session, character_id)
    assert character.data["spell_slots"]["slots"]["1"]["remaining"] == 1


async def test_cast_save_none_effect_success_deals_no_damage(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "fb-none@example.com"
    )
    frostbite = CatalogRow(
        category="spell",
        name="Frostbite",
        level=0,
        school="Evocation",
        properties={
            "saving_throw": "constitution",
            "save_effect": "none",
            "damage_structured": {"dice": "1d6", "type": "Necrotic"},
        },
    )
    items = await load_catalog_rows(db_session, [frostbite])
    await add_sheet_spell(
        client,
        character_id,
        name="Frostbite",
        level=0,
        catalog_item_id=str(items["Frostbite"].id),
    )

    roll_generator.d20_sequence = [14, 16, 2, 15]
    roll_generator.die_sequence = [3]

    exchange = await send_turn(client, campaign_id, "Кастую Frostbite на гоблина.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    _monster_attack, save_event = combat["events"]
    assert save_event["type"] == "save"
    assert save_event["success"] is True
    assert save_event["save_effect"] == "none"
    assert save_event["damage"] == []
    assert "slot_level" not in save_event

    state = await get_scene(db_session, campaign_id)
    creature = next(iter(state["creatures"].values()))
    assert creature["hp"] == 10


async def test_upcast_heal_uses_declared_slot_and_catalog_dice(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "upcast-heal@example.com", level=5
    )
    items = await load_catalog_rows(db_session, [cure_wounds_row()])
    await add_sheet_spell(
        client,
        character_id,
        name="Cure Wounds",
        level=1,
        catalog_item_id=str(items["Cure Wounds"].id),
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 3
    await db_session.commit()

    roll_generator.die_sequence = [4, 4, 4, 4, 4, 4]

    exchange = await send_turn(
        client, campaign_id, "Кастую исцеление ран ячейкой 3 уровня."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    heal_event = combat["events"][0]
    assert heal_event["type"] == "heal"
    assert heal_event["target"] == "Ariel"
    assert heal_event["hp_before"] == 3
    assert heal_event["hp_after"] == 27
    assert heal_event["amount"] == 24

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 27
    slots = character.data["spell_slots"]["slots"]
    assert slots["1"]["remaining"] == 4
    assert slots["2"]["remaining"] == 3
    assert slots["3"]["remaining"] == 1

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["intent"]["slot_level"] == 3


async def test_cast_declared_slot_below_spell_level_defers(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "low-slot@example.com", level=5
    )
    solar_beam = CatalogRow(
        category="spell",
        name="Solar Beam",
        level=2,
        school="Evocation",
        properties={
            "requires_attack_roll": True,
            "attack_type": "ranged",
            "damage_structured": {"dice": "2d6", "type": "Fire"},
        },
    )
    items = await load_catalog_rows(db_session, [solar_beam])
    await add_sheet_spell(
        client,
        character_id,
        name="Solar Beam",
        level=2,
        catalog_item_id=str(items["Solar Beam"].id),
    )

    calls = roll_generator.calls
    exchange = await send_turn(
        client, campaign_id, "Кастую Solar Beam ячейкой 1 уровня."
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == calls

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "ячейка 1-го уровня ниже уровня заклинания Solar Beam"
    )


async def test_cantrip_scaling_uses_character_level(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "cantrip-scale@example.com", level=5
    )
    items = await load_catalog_rows(db_session, [fire_bolt_scaled_row()])
    await add_sheet_spell(
        client,
        character_id,
        name="Fire Bolt",
        level=0,
        catalog_item_id=str(items["Fire Bolt"].id),
    )

    roll_generator.d20_sequence = [14, 16, 2, 18]
    roll_generator.die_sequence = [5, 5]

    exchange = await send_turn(
        client, campaign_id, "Кастую огненный снаряд в гоблина."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    _monster_attack, attack_event, damage_event = combat["events"]
    assert attack_event["type"] == "attack"
    assert attack_event["hit"] is True
    assert attack_event["damage"] == [
        {"dice": "2d10", "amount": 10, "type": "Fire", "critical": False}
    ]
    assert "slot_level" not in attack_event
    assert damage_event["hp_before"] == 10
    assert damage_event["hp_after"] == 0
    assert damage_event["dead"] is True
    assert combat["combat_over"] is True

    character = await get_character_row(db_session, character_id)
    assert character.data["spell_slots"]["slots"]["1"]["remaining"] == 4


async def test_cantrip_with_declared_slot_defers(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "cantrip-slot@example.com"
    )
    items = await load_catalog_rows(db_session, [fire_bolt_scaled_row()])
    await add_sheet_spell(
        client,
        character_id,
        name="Fire Bolt",
        level=0,
        catalog_item_id=str(items["Fire Bolt"].id),
    )

    calls = roll_generator.calls
    exchange = await send_turn(
        client, campaign_id, "Кастую огненный снаряд ячейкой 2 уровня."
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == calls

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "заговоры не требуют ячеек"
    )


async def test_warlock_casts_at_pact_slot_level(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_warlock_campaign(
        client, "warlock-upcast@example.com", level=5
    )
    items = await load_catalog_rows(db_session, [cure_wounds_row()])
    await add_sheet_spell(
        client,
        character_id,
        name="Cure Wounds",
        level=1,
        catalog_item_id=str(items["Cure Wounds"].id),
    )
    character = await get_character_row(db_session, character_id)
    assert character.data["spell_slots"] == {
        "progression": "warlock",
        "total": 2,
        "remaining": 2,
        "slot_level": 3,
    }
    character.current_hp = 3
    await db_session.commit()

    roll_generator.die_sequence = [4, 4, 4, 4, 4, 4]

    exchange = await send_turn(client, campaign_id, "Кастую исцеление ран.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    heal_event = combat["events"][0]
    assert heal_event["hp_before"] == 3
    assert heal_event["hp_after"] == 30
    assert heal_event["amount"] == 27

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 30
    assert character.data["spell_slots"]["remaining"] == 1
    assert character.data["spell_slots"]["slot_level"] == 3


async def test_warlock_slot_level_mismatch_defers(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_warlock_campaign(
        client, "warlock-mismatch@example.com", level=5
    )
    items = await load_catalog_rows(db_session, [cure_wounds_row()])
    await add_sheet_spell(
        client,
        character_id,
        name="Cure Wounds",
        level=1,
        catalog_item_id=str(items["Cure Wounds"].id),
    )

    calls = roll_generator.calls
    exchange = await send_turn(
        client, campaign_id, "Кастую исцеление ран ячейкой 1 уровня."
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == calls

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "pact-ячейки имеют уровень 3"
    )


async def test_warlock_spell_above_pact_slot_level_defers(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_warlock_campaign(
        client, "warlock-high@example.com", level=5
    )
    wall_of_fire = CatalogRow(
        category="spell",
        name="Wall of Fire",
        level=4,
        school="Evocation",
        properties={},
    )
    items = await load_catalog_rows(db_session, [wall_of_fire])
    await add_sheet_spell(
        client,
        character_id,
        name="Wall of Fire",
        level=4,
        catalog_item_id=str(items["Wall of Fire"].id),
    )

    calls = roll_generator.calls
    exchange = await send_turn(
        client, campaign_id, "Кастую Wall of Fire на гоблина."
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == calls

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "заклинание Wall of Fire выше уровня pact-ячеек"
    )


async def test_short_rest_spends_declared_hit_dice(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "shortrest-two@example.com", level=3
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 3
    await db_session.commit()

    roll_generator.die_sequence = [3, 2]

    exchange = await send_turn(
        client, campaign_id, "Короткий отдых, трачу 2 кости хитов."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "short_rest"
    assert event["hp_before"] == 3
    assert event["hp_after"] == 10
    assert event["hit_dice_spent"] == 2
    assert event["hit_dice_remaining"] == 1
    assert "slots_restored" not in event

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 10
    assert character.data["hit_dice"]["remaining"] == 1

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["intent"]["hit_dice_count"] == 2


async def test_short_rest_too_many_dice_defers(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    _character_id, campaign_id = await setup_campaign(
        client, "shortrest-many@example.com"
    )

    calls = roll_generator.calls
    exchange = await send_turn(
        client, campaign_id, "Короткий отдых, трачу 3 кости хитов."
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == calls

    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "недостаточно костей хитов"
    )


async def test_short_rest_restores_warlock_pact_slots(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_warlock_campaign(
        client, "warlock-shortrest@example.com", level=5
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 3
    character.data = {
        **character.data,
        "spell_slots": {
            **character.data["spell_slots"],
            "remaining": 0,
        },
    }
    await db_session.commit()

    roll_generator.die_sequence = [2]

    exchange = await send_turn(client, campaign_id, "Короткий отдых.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "short_rest"
    assert event["hp_before"] == 3
    assert event["hp_after"] == 6
    assert event["hit_dice_spent"] == 1
    assert event["hit_dice_remaining"] == 4
    assert event["slots_restored"] == {"pact": 2}

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 6
    assert character.data["spell_slots"]["remaining"] == 2
    assert character.data["hit_dice"]["remaining"] == 4


async def test_long_rest_full_canon_package(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "longfull@example.com"
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 2
    character.temp_hp = 5
    character.data = {
        **character.data,
        "hit_dice": {**character.data["hit_dice"], "remaining": 0},
        "spell_slots": {
            **character.data["spell_slots"],
            "slots": {"1": {"total": 2, "remaining": 0}},
        },
        "death_saves": {
            "successes": 0,
            "failures": 2,
            "stable": False,
            "dead": False,
        },
        "concentration": {
            "catalog_item_id": "00000000-0000-0000-0000-000000000000",
            "name": "Hold Person",
        },
    }
    db_session.add(
        CharacterCondition(
            character_id=UUID(str(character_id)),
            condition_key="Exhaustion",
            source="Голод",
            level=2,
            duration=None,
            applied_sequence=1,
        )
    )
    await db_session.commit()

    calls = roll_generator.calls
    exchange = await send_turn(client, campaign_id, "Устраиваем долгий отдых.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    rest_event, break_event, condition_event = combat["events"]
    assert rest_event["type"] == "long_rest"
    assert rest_event["hp_before"] == 2
    assert rest_event["hp_after"] == 7
    assert rest_event["temp_hp_removed"] == 5
    assert rest_event["hit_dice_restored"] == 1
    assert rest_event["slots_restored"] == {"1": 2}
    assert rest_event["death_saves_reset"] is True
    assert break_event["type"] == "concentration_break"
    assert break_event["actor"] == "Ariel"
    assert break_event["spell"] == "Hold Person"
    assert condition_event["type"] == "condition"
    assert condition_event["condition"] == "Exhaustion"
    assert condition_event["target"] == "Ariel"
    assert condition_event["source"] == "долгий отдых"
    assert condition_event["reason"] == "reduced"
    assert condition_event["level"] == 1
    assert roll_generator.calls == calls

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 7
    assert character.temp_hp == 0
    assert character.data["hit_dice"]["remaining"] == 1
    assert character.data["spell_slots"]["slots"]["1"]["remaining"] == 2
    assert character.data["death_saves"] == {
        "successes": 0,
        "failures": 0,
        "stable": False,
        "dead": False,
    }
    assert character.data["concentration"] is None
    condition_rows = list(
        await db_session.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == UUID(str(character_id))
            )
        )
    )
    assert [(row.condition_key, row.level) for row in condition_rows] == [
        ("Exhaustion", 1)
    ]

    exchange = await send_turn(client, campaign_id, "Снова долгий отдых.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    second_rest, removed_event = combat["events"]
    assert second_rest["type"] == "long_rest"
    assert "hit_dice_restored" not in second_rest
    assert "slots_restored" not in second_rest
    assert "death_saves_reset" not in second_rest
    assert removed_event["reason"] == "removed"
    assert "level" not in removed_event

    condition_rows = list(
        await db_session.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == UUID(str(character_id))
            )
        )
    )
    assert condition_rows == []


async def test_replay_short_rest_does_not_reroll(
    client: AsyncClient,
    db_session,
    fake_chat,
    roll_generator: FixedRollGenerator,
) -> None:
    from app.services.llm import ProviderUnavailableError

    character_id, campaign_id = await setup_campaign(
        client, "rest-replay@example.com", level=3
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 3
    await db_session.commit()

    roll_generator.die_sequence = [3, 2]
    fake_chat.fail_next = ProviderUnavailableError("провайдер недоступен")
    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Короткий отдых, трачу 2 кости хитов.",
            "client_message_id": "rest-replay-1",
        },
    )
    assert response.status_code == 503
    calls_after_first = roll_generator.calls
    assert calls_after_first > 0

    exchange = await send_turn(
        client,
        campaign_id,
        "Короткий отдых, трачу 2 кости хитов.",
        client_message_id="rest-replay-1",
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "short_rest"
    assert event["hp_after"] == 10
    assert roll_generator.calls == calls_after_first

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 10
    assert character.data["hit_dice"]["remaining"] == 1


async def test_replay_upcast_heal_does_not_respawn_slot(
    client: AsyncClient,
    db_session,
    fake_chat,
    roll_generator: FixedRollGenerator,
) -> None:
    from app.services.llm import ProviderUnavailableError

    character_id, campaign_id = await setup_campaign(
        client, "heal-replay@example.com", level=5
    )
    items = await load_catalog_rows(db_session, [cure_wounds_row()])
    await add_sheet_spell(
        client,
        character_id,
        name="Cure Wounds",
        level=1,
        catalog_item_id=str(items["Cure Wounds"].id),
    )
    character = await get_character_row(db_session, character_id)
    character.current_hp = 3
    await db_session.commit()

    roll_generator.die_sequence = [4, 4, 4, 4, 4, 4]
    fake_chat.fail_next = ProviderUnavailableError("провайдер недоступен")
    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Кастую исцеление ран ячейкой 3 уровня.",
            "client_message_id": "heal-replay-1",
        },
    )
    assert response.status_code == 503
    calls_after_first = roll_generator.calls
    assert calls_after_first > 0

    exchange = await send_turn(
        client,
        campaign_id,
        "Кастую исцеление ран ячейкой 3 уровня.",
        client_message_id="heal-replay-1",
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    heal_event = combat["events"][0]
    assert heal_event["amount"] == 24
    assert roll_generator.calls == calls_after_first

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 27
    assert character.data["spell_slots"]["slots"]["3"]["remaining"] == 1


def test_format_combat_event_slot_and_rest_lines() -> None:
    from app.services.game_master import _format_combat_event

    attack = {
        "type": "attack",
        "attacker": "Ariel",
        "target": "Гоблин",
        "attack_bonus": 5,
        "d20": 18,
        "dice": [18],
        "mode": "normal",
        "target_ac": 15,
        "hit": True,
        "critical": False,
        "attack_total": 23,
        "damage": [],
        "slot_level": 3,
    }
    assert "ячейкой 3 уровня" in _format_combat_event(attack)

    save = {
        "type": "save",
        "actor": "Гоблин",
        "ability": "dexterity",
        "dc": 13,
        "d20": 15,
        "modifier": 2,
        "success": True,
        "total": 17,
        "damage": [],
        "save_effect": "half",
        "slot_level": 3,
    }
    assert "ячейкой 3 уровня" in _format_combat_event(save)

    applied = {
        "type": "condition",
        "target": "Ariel",
        "condition": "Prone",
        "source": "Волк (Bite)",
        "reason": "applied",
    }
    assert "на Ariel" in _format_combat_event(applied)

    reduced = {
        "type": "condition",
        "target": "Ariel",
        "condition": "Exhaustion",
        "source": "долгий отдых",
        "reason": "reduced",
        "level": 1,
    }
    assert "уменьшено до уровня 1" in _format_combat_event(reduced)

    removed = {
        "type": "condition",
        "target": "Ariel",
        "condition": "Exhaustion",
        "source": "долгий отдых",
        "reason": "removed",
    }
    assert "снято" in _format_combat_event(removed)

    short = {
        "type": "short_rest",
        "actor": "",
        "hp_before": 3,
        "hp_after": 6,
        "hit_dice_spent": 1,
        "hit_dice_remaining": 4,
        "slots_restored": {"pact": 2},
    }
    assert "ячейки магии договора: 2" in _format_combat_event(short)

    long_rest = {
        "type": "long_rest",
        "actor": "",
        "hp_before": 2,
        "hp_after": 7,
        "hit_dice_total": 1,
        "temp_hp_removed": 5,
        "hit_dice_restored": 1,
        "slots_restored": {"1": 2},
        "death_saves_reset": True,
    }
    text = _format_combat_event(long_rest)
    assert "Восстановлено костей хитов: 1" in text
    assert "уровень 1 — 2" in text
    assert "Спасброски от смерти сброшены" in text


def test_guard_allows_numbers_from_rest_events() -> None:
    combat = {
        "version": 1,
        "kind": "combat",
        "initiative": [],
        "events": [
            {
                "type": "long_rest",
                "actor": "",
                "hp_before": 2,
                "hp_after": 7,
                "hit_dice_total": 1,
                "temp_hp_removed": 5,
                "hit_dice_restored": 1,
                "slots_restored": {"1": 2},
                "death_saves_reset": True,
            }
        ],
    }
    assert not _has_fabricated_mechanics(
        "Долгий отдых вернул силы: восстановлено костей хитов 1, "
        "ячейки заклинаний: уровень 1 — 2, спасброски от смерти сброшены.",
        None,
        combat,
    )
    assert _has_fabricated_mechanics(
        "После отдыха гоблин всё же атакует: итог атаки 99.",
        None,
        combat,
    )
