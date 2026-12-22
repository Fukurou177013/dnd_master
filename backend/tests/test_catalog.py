from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.models import CatalogItem, Character, CharacterItem, User
from app.scripts.import_catalog import load_catalog
from app.scripts.parse_catalog import (
    CatalogRow,
    parse_armor,
    parse_catalog,
    parse_gear,
    parse_spell_descriptions,
    parse_weapons,
    read_catalog,
    write_catalog,
)

PASSWORD = "correct horse battery staple"

WEAPONS_MD = """
| Simple Melee Weapons | Damage | Properties | Mastery | Weight | Cost |
|---|---|---|---|---|---|
| Dagger | 1d4 Piercing | Finesse, Light, Thrown (Range 20/60) | Nick | 1 lb. | 2 GP |
| Greatclub | 1d8 Bludgeoning | Two-Handed | Push | 10 lb. | 2 SP |
"""

ARMOR_MD = """
| Light Armor (1 Minute to Don or Doff) | Armor Class (AC) | Strength | Stealth | Weight | Cost |
|---|---|---|---|---|---|
| Leather Armor | 11 + Dex modifier | — | — | 10 lb. | 10 GP |

| Heavy Armor (10 Minutes to Don and 5 Minutes to Doff) | Armor Class (AC) | Strength | Stealth | Weight | Cost |
|---|---|---|---|---|---|
| Chain Mail | 16 | Str 13 | Disadvantage | 55 lb. | 75 GP |

| Shield (Utilize Action to Don or Doff) | Armor Class (AC) | Weight | Cost |
|---|---|---|---|
| Shield | +2 | 6 lb. | 10 GP |
"""

GEAR_MD = """
| Item | Weight | Cost |
|---|---|---|
| Acid | 1 lb. | 25 GP |
| Rope | 5 lb. | 1 GP |
"""

SPELL_DESCRIPTIONS_MD = """
## Spell Descriptions

### Light

_Evocation Cantrip (Bard)_

- **Casting Time:** Action
- **Range:** Touch
- **Components:** V, M (a firefly)
- **Duration:** 1 hour

You touch one object and make it shed bright light.

### Burning Hands

_Level 1 Evocation (Bard, Sorcerer, Wizard)_

- **Casting Time:** Action
- **Range:** Self (15-foot Cone)
- **Components:** V, S
- **Duration:** Instantaneous

Each creature in a 15-foot Cone originating from you must succeed on a Dexterity saving throw or take 3d6 Fire damage. On a successful save, a creature takes half as much damage.

_**Using a Higher-Level Spell Slot.**_ The damage increases by 1d6 for each spell slot level above 1.

### Fire Bolt

_Evocation Cantrip (Wizard)_

- **Casting Time:** Action
- **Range:** 120 feet
- **Components:** V, S
- **Duration:** Instantaneous

You hurl a mote of fire. Make a ranged spell attack against the target. On a hit, the target takes 1d10 Fire damage.

_**Cantrip Upgrade.**_ The damage increases by 1d10 when you reach levels 5 (2d10), 11 (3d10), and 17 (4d10).

### Hold Person

_Level 2 Enchantment (Bard, Cleric, Druid, Sorcerer, Warlock, Wizard)_

- **Casting Time:** Action
- **Range:** 60 feet
- **Components:** V, S, M (a small, straight piece of iron)
- **Duration:** Concentration, up to 1 minute

One Large or Medium creature must succeed on a Wisdom saving throw or have the Paralyzed condition for the duration.

### Cure Wounds

_Level 1 Abjuration (Bard, Cleric, Druid, Paladin, Ranger)_

- **Casting Time:** Action
- **Range:** Touch
- **Components:** V, S
- **Duration:** Instantaneous

A creature you touch regains a number of Hit Points equal to 2d8 plus your spellcasting ability modifier.

_**Using a Higher-Level Spell Slot.**_ The healing increases by 2d8 for each spell slot level above 1.

### Healing Word

_Level 1 Abjuration (Bard, Cleric, Druid)_

- **Casting Time:** Bonus Action
- **Range:** 60 feet
- **Components:** V
- **Duration:** Instantaneous

A creature of your choice that you can see within range regains Hit Points equal to 2d4 plus your spellcasting ability modifier.

_**Using a Higher-Level Spell Slot.**_ The healing increases by 2d4 for each spell slot level above 1.

### Arcane Sword

_Level 7 Evocation (Bard, Wizard)_

- **Casting Time:** Action
- **Range:** 90 feet
- **Components:** V, S, M (a miniature sword worth

250+ GP)
- **Duration:** Concentration, up to 1 minute

You create a spectral sword that hovers within range.

### Suggestion

_Level 2 Enchantment (Bard, Sorcerer, Warlock, Wizard)_

- **Casting Time:** Action
- **Range:** 30 feet
- **Components:** V, M (a drop of honey)
- **Duration:** Concentration, up to 8 hours

You suggest a course of activity to one creature.

> # Summon Dragon

_Level 5 Conjuration (Wizard)_

> - **Casting Time:** Action
> - **Range:** 60 feet
> - **Components:** V, S, M (an object with the image of a dragon)
> - **Duration:** Concentration, up to 1 hour

You call forth a Dragon spirit.

## Draconic Spirit

This stat block must not become part of the spell description.

## Glossary Conventions

End of the spell descriptions.
"""


def full_markdown() -> str:
    return (
        "# Equipment\n\n## Weapons\n\n"
        + WEAPONS_MD
        + "\n## Armor\n\n"
        + ARMOR_MD
        + "\n## Adventuring Gear\n\n"
        + GEAR_MD
        + "\n# Spells\n\n"
        + SPELL_DESCRIPTIONS_MD
    )


def catalog_row(
    category: str,
    name: str,
    *,
    level: int | None = None,
    school: str | None = None,
    **properties: object,
) -> CatalogRow:
    return CatalogRow(
        category=category,
        name=name,
        level=level,
        school=school,
        properties=dict(properties),
    )


def dagger_row() -> CatalogRow:
    return catalog_row(
        "weapon",
        "Dagger",
        damage="1d4 Piercing",
        finesse=True,
        ranged=False,
        weapon_category="Simple Melee",
        mastery="Nick",
    )


def mace_row() -> CatalogRow:
    return catalog_row(
        "weapon",
        "Mace",
        damage="1d6 Bludgeoning",
        finesse=False,
        ranged=False,
        weapon_category="Simple Melee",
        mastery="Sap",
    )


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
        "max_hp": 7,
        "armor_class": 12,
        "speed": 30,
        "notes": "Test character",
        "data": {"skills": ["Arcana", "History"]},
    }


async def register_and_login(client: AsyncClient, email: str) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "display_name": "Test User"},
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


async def create_character_with(client: AsyncClient, **overrides: object) -> str:
    payload = character_payload()
    payload.update(overrides)
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_parse_weapons_categories_and_finesse() -> None:
    rows = parse_weapons(WEAPONS_MD)
    assert [row.name for row in rows] == ["Dagger", "Greatclub"]
    dagger = rows[0]
    assert dagger.category == "weapon"
    assert dagger.level is None
    assert dagger.properties["finesse"] is True
    assert dagger.properties["weapon_category"] == "Simple Melee"
    assert dagger.properties["damage"] == "1d4 Piercing"
    assert "Thrown (Range 20/60)" in dagger.properties["traits"]
    assert "attribution" in dagger.properties
    assert rows[1].properties["finesse"] is False


def test_parse_armor_subcategories() -> None:
    rows = parse_armor(ARMOR_MD)
    by_name = {row.name: row for row in rows}
    assert by_name["Leather Armor"].properties["armor_category"] == "Light Armor"
    assert by_name["Leather Armor"].properties["strength"] is None
    assert by_name["Chain Mail"].properties["strength"] == "Str 13"
    assert by_name["Chain Mail"].properties["stealth_disadvantage"] is True
    assert by_name["Shield"].properties["armor_category"] == "Shield"


def test_parse_gear_rows() -> None:
    rows = parse_gear(GEAR_MD)
    assert [(row.name, row.properties["cost"]) for row in rows] == [
        ("Acid", "25 GP"),
        ("Rope", "1 GP"),
    ]


def test_parse_spell_descriptions_classes_and_flags() -> None:
    descriptions = parse_spell_descriptions(SPELL_DESCRIPTIONS_MD)

    light = descriptions["Light"]
    assert light.level == 0
    assert light.school == "Evocation"
    assert light.properties["classes"] == ["Bard"]
    assert light.properties["material"] is True
    assert light.properties["concentration"] is False

    hold_person = descriptions["Hold Person"]
    assert hold_person.level == 2
    assert hold_person.properties["concentration"] is True
    assert hold_person.properties["classes"] == [
        "Bard",
        "Cleric",
        "Druid",
        "Sorcerer",
        "Warlock",
        "Wizard",
    ]

    burning_hands = descriptions["Burning Hands"]
    assert burning_hands.properties["saving_throw"] == "dexterity"
    assert burning_hands.properties["save_effect"] == "half"
    assert burning_hands.properties["damage"] == "3d6 Fire"
    assert burning_hands.properties["damage_structured"] == {
        "dice": "3d6",
        "type": "Fire",
        "upcast_dice_per_slot": {"dice": "1d6", "above_level": 1},
    }


def test_parse_spell_descriptions_extracts_mechanics() -> None:
    descriptions = parse_spell_descriptions(SPELL_DESCRIPTIONS_MD)

    fire_bolt = descriptions["Fire Bolt"]
    assert fire_bolt.level == 0
    assert fire_bolt.school == "Evocation"
    assert fire_bolt.properties["casting_time"] == "Action"
    assert fire_bolt.properties["range"] == "120 feet"
    assert fire_bolt.properties["components"] == "V, S"
    assert fire_bolt.properties["duration"] == "Instantaneous"
    assert fire_bolt.properties["requires_attack_roll"] is True
    assert fire_bolt.properties["attack_type"] == "ranged"
    assert fire_bolt.properties["damage"] == "1d10 Fire"
    assert fire_bolt.properties["damage_structured"] == {
        "dice": "1d10",
        "type": "Fire",
        "cantrip_scaling": [
            {"level": 5, "dice": "2d10"},
            {"level": 11, "dice": "3d10"},
            {"level": 17, "dice": "4d10"},
        ],
    }
    assert "1d10 Fire damage" in fire_bolt.properties["description"]

    hold_person = descriptions["Hold Person"]
    assert hold_person.properties["saving_throw"] == "wisdom"
    assert hold_person.properties["save_effect"] == "none"
    assert hold_person.properties["conditions_on_fail"] == ["Paralyzed"]
    assert hold_person.properties["damage"] is None
    assert hold_person.properties["damage_structured"] is None


def test_parse_spell_descriptions_extracts_healing_structured() -> None:
    descriptions = parse_spell_descriptions(SPELL_DESCRIPTIONS_MD)

    cure_wounds = descriptions["Cure Wounds"]
    assert cure_wounds.level == 1
    assert cure_wounds.properties["healing_structured"] == {
        "dice": "2d8",
        "upcast_dice_per_slot": {"dice": "2d8", "above_level": 1},
    }
    assert cure_wounds.properties["damage_structured"] is None

    healing_word = descriptions["Healing Word"]
    assert healing_word.properties["healing_structured"] == {
        "dice": "2d4",
        "upcast_dice_per_slot": {"dice": "2d4", "above_level": 1},
    }

    burning_hands = descriptions["Burning Hands"]
    assert burning_hands.properties.get("healing_structured") is None


def test_committed_catalog_healing_structured_is_stable() -> None:
    catalog_dir = Path(__file__).resolve().parents[1] / "data" / "catalog"
    spells = read_catalog(catalog_dir / "spells.jsonl")
    equipment = read_catalog(catalog_dir / "equipment.jsonl")
    assert len(spells) == 339
    assert len(equipment) == 133
    by_name = {row.name: row for row in spells}
    assert by_name["Cure Wounds"].properties["healing_structured"] == {
        "dice": "2d8",
        "upcast_dice_per_slot": {"dice": "2d8", "above_level": 1},
    }
    assert by_name["Healing Word"].properties["healing_structured"] == {
        "dice": "2d4",
        "upcast_dice_per_slot": {"dice": "2d4", "above_level": 1},
    }
    healing_spells = sorted(
        row.name
        for row in spells
        if row.properties.get("healing_structured") is not None
    )
    assert healing_spells == [
        "Conjure Celestial",
        "Cure Wounds",
        "Find Steed",
        "Healing Word",
        "Mass Cure Wounds",
        "Mass Healing Word",
    ]
    assert all(
        "healing_structured" not in row.properties for row in equipment
    )


def test_parse_spell_descriptions_handles_wrapping_and_blockquotes() -> None:
    descriptions = parse_spell_descriptions(SPELL_DESCRIPTIONS_MD)

    arcane_sword = descriptions["Arcane Sword"]
    assert arcane_sword.properties["components"] == (
        "V, S, M (a miniature sword worth 250+ GP)"
    )
    assert arcane_sword.properties["description"] == (
        "You create a spectral sword that hovers within range."
    )

    suggestion = descriptions["Suggestion"]
    assert suggestion.properties["range"] == "30 feet"
    assert "Summon Dragon" not in suggestion.properties["description"]
    summon = descriptions["Summon Dragon"]
    assert summon.properties["range"] == "60 feet"
    assert summon.properties["description"] == "You call forth a Dragon spirit."


def test_parse_spell_descriptions_requires_classes() -> None:
    markdown = """
### Mordenkainen's Sword

_Level 7 Evocation_

- **Casting Time:** Action

You create a sword.
"""
    with pytest.raises(ValueError):
        parse_spell_descriptions(markdown)


def test_parse_spell_descriptions_rejects_duplicates() -> None:
    markdown = """
### Light

_Evocation Cantrip (Bard)_

You touch one object.

### Light

_Evocation Cantrip (Wizard)_

You touch one object again.
"""
    with pytest.raises(ValueError):
        parse_spell_descriptions(markdown)


def test_parse_spell_descriptions_validates_expected_count() -> None:
    descriptions = parse_spell_descriptions(SPELL_DESCRIPTIONS_MD, expected=9)
    assert len(descriptions) == 9
    with pytest.raises(ValueError):
        parse_spell_descriptions(SPELL_DESCRIPTIONS_MD, expected=8)


def test_parse_catalog_enriches_spell_rows() -> None:
    rows = parse_catalog(full_markdown(), validate_complete=False)
    by_name = {row.name: row for row in rows if row.category == "spell"}
    light = by_name["Light"]
    assert light.properties["casting_time"] == "Action"
    assert light.properties["range"] == "Touch"
    assert light.properties["concentration"] is False
    assert light.properties["description"] == (
        "You touch one object and make it shed bright light."
    )


def test_parse_catalog_is_deterministic(tmp_path: Path) -> None:
    first = parse_catalog(full_markdown(), validate_complete=False)
    second = parse_catalog(full_markdown(), validate_complete=False)
    assert [row.to_dict() for row in first] == [row.to_dict() for row in second]

    first_paths = write_catalog(first, tmp_path / "first")
    second_paths = write_catalog(second, tmp_path / "second")
    for key in first_paths:
        assert first_paths[key].read_bytes() == second_paths[key].read_bytes()

    equipment = read_catalog(first_paths["equipment"])
    spells = read_catalog(first_paths["spells"])
    assert {row.category for row in equipment} == {"weapon", "armor", "gear"}
    assert {row.category for row in spells} == {"spell"}
    assert read_catalog(first_paths["equipment"])[0].chunk_key == equipment[0].chunk_key


def test_parse_catalog_fails_loudly_without_anchors() -> None:
    with pytest.raises(ValueError):
        parse_catalog("no catalog here", validate_complete=False)


def test_parse_catalog_requires_complete_counts() -> None:
    with pytest.raises(ValueError):
        parse_catalog(full_markdown())


def test_write_catalog_accepts_generator(tmp_path: Path) -> None:
    rows = parse_catalog(full_markdown(), validate_complete=False)
    paths = write_catalog(iter(rows), tmp_path / "catalog")
    equipment = read_catalog(paths["equipment"])
    spells = read_catalog(paths["spells"])
    assert equipment
    assert spells
    assert len(equipment) + len(spells) == len(rows)


async def test_load_catalog_is_idempotent(db_session) -> None:
    rows = [dagger_row(), catalog_row("spell", "Light", level=0, school="Evocation")]

    assert await load_catalog(db_session, rows) == (2, 0, 0)
    assert await load_catalog(db_session, rows) == (0, 2, 0)
    count = await db_session.scalar(select(func.count()).select_from(CatalogItem))
    assert count == 2

    updated = [
        catalog_row("weapon", "Dagger", damage="1d6 Piercing", finesse=True),
    ]
    assert await load_catalog(db_session, updated) == (0, 1, 0)
    dagger = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Dagger")
    )
    assert dagger is not None
    assert dagger.properties["damage"] == "1d6 Piercing"


async def test_load_catalog_prunes_stale_rows(db_session) -> None:
    await load_catalog(
        db_session,
        [
            dagger_row(),
            mace_row(),
            catalog_row("spell", "Light", level=0, school="Evocation"),
        ],
    )

    assert await load_catalog(db_session, [dagger_row()], prune=True) == (0, 1, 2)
    names = set((await db_session.scalars(select(CatalogItem.name))).all())
    assert names == {"Dagger"}


async def test_catalog_endpoint_requires_authentication(client: AsyncClient) -> None:
    response = await client.get("/api/v1/rules/catalog")
    assert response.status_code == 401


async def test_catalog_endpoint_filters_and_validates(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "catalog@example.com")

    response = await client.get("/api/v1/rules/catalog")
    assert response.status_code == 200
    assert response.json() == {"items": []}

    await load_catalog(
        db_session,
        [
            dagger_row(),
            catalog_row("armor", "Shield", armor_class="+2"),
            catalog_row("spell", "Light", level=0, school="Evocation"),
        ],
    )

    response = await client.get("/api/v1/rules/catalog", params={"category": "weapon"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["name"] for item in items] == ["Dagger"]
    assert items[0]["properties"]["finesse"] is True
    assert "attribution" not in items[0]["properties"]

    response = await client.get("/api/v1/rules/catalog", params={"q": "DAG"})
    assert [item["name"] for item in response.json()["items"]] == ["Dagger"]

    response = await client.get("/api/v1/rules/catalog", params={"limit": 1})
    assert len(response.json()["items"]) == 1

    assert (
        await client.get("/api/v1/rules/catalog", params={"category": "nope"})
    ).status_code == 422
    assert (
        await client.get("/api/v1/rules/catalog", params={"limit": 101})
    ).status_code == 422


async def test_catalog_detail_returns_description(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "catalog-detail@example.com")
    await load_catalog(db_session, [fire_bolt_row()])
    spell = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Fire Bolt")
    )
    assert spell is not None

    response = await client.get(
        "/api/v1/rules/catalog",
        params={"category": "spell"},
    )
    assert response.status_code == 200
    properties = response.json()["items"][0]["properties"]
    assert "description" not in properties

    response = await client.get(f"/api/v1/rules/catalog/{spell.id}")
    assert response.status_code == 200
    assert "1d10 Fire damage" in response.json()["properties"]["description"]

    response = await client.get(f"/api/v1/rules/catalog/{uuid.uuid4()}")
    assert response.status_code == 404


async def test_derived_attacks_use_dexterity_for_finesse(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "finesse@example.com")
    character_id = await create_character(client)
    await load_catalog(db_session, [dagger_row()])
    dagger = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Dagger")
    )
    assert dagger is not None

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": "Dagger",
                    "quantity": 1,
                    "catalog_item_id": str(dagger.id),
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    attacks = response.json()["derived_attacks"]
    assert attacks == [
        {
            "name": "Dagger",
            "attack_bonus": 4,
            "damage": "1d4 Piercing",
            "ability": "dexterity",
            "kind": "weapon",
            "ranged": False,
            "catalog_item_id": str(dagger.id),
            "applied_feats": [],
        }
    ]

    fetched = await client.get(f"/api/v1/characters/{character_id}")
    assert fetched.json()["derived_attacks"] == attacks


def fire_bolt_row() -> CatalogRow:
    return catalog_row(
        "spell",
        "Fire Bolt",
        level=0,
        school="Evocation",
        classes=["Wizard"],
        casting_time="Action",
        range="120 feet",
        components="V, S",
        duration="Instantaneous",
        description=(
            "You hurl a mote of fire. Make a ranged spell attack against the "
            "target. On a hit, the target takes 1d10 Fire damage."
        ),
        concentration=False,
        requires_attack_roll=True,
        attack_type="ranged",
        damage="1d10 Fire",
    )


async def test_spell_catalog_link_returns_details_and_attack(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "spell-link@example.com")
    character_id = await create_character(client)
    await load_catalog(db_session, [fire_bolt_row()])
    spell = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Fire Bolt")
    )
    assert spell is not None

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "spells": [
                {
                    "name": "Подмена",
                    "level": 5,
                    "catalog_item_id": str(spell.id),
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    sheet = response.json()
    stored = sheet["spells"][0]
    assert stored["name"] == "Fire Bolt"
    assert stored["level"] == 0
    assert stored["catalog_item_id"] == str(spell.id)
    assert stored["catalog"]["properties"]["casting_time"] == "Action"
    assert stored["catalog"]["properties"]["components"] == "V, S"
    assert "1d10 Fire damage" in stored["catalog"]["properties"]["description"]

    attacks = sheet["derived_attacks"]
    assert attacks == [
        {
            "name": "Fire Bolt",
            "attack_bonus": 5,
            "damage": "1d10 Fire",
            "ability": "intelligence",
            "kind": "spell",
            "ranged": True,
            "catalog_item_id": str(spell.id),
            "applied_feats": [],
        }
    ]

    light = await client.get(f"/api/v1/characters/{character_id}")
    assert light.status_code == 200
    assert light.json()["spells"][0]["catalog"] is None

    detailed = await client.get(
        f"/api/v1/characters/{character_id}",
        params={"include_spell_details": "true"},
    )
    assert detailed.status_code == 200
    assert (
        detailed.json()["spells"][0]["catalog"]["properties"]["description"]
        == stored["catalog"]["properties"]["description"]
    )


async def test_sheet_rejects_non_spell_catalog_link(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "spell-wrong-category@example.com")
    character_id = await create_character(client)
    await load_catalog(db_session, [dagger_row()])
    dagger = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Dagger")
    )
    assert dagger is not None

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "spells": [
                {
                    "name": "Dagger",
                    "level": 0,
                    "catalog_item_id": str(dagger.id),
                }
            ]
        },
    )
    assert response.status_code == 422
    assert "заклинание" in response.json()["detail"]


async def test_sheet_inventory_rejects_spell_and_canonicalizes_name(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "inventory-canon@example.com")
    character_id = await create_character(client)
    await load_catalog(
        db_session,
        [
            dagger_row(),
            catalog_row("spell", "Fire Bolt", level=0, school="Evocation"),
        ],
    )
    dagger = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Dagger")
    )
    spell = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Fire Bolt")
    )
    assert dagger is not None
    assert spell is not None

    wrong = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": "Fire Bolt",
                    "quantity": 1,
                    "catalog_item_id": str(spell.id),
                }
            ]
        },
    )
    assert wrong.status_code == 422
    assert "предмет каталога" in wrong.json()["detail"]

    ok = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": "Меч",
                    "quantity": 1,
                    "catalog_item_id": str(dagger.id),
                }
            ]
        },
    )
    assert ok.status_code == 200, ok.text
    stored = [
        item for item in ok.json()["inventory"] if item["source"] == "manual"
    ]
    assert stored[0]["name"] == "Dagger"


async def test_derived_attacks_finesse_prefers_stronger_ability(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "finesse-strength@example.com")
    character_id = await create_character_with(
        client,
        strength=16,
        dexterity=10,
    )
    await load_catalog(db_session, [dagger_row()])
    dagger = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Dagger")
    )
    assert dagger is not None

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": "Dagger",
                    "quantity": 1,
                    "catalog_item_id": str(dagger.id),
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    attack = response.json()["derived_attacks"][0]
    assert attack["ability"] == "strength"
    assert attack["attack_bonus"] == 5


async def test_derived_attacks_skip_zero_quantity(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "zero-quantity@example.com")
    character_id = await create_character(client)
    await load_catalog(db_session, [dagger_row()])
    dagger = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Dagger")
    )
    assert dagger is not None

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": "Dagger",
                    "quantity": 0,
                    "catalog_item_id": str(dagger.id),
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["derived_attacks"] == []


async def test_derived_attacks_use_strength_without_finesse(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "strength@example.com")
    character_id = await create_character(client)
    await load_catalog(db_session, [mace_row()])
    mace = await db_session.scalar(select(CatalogItem).where(CatalogItem.name == "Mace"))

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {"name": "Mace", "quantity": 1, "catalog_item_id": str(mace.id)}
            ]
        },
    )
    assert response.status_code == 200, response.text
    attack = response.json()["derived_attacks"][0]
    assert attack["ability"] == "strength"
    assert attack["attack_bonus"] == 1


async def test_derived_attacks_empty_without_catalog_links(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "manual@example.com")
    character_id = await create_character(client)

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={"inventory": [{"name": "Верёвка", "quantity": 2}]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["derived_attacks"] == []

    summary = (await client.get("/api/v1/characters")).json()[0]
    assert "derived_attacks" not in summary


async def test_derived_attacks_legacy_proficiency_fallback(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "legacy-attacks@example.com")
    user = await db_session.scalar(
        select(User).where(User.email == "legacy-attacks@example.com")
    )
    assert user is not None
    await load_catalog(db_session, [mace_row()])
    mace = await db_session.scalar(select(CatalogItem).where(CatalogItem.name == "Mace"))
    assert mace is not None

    character = Character(
        user_id=user.id,
        name="Old Hero",
        level=5,
        species="Elf",
        character_class="Wizard",
        background="Sage",
        strength=16,
        dexterity=10,
        constitution=12,
        intelligence=16,
        wisdom=10,
        charisma=10,
        max_hp=7,
        current_hp=7,
        armor_class=12,
        speed=30,
        notes=None,
        data={"skills": ["Arcana"]},
    )
    db_session.add(character)
    await db_session.flush()
    db_session.add(
        CharacterItem(
            character_id=character.id,
            position=0,
            name="Mace",
            quantity=1,
            notes=None,
            catalog_item_id=mace.id,
        )
    )
    await db_session.commit()

    response = await client.get(f"/api/v1/characters/{character.id}")
    assert response.status_code == 200, response.text
    attack = response.json()["derived_attacks"][0]
    assert attack["ability"] == "strength"
    assert attack["attack_bonus"] == 6


async def test_catalog_item_id_survives_repeated_patch(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "roundtrip@example.com")
    character_id = await create_character(client)
    await load_catalog(db_session, [dagger_row()])
    dagger = await db_session.scalar(
        select(CatalogItem).where(CatalogItem.name == "Dagger")
    )
    assert dagger is not None
    item = {
        "name": "Dagger",
        "quantity": 1,
        "catalog_item_id": str(dagger.id),
    }

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={"inventory": [item]},
    )
    assert response.status_code == 200, response.text

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={"inventory": [item], "inspiration": True},
    )
    assert response.status_code == 200, response.text
    stored = response.json()["inventory"][0]
    assert stored["catalog_item_id"] == str(dagger.id)
    assert response.json()["derived_attacks"][0]["catalog_item_id"] == str(dagger.id)


async def test_patch_rejects_unknown_catalog_item(client: AsyncClient) -> None:
    await register_and_login(client, "unknown-catalog@example.com")
    character_id = await create_character(client)

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={
            "inventory": [
                {
                    "name": "Призрак",
                    "quantity": 1,
                    "catalog_item_id": str(uuid.uuid4()),
                }
            ]
        },
    )
    assert response.status_code == 422
    assert "каталог" in response.json()["detail"]
