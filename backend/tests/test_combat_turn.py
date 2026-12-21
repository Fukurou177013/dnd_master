from __future__ import annotations

from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models import CampaignSceneState, CatalogItem, Character
from app.scripts.import_catalog import load_catalog
from app.scripts.import_monsters import load_monsters
from app.scripts.parse_catalog import CatalogRow
from app.scripts.parse_monsters import MONSTERS_FILE, load_monsters_file
from app.services.game_master import _has_fabricated_mechanics
from tests.fakes import FixedRollGenerator

PASSWORD = "correct horse battery staple"


def character_payload() -> dict:
    return {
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
) -> tuple[str, str]:
    await register_and_login(client, email)
    response = await client.post(
        "/api/v1/characters", json=character_payload()
    )
    assert response.status_code == 201, response.text
    character_id = response.json()["id"]
    response = await client.post(
        "/api/v1/campaigns",
        json={"name": "Lost Mine", "character_id": character_id},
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


async def test_weapon_attack_against_goblin(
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
    roll_generator.d20_sequence = [14, 16]
    roll_generator.die_sequence = [3]

    exchange = await send_turn(
        client, campaign_id, "Я атакую гоблина кинжалом."
    )

    combat = exchange["user_message"]["combat"]
    assert combat is not None
    assert combat["initiative"] == [
        {
            "combatant": "Гоблин",
            "bonus": 2,
            "d20": 14,
            "total": 16,
        }
    ]
    attack_event, damage_event = combat["events"]
    assert attack_event["type"] == "attack"
    assert attack_event["attacker"] == "Ariel"
    assert attack_event["target"] == "Гоблин"
    assert attack_event["attack_bonus"] == 5
    assert attack_event["d20"] == 16
    assert attack_event["attack_total"] == 21
    assert attack_event["target_ac"] == 15
    assert attack_event["hit"] is True
    assert attack_event["critical"] is False
    assert attack_event["damage"] == [
        {"dice": "1d4+3", "amount": 6, "type": "Piercing", "critical": False}
    ]
    assert damage_event["type"] == "damage"
    assert damage_event["hp_before"] == 10
    assert damage_event["hp_after"] == 4
    assert damage_event["dead"] is False

    state = await get_scene(db_session, campaign_id)
    creatures = state["creatures"]
    assert len(creatures) == 1
    creature = next(iter(creatures.values()))
    assert creature["name"] == "Гоблин"
    assert creature["hp"] == 4
    assert creature["ac"] == 15

    roll_generator.d20_sequence = [16]
    roll_generator.die_sequence = [4]

    second = await send_turn(
        client, campaign_id, "Снова атакую гоблина кинжалом."
    )
    state = await get_scene(db_session, campaign_id)
    creatures = state["creatures"]
    assert len(creatures) == 1
    creature = next(iter(creatures.values()))
    assert creature["hp"] == 0
    assert creature["dead"] is True

    second_combat = second["user_message"]["combat"]
    assert second_combat["initiative"] == []
    second_damage = second_combat["events"][1]
    assert second_damage["hp_after"] == 0
    assert second_damage["dead"] is True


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
                {"name": "Fire Bolt", "level": 0, "catalog_item_id": str(catalog_item.id)}
            ]
        },
    )
    assert response.status_code == 200, response.text

    roll_generator.d20_sequence = [14, 18]
    roll_generator.die_sequence = [7]

    exchange = await send_turn(
        client, campaign_id, "Кастую огненный снаряд в гоблина."
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    attack_event = combat["events"][0]
    assert attack_event["type"] == "attack"
    assert attack_event["attack_bonus"] == 5
    assert attack_event["d20"] == 18
    assert attack_event["attack_total"] == 23
    assert attack_event["hit"] is True
    assert attack_event["damage"] == [
        {"dice": "1d10", "amount": 7, "type": "Fire", "critical": False}
    ]
    damage_event = combat["events"][1]
    assert damage_event["hp_after"] == 3

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == character.max_hp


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
    await db_session.commit()

    exchange = await send_turn(client, campaign_id, "Устраиваем долгий отдых.")
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    event = combat["events"][0]
    assert event["type"] == "long_rest"
    assert event["hp_before"] == 2
    assert event["hp_after"] == character.max_hp
    assert event["temp_hp_removed"] == 5

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == character.max_hp
    assert character.temp_hp == 0
    assert character.data["hit_dice"]["remaining"] == 1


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
    event = combat["events"][0]
    assert event["type"] == "death_save"
    assert event["d20"] == 20
    assert event["outcome"] == "critical_success"
    assert event["hp_regained"] == 1

    character = await get_character_row(db_session, character_id)
    assert character.current_hp == 1
    assert character.data["death_saves"]["successes"] == 0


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
    roll_generator.d20_sequence = [14, 16]
    roll_generator.die_sequence = [3]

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

    exchange = await send_turn(
        client,
        campaign_id,
        "Я атакую гоблина кинжалом.",
        client_message_id="replay-1",
    )
    combat = exchange["user_message"]["combat"]
    assert combat is not None
    attack_event = combat["events"][0]
    assert attack_event["d20"] == 16
    assert roll_generator.calls == calls_after_first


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


def test_guard_allows_numbers_from_events() -> None:
    combat = {
        "version": 1,
        "kind": "combat",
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
        "Кинжал находит цель: итог атаки 21 против AC 15, урон 6.",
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
