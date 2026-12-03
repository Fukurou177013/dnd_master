from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select

from app.models import Character, User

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
        "current_hp": 7,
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
