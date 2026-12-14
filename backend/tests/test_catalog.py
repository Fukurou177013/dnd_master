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
    parse_spells,
    parse_weapons,
    read_catalog,
    write_catalog,
)

PASSWORD = "correct horse battery staple"

WEAPONS_MD = """
| **Name** | **Damage** | **Properties** | **Mastery** | **Weight** | **Cost** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| *Simple Melee Weapons* | | | | | |
| Dagger | 1d4 Piercing | Finesse, Light, Thrown (Range 20/60) | Nick | 1 lb. | 2 GP |
| Greatclub | 1d8 Bludgeoning | Two-Handed | Push | 10 lb. | 2 SP |
"""

ARMOR_MD = """
| **Armor** | **Armor Class (AC)** | **Strength** | **Stealth** | **Weight** | **Cost** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Light Armor (1 Minute to Don or Doff)** | | | | | |
| Leather Armor | 11 + Dex modifier | - | - | 10 lb. | 10 GP |
| **Heavy Armor (10 Minutes to Don and 5 Minutes to Doff)** | | | | | |
| Chain Mail | 16 | Str 13 | Disadvantage | 55 lb. | 75 GP |
| **Shield** | | | | | |
| Shield | +2 | - | - | 6 lb. | 10 GP |
"""

GEAR_MD = """
| **Item** | **Weight** | **Cost** |
| :--- | :--- | :--- |
| Acid | 1 lb. | 25 GP |
| Rope | 5 lb. | 1 GP |
"""

SPELLS_MD = """
### Cantrips (Level 0 Bard Spells)

| **Spell** | **School** | **Special** |
| :--- | :--- | :--- |
| Light | Evocation | - |

**Level 1 Paladin Spells**

| **Spell** | **School** | **Special** |
| :--- | :--- | :--- |
| Bless | Enchantment | C, M |
| Shield | Abjuration | - |

### Level 1 Wizard Spells

| **Spell** | **School** | **Special** |
| :--- | :--- | :--- |
| Bless | Enchantment | C, M |
| Shield | Abjuration | - |
"""


SPELL_DESCRIPTIONS_MD = """
## Spell Descriptions

### Light
*Evocation Cantrip (Bard)*

**Casting Time:** Action

**Range:** Touch

**Components:** V, M (a firefly)

**Duration:** 1 hour

You touch one object and make it shed bright light.

### Bless
*Level 1 Enchantment (Cleric, Paladin, Wizard)*

**Casting Time:** Action

**Range:** 30 feet

**Components:** V, S, M (holy water)

**Duration:** Concentration, up to 1 minute

Up to three creatures of your choice must make a Charisma saving throw.

### Fire Bolt
*Evocation Cantrip (Wizard)*

**Casting Time:** Action

**Range:** 120 feet

**Components:** V, S

**Duration:** Instantaneous

You hurl a mote of fire. Make a ranged spell attack against the target. On a
hit, the target takes 1d10 Fire damage.

### Guidance
*Divination Cantrip (Cleric, Druid)*

**Casting Time:** Action

**Range:** Touch **Component:** V, S

**Duration:** Concentration, up to 1 minute

You touch a willing creature and choose a skill.

### Arcane Sword
*Level 7 Evocation (Bard, Wizard)*

**Casting Time:** Action

**Range:** 90 feet

**Components:** V, S, M (a miniature sword worth

250+ GP)

**Duration:** Concentration, up to 1 minute

You create a spectral sword that hovers within range.

### Mislead
*Level 5 Illusion (Bard, Warlock, Wizard)*

**Casting Time:** Action

**Range:** Self

**Components:** S

**Duration:** Concentration, up to 1 hour

You become invisible. The illusion ends early if you make an attack roll.

### Suggestion
*Level 2 Enchantment (Bard, Sorcerer, Warlock, Wizard)*

**Casting Time:** Action

**Range:** 30 feet

**Components:** V, M (a drop of honey)

**Duration:** Concentration, up to 8 hours

You suggest a course of activity to one creature.

> # Summon Dragon

*Level 5 Conjuration (Wizard)*

**Casting Time:** Action

> **Range:** 60 feet

**Components:** V, S, M (an object with the image of a dragon)

**Duration:** Concentration, up to 1 hour

You call forth a Dragon spirit.

## Draconic Spirit

This stat block must not become part of the spell description.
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
        + SPELLS_MD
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
        "current_hp": 7,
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


def test_parse_spells_merges_classes_and_handles_bold_levels() -> None:
    rows = parse_spells(SPELLS_MD)
    by_key = {(row.name, row.level): row for row in rows}
    assert len(rows) == 3
    light = by_key[("Light", 0)]
    assert light.properties["classes"] == ["Bard"]
    bless = by_key[("Bless", 1)]
    assert bless.school == "Enchantment"
    assert bless.properties["classes"] == ["Paladin", "Wizard"]
    assert bless.properties["concentration"] is True
    assert bless.properties["material"] is True
    assert by_key[("Shield", 1)].properties["classes"] == ["Paladin", "Wizard"]


def test_parse_spells_accepts_plain_header() -> None:
    markdown = """
### Level 9 Cleric Spells

| Spell | School | Special |
| :--- | :--- | :--- |
| Mass Heal | Abjuration | - |
"""
    rows = parse_spells(markdown)
    assert len(rows) == 1
    assert rows[0].name == "Mass Heal"
    assert rows[0].level == 9
    assert rows[0].properties["classes"] == ["Cleric"]


def test_parse_spells_requires_expected_sections() -> None:
    assert len(parse_spells(SPELLS_MD, expected_sections=3)) == 3
    with pytest.raises(ValueError):
        parse_spells(SPELLS_MD, expected_sections=4)


def test_parse_spells_rejects_known_heading_without_table() -> None:
    with pytest.raises(ValueError):
        parse_spells("### Level 1 Bard Spells\n\nНет таблицы\n")


def test_parse_spells_rejects_unknown_special_token() -> None:
    markdown = """
### Level 1 Bard Spells

| **Spell** | **School** | **Special** |
| :--- | :--- | :--- |
| Bane | Enchantment | X |
"""
    with pytest.raises(ValueError):
        parse_spells(markdown)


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
    assert "1d10 Fire damage" in fire_bolt.properties["description"]

    bless = descriptions["Bless"]
    assert bless.level == 1
    assert bless.properties["concentration"] is True
    assert bless.properties["requires_attack_roll"] is False
    assert "*" not in bless.properties["description"]


def test_parse_spell_descriptions_handles_wrapping_and_blockquotes() -> None:
    descriptions = parse_spell_descriptions(SPELL_DESCRIPTIONS_MD)

    guidance = descriptions["Guidance"]
    assert guidance.properties["range"] == "Touch"
    assert guidance.properties["components"] == "V, S"

    arcane_sword = descriptions["Arcane Sword"]
    assert arcane_sword.properties["components"] == (
        "V, S, M (a miniature sword worth 250+ GP)"
    )
    assert arcane_sword.properties["description"] == (
        "You create a spectral sword that hovers within range."
    )

    mislead = descriptions["Mislead"]
    assert mislead.properties["requires_attack_roll"] is False
    assert mislead.properties["attack_type"] is None

    suggestion = descriptions["Suggestion"]
    assert suggestion.properties["range"] == "30 feet"
    assert "Summon Dragon" not in suggestion.properties["description"]
    summon = descriptions["Summon Dragon"]
    assert summon.properties["range"] == "60 feet"
    assert summon.properties["description"] == "You call forth a Dragon spirit."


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
            "catalog_item_id": str(dagger.id),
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
            "catalog_item_id": str(spell.id),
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
