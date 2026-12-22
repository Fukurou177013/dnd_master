from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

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
from app.rules.combat_events import DamageRoll
from app.scripts.import_catalog import load_catalog
from app.scripts.import_monsters import load_monsters
from app.scripts.parse_catalog import CatalogRow
from app.scripts.parse_monsters import MONSTERS_FILE, load_monsters_file
from app.services.combat import (
    _apply_character_damage,
    _monster_save_action,
    _tick_condition_durations,
)
from app.services.game_master import (
    _format_combat_event,
    _has_fabricated_mechanics,
)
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


async def add_sheet_inventory(
    client: AsyncClient,
    character_id: str,
    *,
    name: str,
    catalog_item_id: str,
    quantity: int = 1,
) -> None:
    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": name,
                    "quantity": quantity,
                    "catalog_item_id": catalog_item_id,
                }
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


async def set_scene(db_session, campaign_id: str, state: dict) -> None:
    row = await db_session.scalar(
        select(CampaignSceneState).where(
            CampaignSceneState.campaign_id == UUID(str(campaign_id))
        )
    )
    assert row is not None
    row.state = state
    await db_session.commit()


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
    roll_generator.die_sequence = [1, 3]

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
    monster_attack, damage_one, attack, goblin_damage = combat["events"]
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
    ]
    assert damage_one["type"] == "damage"
    assert damage_one["target"] == "Ariel"
    assert damage_one["hp_before"] == 7
    assert damage_one["hp_after"] == 4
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
    assert character.current_hp == 4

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
    assert character.current_hp == 4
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
    roll_generator.die_sequence = [6, 6]

    exchange = await send_turn(
        client, campaign_id, "Я атакую гоблина кинжалом."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["round"] == 1
    assert combat["combat_over"] is True
    monster_attack, damage_one, failure_event = combat["events"]
    assert monster_attack["critical"] is True
    assert monster_attack["damage"] == [
        {"dice": "1d6+2", "amount": 14, "type": "Slashing", "critical": True},
    ]
    assert damage_one["hp_before"] == 7
    assert damage_one["hp_after"] == 0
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
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": {
            **_scene_creature("c-1", "Giant Centipede", "Волк"),
            "hp": 11,
            "max_hp": 11,
        }
    }
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d20_sequence = [14, 18, 15, 20]
    roll_generator.die_sequence = [1, 4, 1]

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
    assert condition_event["condition"] == "Poisoned"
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
        ("Poisoned", "Волк (Bite)")
    ]
    assert condition_rows[0].applied_sequence == 4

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
    roll_generator.die_sequence = [1, 3]

    exchange = await send_turn(
        client, campaign_id, "Я атакую гоблина кинжалом."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event_types = [event["type"] for event in combat["events"]]
    assert "concentration_save" in event_types
    assert "concentration_break" in event_types
    save_event = combat["events"][2]
    assert save_event["type"] == "concentration_save"
    assert save_event["ability"] == "constitution"
    assert save_event["d20"] == 5
    assert save_event["modifier"] == 1
    assert save_event["total"] == 6
    assert save_event["dc"] == 10
    assert save_event["success"] is False
    break_event = combat["events"][3]
    assert break_event["type"] == "concentration_break"
    assert break_event["spell"] == "Hold Person"

    character = await get_character_row(db_session, character_id)
    assert character.data["concentration"] is None
    assert character.current_hp == 4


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
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": {
            **_scene_creature("c-1", "Shrieker Fungus", "Кот"),
            "hp": 5,
            "max_hp": 5,
        }
    }
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d20_sequence = [14, 19, 15]
    roll_generator.die_sequence = [4]

    exchange = await send_turn(client, campaign_id, "Я атакую кота кинжалом.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["note"] == "Кот пропускает ход: нет доступного действия"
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
    roll_generator.die_sequence = [1, 3]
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
    roll_generator.die_sequence = [1, 3]
    await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    roll_generator.d20_sequence = [5, 2, 15, 3]
    roll_generator.die_sequence = [4]
    await send_turn(client, campaign_id, "Я атакую волка кинжалом.")

    roll_generator.d20_sequence = [10, 15, 8]
    roll_generator.die_sequence = [2, 1, 1]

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
        wolf_hit,
        wolf_damage,
        failure_event,
    ) = combat["events"]
    assert goblin_hit["type"] == "monster_attack"
    assert goblin_hit["hit"] is True
    assert damage_one["hp_before"] == 4
    assert damage_one["hp_after"] == 0
    assert damage_one["knocked_out"] is True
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
    roll_generator.die_sequence = [1, 3]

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
    player_attack = combat["events"][2]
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


def test_guard_blocks_resource_and_rage_numbers_without_events() -> None:
    assert _has_fabricated_mechanics(
        "Второе дыхание восстановило 5 хитов.", None, None
    )
    assert _has_fabricated_mechanics(
        "Ярость добавляет 2 к урону каждой атаке.", None, None
    )
    assert _has_fabricated_mechanics(
        "У тебя осталось 2 применения изгнания нежити.", None, None
    )
    assert _has_fabricated_mechanics(
        "Ты восстановил 3 очка фокуса.", None, None
    )


def test_guard_allows_resource_and_rage_numbers_from_events() -> None:
    combat = {
        "version": 1,
        "kind": "combat",
        "initiative": [],
        "events": [
            {
                "type": "heal",
                "target": "Ariel",
                "amount": 7,
                "hp_before": 4,
                "hp_after": 11,
            },
            {
                "type": "resource",
                "actor": "Ariel",
                "resource": "second_wind",
                "spent": 1,
                "remaining": 1,
                "total": 2,
            },
            {
                "type": "ability",
                "actor": "Ariel",
                "ability": "second_wind",
            },
            {
                "type": "rage",
                "actor": "Ariel",
                "state": "start",
                "rounds_left": 100,
                "damage_bonus": 2,
            },
            {
                "type": "resource",
                "actor": "Ariel",
                "resource": "rages",
                "spent": 1,
                "remaining": 1,
                "total": 2,
            },
        ],
    }
    assert not _has_fabricated_mechanics(
        "Второе дыхание восстановило 7 хитов; ярость даёт бонус урона 2, "
        "применений ярости осталось 1.",
        None,
        combat,
    )


async def add_character_condition(
    db_session,
    character_id: str,
    *,
    condition_key: str,
    level: int | None = None,
    duration: dict | None = None,
) -> None:
    db_session.add(
        CharacterCondition(
            character_id=UUID(str(character_id)),
            condition_key=condition_key,
            source="тестовое состояние",
            level=level,
            duration=duration,
            applied_sequence=1,
        )
    )
    await db_session.commit()


async def test_round_tick_expires_character_condition(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "tickrounds@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await add_character_condition(
        db_session,
        character_id,
        condition_key="Charmed",
        duration={"kind": "rounds", "rounds": 1},
    )
    roll_generator.d20_sequence = [10, 14, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]

    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    removal = combat["events"][-1]
    assert removal["type"] == "condition"
    assert removal["condition"] == "Charmed"
    assert removal["reason"] == "removed"
    assert removal["target"] == "Ariel"

    rows = list(
        await db_session.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == UUID(str(character_id))
            )
        )
    )
    assert rows == []


async def test_combat_end_clears_combat_duration_only(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "combattend@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await add_character_condition(
        db_session,
        character_id,
        condition_key="Charmed",
        duration={"kind": "combat"},
    )
    await add_character_condition(
        db_session,
        character_id,
        condition_key="Exhaustion",
        level=1,
    )
    roll_generator.d20_sequence = [10, 14, 12, 20]
    roll_generator.die_sequence = [1, 4, 4]

    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["combat_over"] is True
    removal = combat["events"][-1]
    assert removal["type"] == "condition"
    assert removal["condition"] == "Charmed"
    assert removal["reason"] == "removed"

    rows = {
        row.condition_key: row
        for row in await db_session.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == UUID(str(character_id))
            )
        )
    }
    assert set(rows) == {"Exhaustion"}


async def test_character_damage_removes_until_damage_condition(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "untildamage@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await add_character_condition(
        db_session,
        character_id,
        condition_key="Frightened",
        duration={"kind": "until_damage", "rounds": 10},
    )
    roll_generator.d20_sequence = [10, 14, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]

    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    removal = next(
        event
        for event in combat["events"]
        if event.get("type") == "condition"
    )
    assert removal["condition"] == "Frightened"
    assert removal["reason"] == "removed"
    rows = list(
        await db_session.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == UUID(str(character_id))
            )
        )
    )
    assert rows == []


async def test_condition_immunity_blocks_spell_condition(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "immune@example.com"
    )
    poison_hex = CatalogRow(
        category="spell",
        name="Poison Hex",
        level=1,
        school="Necromancy",
        properties={
            "saving_throw": "constitution",
            "save_effect": "none",
            "damage_structured": {"dice": "2d8", "type": "Necrotic"},
            "conditions_on_fail": ["Poisoned"],
            "concentration": False,
        },
    )
    await load_catalog(db_session, [poison_hex])
    catalog_item = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Poison Hex")
    )
    assert catalog_item is not None
    await add_sheet_spell(
        client,
        character_id,
        name="Poison Hex",
        level=1,
        catalog_item_id=str(catalog_item.id),
    )
    roll_generator.d20_sequence = [10, 14, 12, 2, 2]
    roll_generator.die_sequence = [1, 4, 4]

    exchange = await send_turn(
        client,
        campaign_id,
        "Кастую poison hex ячейкой 1 уровня на анимированный доспех.",
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["note"] == (
        "Анимированный доспех невосприимчив к состоянию Poisoned"
    )
    save_event = next(
        event for event in combat["events"] if event.get("type") == "save"
    )
    assert save_event["actor"] == "Анимированный доспех"
    assert save_event["success"] is False
    monster_attacks = [
        event
        for event in combat["events"]
        if event.get("type") == "monster_attack"
    ]
    assert len(monster_attacks) == 2
    condition_events = [
        event
        for event in combat["events"]
        if event.get("type") == "condition"
    ]
    assert condition_events == []
    state = await get_scene(db_session, campaign_id)
    creature = next(iter(state["creatures"].values()))
    assert creature["conditions"] == {}
    assert creature["hp"] == 25


async def test_blinded_character_rolls_disadvantage_and_monster_advantage(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "blinded@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await add_character_condition(db_session, character_id, condition_key="Blinded")
    roll_generator.d20_sequence = [10, 14, 5, 15, 18, 3]
    roll_generator.die_sequence = [1]

    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    monster_attack, damage_event, attack = combat["events"]
    assert monster_attack["type"] == "monster_attack"
    assert monster_attack["mode"] == "advantage"
    assert monster_attack["dice"] == [5, 15]
    assert monster_attack["d20"] == 15
    assert monster_attack["hit"] is True
    assert attack["mode"] == "disadvantage"
    assert attack["dice"] == [18, 3]
    assert attack["d20"] == 3
    assert attack["attack_total"] == 8
    assert attack["hit"] is False
    assert damage_event["type"] == "damage"
    assert damage_event["target"] == "Ariel"


async def test_paralyzed_character_cannot_act(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "paralyzed@example.com"
    )
    await add_character_condition(
        db_session, character_id, condition_key="Paralyzed"
    )

    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == 0
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "персонаж бездействует: боевые действия недоступны"
    )


async def test_exhaustion_penalizes_initiative_and_attack(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "exhausted@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await add_character_condition(
        db_session, character_id, condition_key="Exhaustion", level=1
    )
    roll_generator.d20_sequence = [10, 14, 12, 18]
    roll_generator.die_sequence = [1, 3]

    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    initiative = {
        entry["combatant"]: entry for entry in combat["initiative"]
    }
    assert initiative["Ariel"] == {
        "combatant": "Ariel",
        "bonus": 0,
        "d20": 10,
        "total": 10,
    }
    _monster_attack, _damage, attack, goblin_damage = combat["events"]
    assert _monster_attack["mode"] == "normal"
    assert attack["attack_bonus"] == 5
    assert attack["exhaustion_penalty"] == 2
    assert attack["attack_total"] == 21
    assert attack["hit"] is True
    assert goblin_damage["hp_after"] == 4


def _goblin_creature(creature_id: str) -> dict:
    return {
        "id": creature_id,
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
        "dead": False,
    }


async def test_same_name_creatures_require_disambiguation(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "twogoblins@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await send_turn(client, campaign_id, "Я осматриваюсь.")  # создаёт сцену
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": _goblin_creature("c-1"),
        "c-2": _goblin_creature("c-2"),
    }
    await set_scene(db_session, campaign_id, scene)

    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == 0
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "уточни цель: несколько существ «Гоблин» — 1-й, 2-й"
    )
    assert (await get_scene(db_session, campaign_id))["creatures"] == {
        "c-1": _goblin_creature("c-1"),
        "c-2": _goblin_creature("c-2"),
    }


async def test_same_name_creatures_select_by_ordinal(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "goblinordinal@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": _goblin_creature("c-1"),
        "c-2": _goblin_creature("c-2"),
    }
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d20_sequence = [10, 5, 14, 12, 18, 2]
    roll_generator.die_sequence = [1, 3]

    exchange = await send_turn(
        client, campaign_id, "Я атакую второго гоблина кинжалом."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["round"] == 1
    events = combat["events"]
    monster_attack = events[0]
    _damage = events[1]
    attack, goblin_damage = events[2:4]
    second_monster_attack = events[4]
    assert monster_attack["attacker"] == "Гоблин"
    assert monster_attack["hit"] is True
    assert second_monster_attack["attacker"] == "Гоблин"
    assert second_monster_attack["hit"] is False
    assert attack["hit"] is True
    assert goblin_damage["hp_after"] == 4
    state = await get_scene(db_session, campaign_id)
    assert state["creatures"]["c-1"]["hp"] == 10
    assert state["creatures"]["c-2"]["hp"] == 4


async def test_same_name_creatures_single_alive_resolves(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "goblinsingle@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    dead_goblin = _goblin_creature("c-2")
    dead_goblin["dead"] = True
    scene["creatures"] = {
        "c-1": _goblin_creature("c-1"),
        "c-2": dead_goblin,
    }
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d20_sequence = [10, 5, 18, 12]
    roll_generator.die_sequence = [3, 1]

    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    attack, goblin_damage, _monster_attack, _damage = combat["events"]
    assert attack["hit"] is True
    assert goblin_damage["hp_after"] == 4
    state = await get_scene(db_session, campaign_id)
    assert state["creatures"]["c-1"]["hp"] == 4


async def test_ankheg_falls_back_to_bite_when_recharge_unavailable(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "ankhegrecharge@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d6 = 4
    roll_generator.d20_sequence = [10, 2, 18, 2]
    roll_generator.die_sequence = [3]

    exchange = await send_turn(client, campaign_id, "Я атакую анкега кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert "note" not in combat
    assert not any(
        event["type"] == "save" for event in combat["events"]
    )
    attack, ankheg_damage, monster_attack = combat["events"]
    assert attack["type"] == "attack"
    assert attack["target"] == "Анкег"
    assert ankheg_damage["hp_after"] == 39
    assert monster_attack["type"] == "monster_attack"
    assert monster_attack["action"] == "Bite"
    assert monster_attack["hit"] is False


async def test_monster_save_action_rolls_character_save(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "ankhegsave@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d6 = 6
    roll_generator.d20_sequence = [10, 2, 18, 5]
    roll_generator.die_sequence = [3, 1, 1, 1, 1]

    exchange = await send_turn(client, campaign_id, "Я атакую анкега кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert "note" not in combat
    attack, ankheg_damage, save_event, character_damage = combat["events"]
    assert attack["type"] == "attack"
    assert ankheg_damage["hp_after"] == 39
    assert save_event["type"] == "save"
    assert save_event["actor"] == "Ariel"
    assert save_event["action"] == "Acid Spray"
    assert save_event["ability"] == "dexterity"
    assert save_event["dc"] == 12
    assert save_event["d20"] == 5
    assert save_event["modifier"] == 2
    assert save_event["total"] == 7
    assert save_event["success"] is False
    assert save_event["save_effect"] == "half"
    assert save_event["damage"] == [
        {"dice": "4d6", "amount": 4, "type": "Acid", "critical": False}
    ]
    assert character_damage["type"] == "damage"
    assert character_damage["target"] == "Ariel"
    assert character_damage["hp_after"] == 3


async def _set_character_data(db_session, character_id: str, mutate) -> None:
    character = await db_session.get(Character, UUID(str(character_id)))
    assert character is not None
    data = dict(character.data or {})
    mutate(data)
    character.data = data
    await db_session.commit()


async def test_short_rest_restores_class_resources(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "restresources@example.com",
        character_class="Fighter",
        constitution=14,
    )

    def spend(data: dict) -> None:
        resources = data.get("class_resources") or {}
        entry = resources.get("second_wind")
        if isinstance(entry, dict):
            data["class_resources"] = {
                **resources,
                "second_wind": {**entry, "remaining": 1},
            }
        data["rage"] = {"rounds_left": 3, "damage_bonus": 2}
        data["dodge"] = {"until": "start_of_next_turn", "round": 1}

    await _set_character_data(db_session, character_id, spend)
    roll_generator.die_sequence = [6]

    exchange = await send_turn(client, campaign_id, "Делаю короткий отдых.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "short_rest"
    assert event["resources_restored"] == {"second_wind": 1}

    character = await db_session.get(Character, UUID(str(character_id)))
    assert character is not None
    resources = character.data["class_resources"]
    assert resources["second_wind"] == {"total": 2, "remaining": 2}
    assert character.data["rage"] is None
    assert character.data["dodge"] is None


async def test_long_rest_restores_all_class_resources(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "longrestresources@example.com",
        character_class="Barbarian",
        strength=16,
        constitution=14,
    )

    def spend(data: dict) -> None:
        resources = data.get("class_resources") or {}
        entry = resources.get("rages")
        if isinstance(entry, dict):
            data["class_resources"] = {
                **resources,
                "rages": {**entry, "remaining": 0},
            }
        data["rage"] = {"rounds_left": 5, "damage_bonus": 2}
        data["dodge"] = {"until": "start_of_next_turn", "round": 2}

    await _set_character_data(db_session, character_id, spend)

    exchange = await send_turn(client, campaign_id, "Делаю долгий отдых.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "long_rest"
    assert event["resources_restored"] == {"rages": 2}

    character = await db_session.get(Character, UUID(str(character_id)))
    assert character is not None
    resources = character.data["class_resources"]
    assert resources["rages"]["remaining"] == 2
    assert character.data["rage"] is None
    assert character.data["dodge"] is None


async def test_short_rest_leaves_bardic_without_font(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "bardrest@example.com",
        character_class="Bard",
        charisma=16,
        constitution=14,
    )

    def spend(data: dict) -> None:
        resources = data.get("class_resources") or {}
        entry = resources.get("bardic_inspiration")
        if isinstance(entry, dict):
            data["class_resources"] = {
                **resources,
                "bardic_inspiration": {**entry, "remaining": 0},
            }

    await _set_character_data(db_session, character_id, spend)
    roll_generator.die_sequence = [6]

    exchange = await send_turn(client, campaign_id, "Делаю короткий отдых.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert "resources_restored" not in event

    character = await db_session.get(Character, UUID(str(character_id)))
    assert character is not None
    entry = character.data["class_resources"]["bardic_inspiration"]
    assert entry["remaining"] == 0


async def test_rage_activation_spends_resource_and_boosts_damage(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    battleaxe = CatalogRow(
        category="weapon",
        name="Battleaxe",
        level=None,
        school=None,
        properties={
            "damage": "1d8 Slashing",
            "ranged": False,
            "finesse": False,
        },
    )
    await load_catalog(db_session, [battleaxe])
    axe_item = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Battleaxe")
    )
    assert axe_item is not None
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "ragebarb@example.com",
        character_class="Barbarian",
        strength=16,
        max_hp=12,
        armor_class=14,
    )
    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": "Battleaxe",
                    "quantity": 1,
                    "catalog_item_id": str(axe_item.id),
                }
            ]
        },
    )
    assert response.status_code == 200, response.text

    exchange = await send_turn(client, campaign_id, "Впадаю в ярость!")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    rage_event, resource_event, ability_event = combat["events"]
    assert rage_event["type"] == "rage"
    assert rage_event["state"] == "start"
    assert rage_event["damage_bonus"] == 2
    assert resource_event["type"] == "resource"
    assert resource_event["resource"] == "rages"
    assert resource_event["spent"] == 1
    assert resource_event["remaining"] == 1
    assert resource_event["total"] == 2
    assert ability_event["type"] == "ability"
    assert ability_event["ability"] == "rage"

    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 4]

    exchange = await send_turn(
        client, campaign_id, "Атакую гоблина боевым топором."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    events = combat["events"]
    attack = next(
        event for event in events if event["type"] == "attack"
    )
    assert attack["hit"] is True
    assert len(attack["damage"]) == 2
    assert attack["damage"][0]["dice"] == "1d8"
    assert attack["damage"][0]["amount"] == 4
    assert attack["damage"][1] == {
        "dice": "+2",
        "amount": 2,
        "type": None,
        "critical": False,
    }
    goblin_damage = next(
        event
        for event in events
        if event.get("type") == "damage" and event["target"] == "Гоблин"
    )
    assert goblin_damage["hp_after"] == 4

    roll_generator.d20_sequence = [2]
    exchange = await send_turn(client, campaign_id, "Завершаю ярость.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    end_event = next(
        event for event in combat["events"] if event["type"] == "rage"
    )
    assert end_event["state"] == "end"
    assert end_event["reason"] == "завершена игроком"
    character = await db_session.get(Character, UUID(str(character_id)))
    assert character is not None
    assert character.data["rage"] is None


async def test_rage_without_resource_is_deferred(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    _character_id, campaign_id = await setup_campaign(
        client, "ragewiz@example.com"
    )

    exchange = await send_turn(client, campaign_id, "Впадаю в ярость!")

    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == 0
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "нет доступных применений ярости"
    )


async def test_second_wind_heals_and_spends(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "secondwind@example.com",
        character_class="Fighter",
        constitution=14,
        max_hp=10,
    )

    def damage(data: dict) -> None:
        del data

    await _set_character_data(db_session, character_id, damage)
    character = await db_session.get(Character, UUID(str(character_id)))
    assert character is not None
    character.current_hp = 4
    await db_session.commit()
    roll_generator.die_sequence = [6]

    exchange = await send_turn(
        client, campaign_id, "Использую второе дыхание."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    heal_event, resource_event, ability_event = combat["events"]
    assert heal_event["type"] == "heal"
    assert heal_event["hp_before"] == 4
    assert heal_event["amount"] == 7
    assert heal_event["hp_after"] == 11
    assert resource_event["resource"] == "second_wind"
    assert resource_event["remaining"] == 1
    assert ability_event["ability"] == "second_wind"


def _scene_creature(creature_id: str, key: str, name: str) -> dict:
    return {
        "id": creature_id,
        "key": key,
        "name": name,
        "is_monster": True,
        "ac": 15,
        "hp": 10,
        "max_hp": 10,
        "temp_hp": 0,
        "initiative_bonus": 2,
        "conditions": {},
        "uses_left": {},
        "dead": False,
    }


async def test_turn_undead_saves_against_scene_undead(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    _character_id, campaign_id = await setup_campaign(
        client,
        "turnundead@example.com",
        character_class="Cleric",
        level=2,
        wisdom=16,
    )
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": _scene_creature("c-1", "Skeleton", "Скелет"),
        "c-2": _scene_creature("c-2", "Goblin Warrior", "Гоблин"),
    }
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d20_sequence = [2]

    exchange = await send_turn(client, campaign_id, "Использую изгнание нежити.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    resource_event, ability_event, save_event = combat["events"][:3]
    assert resource_event["resource"] == "channel_divinity"
    assert resource_event["remaining"] == 1
    assert ability_event["ability"] == "turn_undead"
    assert save_event["actor"] == "Скелет"
    assert save_event["ability"] == "wisdom"
    assert save_event["dc"] == 13
    assert save_event["action"] == "Turn Undead"
    assert save_event["modifier"] == -1
    assert save_event["total"] == 1
    assert save_event["success"] is False
    condition_events = [
        event for event in combat["events"] if event.get("type") == "condition"
    ]
    assert [event["condition"] for event in condition_events] == [
        "Frightened",
        "Incapacitated",
    ]
    state = await get_scene(db_session, campaign_id)
    skeleton_conditions = state["creatures"]["c-1"]["conditions"]
    assert set(skeleton_conditions) == {"Frightened", "Incapacitated"}
    assert skeleton_conditions["Frightened"]["duration"] == {
        "kind": "until_damage",
        "rounds": 10,
    }
    assert state["creatures"]["c-2"]["conditions"] == {}


async def test_dodge_costs_focus_and_penalizes_monster_attacks(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "dodgemonk@example.com",
        character_class="Monk",
        level=2,
        dexterity=16,
        wisdom=14,
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [10, 5, 18]
    roll_generator.die_sequence = [3]
    exchange = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")
    assert exchange["user_message"]["combat"] is not None

    roll_generator.d20_sequence = [11, 3]
    roll_generator.die_sequence = []
    exchange = await send_turn(client, campaign_id, "Уклоняюсь.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    resource_event, ability_event, monster_attack = combat["events"]
    assert resource_event["type"] == "resource"
    assert resource_event["resource"] == "focus_points"
    assert resource_event["remaining"] == 1
    assert ability_event["ability"] == "dodge"
    assert monster_attack["type"] == "monster_attack"
    assert monster_attack["mode"] == "disadvantage"
    assert monster_attack["dice"] == [11, 3]
    assert monster_attack["d20"] == 3
    assert monster_attack["hit"] is False


async def test_magical_cunning_restores_pact_slots(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_warlock_campaign(
        client,
        "magicalcunning@example.com",
        level=2,
    )

    def spend(data: dict) -> None:
        slots = data.get("spell_slots") or {}
        if slots.get("progression") == "warlock":
            data["spell_slots"] = {**slots, "remaining": 0}

    await _set_character_data(db_session, character_id, spend)

    exchange = await send_turn(
        client, campaign_id, "Использую магическую хитрость."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["note"] == (
        "магическая хитрость: восстановлено pact-ячеек — 1"
    )
    resource_event, ability_event = combat["events"]
    assert resource_event["resource"] == "magical_cunning"
    assert resource_event["remaining"] == 0
    assert ability_event["ability"] == "magical_cunning"
    character = await db_session.get(Character, UUID(str(character_id)))
    assert character is not None
    assert character.data["spell_slots"]["remaining"] == 1


async def _set_hp(
    db_session,
    character_id: str,
    current_hp: int,
    max_hp: int,
) -> None:
    character = await db_session.get(Character, UUID(str(character_id)))
    assert character is not None
    character.current_hp = current_hp
    character.max_hp = max_hp
    await db_session.commit()


async def test_dodge_applies_to_pre_monster_attacks_next_round(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "dodgepre@example.com",
        character_class="Monk",
        level=2,
        dexterity=16,
        wisdom=14,
        constitution=14,
    )
    await _set_hp(db_session, character_id, 30, 30)
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [12, 16, 10, 18]
    roll_generator.die_sequence = [1, 1, 3]
    first = await send_turn(client, campaign_id, "Я атакую гоблина кинжалом.")
    assert first["user_message"]["combat"] is not None

    roll_generator.d20_sequence = [12]
    roll_generator.die_sequence = [1, 1]
    second = await send_turn(client, campaign_id, "Уклоняюсь.")
    assert second["user_message"]["combat"] is not None

    roll_generator.d20_sequence = [11, 3, 18]
    roll_generator.die_sequence = [3]
    exchange = await send_turn(
        client, campaign_id, "Я атакую гоблина кинжалом."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    monster_attack, attack = (
        combat["events"][0],
        combat["events"][1],
    )
    assert monster_attack["type"] == "monster_attack"
    assert monster_attack["mode"] == "disadvantage"
    assert monster_attack["dice"] == [11, 3]
    assert monster_attack["d20"] == 3
    assert monster_attack["hit"] is False
    assert attack["type"] == "attack"
    assert attack["hit"] is True


def _dragon_creature() -> dict:
    return {
        "id": "c-1",
        "key": "Adult Black Dragon",
        "name": "Дракон",
        "is_monster": True,
        "ac": 19,
        "hp": 195,
        "max_hp": 195,
        "temp_hp": 0,
        "initiative_bonus": 12,
        "conditions": {},
        "uses_left": {},
        "dead": False,
    }


async def test_dragon_uses_recharge_breath_before_multiattack(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "dragonbreath@example.com"
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {"c-1": _dragon_creature()}
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d6 = 6
    roll_generator.d20_sequence = [5, 2, 2]

    exchange = await send_turn(client, campaign_id, "Я атакую дракона кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    save_event, damage_event = combat["events"]
    assert save_event["type"] == "save"
    assert save_event["actor"] == "Ariel"
    assert save_event["action"] == "Acid Breath"
    assert save_event["ability"] == "dexterity"
    assert save_event["dc"] == 18
    assert save_event["total"] == 4
    assert save_event["success"] is False
    assert save_event["save_effect"] == "half"
    assert damage_event["type"] == "damage"
    assert damage_event["amount"] == 12
    assert damage_event["damage_type"] == "Acid"
    assert not any(
        event["type"] == "monster_attack" for event in combat["events"]
    )
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "персонаж без сознания, действие пропущено"
    )


async def test_dragon_falls_back_to_multiattack_when_recharge_fails(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "dragonmulti@example.com", level=5
    )
    await _set_hp(db_session, character_id, 60, 60)
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": {
            "id": "c-1",
            "key": "Adult White Dragon",
            "name": "Дракон",
            "is_monster": True,
            "ac": 18,
            "hp": 200,
            "max_hp": 200,
            "temp_hp": 0,
            "initiative_bonus": 10,
            "conditions": {},
            "uses_left": {},
            "dead": False,
        }
    }
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d6 = 4
    roll_generator.d20_sequence = [5, 2, 2, 2, 2, 18]

    exchange = await send_turn(client, campaign_id, "Я атакую дракона кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    monster_attacks = [
        event
        for event in combat["events"]
        if event["type"] == "monster_attack"
    ]
    assert [event["action"] for event in monster_attacks] == ["Rend"] * 3
    assert not any(
        event["type"] == "save" for event in combat["events"]
    )


async def test_lay_on_hands_self_heal_and_named_creature_deferred(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "layhands@example.com",
        character_class="Paladin",
        level=1,
        strength=16,
        charisma=14,
        constitution=14,
    )
    await _set_hp(db_session, character_id, 4, 20)

    exchange = await send_turn(
        client, campaign_id, "Накладываю руки на гоблина, трачу 5 хитов."
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == 0
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "лечение другого существа пока арбитрское"
    )

    exchange = await send_turn(
        client, campaign_id, "Накладываю руки на себя, трачу 5 хитов."
    )
    assert roll_generator.calls == 0
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    heal_event, resource_event, ability_event = combat["events"]
    assert heal_event["type"] == "heal"
    assert heal_event["hp_before"] == 4
    assert heal_event["amount"] == 5
    assert heal_event["hp_after"] == 9
    assert resource_event["resource"] == "lay_on_hands"
    assert resource_event["spent"] == 5
    assert resource_event["remaining"] == 0
    assert ability_event["ability"] == "lay_on_hands"


async def test_magical_cunning_full_slots_deferred(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    _character_id, campaign_id = await setup_warlock_campaign(
        client, "cunningfull@example.com", level=2
    )

    exchange = await send_turn(
        client, campaign_id, "Использую магическую хитрость."
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == 0
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "все pact-ячейки уже полны"
    )


async def test_turn_undead_without_undead_deferred(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "turnundeadnone@example.com",
        character_class="Cleric",
        level=2,
        wisdom=16,
    )
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": _scene_creature("c-1", "Goblin Warrior", "Гоблин")
    }
    await set_scene(db_session, campaign_id, scene)

    exchange = await send_turn(client, campaign_id, "Использую изгнание нежити.")

    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == 0
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "в сцене нет нежити"
    )
    character = await get_character_row(db_session, character_id)
    assert character.data["class_resources"]["channel_divinity"][
        "remaining"
    ] == 2


async def test_divine_spark_heal(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "sparkheal@example.com",
        character_class="Cleric",
        level=2,
        wisdom=16,
        constitution=14,
    )
    await _set_hp(db_session, character_id, 4, 20)
    roll_generator.die_sequence = [5]

    exchange = await send_turn(
        client, campaign_id, "Божественной искрой лечу себя."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    resource_event, heal_event, ability_event = combat["events"]
    assert resource_event["resource"] == "channel_divinity"
    assert resource_event["spent"] == 1
    assert resource_event["remaining"] == 1
    assert heal_event["type"] == "heal"
    assert heal_event["hp_before"] == 4
    assert heal_event["amount"] == 8
    assert heal_event["hp_after"] == 12
    assert ability_event["ability"] == "divine_spark"
    assert ability_event["detail"] == "лечение"
    assert roll_generator.calls == 1


async def test_divine_spark_damage_save_and_halving(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    _character_id, campaign_id = await setup_campaign(
        client,
        "sparkdamage@example.com",
        character_class="Cleric",
        level=2,
        wisdom=16,
        constitution=14,
    )
    roll_generator.d20_sequence = [10, 5, 2, 2]
    roll_generator.die_sequence = [5]

    exchange = await send_turn(
        client,
        campaign_id,
        "Божественной искрой наношу некротический урон гоблину.",
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    events = combat["events"]
    resource_event, damage_event, ability_event, save_event = events[:4]
    assert resource_event["resource"] == "channel_divinity"
    assert damage_event["type"] == "damage"
    assert damage_event["target"] == "Гоблин"
    assert damage_event["amount"] == 8
    assert damage_event["damage_type"] == "Necrotic"
    assert damage_event["hp_after"] == 2
    assert ability_event["ability"] == "divine_spark"
    assert ability_event["target"] == "Гоблин"
    assert save_event["type"] == "save"
    assert save_event["actor"] == "Гоблин"
    assert save_event["ability"] == "constitution"
    assert save_event["action"] == "Divine Spark"
    assert save_event["dc"] == 13
    assert save_event["d20"] == 2
    assert save_event["modifier"] == 0
    assert save_event["total"] == 2
    assert save_event["success"] is False
    assert save_event["save_effect"] == "half"
    assert save_event["damage"] == [
        {
            "dice": "1d8+3",
            "amount": 8,
            "type": "Necrotic",
            "critical": False,
        }
    ]
    assert events[4]["type"] == "monster_attack"


async def test_flurry_of_blows_strikes_twice(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "flurry@example.com",
        character_class="Monk",
        level=2,
        dexterity=16,
        wisdom=14,
        constitution=14,
    )
    await _set_hp(db_session, character_id, 30, 30)
    roll_generator.d20_sequence = [10, 5, 18, 18]
    roll_generator.die_sequence = [4, 4]

    exchange = await send_turn(client, campaign_id, "Шквал ударов по гоблину.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    events = combat["events"]
    (
        resource_event,
        ability_event,
        first_attack,
        first_damage,
        second_attack,
        second_damage,
    ) = events
    assert resource_event["resource"] == "focus_points"
    assert resource_event["spent"] == 1
    assert resource_event["remaining"] == 1
    assert ability_event["ability"] == "flurry"
    assert ability_event["target"] == "Гоблин"
    for attack in (first_attack, second_attack):
        assert attack["type"] == "attack"
        assert attack["attack_bonus"] == 5
        assert attack["hit"] is True
        assert attack["damage"][0]["dice"] == "1d6+3"
        assert attack["damage"][0]["type"] == "Bludgeoning"
    assert first_damage["hp_after"] == 3
    assert second_damage["hp_after"] == 0
    assert combat["combat_over"] is True
    character = await get_character_row(db_session, character_id)
    assert character.data["class_resources"]["focus_points"][
        "remaining"
    ] == 1


async def test_step_of_the_wind_and_bardic_inspiration(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    _monk_id, monk_campaign = await setup_campaign(
        client,
        "stepwind@example.com",
        character_class="Monk",
        level=2,
        dexterity=16,
        wisdom=14,
    )

    step = await send_turn(client, monk_campaign, "Шаг ветра.")
    step_combat = step["user_message"]["combat"]
    assert step_combat is not None
    step_resource, step_ability = step_combat["events"]
    assert step_resource["resource"] == "focus_points"
    assert step_resource["spent"] == 1
    assert step_resource["remaining"] == 1
    assert step_ability["ability"] == "step_of_the_wind"
    assert roll_generator.calls == 0

    await register_and_login(client, "bardinspire@example.com")
    response = await client.post(
        "/api/v1/characters",
        json=character_payload(
            character_class="Bard",
            level=1,
            charisma=16,
        ),
    )
    assert response.status_code == 201, response.text
    character_id = response.json()["id"]
    response = await client.post(
        "/api/v1/campaigns",
        json={"name": "Bard Hall", "character_id": character_id},
    )
    assert response.status_code == 201, response.text
    bard_campaign = response.json()["id"]

    inspire = await send_turn(
        client, bard_campaign, "Использую бардовское вдохновение."
    )
    inspire_combat = inspire["user_message"]["combat"]
    assert inspire_combat is not None
    inspire_resource, inspire_ability = inspire_combat["events"]
    assert inspire_resource["resource"] == "bardic_inspiration"
    assert inspire_resource["spent"] == 1
    assert inspire_resource["remaining"] == 2
    assert inspire_resource["total"] == 3
    assert inspire_ability["ability"] == "bardic_inspiration"
    assert inspire_ability["detail"] == "кость d6"
    assert roll_generator.calls == 0


async def test_sorcery_conversion_both_directions(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "sorceryconv@example.com",
        character_class="Sorcerer",
        level=2,
        charisma=16,
        constitution=14,
    )
    character = await get_character_row(db_session, character_id)
    assert character.data["spell_slots"] == {
        "progression": "full",
        "slots": {"1": {"total": 3, "remaining": 3}},
    }
    assert character.data["class_resources"]["sorcery_points"] == {
        "total": 2,
        "remaining": 2,
    }

    exchange = await send_turn(
        client, campaign_id, "Создаю ячейку 1 уровня из очков."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    resource_event, ability_event = combat["events"]
    assert resource_event["resource"] == "sorcery_points"
    assert resource_event["spent"] == 2
    assert resource_event["remaining"] == 0
    assert ability_event["ability"] == "sorcery_conversion"
    assert ability_event["detail"] == "создана ячейка 1-го уровня"
    character = await get_character_row(db_session, character_id)
    assert character.data["spell_slots"]["slots"]["1"]["remaining"] == 4
    assert character.data["class_resources"]["sorcery_points"][
        "remaining"
    ] == 0

    exchange = await send_turn(
        client, campaign_id, "Трачу ячейку 1 уровня на очки."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    resource_event, ability_event = combat["events"]
    assert resource_event["resource"] == "sorcery_points"
    assert resource_event["restored"] == 1
    assert resource_event["remaining"] == 1
    assert resource_event["total"] == 2
    assert ability_event["ability"] == "sorcery_conversion"
    assert ability_event["detail"] == (
        "ячейка 1-го уровня обменяна на очки"
    )
    character = await get_character_row(db_session, character_id)
    assert character.data["spell_slots"]["slots"]["1"]["remaining"] == 3
    assert character.data["class_resources"]["sorcery_points"][
        "remaining"
    ] == 1
    assert roll_generator.calls == 0


async def test_stunning_strike_applies_stunned_on_failed_save(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "stun@example.com",
        character_class="Monk",
        level=5,
        dexterity=16,
        wisdom=14,
        constitution=14,
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [10, 5, 18, 2]
    roll_generator.die_sequence = [3]

    exchange = await send_turn(
        client,
        campaign_id,
        "Бью гоблина кинжалом с оглушающим ударом.",
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    (
        attack,
        damage_event,
        resource_event,
        ability_event,
        save_event,
        condition_event,
    ) = combat["events"]
    assert attack["type"] == "attack"
    assert attack["hit"] is True
    assert damage_event["hp_after"] == 4
    assert resource_event["resource"] == "focus_points"
    assert resource_event["spent"] == 1
    assert resource_event["total"] == 5
    assert resource_event["remaining"] == 4
    assert ability_event["ability"] == "stunning_strike"
    assert ability_event["target"] == "Гоблин"
    assert save_event["type"] == "save"
    assert save_event["actor"] == "Гоблин"
    assert save_event["ability"] == "constitution"
    assert save_event["action"] == "Stunning Strike"
    assert save_event["dc"] == 13
    assert save_event["d20"] == 2
    assert save_event["modifier"] == 0
    assert save_event["success"] is False
    assert condition_event["type"] == "condition"
    assert condition_event["condition"] == "Stunned"
    assert condition_event["target"] == "Гоблин"
    assert combat["note"] == "Гоблин пропускает ход: бездействует"
    state = await get_scene(db_session, campaign_id)
    conditions = state["creatures"]["c-1"]["conditions"] if "c-1" in state[
        "creatures"
    ] else next(iter(state["creatures"].values()))["conditions"]
    assert conditions["Stunned"]["duration"] == {
        "kind": "end_of_next_turn",
        "applied_round": 1,
    }


async def test_stunning_strike_miss_does_not_spend_focus(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "stunmiss@example.com",
        character_class="Monk",
        level=5,
        dexterity=16,
        wisdom=14,
        constitution=14,
    )
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [10, 5, 2, 2]

    exchange = await send_turn(
        client,
        campaign_id,
        "Бью гоблина кинжалом с оглушающим ударом.",
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert not any(
        event["type"] == "resource" for event in combat["events"]
    )
    assert combat["events"][0]["hit"] is False
    character = await get_character_row(db_session, character_id)
    assert character.data["class_resources"]["focus_points"][
        "remaining"
    ] == 5


async def test_stunning_strike_without_focus_deferred(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "stunnofocus@example.com",
        character_class="Monk",
        level=5,
        dexterity=16,
        wisdom=14,
    )

    def drain(data: dict) -> None:
        resources = data.get("class_resources") or {}
        entry = resources.get("focus_points")
        if isinstance(entry, dict):
            data["class_resources"] = {
                **resources,
                "focus_points": {**entry, "remaining": 0},
            }

    await _set_character_data(db_session, character_id, drain)

    exchange = await send_turn(
        client,
        campaign_id,
        "Бью гоблина кинжалом с оглушающим ударом.",
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == 0
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "нет очков фокуса для оглушающего удара"
    )


async def test_stunning_strike_requires_level_five(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    _character_id, campaign_id = await setup_campaign(
        client,
        "stunlowlevel@example.com",
        character_class="Monk",
        level=2,
        dexterity=16,
        wisdom=14,
    )

    exchange = await send_turn(
        client,
        campaign_id,
        "Бью гоблина кинжалом с оглушающим ударом.",
    )
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == 0
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "оглушающий удар доступен монаху с 5 уровня"
    )


async def test_rage_halves_weapon_damage_and_bans_cast(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "rageresist@example.com",
        character_class="Barbarian",
        level=1,
        strength=16,
        dexterity=14,
        constitution=14,
    )
    await _set_hp(db_session, character_id, 30, 30)
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    exchange = await send_turn(client, campaign_id, "Впадаю в ярость!")
    assert exchange["user_message"]["combat"] is not None

    roll_generator.d20_sequence = [5, 14, 12, 18]
    roll_generator.die_sequence = [1, 1, 3]
    exchange = await send_turn(client, campaign_id, "Атакую гоблина кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    character_damage = [
        event
        for event in combat["events"]
        if event.get("type") == "damage" and event.get("target") == "Ariel"
    ]
    assert len(character_damage) == 1
    assert character_damage[0]["amount"] == 1
    assert character_damage[0]["hp_before"] == 30
    assert character_damage[0]["hp_after"] == 29

    calls_before = roll_generator.calls
    exchange = await send_turn(client, campaign_id, "Кастую огненный шар.")
    assert exchange["user_message"]["combat"] is None
    assert roll_generator.calls == calls_before
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "нельзя кастовать в ярости"
    )


async def test_incapacitating_condition_ends_rage_and_skips_action(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "rageincap@example.com",
        character_class="Barbarian",
        level=1,
        strength=16,
        dexterity=14,
        constitution=14,
        charisma=10,
    )
    await _set_hp(db_session, character_id, 30, 30)
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    exchange = await send_turn(client, campaign_id, "Впадаю в ярость!")
    assert exchange["user_message"]["combat"] is not None
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": _scene_creature("c-1", "Ghost", "Призрак")
    }
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d6 = 6
    roll_generator.d20_sequence = [5, 14, 2]

    exchange = await send_turn(client, campaign_id, "Атакую призрака кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    events = combat["events"]
    save_event = next(event for event in events if event["type"] == "save")
    assert save_event["action"] == "Possession"
    assert save_event["actor"] == "Ariel"
    assert save_event["ability"] == "charisma"
    assert save_event["dc"] == 13
    assert save_event["success"] is False
    rage_end = next(event for event in events if event["type"] == "rage")
    assert rage_end["state"] == "end"
    assert rage_end["reason"] == "персонаж обездвижен"
    condition_event = next(
        event for event in events if event["type"] == "condition"
    )
    assert condition_event["condition"] == "Incapacitated"
    assert not any(
        event["type"] == "attack" for event in events
    )
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["combat_deferred_reason"] == (
        "персонаж бездействует: боевые действия недоступны"
    )
    character = await get_character_row(db_session, character_id)
    assert character.data["rage"] is None


async def test_legacy_character_gets_class_resources_on_rest(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "legacyres@example.com",
        character_class="Fighter",
        constitution=14,
    )

    def strip(data: dict) -> None:
        data.pop("class_resources", None)

    await _set_character_data(db_session, character_id, strip)
    roll_generator.die_sequence = [6]

    exchange = await send_turn(client, campaign_id, "Делаю короткий отдых.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["events"][0]["type"] == "short_rest"
    character = await get_character_row(db_session, character_id)
    assert character.data["class_resources"]["second_wind"] == {
        "total": 2,
        "remaining": 2,
    }


async def test_prompt_character_includes_combat_applied_condition(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
    fake_chat,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client, "promptprone@example.com"
    )
    await _set_hp(db_session, character_id, 30, 30)
    await add_sheet_attack(
        client,
        character_id,
        name="Кинжал",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    await send_turn(client, campaign_id, "Я осматриваюсь.")
    scene = await get_scene(db_session, campaign_id)
    scene["creatures"] = {
        "c-1": _scene_creature("c-1", "Giant Centipede", "Кабан")
    }
    await set_scene(db_session, campaign_id, scene)
    roll_generator.d20_sequence = [5, 14, 20, 18, 12]

    exchange = await send_turn(client, campaign_id, "Я атакую кабана кинжалом.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    condition_event = next(
        event for event in combat["events"] if event["type"] == "condition"
    )
    assert condition_event["condition"] == "Poisoned"
    assert condition_event["target"] == "Ariel"
    contents = [
        call[1].content for call in fake_chat.calls if len(call) > 1
    ]
    assert any('"Poisoned"' in content for content in contents)


async def test_guard_ignores_ordinary_narration_numbers() -> None:
    assert not _has_fabricated_mechanics(
        "До рассвета осталось 3 часа.", None, None
    )
    assert not _has_fabricated_mechanics(
        "В колчане осталось 12 стрел.", None, None
    )
    assert not _has_fabricated_mechanics(
        "Осталось только 2 дня пути.", None, None
    )
    assert not _has_fabricated_mechanics(
        "Ярость бури длилась 3 дня.", None, None
    )


async def test_short_rest_restores_one_rage_per_canon(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "ragesshortrest@example.com",
        character_class="Barbarian",
        level=1,
        strength=16,
        constitution=14,
    )

    def drain(data: dict) -> None:
        resources = data.get("class_resources") or {}
        entry = resources.get("rages")
        if isinstance(entry, dict):
            data["class_resources"] = {
                **resources,
                "rages": {**entry, "remaining": 0},
            }

    await _set_character_data(db_session, character_id, drain)
    roll_generator.die_sequence = [6]

    exchange = await send_turn(client, campaign_id, "Делаю короткий отдых.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["resources_restored"] == {"rages": 1}
    character = await get_character_row(db_session, character_id)
    assert character.data["class_resources"]["rages"]["remaining"] == 1


async def test_sorcerous_restoration_half_level_once_per_long_rest(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "sorcrestoration@example.com",
        character_class="Sorcerer",
        level=5,
        charisma=16,
        constitution=14,
    )

    def spend_all(data: dict) -> None:
        resources = data.get("class_resources") or {}
        entry = resources.get("sorcery_points")
        if isinstance(entry, dict):
            data["class_resources"] = {
                **resources,
                "sorcery_points": {**entry, "remaining": 0},
            }

    character = await get_character_row(db_session, character_id)
    entry = character.data["class_resources"]["sorcery_points"]
    assert entry["total"] == 5
    assert entry["sorcerous_restoration_used"] is False

    await _set_character_data(db_session, character_id, spend_all)
    roll_generator.die_sequence = [4]

    first = await send_turn(client, campaign_id, "Делаю короткий отдых.")
    first_event = first["user_message"]["combat"]["events"][0]
    assert first_event["resources_restored"] == {"sorcery_points": 2}
    character = await get_character_row(db_session, character_id)
    entry = character.data["class_resources"]["sorcery_points"]
    assert entry["remaining"] == 2
    assert entry["sorcerous_restoration_used"] is True

    await _set_character_data(db_session, character_id, spend_all)
    roll_generator.die_sequence = [4]
    second = await send_turn(client, campaign_id, "Делаю короткий отдых.")
    second_event = second["user_message"]["combat"]["events"][0]
    assert "resources_restored" not in second_event
    character = await get_character_row(db_session, character_id)
    entry = character.data["class_resources"]["sorcery_points"]
    assert entry["remaining"] == 0
    assert entry["sorcerous_restoration_used"] is True

    long_rest = await send_turn(client, campaign_id, "Делаю долгий отдых.")
    long_event = long_rest["user_message"]["combat"]["events"][0]
    assert long_event["resources_restored"] == {"sorcery_points": 5}
    character = await get_character_row(db_session, character_id)
    entry = character.data["class_resources"]["sorcery_points"]
    assert entry["remaining"] == 5
    assert entry["sorcerous_restoration_used"] is False


async def test_divine_spark_scales_at_level_seven(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "sparkscale@example.com",
        character_class="Cleric",
        level=7,
        wisdom=16,
        constitution=14,
    )
    await _set_hp(db_session, character_id, 4, 40)
    roll_generator.die_sequence = [5, 4]

    exchange = await send_turn(
        client, campaign_id, "Божественной искрой лечу себя."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    _resource, heal_event, _ability = combat["events"]
    assert heal_event["type"] == "heal"
    assert heal_event["amount"] == 12
    assert heal_event["hp_after"] == 16


async def test_heightened_focus_makes_three_flurry_strikes(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    _character_id, campaign_id = await setup_campaign(
        client,
        "flurryten@example.com",
        character_class="Monk",
        level=10,
        dexterity=16,
        wisdom=14,
        constitution=14,
    )
    roll_generator.d20_sequence = [10, 5, 18, 18, 18]
    roll_generator.die_sequence = [1, 1, 1]

    exchange = await send_turn(client, campaign_id, "Шквал ударов по гоблину.")

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    attacks = [
        event for event in combat["events"] if event["type"] == "attack"
    ]
    assert len(attacks) == 3
    assert attacks[0]["attack_bonus"] == 7
    assert attacks[0]["damage"][0]["dice"] == "1d8+3"
    resource_event = combat["events"][0]
    assert resource_event["resource"] == "focus_points"
    assert resource_event["total"] == 10
    assert resource_event["remaining"] == 9


async def test_eldritch_master_restores_all_pact_slots(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_warlock_campaign(
        client, "eldritchmaster@example.com", level=20
    )

    def spend(data: dict) -> None:
        slots = data.get("spell_slots") or {}
        if slots.get("progression") == "warlock":
            data["spell_slots"] = {**slots, "remaining": 0}

    await _set_character_data(db_session, character_id, spend)
    character = await get_character_row(db_session, character_id)
    total_slots = character.data["spell_slots"]["total"]
    assert total_slots > 1

    exchange = await send_turn(
        client, campaign_id, "Использую магическую хитрость."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["note"] == (
        f"магическая хитрость: восстановлено pact-ячеек — {total_slots}"
    )
    character = await get_character_row(db_session, character_id)
    assert character.data["spell_slots"]["remaining"] == total_slots


def weapon_row(
    name: str,
    damage: str,
    *,
    ranged: bool = False,
    finesse: bool = False,
    traits: list[str] | None = None,
) -> CatalogRow:
    return CatalogRow(
        category="weapon",
        name=name,
        level=None,
        school=None,
        properties={
            "damage": damage,
            "ranged": ranged,
            "finesse": finesse,
            "traits": list(traits or []),
        },
    )


async def test_versatile_weapon_grip_changes_damage_die(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    items = await load_catalog_rows(
        db_session,
        [weapon_row("Longsword", "1d8 Slashing", traits=["Versatile (1d10)"])],
    )
    character_id, campaign_id = await setup_campaign(
        client,
        "versatile@example.com",
        character_class="Fighter",
        background="Criminal",
        background_ability_bonus={"dexterity": 2, "constitution": 1},
        strength=16,
        dexterity=14,
        constitution=14,
        intelligence=8,
        wisdom=10,
        charisma=8,
        max_hp=24,
        armor_class=16,
        data={"skill_proficiencies": ["Athletics", "Intimidation"]},
    )
    await add_sheet_inventory(
        client,
        character_id,
        name="Longsword",
        catalog_item_id=str(items["Longsword"].id),
    )
    roll_generator.d20_sequence = [15, 5, 10, 1]
    roll_generator.die_sequence = [2]

    exchange = await send_turn(
        client, campaign_id, "Атакую гоблина Longsword двумя руками."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    attack = next(
        event for event in combat["events"] if event["type"] == "attack"
    )
    assert attack["hit"] is True
    assert attack["damage"] == [
        {
            "dice": "1d10",
            "amount": 2,
            "type": "Slashing",
            "critical": False,
        }
    ]
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["intent"]["weapon_grip"] == "two_handed"

    roll_generator.d20_sequence = [10, 1]
    roll_generator.die_sequence = [3]
    exchange = await send_turn(
        client, campaign_id, "Атакую гоблина Longsword одной рукой."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    attack = next(
        event for event in combat["events"] if event["type"] == "attack"
    )
    assert attack["damage"] == [
        {
            "dice": "1d8",
            "amount": 3,
            "type": "Slashing",
            "critical": False,
        }
    ]
    message = await last_user_message(db_session, campaign_id)
    assert message.message_metadata["intent"]["weapon_grip"] == "one_handed"


async def test_invalid_and_conflicting_weapon_grip_defers_without_rolls(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    setups = [
        (
            "grip-onehanded@example.com",
            "Greatsword",
            "Атакую гоблина Greatsword одной рукой.",
            "one_handed",
            "attack",
            "двумя руками",
        ),
        (
            "grip-twohanded@example.com",
            "Dagger",
            "Атакую гоблина Dagger двумя руками.",
            "two_handed",
            "attack",
            "нельзя удержать двумя руками",
        ),
        (
            "grip-conflict@example.com",
            "Longsword",
            "Атакую гоблина Longsword одной рукой и обеими руками.",
            None,
            "ambiguous",
            "хват",
        ),
    ]
    campaigns: list[tuple[str, str, str, str, str, str | None, str, str]] = []
    for email, weapon_name, content, grip, intent_kind, reason in setups:
        character_id, campaign_id = await setup_campaign(
            client,
            email,
            character_class="Fighter",
            background="Criminal",
            background_ability_bonus={"dexterity": 2, "constitution": 1},
            strength=16,
            dexterity=14,
            constitution=14,
            intelligence=8,
            wisdom=10,
            charisma=8,
            max_hp=24,
            armor_class=16,
            data={"skill_proficiencies": ["Athletics", "Intimidation"]},
        )
        campaigns.append(
            (
                email,
                character_id,
                campaign_id,
                weapon_name,
                content,
                grip,
                intent_kind,
                reason,
            )
        )
    items = await load_catalog_rows(
        db_session,
        [
            weapon_row("Greatsword", "2d6 Slashing", traits=["Two-Handed"]),
            weapon_row(
                "Dagger", "1d4 Piercing", finesse=True, traits=["Finesse"]
            ),
            weapon_row(
                "Longsword", "1d8 Slashing", traits=["Versatile (1d10)"]
            ),
        ],
    )
    for (
        email,
        character_id,
        campaign_id,
        weapon_name,
        content,
        grip,
        intent_kind,
        reason,
    ) in campaigns:
        response = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": PASSWORD},
        )
        assert response.status_code == 200, response.text
        await add_sheet_inventory(
            client,
            character_id,
            name=weapon_name,
            catalog_item_id=str(items[weapon_name].id),
        )
        calls_before = roll_generator.calls
        exchange = await send_turn(client, campaign_id, content)
        assert exchange["user_message"]["combat"] is None
        assert roll_generator.calls == calls_before
        message = await last_user_message(db_session, campaign_id)
        assert message.message_metadata["intent"]["kind"] == intent_kind
        assert message.message_metadata["intent"]["weapon_grip"] == grip
        if intent_kind == "attack":
            deferred = message.message_metadata["combat_deferred_reason"]
            assert reason in deferred
        else:
            assert reason in message.message_metadata["intent"]["ambiguous_reason"]
        state = await get_scene(db_session, campaign_id)
        assert state["combat"] is None


async def test_great_weapon_fighting_requires_melee_two_handed_grip(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
    fake_chat,
) -> None:
    await seed_monsters(db_session)
    fighters = [
        ("gwf-greatsword@example.com", "Greatsword"),
        ("gwf-shortbow@example.com", "Shortbow"),
        ("gwf-longsword@example.com", "Longsword"),
    ]
    campaigns: list[tuple[str, str, str, str]] = []
    for email, weapon_name in fighters:
        character_id, campaign_id = await setup_campaign(
            client,
            email,
            character_class="Fighter",
            background="Criminal",
            background_ability_bonus={"dexterity": 2, "constitution": 1},
            strength=16,
            dexterity=14,
            constitution=14,
            intelligence=8,
            wisdom=10,
            charisma=8,
            max_hp=24,
            armor_class=16,
            data={
                "skill_proficiencies": ["Athletics", "Intimidation"],
                "rule_selections": {"feats": ["Great Weapon Fighting"]},
            },
        )
        campaigns.append((email, character_id, campaign_id, weapon_name))
    items = await load_catalog_rows(
        db_session,
        [
            weapon_row("Greatsword", "2d6 Slashing", traits=["Two-Handed"]),
            weapon_row(
                "Shortbow",
                "1d6 Piercing",
                ranged=True,
                traits=["Ammunition (Range 80/320; Arrow)", "Two-Handed"],
            ),
            weapon_row(
                "Longsword", "1d8 Slashing", traits=["Versatile (1d10)"]
            ),
        ],
    )
    for email, character_id, campaign_id, weapon_name in campaigns:
        response = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": PASSWORD},
        )
        assert response.status_code == 200, response.text
        await add_sheet_inventory(
            client,
            character_id,
            name=weapon_name,
            catalog_item_id=str(items[weapon_name].id),
        )
        if weapon_name == "Greatsword":
            roll_generator.d20_sequence = [15, 5, 10, 1]
            roll_generator.die_sequence = [1, 2]
            exchange = await send_turn(
                client, campaign_id, "Атакую гоблина Greatsword."
            )
            combat = exchange["user_message"]["combat"]
            assert combat is not None
            attack = next(
                event for event in combat["events"] if event["type"] == "attack"
            )
            assert attack["damage"] == [
                {
                    "dice": "2d6",
                    "amount": 6,
                    "type": "Slashing",
                    "critical": False,
                    "applied_feats": ["Great Weapon Fighting"],
                }
            ]
            assert "Бой с большим оружием" in (
                fake_chat.answer_calls[-1][0].content
            )
        elif weapon_name == "Shortbow":
            roll_generator.d20_sequence = [15, 5, 12, 1]
            roll_generator.die_sequence = [1]
            exchange = await send_turn(
                client, campaign_id, "Атакую гоблина Shortbow."
            )
            combat = exchange["user_message"]["combat"]
            assert combat is not None
            attack = next(
                event for event in combat["events"] if event["type"] == "attack"
            )
            assert attack["damage"] == [
                {
                    "dice": "1d6",
                    "amount": 1,
                    "type": "Piercing",
                    "critical": False,
                }
            ]
        else:
            roll_generator.d20_sequence = [15, 5, 10, 1]
            roll_generator.die_sequence = [1]
            exchange = await send_turn(
                client, campaign_id, "Атакую гоблина Longsword."
            )
            combat = exchange["user_message"]["combat"]
            assert combat is not None
            first = next(
                event for event in combat["events"] if event["type"] == "attack"
            )
            assert first["damage"] == [
                {
                    "dice": "1d8",
                    "amount": 1,
                    "type": "Slashing",
                    "critical": False,
                }
            ]
            roll_generator.d20_sequence = [10, 1]
            roll_generator.die_sequence = [1]
            exchange = await send_turn(
                client,
                campaign_id,
                "Атакую гоблина Longsword двумя руками.",
            )
            combat = exchange["user_message"]["combat"]
            assert combat is not None
            second = next(
                event for event in combat["events"] if event["type"] == "attack"
            )
            assert second["damage"] == [
                {
                    "dice": "1d10",
                    "amount": 3,
                    "type": "Slashing",
                    "critical": False,
                    "applied_feats": ["Great Weapon Fighting"],
                }
            ]


async def test_savage_attacker_rerolls_once_and_replays_without_rolling(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
    fake_chat,
) -> None:
    await seed_monsters(db_session)
    character_id, campaign_id = await setup_campaign(
        client,
        "savage@example.com",
        character_class="Fighter",
        background="Soldier",
        background_ability_bonus={"strength": 2, "dexterity": 1},
        strength=16,
        dexterity=14,
        constitution=14,
        intelligence=8,
        wisdom=10,
        charisma=8,
        max_hp=24,
        armor_class=16,
        data={"skill_proficiencies": ["Athletics", "Intimidation"]},
    )
    items = await load_catalog_rows(
        db_session,
        [weapon_row("Greatsword", "2d6 Slashing", traits=["Two-Handed"])],
    )
    await add_sheet_inventory(
        client,
        character_id,
        name="Greatsword",
        catalog_item_id=str(items["Greatsword"].id),
    )
    roll_generator.d20_sequence = [15, 5, 10, 1]
    roll_generator.die_sequence = [1, 1, 4, 4]

    first = await send_turn(
        client,
        campaign_id,
        "Атакую гоблина Greatsword.",
        client_message_id="savage-replay-1",
    )
    combat = first["user_message"]["combat"]
    assert combat is not None
    attack = next(
        event for event in combat["events"] if event["type"] == "attack"
    )
    assert attack["damage"] == [
        {
            "dice": "2d6",
            "amount": 8,
            "type": "Slashing",
            "critical": False,
            "applied_feats": ["Savage Attacker"],
            "alternate_amount": 2,
        }
    ]
    assert roll_generator.die_sequence == []
    prompt = fake_chat.answer_calls[-1][0].content
    assert "Беспощадный атакующий" in prompt
    assert "выбран 8, отброшен 2" in prompt
    calls_after_first = roll_generator.calls

    replay = await send_turn(
        client,
        campaign_id,
        "Атакую гоблина Greatsword.",
        client_message_id="savage-replay-1",
    )
    assert replay["user_message"]["combat"] == combat
    assert roll_generator.calls == calls_after_first
    assert roll_generator.die_sequence == []

    roll_generator.d20_sequence = [10, 1]
    roll_generator.die_sequence = [3, 3, 1, 1]
    second = await send_turn(
        client, campaign_id, "Атакую гоблина Greatsword."
    )
    second_combat = second["user_message"]["combat"]
    assert second_combat is not None
    second_attack = next(
        event
        for event in second_combat["events"]
        if event["type"] == "attack"
    )
    assert second_attack["damage"] == [
        {
            "dice": "2d6",
            "amount": 6,
            "type": "Slashing",
            "critical": False,
            "applied_feats": ["Savage Attacker"],
            "alternate_amount": 2,
        }
    ]


async def test_archery_bonus_applies_only_to_linked_ranged_weapon(
    client: AsyncClient,
    db_session,
) -> None:
    character_id, _ = await setup_campaign(
        client,
        "archery@example.com",
        character_class="Fighter",
        background="Criminal",
        background_ability_bonus={"dexterity": 2, "constitution": 1},
        strength=14,
        dexterity=16,
        constitution=14,
        intelligence=14,
        wisdom=10,
        charisma=8,
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"feats": ["Archery"]},
        },
    )
    await load_catalog_rows(
        db_session,
        [
            weapon_row(
                "Shortbow",
                "1d6 Piercing",
                ranged=True,
                traits=["Ammunition (Range 80/320; Arrow)", "Two-Handed"],
            ),
            weapon_row(
                "Dagger", "1d4 Piercing", finesse=True, traits=["Finesse"]
            ),
            CatalogRow(
                category="spell",
                name="Fire Bolt",
                level=0,
                school="Evocation",
                properties={
                    "requires_attack_roll": True,
                    "attack_type": "ranged",
                    "damage": "1d10 Fire",
                },
            ),
        ],
    )
    items = {
        name: await db_session.scalar(
            select(CatalogItem).where(CatalogItem.name == name)
        )
        for name in ("Shortbow", "Dagger", "Fire Bolt")
    }
    assert all(items.values())
    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": "Shortbow",
                    "quantity": 1,
                    "catalog_item_id": str(items["Shortbow"].id),
                },
                {
                    "name": "Dagger",
                    "quantity": 1,
                    "catalog_item_id": str(items["Dagger"].id),
                },
            ],
            "spells": [
                {
                    "name": "Fire Bolt",
                    "level": 0,
                    "catalog_item_id": str(items["Fire Bolt"].id),
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    attacks = {
        attack["name"]: attack for attack in response.json()["derived_attacks"]
    }
    assert attacks["Shortbow"]["attack_bonus"] == 7
    assert attacks["Shortbow"]["applied_feats"] == ["Archery"]
    assert attacks["Dagger"]["attack_bonus"] == 5
    assert attacks["Dagger"]["applied_feats"] == []
    assert attacks["Fire Bolt"]["attack_bonus"] == 4
    assert attacks["Fire Bolt"]["applied_feats"] == []


def test_guard_accepts_savage_attacker_alternate_amount() -> None:
    combat = {
        "version": 1,
        "kind": "combat",
        "initiative": [],
        "events": [
            {
                "type": "attack",
                "attacker": "Ariel",
                "target": "Гоблин",
                "attack_bonus": 5,
                "d20": 10,
                "dice": [10],
                "mode": "normal",
                "target_ac": 15,
                "hit": True,
                "critical": False,
                "attack_total": 15,
                "damage": [
                    {
                        "dice": "2d6",
                        "amount": 8,
                        "type": "Slashing",
                        "critical": False,
                        "applied_feats": ["Savage Attacker"],
                        "alternate_amount": 2,
                    }
                ],
            }
        ],
    }
    assert not _has_fabricated_mechanics(
        "Выбран 8, отброшен 2.", None, combat
    )
    assert _has_fabricated_mechanics(
        "Урон составил 99, отброшен 2.", None, combat
    )


async def _rogue_setup(
    client: AsyncClient,
    db_session,
    email: str,
    *,
    level: int = 3,
    weapon: str = "Dagger",
    invisible: bool = True,
) -> tuple[str, str, dict[str, CatalogItem]]:
    await seed_monsters(db_session)
    items = await load_catalog_rows(
        db_session,
        [
            weapon_row(
                "Dagger",
                "1d4 Piercing",
                finesse=True,
                traits=["Finesse"],
            ),
            weapon_row(
                "Shortbow",
                "1d6 Piercing",
                ranged=True,
                traits=["Ammunition (Range 80/320; Arrow)", "Two-Handed"],
            ),
        ],
    )
    character_id, campaign_id = await setup_campaign(
        client,
        email,
        level=level,
        character_class="Rogue",
        background="Criminal",
        background_ability_bonus={"dexterity": 2, "constitution": 1},
        strength=8,
        dexterity=16,
        constitution=14,
        intelligence=12,
        wisdom=10,
        charisma=10,
        max_hp=24,
        armor_class=16,
        data={"skill_proficiencies": ["Deception", "Stealth"]},
    )
    if invisible:
        await add_character_condition(
            db_session, character_id, condition_key="Invisible"
        )
    return character_id, campaign_id, items


async def test_rogue_sneak_attack_with_advantage_and_replay(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
    fake_chat,
) -> None:
    _character_id, campaign_id, _items = await _rogue_setup(
        client, db_session, "sneak-adv@example.com"
    )
    roll_generator.d20_sequence = [18, 2, 15, 5, 1, 2]
    roll_generator.die_sequence = [2, 3, 4]

    first = await send_turn(
        client,
        campaign_id,
        "Атакую гоблина Dagger.",
        client_message_id="sneak-replay",
    )
    combat = first["user_message"]["combat"]
    assert combat is not None
    attack = next(
        event for event in combat["events"] if event["type"] == "attack"
    )
    assert attack["mode"] == "advantage"
    assert attack["hit"] is True
    assert attack["damage"] == [
        {
            "dice": "1d4",
            "amount": 2,
            "type": "Piercing",
            "critical": False,
        },
        {
            "dice": "2d6",
            "amount": 7,
            "type": "Piercing",
            "critical": False,
            "feature": "Sneak Attack",
        },
    ]
    damage = next(
        event for event in combat["events"] if event["type"] == "damage"
    )
    assert damage["hp_before"] == 10
    assert damage["hp_after"] == 1
    assert damage["dead"] is False
    prompt = fake_chat.answer_calls[-1][0].content
    assert "Скрытая атака" in prompt
    assert "2d6" in prompt
    assert roll_generator.die_sequence == []

    calls_after = roll_generator.calls
    replay = await send_turn(
        client,
        campaign_id,
        "Атакую гоблина Dagger.",
        client_message_id="sneak-replay",
    )
    assert replay["user_message"]["combat"] == combat
    assert roll_generator.calls == calls_after
    state = await get_scene(db_session, campaign_id)
    assert next(iter(state["creatures"].values()))["hp"] == 1

    roll_generator.d20_sequence = [12, 9]
    roll_generator.die_sequence = [1, 1, 2]
    second = await send_turn(
        client, campaign_id, "Атакую гоблина Dagger."
    )
    second_combat = second["user_message"]["combat"]
    assert second_combat is not None
    assert second_combat["combat_over"] is True
    second_attack = next(
        event
        for event in second_combat["events"]
        if event["type"] == "attack"
    )
    assert second_attack["damage"] == [
        {
            "dice": "1d4",
            "amount": 1,
            "type": "Piercing",
            "critical": False,
        },
        {
            "dice": "2d6",
            "amount": 3,
            "type": "Piercing",
            "critical": False,
            "feature": "Sneak Attack",
        },
    ]
    assert roll_generator.die_sequence == []


async def test_rogue_sneak_attack_critical_doubles_dice(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    _character_id, campaign_id, _items = await _rogue_setup(
        client, db_session, "sneak-crit@example.com"
    )
    roll_generator.d20_sequence = [18, 2, 20, 5]
    roll_generator.die_sequence = [2, 2, 1, 2, 3, 4]

    exchange = await send_turn(
        client, campaign_id, "Атакую гоблина Dagger."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["combat_over"] is True
    attack = next(
        event for event in combat["events"] if event["type"] == "attack"
    )
    assert attack["critical"] is True
    assert attack["damage"] == [
        {
            "dice": "1d4",
            "amount": 4,
            "type": "Piercing",
            "critical": True,
        },
        {
            "dice": "2d6",
            "amount": 10,
            "type": "Piercing",
            "critical": True,
            "feature": "Sneak Attack",
        },
    ]
    damage = next(
        event for event in combat["events"] if event["type"] == "damage"
    )
    assert damage["hp_after"] == 0
    assert damage["dead"] is True
    assert roll_generator.die_sequence == []


async def test_rogue_sneak_attack_with_ranged_weapon(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    _character_id, campaign_id, _items = await _rogue_setup(
        client,
        db_session,
        "sneak-ranged@example.com",
        level=1,
        weapon="Shortbow",
    )
    roll_generator.d20_sequence = [18, 2, 15, 5, 1, 2]
    roll_generator.die_sequence = [2, 3, 4]

    exchange = await send_turn(
        client, campaign_id, "Атакую гоблина Shortbow."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    attack = next(
        event for event in combat["events"] if event["type"] == "attack"
    )
    assert attack["damage"] == [
        {
            "dice": "1d6",
            "amount": 2,
            "type": "Piercing",
            "critical": False,
        },
        {
            "dice": "1d6",
            "amount": 3,
            "type": "Piercing",
            "critical": False,
            "feature": "Sneak Attack",
        },
    ]


async def test_sneak_attack_requires_advantage_and_real_weapon(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    _character_id, campaign_id, _items = await _rogue_setup(
        client,
        db_session,
        "sneak-normal@example.com",
        invisible=False,
    )
    roll_generator.d20_sequence = [14, 16, 12, 18]
    roll_generator.die_sequence = [1, 2]
    exchange = await send_turn(
        client,
        campaign_id,
        "Атакую гоблина Dagger, рядом союзник.",
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    attack = next(
        event for event in combat["events"] if event["type"] == "attack"
    )
    assert attack["mode"] == "normal"
    assert attack["damage"] == [
        {
            "dice": "1d4",
            "amount": 1,
            "type": "Piercing",
            "critical": False,
        }
    ]

    _character_id, manual_campaign, _items = await _rogue_setup(
        client,
        db_session,
        "sneak-manual@example.com",
        invisible=True,
    )
    await add_sheet_attack(
        client,
        _character_id,
        name="Рапирой",
        attack_bonus=5,
        damage="1d4+3 Piercing",
    )
    roll_generator.d20_sequence = [18, 2, 15, 5, 1, 2]
    roll_generator.die_sequence = [2]
    manual = await send_turn(
        client, manual_campaign, "Атакую гоблина рапирой."
    )
    manual_combat = manual["user_message"]["combat"]
    assert manual_combat is not None
    manual_attack = next(
        event
        for event in manual_combat["events"]
        if event["type"] == "attack"
    )
    assert manual_attack["mode"] == "advantage"
    assert manual_attack["damage"] == [
        {
            "dice": "1d4+3",
            "amount": 5,
            "type": "Piercing",
            "critical": False,
        }
    ]


async def test_sneak_attack_not_applied_for_non_rogue_or_spell(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    await load_catalog_rows(
        db_session,
        [
            weapon_row(
                "Dagger",
                "1d4 Piercing",
                finesse=True,
                traits=["Finesse"],
            )
        ],
    )
    wizard_id, wizard_campaign = await setup_campaign(
        client, "sneak-wizard@example.com"
    )
    await add_character_condition(
        db_session, wizard_id, condition_key="Invisible"
    )
    roll_generator.d20_sequence = [18, 2, 15, 5, 1, 2]
    roll_generator.die_sequence = [2]
    wizard_turn = await send_turn(
        client, wizard_campaign, "Атакую гоблина Dagger."
    )
    wizard_combat = wizard_turn["user_message"]["combat"]
    assert wizard_combat is not None
    wizard_attack = next(
        event for event in wizard_combat["events"] if event["type"] == "attack"
    )
    assert wizard_attack["mode"] == "advantage"
    assert wizard_attack["damage"] == [
        {
            "dice": "1d4",
            "amount": 2,
            "type": "Piercing",
            "critical": False,
        }
    ]

    await seed_monsters(db_session)
    rogue_id, rogue_campaign, _items = await _rogue_setup(
        client, db_session, "sneak-spell@example.com"
    )
    spell = CatalogRow(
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
    await load_catalog(db_session, [spell])
    spell_item = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Fire Bolt")
    )
    assert spell_item is not None
    await add_sheet_spell(
        client,
        rogue_id,
        name="Fire Bolt",
        level=0,
        catalog_item_id=str(spell_item.id),
    )
    roll_generator.d20_sequence = [18, 2, 15, 5, 1, 2]
    roll_generator.die_sequence = [7]
    spell_turn = await send_turn(
        client, rogue_campaign, "Кастую огненный снаряд в гоблина."
    )
    spell_combat = spell_turn["user_message"]["combat"]
    assert spell_combat is not None
    spell_attack = next(
        event for event in spell_combat["events"] if event["type"] == "attack"
    )
    assert spell_attack["mode"] == "advantage"
    assert spell_attack["damage"] == [
        {
            "dice": "1d10",
            "amount": 7,
            "type": "Fire",
            "critical": False,
        }
    ]


async def test_legacy_rogue_gets_sneak_attack_without_losing_resources(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "legacy-sneak@example.com",
        level=3,
        character_class="Rogue",
        background="Criminal",
        background_ability_bonus={"dexterity": 2, "constitution": 1},
        strength=8,
        dexterity=16,
        constitution=14,
        intelligence=12,
        wisdom=10,
        charisma=10,
        max_hp=24,
        armor_class=16,
        data={"skill_proficiencies": ["Deception", "Stealth"]},
    )

    def corrupt(data: dict) -> None:
        data["class_resources"] = {
            "sneak_attack": {"dice": "99d20"},
            "custom_resource": {"total": 2, "remaining": 1},
        }

    await _set_character_data(db_session, character_id, corrupt)
    roll_generator.die_sequence = [4]
    exchange = await send_turn(
        client, campaign_id, "Делаю короткий отдых."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert "sneak_attack" not in (event.get("resources_restored") or {})
    character = await get_character_row(db_session, character_id)
    assert character.data["class_resources"] == {
        "sneak_attack": {"dice": "2d6"},
        "custom_resource": {"total": 2, "remaining": 1},
    }


def test_guard_accepts_sneak_attack_feature_amount() -> None:
    combat = {
        "version": 1,
        "kind": "combat",
        "initiative": [],
        "events": [
            {
                "type": "attack",
                "attacker": "Rogue",
                "target": "Гоблин",
                "attack_bonus": 5,
                "d20": 10,
                "dice": [10],
                "mode": "advantage",
                "target_ac": 10,
                "hit": True,
                "critical": False,
                "attack_total": 15,
                "damage": [
                    {
                        "dice": "1d4",
                        "amount": 2,
                        "type": "Piercing",
                        "critical": False,
                    },
                    {
                        "dice": "2d6",
                        "amount": 7,
                        "type": "Piercing",
                        "critical": False,
                        "feature": "Sneak Attack",
                    },
                ],
            }
        ],
    }
    assert not _has_fabricated_mechanics(
        "Урон составил 7.", None, combat
    )
    assert _has_fabricated_mechanics(
        "Урон составил 99.", None, combat
    )


async def test_dwarf_long_rest_restores_to_updated_max_hp(
    client: AsyncClient,
    db_session,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client,
        "dwarf-rest@example.com",
        species="Dwarf",
        level=3,
    )
    character = await get_character_row(db_session, character_id)
    assert character.max_hp == 23
    await _set_hp(db_session, character_id, 3, 23)
    exchange = await send_turn(
        client, campaign_id, "Устраиваем долгий отдых."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "long_rest"
    assert event["hp_after"] == 23
    character = await get_character_row(db_session, character_id)
    assert character.max_hp == 23
    assert character.current_hp == 23


async def test_gnomish_cunning_applies_to_monster_save_action(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    gnome_id, gnome_campaign = await setup_campaign(
        client, "gnome-monster@example.com", species="Gnome"
    )
    gnome = await get_character_row(db_session, gnome_id)
    action = {"name": "Mind Probe", "ability": "wisdom", "dc": 10}

    events: list = []
    roll_generator.d20_sequence = [4, 17]
    await _monster_save_action(
        db_session,
        gnome,
        campaign_id=UUID(str(gnome_campaign)),
        creature={"name": "Сфинкс"},
        action=action,
        generator=roll_generator,
        events=events,
        character_flags={},
        effects={},
    )
    assert events[0].d20 == 17
    assert events[0].success is True
    assert roll_generator.d20_sequence == []

    events = []
    roll_generator.d20_sequence = [8]
    await _monster_save_action(
        db_session,
        gnome,
        campaign_id=UUID(str(gnome_campaign)),
        creature={"name": "Сфинкс"},
        action=action,
        generator=roll_generator,
        events=events,
        character_flags={"disadvantage_on": ["saves_wisdom"]},
        effects={},
    )
    assert events[0].d20 == 8
    assert roll_generator.d20_sequence == []

    events = []
    roll_generator.d20_sequence = [9]
    await _monster_save_action(
        db_session,
        gnome,
        campaign_id=UUID(str(gnome_campaign)),
        creature={"name": "Сфинкс"},
        action={"name": "Venom", "ability": "constitution", "dc": 10},
        generator=roll_generator,
        events=events,
        character_flags={},
        effects={},
    )
    assert events[0].d20 == 9
    assert roll_generator.d20_sequence == []

    elf_id, elf_campaign = await setup_campaign(
        client, "elf-monster@example.com"
    )
    elf = await get_character_row(db_session, elf_id)
    events = []
    roll_generator.d20_sequence = [9]
    await _monster_save_action(
        db_session,
        elf,
        campaign_id=UUID(str(elf_campaign)),
        creature={"name": "Сфинкс"},
        action=action,
        generator=roll_generator,
        events=events,
        character_flags={},
        effects={},
    )
    assert events[0].d20 == 9
    assert roll_generator.d20_sequence == []


async def test_gnomish_cunning_save_ends_only_for_gnome_character(
    client: AsyncClient,
    db_session,
) -> None:
    gnome_id, _ = await setup_campaign(
        client, "gnome-saveends@example.com", species="Gnome"
    )
    await add_character_condition(
        db_session,
        gnome_id,
        condition_key="Frightened",
        duration={"kind": "save_ends", "ability": "wisdom", "dc": 10},
    )
    gnome = await get_character_row(db_session, gnome_id)
    generator = FixedRollGenerator(d20_sequence=[3, 18])
    events: list = []
    await _tick_condition_durations(
        db_session,
        gnome,
        state={"creatures": {}},
        monsters_by_key={},
        effects={},
        generator=generator,
        events=events,
        round_now=1,
    )
    assert events[0].d20 == 18
    assert events[0].success is True
    assert generator.d20_sequence == []

    elf_id, _ = await setup_campaign(
        client, "elf-saveends@example.com"
    )
    await add_character_condition(
        db_session,
        elf_id,
        condition_key="Frightened",
        duration={"kind": "save_ends", "ability": "wisdom", "dc": 10},
    )
    elf = await get_character_row(db_session, elf_id)
    generator = FixedRollGenerator(d20_sequence=[18])
    events = []
    await _tick_condition_durations(
        db_session,
        elf,
        state={"creatures": {}},
        monsters_by_key={},
        effects={},
        generator=generator,
        events=events,
        round_now=1,
    )
    assert events[0].d20 == 18
    assert generator.d20_sequence == []

    creature_state = {
        "creatures": {
            "c-1": {
                "name": "Гоблин",
                "key": "Goblin Warrior",
                "conditions": {
                    "Frightened": {
                        "source": "тест",
                        "duration": {
                            "kind": "save_ends",
                            "ability": "wisdom",
                            "dc": 10,
                        },
                        "level": None,
                        "applied_sequence": 1,
                    }
                },
            }
        }
    }
    generator = FixedRollGenerator(d20_sequence=[18])
    events = []
    await _tick_condition_durations(
        db_session,
        gnome,
        state=creature_state,
        monsters_by_key={},
        effects={},
        generator=generator,
        events=events,
        round_now=1,
    )
    assert events[0].actor == "Гоблин"
    assert events[0].d20 == 18
    assert generator.d20_sequence == []


def test_format_combat_event_resourceful_label() -> None:
    text = _format_combat_event(
        {
            "type": "ability",
            "actor": "Ariel",
            "ability": "resourceful",
            "detail": "героическое вдохновение получено",
        }
    )
    assert "Находчивость" in text
    assert "героическое вдохновение получено" in text


async def test_human_resourceful_grants_inspiration_on_long_rest(
    client: AsyncClient,
    db_session,
    fake_chat,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "human-rest@example.com", species="Human"
    )
    first = await send_turn(
        client,
        campaign_id,
        "Устраиваем долгий отдых.",
        client_message_id="human-long-rest",
    )
    combat = first["user_message"]["combat"]
    assert combat is not None
    events = combat["events"]
    rest = events[0]
    assert rest["type"] == "long_rest"
    assert "resourceful" not in rest
    abilities = [
        event
        for event in events
        if event["type"] == "ability" and event["ability"] == "resourceful"
    ]
    assert len(abilities) == 1
    assert abilities[0]["actor"] == "Ariel"
    assert abilities[0]["detail"] == "героическое вдохновение получено"
    assert first["inspiration_awarded"] is False
    character = await get_character_row(db_session, character_id)
    assert character.inspiration is True
    prompt = fake_chat.answer_calls[-1][0].content
    assert "Сервер выдал персонажу вдохновение" in prompt
    assert "Сервер не выдавал вдохновение" not in prompt
    calls_after = len(fake_chat.answer_calls)

    replay = await send_turn(
        client,
        campaign_id,
        "Устраиваем долгий отдых.",
        client_message_id="human-long-rest",
    )
    assert replay["user_message"]["combat"] == combat
    assert len(fake_chat.answer_calls) == calls_after
    character = await get_character_row(db_session, character_id)
    assert character.inspiration is True

    second = await send_turn(
        client,
        campaign_id,
        "Ещё один долгий отдых.",
        client_message_id="human-long-rest-2",
    )
    second_combat = second["user_message"]["combat"]
    assert second_combat is not None
    second_abilities = [
        event
        for event in second_combat["events"]
        if event["type"] == "ability" and event["ability"] == "resourceful"
    ]
    assert len(second_abilities) == 1
    character = await get_character_row(db_session, character_id)
    assert character.inspiration is True


async def test_resourceful_short_rest_and_non_human_do_not_award(
    client: AsyncClient,
    db_session,
) -> None:
    human_id, human_campaign = await setup_campaign(
        client, "human-short@example.com", species="Human"
    )
    short = await send_turn(client, human_campaign, "Делаю короткий отдых.")
    short_combat = short["user_message"]["combat"]
    assert short_combat is not None
    assert not any(
        event.get("ability") == "resourceful"
        for event in short_combat["events"]
    )
    human = await get_character_row(db_session, human_id)
    assert human.inspiration is False

    elf_id, elf_campaign = await setup_campaign(
        client, "elf-long-resourceful@example.com", species="Elf"
    )
    long = await send_turn(
        client, elf_campaign, "Устраиваем долгий отдых."
    )
    long_combat = long["user_message"]["combat"]
    assert long_combat is not None
    assert not any(
        event.get("ability") == "resourceful"
        for event in long_combat["events"]
    )
    elf = await get_character_row(db_session, elf_id)
    assert elf.inspiration is False


async def test_resourceful_not_awarded_for_deferred_long_rest(
    client: AsyncClient,
    db_session,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "human-deferred@example.com", species="Human"
    )
    await _set_hp(db_session, character_id, 0, 7)
    exchange = await send_turn(
        client, campaign_id, "Устраиваем долгий отдых."
    )
    assert exchange["user_message"]["combat"] is None
    character = await get_character_row(db_session, character_id)
    assert character.inspiration is False


async def test_resourceful_survives_moderation_answer_rollback(
    client: AsyncClient,
    db_session,
    fake_moderation,
    fake_inspiration,
) -> None:
    character_id, campaign_id = await setup_campaign(
        client, "human-moderation@example.com", species="Human"
    )
    fake_inspiration.award_next = True
    fake_moderation.block_on_calls = {3}
    exchange = await send_turn(
        client, campaign_id, "Устраиваем долгий отдых."
    )
    assert exchange["inspiration_awarded"] is False
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert any(
        event.get("ability") == "resourceful" for event in combat["events"]
    )
    character = await get_character_row(db_session, character_id)
    assert character.inspiration is True
    message = await last_user_message(db_session, campaign_id)
    metadata = message.message_metadata
    assert metadata["inspiration_awarded"] is False
    assert metadata["inspiration_applied"] is False


def _resistance_character(
    resistances: object = None,
    *,
    temp_hp: int = 0,
    rage: dict | None = None,
    concentration: dict | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        name="Ariel",
        current_hp=20,
        max_hp=20,
        temp_hp=temp_hp,
        data={
            "passive_effects": {"resistances": resistances},
            "rage": rage,
            "concentration": concentration,
            "ability_modifiers": {"constitution": 0},
            "death_saves": {
                "successes": 0,
                "failures": 0,
                "stable": False,
                "dead": False,
            },
        },
    )


async def test_passive_resistance_halves_character_damage(
    db_session,
) -> None:
    async def hit(
        damage_type: str,
        amount: int,
        *,
        resistances: object = None,
        temp_hp: int = 0,
        rage: dict | None = None,
    ) -> tuple[SimpleNamespace, list]:
        character = _resistance_character(
            resistances, temp_hp=temp_hp, rage=rage
        )
        events: list = []
        await _apply_character_damage(
            db_session,
            character,
            source="тест",
            damage_rolls=[DamageRoll("1d10", amount, damage_type)],
            events=events,
            generator=FixedRollGenerator(),
        )
        return character, events

    resisted, events = await hit("Poison", 9, resistances=["Poison"])
    assert resisted.current_hp == 16
    assert events[0].damage_amount == 4

    lower, _events = await hit("poison", 9, resistances=["Poison"])
    assert lower.current_hp == 16

    untyped, _events = await hit("Poison", 9, resistances=["Fire"])
    assert untyped.current_hp == 11

    invalid, _events = await hit("Poison", 9, resistances="Poison")
    assert invalid.current_hp == 11

    invalid_list, _events = await hit(
        "Poison", 9, resistances=[None, "", 5]
    )
    assert invalid_list.current_hp == 11

    zero, zero_events = await hit("Poison", 1, resistances=["Poison"])
    assert zero.current_hp == 20
    assert zero_events == []

    rounded, _events = await hit("Poison", 3, resistances=["Poison"])
    assert rounded.current_hp == 19

    absorbed, absorbed_events = await hit(
        "Poison", 9, resistances=["Poison"], temp_hp=5
    )
    assert absorbed.current_hp == 20
    assert absorbed.temp_hp == 1
    assert absorbed_events[0].temp_hp_before == 5
    assert absorbed_events[0].temp_hp_after == 1

    plain, _events = await hit("Slashing", 9, temp_hp=5)
    assert plain.current_hp == 16
    assert plain.temp_hp == 0

    once, _events = await hit(
        "Slashing",
        9,
        resistances=["Slashing"],
        rage={"rounds_left": 3, "damage_bonus": 2},
    )
    assert once.current_hp == 16


async def test_passive_resistance_concentration_uses_reduced_damage(
    db_session,
) -> None:
    character = _resistance_character(
        ["Poison"], concentration={"name": "Bless"}
    )
    events: list = []
    generator = FixedRollGenerator(d20_sequence=[1])
    await _apply_character_damage(
        db_session,
        character,
        source="тест",
        damage_rolls=[DamageRoll("1d10", 9, "Poison")],
        events=events,
        generator=generator,
    )
    save = next(
        event for event in events if getattr(event, "type", None) == "concentration_save"
    )
    assert save.dc == 10
    assert save.damage_amount == 4
    assert character.current_hp == 16
    assert character.data["concentration"] is None


async def test_dwarven_resilience_advantage_against_poisoned_save_action(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    await seed_monsters(db_session)
    dwarf_id, dwarf_campaign = await setup_campaign(
        client, "dwarf-save-action@example.com", species="Dwarf"
    )
    dwarf = await get_character_row(db_session, dwarf_id)
    poison_action = {
        "name": "Venom",
        "ability": "constitution",
        "dc": 10,
        "conditions_on_fail": ["Poisoned"],
    }

    async def run(
        action: dict,
        d20s: list[int],
        *,
        flags: dict | None = None,
    ) -> tuple[list, FixedRollGenerator]:
        events: list = []
        generator = FixedRollGenerator(d20_sequence=list(d20s))
        await _monster_save_action(
            db_session,
            dwarf,
            campaign_id=UUID(str(dwarf_campaign)),
            creature={"name": "Змея"},
            action=action,
            generator=generator,
            events=events,
            character_flags=flags or {},
            effects={},
        )
        return events, generator

    events, generator = await run(poison_action, [5, 17])
    assert events[0].d20 == 17
    assert generator.d20_sequence == []

    events, generator = await run(
        {**poison_action, "conditions_on_fail": ["poisoned"]}, [4, 16]
    )
    assert events[0].d20 == 16
    assert generator.d20_sequence == []

    events, generator = await run(
        poison_action,
        [8],
        flags={"disadvantage_on": ["saves_constitution"]},
    )
    assert events[0].d20 == 8
    assert generator.d20_sequence == []

    events, generator = await run(
        poison_action,
        [2, 15],
        flags={"advantage_on": ["saves_constitution"]},
    )
    assert events[0].d20 == 15
    assert generator.d20_sequence == []

    events, generator = await run(
        {**poison_action, "conditions_on_fail": ["Frightened"]}, [9]
    )
    assert events[0].d20 == 9
    assert generator.d20_sequence == []

    events, generator = await run(
        {
            "name": "Venom",
            "ability": "constitution",
            "dc": 10,
            "conditions_on_save": ["Poisoned"],
        },
        [9],
    )
    assert events[0].d20 == 9
    assert generator.d20_sequence == []

    events, generator = await run(
        {
            "name": "Venom",
            "ability": "constitution",
            "dc": 10,
            "damage": [{"dice": "1d6", "type": "Poison"}],
        },
        [9],
    )
    assert events[0].d20 == 9

    elf_id, elf_campaign = await setup_campaign(
        client, "elf-save-action@example.com", species="Elf"
    )
    elf = await get_character_row(db_session, elf_id)
    events = []
    generator = FixedRollGenerator(d20_sequence=[9])
    await _monster_save_action(
        db_session,
        elf,
        campaign_id=UUID(str(elf_campaign)),
        creature={"name": "Змея"},
        action={"name": "Venom", "ability": "constitution", "dc": 10},
        generator=generator,
        events=events,
        character_flags={},
        effects={},
    )
    assert events[0].d20 == 9


async def test_dwarven_resilience_save_ends_for_poisoned_only(
    client: AsyncClient,
    db_session,
) -> None:
    dwarf_id, _ = await setup_campaign(
        client, "dwarf-save-ends@example.com", species="Dwarf"
    )
    await add_character_condition(
        db_session,
        dwarf_id,
        condition_key="Poisoned",
        duration={"kind": "save_ends", "ability": "constitution", "dc": 10},
    )
    dwarf = await get_character_row(db_session, dwarf_id)
    generator = FixedRollGenerator(d20_sequence=[2, 18])
    events: list = []
    await _tick_condition_durations(
        db_session,
        dwarf,
        state={"creatures": {}},
        monsters_by_key={},
        effects={},
        generator=generator,
        events=events,
        round_now=1,
    )
    assert events[0].d20 == 18
    assert events[0].success is True
    assert any(getattr(event, "type", None) == "condition" for event in events)
    assert generator.d20_sequence == []

    await add_character_condition(
        db_session,
        dwarf_id,
        condition_key="Frightened",
        duration={"kind": "save_ends", "ability": "wisdom", "dc": 10},
    )
    generator = FixedRollGenerator(d20_sequence=[18])
    events = []
    await _tick_condition_durations(
        db_session,
        dwarf,
        state={"creatures": {}},
        monsters_by_key={},
        effects={},
        generator=generator,
        events=events,
        round_now=1,
    )
    assert events[0].d20 == 18
    assert generator.d20_sequence == []

    await add_character_condition(
        db_session,
        dwarf_id,
        condition_key="Poisoned",
        duration={"kind": "save_ends", "ability": "constitution", "dc": 30},
    )
    generator = FixedRollGenerator(d20_sequence=[2, 3])
    events = []
    await _tick_condition_durations(
        db_session,
        dwarf,
        state={"creatures": {}},
        monsters_by_key={},
        effects={},
        generator=generator,
        events=events,
        round_now=2,
    )
    assert events[0].d20 == 3
    assert events[0].success is False
    assert not any(
        getattr(event, "type", None) == "condition" for event in events
    )
    row = await db_session.scalar(
        select(CharacterCondition).where(
            CharacterCondition.character_id == UUID(str(dwarf_id)),
            CharacterCondition.condition_key == "Poisoned",
        )
    )
    assert row is not None

    elf_id, _ = await setup_campaign(
        client, "elf-save-ends-poison@example.com", species="Elf"
    )
    await add_character_condition(
        db_session,
        elf_id,
        condition_key="Poisoned",
        duration={"kind": "save_ends", "ability": "constitution", "dc": 10},
    )
    elf = await get_character_row(db_session, elf_id)
    generator = FixedRollGenerator(d20_sequence=[18])
    events = []
    await _tick_condition_durations(
        db_session,
        elf,
        state={"creatures": {}},
        monsters_by_key={},
        effects={},
        generator=generator,
        events=events,
        round_now=1,
    )
    assert events[0].d20 == 18
    assert generator.d20_sequence == []

    creature_state = {
        "creatures": {
            "c-1": {
                "name": "Гоблин",
                "key": "Goblin Warrior",
                "conditions": {
                    "Poisoned": {
                        "source": "тест",
                        "duration": {
                            "kind": "save_ends",
                            "ability": "constitution",
                            "dc": 10,
                        },
                        "level": None,
                        "applied_sequence": 1,
                    }
                },
            }
        }
    }
    _dwarf2_id, _ = await setup_campaign(
        client, "dwarf-creature-save-ends@example.com", species="Dwarf"
    )
    dwarf2 = await get_character_row(db_session, _dwarf2_id)
    generator = FixedRollGenerator(d20_sequence=[18])
    events = []
    await _tick_condition_durations(
        db_session,
        dwarf2,
        state=creature_state,
        monsters_by_key={},
        effects={},
        generator=generator,
        events=events,
        round_now=3,
    )
    assert events[0].actor == "Гоблин"
    assert events[0].d20 == 18
    assert generator.d20_sequence == []
