from types import SimpleNamespace
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select

from app.models import Character, User
from app.rules.class_resources import (
    compute_class_resources,
    restored_on_long_rest,
    restored_on_short_rest,
    sneak_attack_dice_value,
)
from app.rules.rules_catalog import RULES_FILE
from app.scripts.parse_rules import load_rules_file
from app.services.rules_catalog import RulesIndex

PASSWORD = "correct horse battery staple"


def character_payload(name: str = "Ariel") -> dict:
    return {
        "name": name,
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
        "max_hp": 7,
        "armor_class": 12,
        "speed": 30,
        "notes": "Test character",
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


async def create_character(client: AsyncClient) -> str:
    response = await client.post("/api/v1/characters", json=character_payload())
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_sheet_lists_round_trip(client: AsyncClient) -> None:
    await register_and_login(client, "sheet@example.com")
    character_id = await create_character(client)
    url = f"/api/v1/characters/{character_id}/sheet"

    response = await client.patch(
        url,
        json={
            "inventory": [
                {"name": "Верёвка", "quantity": 2, "notes": "50 футов"},
                {"name": "Факел", "quantity": 5},
            ],
            "spells": [
                {"name": "Свет", "level": 0},
                {"name": "Огненный шар", "level": 3, "notes": "Только заметки"},
            ],
            "attacks": [
                {
                    "name": "Посох",
                    "attack_bonus": 2,
                    "damage": "1d6",
                    "notes": "Ближний бой",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    sheet = response.json()
    assert [item["name"] for item in sheet["inventory"]] == ["Верёвка", "Факел"]
    assert sheet["inventory"][0]["quantity"] == 2
    assert sheet["inventory"][0]["notes"] == "50 футов"
    assert [spell["name"] for spell in sheet["spells"]] == [
        "Свет",
        "Огненный шар",
    ]
    assert sheet["spells"][1]["level"] == 3
    assert [attack["name"] for attack in sheet["attacks"]] == ["Посох"]
    assert sheet["attacks"][0]["attack_bonus"] == 2
    assert sheet["attacks"][0]["damage"] == "1d6"
    assert all(item["id"] for item in sheet["inventory"])
    assert sheet["inspiration"] is False

    fetched = await client.get(f"/api/v1/characters/{character_id}")
    assert fetched.status_code == 200
    fetched_sheet = fetched.json()
    assert [item["name"] for item in fetched_sheet["inventory"]] == [
        "Верёвка",
        "Факел",
    ]
    assert [spell["name"] for spell in fetched_sheet["spells"]] == [
        "Свет",
        "Огненный шар",
    ]


async def test_sheet_partial_update_keeps_other_lists_and_base_fields(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "partial@example.com")
    character_id = await create_character(client)
    url = f"/api/v1/characters/{character_id}/sheet"

    response = await client.patch(
        url,
        json={
            "inventory": [{"name": "Верёвка", "quantity": 1}],
            "spells": [{"name": "Свет", "level": 0}],
            "attacks": [
                {"name": "Посох", "attack_bonus": 2, "damage": "1d6"}
            ],
        },
    )
    assert response.status_code == 200, response.text

    response = await client.patch(url, json={"inspiration": True})
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["inspiration"] is True
    assert [item["name"] for item in updated["inventory"]] == ["Верёвка"]
    assert [spell["name"] for spell in updated["spells"]] == ["Свет"]
    assert [attack["name"] for attack in updated["attacks"]] == ["Посох"]
    assert updated["strength"] == 8
    assert updated["data"]["ability_score_method"] == "manual"

    response = await client.patch(
        url,
        json={"inventory": [{"name": "Факел", "quantity": 3}]},
    )
    assert response.status_code == 200, response.text
    replaced = response.json()
    assert [item["name"] for item in replaced["inventory"]] == ["Факел"]
    assert replaced["inventory"][0]["quantity"] == 3
    assert [spell["name"] for spell in replaced["spells"]] == ["Свет"]
    assert [attack["name"] for attack in replaced["attacks"]] == ["Посох"]

    response = await client.patch(url, json={"inspiration": False})
    assert response.status_code == 200, response.text
    assert response.json()["inspiration"] is False


async def test_sheet_rejects_invalid_values(client: AsyncClient) -> None:
    await register_and_login(client, "invalid@example.com")
    character_id = await create_character(client)
    url = f"/api/v1/characters/{character_id}/sheet"

    response = await client.patch(
        url,
        json={"inventory": [{"name": "x" * 121, "quantity": 1}]},
    )
    assert response.status_code == 422

    response = await client.patch(
        url,
        json={"inventory": [{"name": "Верёвка", "quantity": -1}]},
    )
    assert response.status_code == 422

    response = await client.patch(
        url,
        json={"spells": [{"name": "Свет", "level": 10}]},
    )
    assert response.status_code == 422

    response = await client.patch(
        url,
        json={"attacks": [{"name": "Меч", "attack_bonus": 31, "damage": "1d8"}]},
    )
    assert response.status_code == 422

    too_many = [{"name": "Факел", "quantity": 1}] * 101
    response = await client.patch(url, json={"inventory": too_many})
    assert response.status_code == 422


async def test_sheet_rejects_foreign_character(client: AsyncClient) -> None:
    await register_and_login(client, "owner@example.com")
    character_id = await create_character(client)

    await client.post("/api/v1/auth/logout")
    await register_and_login(client, "intruder@example.com")

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={"inspiration": True},
    )
    assert response.status_code == 404


async def test_sheet_rejects_unknown_character(client: AsyncClient) -> None:
    await register_and_login(client, "someone@example.com")

    response = await client.patch(
        f"/api/v1/characters/{UUID(int=0)}/sheet",
        json={"inspiration": True},
    )
    assert response.status_code == 404


async def test_sheet_defaults_for_legacy_character(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "legacy@example.com")
    user = await db_session.scalar(
        select(User).where(User.email == "legacy@example.com")
    )
    assert user is not None

    character = Character(
        user_id=user.id,
        name="Old Hero",
        level=1,
        species="Elf",
        character_class="Wizard",
        background="Sage",
        strength=8,
        dexterity=14,
        constitution=12,
        intelligence=16,
        wisdom=10,
        charisma=10,
        max_hp=7,
        current_hp=7,
        armor_class=12,
        speed=30,
        notes=None,
        data={"skills": ["Arcana", "History"]},
    )
    db_session.add(character)
    await db_session.commit()
    await db_session.refresh(character)

    response = await client.get(f"/api/v1/characters/{character.id}")
    assert response.status_code == 200, response.text
    sheet = response.json()
    assert sheet["inspiration"] is False
    assert sheet["inventory"] == []
    assert sheet["spells"] == []
    assert sheet["attacks"] == []

    listed = await client.get("/api/v1/characters")
    assert listed.status_code == 200
    summary = listed.json()[0]
    assert summary["inspiration"] is False
    assert "inventory" not in summary


def _class_payload(
    character_class: str,
    *,
    level: int = 1,
    charisma: int = 10,
) -> dict:
    payload = character_payload()
    payload["character_class"] = character_class
    payload["level"] = level
    payload["charisma"] = charisma
    payload["max_hp"] = 8 + level
    return payload


async def _create_with_payload(
    client: AsyncClient,
    email: str,
    payload: dict,
) -> dict:
    await register_and_login(client, email)
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def test_class_resources_computed_on_create(
    client: AsyncClient,
) -> None:
    barbarian = await _create_with_payload(
        client,
        "resources-barb@example.com",
        _class_payload("Barbarian", level=3),
    )
    assert barbarian["data"]["class_resources"] == {
        "rages": {"total": 3, "remaining": 3, "damage_bonus": 2}
    }
    assert barbarian["data"]["rage"] is None
    assert barbarian["data"]["dodge"] is None

    bard = await _create_with_payload(
        client,
        "resources-bard@example.com",
        _class_payload("Bard", level=1, charisma=16),
    )
    assert bard["data"]["class_resources"] == {
        "bardic_inspiration": {"total": 3, "remaining": 3, "die": "d6"}
    }

    cleric = await _create_with_payload(
        client,
        "resources-cleric@example.com",
        _class_payload("Cleric", level=1),
    )
    assert cleric["data"]["class_resources"] == {}

    fighter = await _create_with_payload(
        client,
        "resources-fighter@example.com",
        _class_payload("Fighter", level=1),
    )
    assert fighter["data"]["class_resources"] == {
        "second_wind": {"total": 2, "remaining": 2}
    }

    monk = await _create_with_payload(
        client,
        "resources-monk@example.com",
        _class_payload("Monk", level=2),
    )
    assert monk["data"]["class_resources"] == {
        "focus_points": {"total": 2, "remaining": 2},
        "martial_arts": {"die": "1d6"},
    }

    paladin = await _create_with_payload(
        client,
        "resources-paladin@example.com",
        _class_payload("Paladin", level=3),
    )
    assert paladin["data"]["class_resources"] == {
        "channel_divinity": {"total": 2, "remaining": 2},
        "lay_on_hands": {"total": 15, "remaining": 15},
    }

    rogue = await _create_with_payload(
        client,
        "resources-rogue@example.com",
        _class_payload("Rogue", level=3),
    )
    assert rogue["data"]["class_resources"] == {
        "sneak_attack": {"dice": "2d6"}
    }

    sorcerer = await _create_with_payload(
        client,
        "resources-sorcerer@example.com",
        _class_payload("Sorcerer", level=2),
    )
    assert sorcerer["data"]["class_resources"] == {
        "sorcery_points": {"total": 2, "remaining": 2}
    }

    warlock = await _create_with_payload(
        client,
        "resources-warlock@example.com",
        _class_payload("Warlock", level=2),
    )
    assert warlock["data"]["class_resources"] == {
        "magical_cunning": {"total": 1, "remaining": 1}
    }

    wizard = await _create_with_payload(
        client,
        "resources-wizard@example.com",
        _class_payload("Wizard", level=1),
    )
    assert wizard["data"]["class_resources"] == {}
    assert wizard["data"]["rage"] is None


async def test_class_resources_survive_client_data_and_recompute(
    client: AsyncClient,
) -> None:
    payload = _class_payload("Fighter", level=1)
    payload["data"] = {
        "skills": ["Athletics"],
        "class_resources": {"second_wind": {"total": 99, "remaining": 99}},
        "rage": {"rounds_left": 5, "damage_bonus": 2},
        "dodge": {"round": 1},
    }
    created = await _create_with_payload(
        client, "resources-client@example.com", payload
    )
    data = created["data"]
    assert data["class_resources"] == {
        "second_wind": {"total": 2, "remaining": 2}
    }
    assert data["rage"] is None
    assert data["dodge"] is None


async def test_rogue_sneak_attack_client_override_is_recomputed(
    client: AsyncClient,
) -> None:
    payload = _class_payload("Rogue", level=3)
    payload["data"] = {
        "skills": ["Arcana", "History"],
        "class_resources": {
            "sneak_attack": {"dice": "99d20"},
            "custom": {"total": 5, "remaining": 5},
        },
    }
    created = await _create_with_payload(
        client, "resources-rogue-client@example.com", payload
    )
    assert created["data"]["class_resources"] == {
        "sneak_attack": {"dice": "2d6"}
    }


SNEAK_ATTACK_PROGRESSION = {
    1: "1d6",
    2: "1d6",
    3: "2d6",
    5: "3d6",
    7: "4d6",
    9: "5d6",
    11: "6d6",
    13: "7d6",
    15: "8d6",
    17: "9d6",
    19: "10d6",
    20: "10d6",
}


def test_sneak_attack_progression_and_dice_validation() -> None:
    rules = RulesIndex(load_rules_file(RULES_FILE))
    for level, dice in SNEAK_ATTACK_PROGRESSION.items():
        resources = compute_class_resources(
            rules,
            character_class="Rogue",
            level=level,
            charisma_mod=0,
        )
        assert resources == {"sneak_attack": {"dice": dice}}
    assert (
        compute_class_resources(
            rules,
            character_class="Wizard",
            level=1,
            charisma_mod=0,
        )
        == {}
    )
    sources = {"sneak_attack": {"dice": "2d6"}}
    assert restored_on_long_rest(sources) == {}
    assert "sneak_attack" not in restored_on_short_rest(
        rules,
        character_class="Rogue",
        level=3,
        class_resources=sources,
    )
    assert sneak_attack_dice_value({"dice": "3d6"}) == "3d6"
    for invalid in (
        None,
        "",
        "-",
        "d6",
        "0d6",
        "11d6",
        "2d8",
        "2d20",
        "bad",
        {"dice": 3},
    ):
        assert sneak_attack_dice_value(invalid) is None


def test_sneak_attack_broken_table_cell_creates_no_resource() -> None:
    class FakeRules:
        def __init__(self, cell: str) -> None:
            self._table = SimpleNamespace(
                properties={
                    "columns": ["Level", "Proficiency Bonus", "Class Features", "Sneak Attack"],
                    "rows": [["1", "+2", "Sneak Attack", cell]],
                }
            )

        def get(self, category: str, key: str):
            if category == "resource_table" and key == "Rogue Features":
                return self._table
            return None

    for cell in ("-", "", "d6", "0d6", "2d8", "11d6", "2d20"):
        assert (
            compute_class_resources(
                FakeRules(cell),
                character_class="Rogue",
                level=1,
                charisma_mod=0,
            )
            == {}
        )


async def test_character_name_is_stripped_and_current_hp_null_rejected(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "name-strip@example.com")
    payload = character_payload()
    payload["name"] = "  Ariel  "
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["name"] == "Ariel"
    assert created["temp_hp"] == 0

    blank = await client.post(
        "/api/v1/characters",
        json={**character_payload(), "name": "   "},
    )
    assert blank.status_code == 422

    null_hp = await client.patch(
        f"/api/v1/characters/{created['id']}",
        json={"current_hp": None},
    )
    assert null_hp.status_code == 422
