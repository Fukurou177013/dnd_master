from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.config import settings
from app.models import Character, RuleOption
from app.rules.character_options import (
    _derive_max_hp,
    _species_hp_bonus_per_level,
)
from app.rules.feats import feat_mechanics_status
from app.rules.rules_catalog import RULES_FILE
from app.scripts.import_catalog import load_catalog
from app.scripts.import_rules import load_rules
from app.scripts.parse_catalog import CatalogRow
from app.scripts.parse_rules import (
    RuleRow,
    load_rules_file,
    parse_conditions,
    parse_rules,
    parse_species,
    read_rules,
    write_rules,
)

PASSWORD = "correct horse battery staple"


def weapon_row(name: str, damage: str) -> CatalogRow:
    return CatalogRow(
        category="weapon",
        name=name,
        properties={
            "damage": damage,
            "finesse": False,
            "ranged": False,
            "weapon_category": "Martial Melee",
            "mastery": None,
        },
    )


def character_payload(**overrides: object) -> dict:
    payload = {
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
        "notes": "Test character",
        "data": {"skill_proficiencies": ["Arcana", "History"]},
    }
    payload.update(overrides)
    return payload


def barbarian_payload(**overrides: object) -> dict:
    payload = {
        "name": "Conan",
        "level": 1,
        "species": "Dragonborn",
        "character_class": "Barbarian",
        "background": "Soldier",
        "ability_score_method": "manual",
        "background_ability_bonus": {"strength": 2, "dexterity": 1},
        "strength": 16,
        "dexterity": 14,
        "constitution": 14,
        "intelligence": 8,
        "wisdom": 10,
        "charisma": 8,
        "data": {"skill_proficiencies": ["Athletics", "Intimidation"]},
    }
    payload.update(overrides)
    return payload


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


def test_parse_rules_requires_anchors() -> None:
    with pytest.raises(ValueError):
        parse_rules("no rules here", validate_complete=False)


def test_parse_species_reads_traits() -> None:
    markdown = (
        "# Character Origins\n\n## Character Species\n\n"
        "### Species Descriptions\n\n"
        "#### Elf\n\n**Creature Type:** Humanoid\n\n**Size:** Medium\n\n"
        "**Speed:** 30 feet\n\n***Darkvision.*** You have Darkvision with a "
        "range of 60 feet.\n"
    )
    rows = parse_species(markdown)
    assert len(rows) == 1
    assert rows[0].key == "Elf"
    assert rows[0].properties["speed"] == 30
    assert rows[0].properties["darkvision"] == 60
    assert "attribution" in rows[0].properties


def test_parse_conditions_reads_glossary() -> None:
    markdown = (
        "# Rules Glossary\n\n### Blinded [Condition]\n\nYou can't see.\n\n"
        "### Charmed [Condition]\n\nYou are charmed.\n"
    )
    rows = parse_conditions(markdown)
    assert [row.key for row in rows] == ["Blinded", "Charmed"]
    assert "can't see" in rows[0].properties["description"]


def test_committed_rules_have_all_categories() -> None:
    rows = load_rules_file(RULES_FILE)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.category] = counts.get(row.category, 0) + 1
    assert counts == {
        "species": 9,
        "subspecies": 24,
        "background": 4,
        "class": 12,
        "subclass": 12,
        "feat": 17,
        "condition": 15,
        "equipment_pack": 16,
        "resource_table": 12,
        "spell_slot_table": 3,
    }
    assert all(row.properties["attribution"] for row in rows)
    assert all(row.license == "CC BY 4.0" for row in rows)


def test_read_rules_recomputes_chunk_key(tmp_path: Path) -> None:
    row = RuleRow(category="condition", key="Test", name="Test")
    data = {**row.to_dict(), "chunk_key": "0" * 64}
    path = tmp_path / "character_rules.jsonl"
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_rules(path)


def test_load_rules_file_missing_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        load_rules_file(tmp_path / "missing.jsonl")


async def test_load_rules_is_idempotent(db_session) -> None:
    rows = load_rules_file(RULES_FILE)
    created, updated, deleted = await load_rules(db_session, rows)
    assert created == 0
    assert updated == len(rows)
    assert deleted == 0


async def test_load_rules_prunes_stale_rows(db_session) -> None:
    rows = load_rules_file(RULES_FILE)
    custom = RuleRow(
        category="condition",
        key="__test_condition__",
        name="__test_condition__",
    )
    assert await load_rules(db_session, [custom]) == (1, 0, 0)

    _, _, deleted = await load_rules(db_session, rows, prune=True)
    assert deleted == 1
    remaining = await db_session.scalar(
        select(func.count())
        .select_from(RuleOption)
        .where(RuleOption.key == "__test_condition__")
    )
    assert remaining == 0


async def test_character_options_requires_authentication(
    client: AsyncClient,
) -> None:
    response = await client.get("/api/v1/rules/character-options")
    assert response.status_code == 401


async def test_character_options_exposes_rules_catalog(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "options@example.com")
    response = await client.get("/api/v1/rules/character-options")
    assert response.status_code == 200, response.text
    options = response.json()
    assert "Elf" in [item["name"] for item in options["species"]]
    assert "Wood Elf" in [item["key"] for item in options["subspecies"]]
    assert "Evoker" in [item["key"] for item in options["subclasses"]]
    assert "Alert" in [item["key"] for item in options["feats"]]
    assert "languages" not in options
    assert "Common" in options["language_rules"]["fixed"]
    assert options["language_rules"]["standard_choices"] == 2
    assert "Abyssal" not in options["language_rules"]["standard"]
    assert "Abyssal" in options["language_rules"]["rare"]
    backgrounds = {item["name"]: item for item in options["backgrounds"]}
    assert backgrounds["Sage"]["feat"] == "Magic Initiate (Wizard)"
    assert backgrounds["Sage"]["origin_feat"] == "Magic Initiate"
    species = {item["name"]: item for item in options["species"]}
    assert species["Human"]["bonus_origin_feat"] is True
    assert species["Elf"]["bonus_origin_feat"] is False
    classes = {item["name"]: item for item in options["classes"]}
    assert classes["Fighter"]["fighting_style_level"] == 1
    assert classes["Paladin"]["fighting_style_level"] == 2
    assert classes["Wizard"]["fighting_style_level"] is None
    assert classes["Fighter"]["asi_levels"] == [4, 6, 8, 12, 14, 16]
    assert classes["Rogue"]["asi_levels"] == [4, 8, 10, 12, 16]
    assert classes["Wizard"]["asi_levels"] == [4, 8, 12, 16]
    feats = {item["key"]: item for item in options["feats"]}
    assert feats["Ability Score Improvement"]["mechanics_status"] == "supported"
    assert feats["Ability Score Improvement"]["effects"] == {
        "ability_score_improvement": True
    }
    assert feats["Alert"]["mechanics_status"] == "partial"
    assert feats["Alert"]["effects"] == {"initiative_proficiency": True}
    assert feats["Alert"]["deferred_features"] == ["Initiative Swap"]
    assert feats["Archery"]["effects"] == {
        "ranged_weapon_attack_bonus": 2
    }
    assert feats["Great Weapon Fighting"]["effects"] == {
        "weapon_damage_die_minimum": 3
    }
    assert feats["Savage Attacker"]["effects"] == {
        "weapon_damage_reroll_once_per_turn": True
    }
    assert feats["Skilled"]["mechanics_status"] == "deferred"
    assert feats["Defense"]["mechanics_status"] == "deferred"
    assert classes["Rogue"]["extra_language_choices"] == [
        {"count": 1, "level": 1}
    ]
    assert classes["Druid"]["fixed_languages"] == [
        {"language": "Druidic", "level": 1}
    ]
    assert "Wizard" in options["starting_equipment"]["classes"]
    assert options["limits"]["max_message_length"] > 0
    conditions = {item["key"]: item for item in options["conditions"]}
    assert conditions["Grappled"]["name_ru"] == "Схвачен"
    assert conditions["Grappled"]["effects"]["speed_multiplier"] == 0
    assert conditions["Exhaustion"]["effects"]["d20_penalty_per_level"] == 2
    assert conditions["Unconscious"]["effects"]["breaks_concentration"] is True
    slot_tables = options["spell_slot_tables"]
    assert set(slot_tables) == {"full", "half", "warlock"}
    full_level_20 = next(
        row for row in slot_tables["full"]["rows"] if row[0] == "20"
    )
    assert full_level_20 == ["20", "4", "3", "3", "3", "3", "2", "2", "1", "1"]
    warlock_level_9 = next(
        row for row in slot_tables["warlock"]["rows"] if row[0] == "9"
    )
    assert warlock_level_9 == ["9", "2", "5"]


async def test_create_grants_starting_items_and_currency(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "grant@example.com")
    await load_catalog(
        db_session,
        [
            weapon_row("Greataxe", "1d12 Slashing"),
            weapon_row("Handaxe", "1d6 Slashing"),
        ],
    )

    response = await client.post(
        "/api/v1/characters", json=barbarian_payload()
    )
    assert response.status_code == 201, response.text
    character = response.json()
    inventory = [
        (item["name"], item["quantity"], item["source"])
        for item in character["inventory"]
    ]
    assert inventory == [("Greataxe", 1, "granted"), ("Handaxe", 4, "granted")]
    assert character["data"]["currency"] == {"gp": 29, "sp": 0, "cp": 0}
    attacks = {attack["name"]: attack for attack in character["derived_attacks"]}
    assert attacks["Greataxe"]["damage"] == "1d12 Slashing"


async def test_create_skips_items_missing_from_catalog(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "missing@example.com")
    await load_catalog(db_session, [weapon_row("Greataxe", "1d12 Slashing")])

    response = await client.post(
        "/api/v1/characters", json=barbarian_payload()
    )
    assert response.status_code == 201, response.text
    character = response.json()
    assert [item["name"] for item in character["inventory"]] == ["Greataxe"]
    assert character["data"]["currency"]["gp"] == 29


async def test_sheet_patch_keeps_granted_items_and_currency_is_server_owned(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "keep@example.com")
    await load_catalog(db_session, [weapon_row("Greataxe", "1d12 Slashing")])
    created = (
        await client.post("/api/v1/characters", json=barbarian_payload())
    ).json()
    character_id = created["id"]

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={"inventory": [{"name": "Верёвка", "quantity": 2}]},
    )
    assert response.status_code == 200, response.text
    inventory = response.json()["inventory"]
    assert [(item["name"], item["source"]) for item in inventory] == [
        ("Greataxe", "granted"),
        ("Верёвка", "manual"),
    ]

    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={"inventory": []},
    )
    assert response.status_code == 200, response.text
    inventory = response.json()["inventory"]
    assert [(item["name"], item["source"]) for item in inventory] == [
        ("Greataxe", "granted")
    ]

    response = await client.patch(
        f"/api/v1/characters/{character_id}",
        json={"data": {"currency": {"gp": 9999}}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["currency"] == {"gp": 29, "sp": 0, "cp": 0}


async def test_create_rejects_unknown_selections(client: AsyncClient) -> None:
    await register_and_login(client, "invalid-rules@example.com")

    unknown_subspecies = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"subspecies": "Nope"},
        }
    )
    response = await client.post(
        "/api/v1/characters", json=unknown_subspecies
    )
    assert response.status_code == 422

    wrong_parent = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"subspecies": "Black"},
        }
    )
    response = await client.post("/api/v1/characters", json=wrong_parent)
    assert response.status_code == 422
    assert "не относится" in response.json()["detail"]

    unknown_language = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"languages": ["Klingon"]},
        }
    )
    response = await client.post("/api/v1/characters", json=unknown_language)
    assert response.status_code == 422


async def test_create_validates_subclass_and_feat_requirements(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "levels@example.com")

    subclass_at_level_one = barbarian_payload(
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"subclass": "Path of the Berserker"},
        }
    )
    response = await client.post(
        "/api/v1/characters", json=subclass_at_level_one
    )
    assert response.status_code == 422
    assert "уровня" in response.json()["detail"]

    wrong_class_subclass = character_payload(
        level=3,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"subclass": "Path of the Berserker"},
        },
    )
    response = await client.post(
        "/api/v1/characters", json=wrong_class_subclass
    )
    assert response.status_code == 422
    assert "не относится" in response.json()["detail"]

    feat_too_high = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"feats": ["Grappler"]},
        }
    )
    response = await client.post("/api/v1/characters", json=feat_too_high)
    assert response.status_code == 422

    feat_prerequisite = barbarian_payload(
        level=4,
        strength=10,
        dexterity=8,
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"feats": ["Grappler"]},
        },
    )
    response = await client.post(
        "/api/v1/characters", json=feat_prerequisite
    )
    assert response.status_code == 422
    assert "требует" in response.json()["detail"]


async def test_create_stores_valid_selections(client: AsyncClient) -> None:
    await register_and_login(client, "selections@example.com")
    payload = character_payload(
        level=4,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {
                "subspecies": "Wood Elf",
                "subclass": "Evoker",
                "feats": ["Ability Score Improvement"],
                "asi_allocations": [
                    {"mode": "single", "ability": "intelligence"}
                ],
                "languages": ["Elvish"],
            },
        },
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    character = response.json()
    options = character["data"]["rule_options"]
    assert options["species"] == "Elf"
    assert options["subspecies"] == "Wood Elf"
    assert options["class"] == "Wizard"
    assert options["subclass"] == "Evoker"
    assert options["feats"] == ["Ability Score Improvement"]
    assert options["asi_allocations"] == [
        {"mode": "single", "ability": "intelligence"}
    ]
    assert character["data"]["feat_ability_bonuses"] == {
        "strength": 0,
        "dexterity": 0,
        "constitution": 0,
        "intelligence": 2,
        "wisdom": 0,
        "charisma": 0,
    }
    assert options["languages"] == ["Common", "Elvish"]
    assert (
        character["data"]["passive_effects"]["background_feature"]
        == "Magic Initiate (Wizard)"
    )
    assert character["data"]["passive_effects"]["feats"] == [
        "Magic Initiate",
        "Ability Score Improvement",
    ]
    assert character["data"]["passive_effects"]["feat_effects"] == {
        "ability_score_improvement": True
    }
    assert character["data"]["passive_effects"]["speed"] == 35
    assert character["speed"] == 35

async def test_patch_partial_data_preserves_rule_selections(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "partial@example.com")
    payload = character_payload(
        level=4,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {
                "subspecies": "Wood Elf",
                "subclass": "Evoker",
                "feats": ["Ability Score Improvement"],
                "asi_allocations": [
                    {"mode": "single", "ability": "intelligence"}
                ],
                "languages": ["Elvish"],
            },
        },
    )
    created = (await client.post("/api/v1/characters", json=payload)).json()
    character_id = created["id"]

    response = await client.patch(
        f"/api/v1/characters/{character_id}",
        json={"data": {"skill_proficiencies": ["Arcana", "History"]}},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["rule_options"]["subspecies"] == "Wood Elf"
    assert data["rule_options"]["subclass"] == "Evoker"
    assert data["rule_options"]["feats"] == ["Ability Score Improvement"]
    assert data["rule_options"]["asi_allocations"] == [
        {"mode": "single", "ability": "intelligence"}
    ]
    assert data["rule_options"]["languages"] == ["Common", "Elvish"]
    assert data["skill_proficiencies"] == ["Arcana", "History"]
    assert data["passive_effects"]["speed"] == 35

    response = await client.patch(
        f"/api/v1/characters/{character_id}",
        json={
            "data": {
                "rule_selections": {
                    "feats": ["Ability Score Improvement"]
                }
            }
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["rule_options"]["subspecies"] == "Wood Elf"
    assert data["rule_options"]["asi_allocations"] == [
        {"mode": "single", "ability": "intelligence"}
    ]
    assert data["rule_options"]["languages"] == ["Common", "Elvish"]
    assert data["skill_proficiencies"] == ["Arcana", "History"]


async def test_client_rule_options_are_ignored_not_fatal(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "owned@example.com")
    created = (
        await client.post("/api/v1/characters", json=character_payload())
    ).json()
    response = await client.patch(
        f"/api/v1/characters/{created['id']}",
        json={"data": {"rule_options": {"feats": 5}}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["rule_options"]["feats"] == []


async def test_repeatable_feat_can_be_selected_twice(client: AsyncClient) -> None:
    await register_and_login(client, "repeatable@example.com")
    payload = character_payload(
        level=8,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {
                "feats": [
                    "Ability Score Improvement",
                    "Ability Score Improvement",
                ],
                "asi_allocations": [
                    {"mode": "single", "ability": "strength"},
                    {"mode": "split", "abilities": ["dexterity", "constitution"]},
                ],
            },
        },
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["rule_options"]["feats"] == [
        "Ability Score Improvement",
        "Ability Score Improvement",
    ]
    assert response.json()["data"]["rule_options"]["asi_allocations"] == [
        {"mode": "single", "ability": "strength"},
        {"mode": "split", "abilities": ["dexterity", "constitution"]},
    ]


async def test_non_repeatable_feat_duplicate_rejected(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "dupe@example.com")
    payload = character_payload(
        level=4,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"feats": ["Alert", "Alert"]},
        },
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 422
    assert "дважды" in response.json()["detail"]


async def test_feature_prerequisites_are_enforced(client: AsyncClient) -> None:
    await register_and_login(client, "features@example.com")

    wizard = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"feats": ["Archery"]},
        }
    )
    response = await client.post("/api/v1/characters", json=wizard)
    assert response.status_code == 422
    assert "Fighting Style" in response.json()["detail"]

    fighter = {
        "name": "Fighter",
        "level": 1,
        "species": "Elf",
        "character_class": "Fighter",
        "background": "Soldier",
        "ability_score_method": "manual",
        "background_ability_bonus": {"strength": 2, "dexterity": 1},
        "strength": 16,
        "dexterity": 14,
        "constitution": 14,
        "intelligence": 8,
        "wisdom": 10,
        "charisma": 8,
        "data": {
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"feats": ["Archery"]},
        },
    }
    response = await client.post("/api/v1/characters", json=fighter)
    assert response.status_code == 201, response.text

    boon = barbarian_payload(
        level=19,
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"feats": ["Boon of Spell Recall"]},
        },
    )
    response = await client.post("/api/v1/characters", json=boon)
    assert response.status_code == 422
    assert "Spellcasting" in response.json()["detail"]

    caster = character_payload(
        level=19,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"feats": ["Boon of Spell Recall"]},
        },
    )
    response = await client.post("/api/v1/characters", json=caster)
    assert response.status_code == 422
    assert "не поддерживается" in response.json()["detail"]


async def test_origin_feats_follow_background_and_species(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "origin-feats@example.com")

    elf_alert = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"feats": ["Alert"]},
        }
    )
    response = await client.post("/api/v1/characters", json=elf_alert)
    assert response.status_code == 422
    assert "предыстория" in response.json()["detail"]

    human_alert = character_payload(
        species="Human",
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"feats": ["Alert"]},
        },
    )
    response = await client.post("/api/v1/characters", json=human_alert)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["rule_options"]["feats"] == ["Alert"]

    human_two_origin = character_payload(
        species="Human",
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"feats": ["Alert", "Skilled"]},
        },
    )
    response = await client.post("/api/v1/characters", json=human_two_origin)
    assert response.status_code == 422
    assert "происхождения" in response.json()["detail"]

    background_feat = character_payload(
        background="Soldier",
        background_ability_bonus={"strength": 2, "dexterity": 1},
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"feats": ["Savage Attacker"]},
        },
    )
    response = await client.post("/api/v1/characters", json=background_feat)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["rule_options"]["feats"] == [
        "Savage Attacker"
    ]


async def test_fighting_style_requires_class_feature_at_level(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "fighting-style@example.com")
    paladin_l1 = barbarian_payload(
        character_class="Paladin",
        level=1,
        background_ability_bonus={"strength": 2, "dexterity": 1},
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"feats": ["Archery"]},
        },
    )
    response = await client.post("/api/v1/characters", json=paladin_l1)
    assert response.status_code == 422
    assert "Fighting Style" in response.json()["detail"]

    paladin_l2 = barbarian_payload(
        character_class="Paladin",
        level=2,
        background_ability_bonus={"strength": 2, "dexterity": 1},
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"feats": ["Archery"]},
        },
    )
    response = await client.post("/api/v1/characters", json=paladin_l2)
    assert response.status_code == 201, response.text

    two_styles = barbarian_payload(
        character_class="Fighter",
        level=1,
        background_ability_bonus={"strength": 2, "dexterity": 1},
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {
                "feats": ["Archery", "Great Weapon Fighting"]
            },
        },
    )
    response = await client.post("/api/v1/characters", json=two_styles)
    assert response.status_code == 422
    assert "один боевой стиль" in response.json()["detail"]


async def test_language_choices_are_limited_by_srd(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "languages@example.com")

    accepted = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {
                "languages": ["Common", "Elvish", "Dwarvish"]
            },
        }
    )
    response = await client.post("/api/v1/characters", json=accepted)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["rule_options"]["languages"] == [
        "Common",
        "Elvish",
        "Dwarvish",
    ]

    too_many = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"languages": ["Elvish", "Dwarvish", "Orc"]},
        }
    )
    response = await client.post("/api/v1/characters", json=too_many)
    assert response.status_code == 422
    assert "не более 2" in response.json()["detail"]

    rare = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"languages": ["Abyssal"]},
        }
    )
    response = await client.post("/api/v1/characters", json=rare)
    assert response.status_code == 422
    assert "Редкие языки" in response.json()["detail"]

    druid = character_payload(
        character_class="Druid",
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"languages": ["Elvish", "Dwarvish"]},
        },
    )
    response = await client.post("/api/v1/characters", json=druid)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["rule_options"]["languages"] == [
        "Common",
        "Druidic",
        "Elvish",
        "Dwarvish",
    ]

    rogue_rare = character_payload(
        character_class="Rogue",
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"languages": ["Infernal", "Elvish"]},
        },
    )
    response = await client.post("/api/v1/characters", json=rogue_rare)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["rule_options"]["languages"] == [
        "Common",
        "Thieves' Cant",
        "Infernal",
        "Elvish",
    ]

    rogue_two_rare = character_payload(
        character_class="Rogue",
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"languages": ["Infernal", "Celestial"]},
        },
    )
    response = await client.post("/api/v1/characters", json=rogue_two_rare)
    assert response.status_code == 422
    assert "Редкие языки" in response.json()["detail"]


async def test_background_skills_are_granted_server_side(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "grant-skills@example.com")
    payload = character_payload(data={"skill_proficiencies": []})
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["skill_proficiencies"] == [
        "Arcana",
        "History",
    ]


async def test_tiefling_legacy_resistance_is_not_baseline(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "tiefling@example.com")
    plain = character_payload(
        species="Tiefling",
        data={"skill_proficiencies": ["Arcana", "History"]},
    )
    response = await client.post("/api/v1/characters", json=plain)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["passive_effects"]["resistances"] == []

    infernal = character_payload(
        species="Tiefling",
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {"subspecies": "Infernal"},
        },
    )
    response = await client.post("/api/v1/characters", json=infernal)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["passive_effects"]["resistances"] == ["Fire"]


async def test_starting_items_normalize_catalog_names(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "normalize@example.com")
    await load_catalog(
        db_session,
        [
            CatalogRow(category="gear", name="Book"),
            CatalogRow(category="gear", name="Parchment"),
            CatalogRow(category="gear", name="Robe"),
            CatalogRow(category="gear", name="Holy Symbol"),
            CatalogRow(category="gear", name="Calligrapher's Supplies"),
        ],
    )
    payload = character_payload(
        background="Acolyte",
        background_ability_bonus={"intelligence": 2, "wisdom": 1},
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    granted = {
        item["name"]
        for item in response.json()["inventory"]
        if item["source"] == "granted"
    }
    assert {"Book", "Parchment", "Robe", "Holy Symbol"} <= granted

    await load_catalog(
        db_session,
        [CatalogRow(category="gear", name="Clothes, Traveler's")],
    )
    response = await client.post(
        "/api/v1/characters", json=barbarian_payload()
    )
    assert response.status_code == 201, response.text
    granted = {
        item["name"]
        for item in response.json()["inventory"]
        if item["source"] == "granted"
    }
    assert "Clothes, Traveler's" in granted


async def test_duplicate_starting_items_are_aggregated(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "aggregate@example.com")
    await load_catalog(db_session, [weapon_row("Dagger", "1d4 Piercing")])
    payload = {
        "name": "Rogue",
        "level": 1,
        "species": "Elf",
        "character_class": "Rogue",
        "background": "Criminal",
        "ability_score_method": "manual",
        "background_ability_bonus": {"dexterity": 2, "constitution": 1},
        "strength": 8,
        "dexterity": 16,
        "constitution": 14,
        "intelligence": 12,
        "wisdom": 10,
        "charisma": 10,
        "data": {"skill_proficiencies": ["Deception", "Stealth"]},
    }
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    daggers = [
        item
        for item in response.json()["inventory"]
        if item["name"] == "Dagger"
    ]
    assert len(daggers) == 1
    assert daggers[0]["quantity"] == 4


async def test_legacy_zero_bonus_requires_bonus_on_background_change(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "legacy-bonus@example.com")
    me = (await client.get("/api/v1/auth/me")).json()
    character = Character(
        user_id=uuid.UUID(me["id"]),
        name="Legacy",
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

    response = await client.patch(
        f"/api/v1/characters/{character.id}",
        json={"background": "Soldier"},
    )
    assert response.status_code == 422
    assert "бонус" in response.json()["detail"]


async def test_oversized_character_data_rejected(client: AsyncClient) -> None:
    await register_and_login(client, "big-data@example.com")
    payload = character_payload(
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "junk": "x" * 30000,
        }
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 422


async def test_oversized_request_body_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        content=b"x" * 300000,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413


async def test_auth_rate_limit_applies(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await register_and_login(client, "auth-limit@example.com")
    monkeypatch.setattr(settings, "auth_rate_limit_per_minute", 1)
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "auth-limit@example.com", "password": PASSWORD},
    )
    assert response.status_code == 429


def test_incomplete_rules_file_is_rejected(tmp_path: Path) -> None:
    rows = [
        RuleRow(
            category="condition",
            key=f"Test {index}",
            name=f"Test {index}",
            properties={"attribution": "SRD"},
            license="CC BY 4.0",
        )
        for index in range(2)
    ]
    path = tmp_path / "character_rules.jsonl"
    path.write_text(
        "".join(
            json.dumps(row.to_dict(), ensure_ascii=False, sort_keys=True) + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_rules_file(path)


def test_rules_jsonl_output_is_deterministic(tmp_path: Path) -> None:
    markdown = (
        "# Character Origins\n\n## Character Species\n\n"
        "### Species Descriptions\n\n"
        "#### Elf\n\n**Creature Type:** Humanoid\n\n**Size:** Medium\n\n"
        "**Speed:** 30 feet\n\n***Darkvision.*** You have Darkvision with a "
        "range of 60 feet.\n"
    )
    rows = parse_species(markdown)
    first = write_rules(rows, tmp_path).read_bytes()
    second = write_rules(rows, tmp_path).read_bytes()
    assert first == second
    assert b"\r" not in first


async def test_feat_selection_is_capped(client: AsyncClient) -> None:
    await register_and_login(client, "feat-cap@example.com")
    payload = character_payload(
        level=20,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {
                "feats": ["Ability Score Improvement"] * 21,
            },
        },
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 422
    assert "20" in response.json()["detail"]


async def test_deeply_nested_data_rejected(client: AsyncClient) -> None:
    await register_and_login(client, "deep-data@example.com")
    nested: dict = {}
    node = nested
    for _ in range(10):
        child: dict = {}
        node["nested"] = child
        node = child
    payload = character_payload(
        data={"skill_proficiencies": ["Arcana", "History"], **nested}
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 422


def test_committed_feat_metadata_and_jsonl_is_lf() -> None:
    rows = load_rules_file(RULES_FILE)
    feats = {row.key: row for row in rows if row.category == "feat"}
    assert len(feats) == 17
    assert feats["Ability Score Improvement"].properties["effects"] == {
        "ability_score_improvement": True
    }
    assert feats["Alert"].properties["effects"] == {
        "initiative_proficiency": True
    }
    assert feats["Alert"].properties["deferred_features"] == [
        "Initiative Swap"
    ]
    assert feats["Archery"].properties["effects"] == {
        "ranged_weapon_attack_bonus": 2
    }
    assert feats["Great Weapon Fighting"].properties["effects"] == {
        "weapon_damage_die_minimum": 3
    }
    assert feats["Savage Attacker"].properties["effects"] == {
        "weapon_damage_reroll_once_per_turn": True
    }
    assert feats["Skilled"].properties["effects"] == {}
    assert feat_mechanics_status(feats["Alert"].properties) == "partial"
    assert (
        feat_mechanics_status(feats["Ability Score Improvement"].properties)
        == "supported"
    )
    assert feat_mechanics_status(feats["Defense"].properties) == "deferred"
    raw = RULES_FILE.read_bytes()
    assert b"\r" not in raw
    assert raw.endswith(b"\n")


async def test_asi_single_updates_derived_values(client: AsyncClient) -> None:
    await register_and_login(client, "asi-single@example.com")
    payload = character_payload(
        level=4,
        constitution=14,
        intelligence=18,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {
                "feats": ["Ability Score Improvement"],
                "asi_allocations": [
                    {"mode": "single", "ability": "intelligence"}
                ],
            },
        },
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    character = response.json()
    data = character["data"]
    assert character["intelligence"] == 18
    assert data["feat_ability_bonuses"]["intelligence"] == 2
    assert data["ability_modifiers"]["intelligence"] == 4
    assert data["saving_throws"]["intelligence"] == 6
    assert data["skill_modifiers"]["Arcana"] == 6
    assert data["passive_perception"] == 10
    assert character["max_hp"] == 26
    assert character["armor_class"] == 12
    assert data["initiative"] == 2
    assert data["passive_effects"]["feats"] == [
        "Magic Initiate",
        "Ability Score Improvement",
    ]
    assert data["passive_effects"]["feat_effects"] == {
        "ability_score_improvement": True
    }


async def test_asi_split_validates_standard_array_after_bonuses(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "asi-split@example.com")
    payload = character_payload(
        level=4,
        ability_score_method="standard_array",
        strength=10,
        dexterity=14,
        constitution=17,
        intelligence=16,
        wisdom=12,
        charisma=8,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {
                "feats": ["Ability Score Improvement"],
                "asi_allocations": [
                    {
                        "mode": "split",
                        "abilities": ["dexterity", "constitution"],
                    }
                ],
            },
        },
    )
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["feat_ability_bonuses"]["dexterity"] == 1
    assert data["feat_ability_bonuses"]["constitution"] == 1
    assert data["ability_modifiers"]["constitution"] == 3


async def test_asi_invalid_allocations_are_rejected(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "asi-invalid@example.com")
    base_data = {"skill_proficiencies": ["Arcana", "History"]}

    def with_selections(selections: dict, **overrides: object) -> dict:
        return character_payload(
            level=overrides.pop("level", 4),
            data={**base_data, "rule_selections": selections},
            **overrides,
        )

    cases = [
        (
            with_selections({"feats": ["Ability Score Improvement"]}),
            "распределений",
        ),
        (
            with_selections(
                {
                    "feats": ["Ability Score Improvement"],
                    "asi_allocations": [
                        {"mode": "single", "ability": "strength"},
                        {"mode": "single", "ability": "dexterity"},
                    ],
                }
            ),
            "распределений",
        ),
        (
            with_selections(
                {
                    "feats": [
                        "Ability Score Improvement",
                        "Ability Score Improvement",
                    ],
                    "asi_allocations": [
                        {"mode": "single", "ability": "strength"},
                        {"mode": "single", "ability": "dexterity"},
                    ],
                }
            ),
            "Ability Score Improvement",
        ),
        (
            with_selections(
                {
                    "feats": ["Ability Score Improvement"],
                    "asi_allocations": [
                        {
                            "mode": "split",
                            "abilities": ["dexterity", "dexterity"],
                        }
                    ],
                }
            ),
            "две разные",
        ),
        (
            with_selections(
                {
                    "feats": ["Ability Score Improvement"],
                    "asi_allocations": [
                        {"mode": "single", "ability": "luck"}
                    ],
                }
            ),
            "Неизвестная характеристика",
        ),
        (
            with_selections(
                {
                    "feats": ["Ability Score Improvement"],
                    "asi_allocations": [
                        {
                            "mode": "single",
                            "ability": "strength",
                            "extra": True,
                        }
                    ],
                }
            ),
            "только mode",
        ),
        (
            with_selections(
                {
                    "feats": ["Ability Score Improvement"],
                    "asi_allocations": [
                        {"mode": "double", "ability": "strength"}
                    ],
                }
            ),
            "Недопустимый режим",
        ),
        (
            with_selections(
                {
                    "feats": ["Ability Score Improvement"],
                    "asi_allocations": [
                        {"mode": "single", "ability": "intelligence"}
                    ],
                },
                intelligence=21,
            ),
            "от 3 до 20",
        ),
        (
            with_selections({}, strength=20),
            "до бонусов",
        ),
    ]
    for payload, expected in cases:
        response = await client.post("/api/v1/characters", json=payload)
        assert response.status_code == 422, response.text
        assert expected in response.json()["detail"]


async def test_asi_patch_preserves_and_rejects_stale_allocations(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "asi-patch@example.com")
    payload = character_payload(
        level=4,
        data={
            "skill_proficiencies": ["Arcana", "History"],
            "rule_selections": {
                "feats": ["Ability Score Improvement"],
                "asi_allocations": [
                    {"mode": "single", "ability": "intelligence"}
                ],
            },
        },
    )
    created = await client.post("/api/v1/characters", json=payload)
    assert created.status_code == 201, created.text
    character_id = created.json()["id"]
    url = f"/api/v1/characters/{character_id}"

    response = await client.patch(url, json={"notes": "Changed"})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["rule_options"]["asi_allocations"] == [
        {"mode": "single", "ability": "intelligence"}
    ]

    response = await client.patch(
        url,
        json={
            "data": {
                "rule_selections": {"asi_allocations": []}
            }
        },
    )
    assert response.status_code == 422

    response = await client.patch(
        url,
        json={
            "level": 8,
            "data": {
                "rule_selections": {
                    "feats": [
                        "Ability Score Improvement",
                        "Ability Score Improvement",
                    ]
                }
            },
        },
    )
    assert response.status_code == 422

    response = await client.patch(
        url,
        json={
            "level": 8,
            "data": {
                "rule_selections": {
                    "feats": [
                        "Ability Score Improvement",
                        "Ability Score Improvement",
                    ],
                    "asi_allocations": [
                        {"mode": "single", "ability": "intelligence"},
                        {"mode": "single", "ability": "dexterity"},
                    ],
                }
            },
        },
    )
    assert response.status_code == 200, response.text

    character = await db_session.get(Character, uuid.UUID(character_id))
    assert character is not None
    data = dict(character.data)
    rule_options = dict(data["rule_options"])
    rule_options.pop("asi_allocations")
    data["rule_options"] = rule_options
    character.data = data
    await db_session.commit()

    response = await client.patch(url, json={"notes": "Legacy"})
    assert response.status_code == 422


async def test_background_fixed_feats_apply_without_manual_duplication(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "fixed-feats@example.com")
    rogue_payload = {
        "name": "Rogue",
        "level": 1,
        "species": "Elf",
        "character_class": "Rogue",
        "background": "Criminal",
        "ability_score_method": "manual",
        "background_ability_bonus": {"dexterity": 2, "constitution": 1},
        "strength": 8,
        "dexterity": 16,
        "constitution": 14,
        "intelligence": 12,
        "wisdom": 10,
        "charisma": 10,
        "data": {"skill_proficiencies": ["Deception", "Stealth"]},
    }
    response = await client.post("/api/v1/characters", json=rogue_payload)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["passive_effects"]["feats"] == ["Alert"]
    assert data["passive_effects"]["feat_effects"] == {
        "initiative_proficiency": True
    }
    assert data["initiative"] == 5

    duplicated = {
        **rogue_payload,
        "data": {
            "skill_proficiencies": ["Deception", "Stealth"],
            "rule_selections": {"feats": ["Alert"]},
        },
    }
    response = await client.post("/api/v1/characters", json=duplicated)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["rule_options"]["feats"] == ["Alert"]
    assert data["passive_effects"]["feats"] == ["Alert"]
    assert data["passive_effects"]["feat_effects"] == {
        "initiative_proficiency": True
    }
    assert data["initiative"] == 5

    soldier = barbarian_payload(
        data={
            "skill_proficiencies": ["Athletics", "Intimidation"],
            "rule_selections": {"feats": ["Savage Attacker"]},
        }
    )
    response = await client.post("/api/v1/characters", json=soldier)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["passive_effects"]["feats"] == ["Savage Attacker"]
    assert data["passive_effects"]["feat_effects"] == {
        "weapon_damage_reroll_once_per_turn": True
    }

    sage = character_payload()
    response = await client.post("/api/v1/characters", json=sage)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["passive_effects"]["feats"] == [
        "Magic Initiate"
    ]
    acolyte = character_payload(
        background="Acolyte",
        background_ability_bonus={"intelligence": 2, "wisdom": 1},
    )
    response = await client.post("/api/v1/characters", json=acolyte)
    assert response.status_code == 201, response.text
    assert response.json()["data"]["passive_effects"]["feats"] == [
        "Magic Initiate"
    ]


@pytest.mark.parametrize(
    ("feat", "overrides"),
    [
        ("Skilled", {"species": "Human"}),
        (
            "Defense",
            {
                "character_class": "Fighter",
                "background": "Soldier",
                "background_ability_bonus": {
                    "strength": 2,
                    "dexterity": 1,
                },
                "strength": 16,
                "dexterity": 14,
                "constitution": 14,
                "intelligence": 8,
                "wisdom": 10,
                "charisma": 8,
                "data": {
                    "skill_proficiencies": ["Athletics", "Intimidation"]
                },
            },
        ),
        (
            "Grappler",
            {
                "level": 4,
                "character_class": "Barbarian",
                "background": "Soldier",
                "background_ability_bonus": {
                    "strength": 2,
                    "dexterity": 1,
                },
                "strength": 14,
                "dexterity": 14,
                "constitution": 14,
                "intelligence": 8,
                "wisdom": 10,
                "charisma": 8,
                "data": {
                    "skill_proficiencies": ["Athletics", "Intimidation"]
                },
            },
        ),
        ("Magic Initiate", {"species": "Human"}),
        (
            "Two-Weapon Fighting",
            {
                "character_class": "Fighter",
                "background": "Soldier",
                "background_ability_bonus": {
                    "strength": 2,
                    "dexterity": 1,
                },
                "strength": 16,
                "dexterity": 14,
                "constitution": 14,
                "intelligence": 8,
                "wisdom": 10,
                "charisma": 8,
                "data": {
                    "skill_proficiencies": ["Athletics", "Intimidation"]
                },
            },
        ),
        ("Boon of Spell Recall", {"level": 19}),
    ],
)
async def test_deferred_manual_feats_are_rejected(
    client: AsyncClient,
    feat: str,
    overrides: dict,
) -> None:
    email = f"deferred-{feat.lower().replace(' ', '-')}@example.com"
    await register_and_login(client, email)
    base_data = dict(
        overrides.get(
            "data",
            {"skill_proficiencies": ["Arcana", "History"]},
        )
    )
    base_data["rule_selections"] = {"feats": [feat]}
    payload = character_payload(**{**overrides, "data": base_data})
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 422, response.text
    assert "не поддерживается" in response.json()["detail"]


async def test_client_feat_bonus_keys_are_recomputed(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "client-feats@example.com")
    created = (
        await client.post("/api/v1/characters", json=character_payload())
    ).json()
    response = await client.patch(
        f"/api/v1/characters/{created['id']}",
        json={
            "data": {
                "feat_ability_bonuses": {"intelligence": 2},
                "asi_allocations": [
                    {"mode": "single", "ability": "intelligence"}
                ],
            }
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["feat_ability_bonuses"] == {
        "strength": 0,
        "dexterity": 0,
        "constitution": 0,
        "intelligence": 0,
        "wisdom": 0,
        "charisma": 0,
    }
    assert data["rule_options"]["asi_allocations"] == []


async def test_asi_keeps_bardic_inspiration_spending(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "bard-asi@example.com")
    payload = {
        "name": "Bard",
        "level": 4,
        "species": "Elf",
        "character_class": "Bard",
        "background": "Sage",
        "ability_score_method": "manual",
        "background_ability_bonus": {"constitution": 2, "intelligence": 1},
        "strength": 8,
        "dexterity": 14,
        "constitution": 14,
        "intelligence": 12,
        "wisdom": 10,
        "charisma": 16,
        "data": {"skill_proficiencies": ["Arcana", "History"]},
    }
    response = await client.post("/api/v1/characters", json=payload)
    assert response.status_code == 201, response.text
    character_id = response.json()["id"]
    character = await db_session.get(Character, uuid.UUID(character_id))
    assert character is not None
    data = dict(character.data)
    resources = dict(data["class_resources"])
    resources["bardic_inspiration"] = {
        **resources["bardic_inspiration"],
        "remaining": 1,
    }
    data["class_resources"] = resources
    character.data = data
    await db_session.commit()

    response = await client.patch(
        f"/api/v1/characters/{character_id}",
        json={
            "charisma": 18,
            "data": {
                "rule_selections": {
                    "feats": ["Ability Score Improvement"],
                    "asi_allocations": [
                        {"mode": "single", "ability": "charisma"}
                    ],
                }
            },
        },
    )
    assert response.status_code == 200, response.text
    inspiration = response.json()["data"]["class_resources"][
        "bardic_inspiration"
    ]
    assert inspiration == {"total": 4, "remaining": 2, "die": "d6"}


@pytest.mark.parametrize(
    ("level", "hit_die", "constitution_modifier"),
    [
        (1, 10, 2),
        (3, 10, 2),
        (20, 10, 2),
        (1, 6, -5),
        (5, 8, 0),
        (4, 12, 3),
        (7, 6, -3),
    ],
)
def test_derive_max_hp_dwarven_toughness_bonus_per_level(
    level: int,
    hit_die: int,
    constitution_modifier: int,
) -> None:
    level_one = max(1, hit_die + constitution_modifier)
    per_level = max(1, hit_die // 2 + 1 + constitution_modifier)
    base = level_one + per_level * (level - 1)
    assert _derive_max_hp(level, hit_die, constitution_modifier) == base
    assert (
        _derive_max_hp(
            level,
            hit_die,
            constitution_modifier,
            bonus_per_level=2,
        )
        == base + 2 * level
    )


def test_species_hp_bonus_requires_dwarven_toughness_trait() -> None:
    assert _species_hp_bonus_per_level({"traits": ["Dwarven Toughness"]}) == 2
    assert (
        _species_hp_bonus_per_level(
            {"traits": ["Darkvision", "Dwarven Toughness"]}
        )
        == 2
    )
    for properties in (
        {},
        {"traits": None},
        {"traits": "Dwarven Toughness"},
        {"traits": ["Darkvision", "Stonecunning"]},
        {"traits": []},
    ):
        assert _species_hp_bonus_per_level(properties) == 0


async def test_dwarven_toughness_adds_two_hp_per_level(
    client: AsyncClient,
) -> None:
    await register_and_login(client, "dwarf-hp@example.com")
    dwarf_one = await client.post(
        "/api/v1/characters",
        json=character_payload(species="Dwarf", level=1, max_hp=999),
    )
    assert dwarf_one.status_code == 201, dwarf_one.text
    one = dwarf_one.json()
    assert one["max_hp"] == 9
    assert one["current_hp"] == 9
    assert "species_hp_bonus" not in one["data"]
    assert "dwarven_toughness" not in one["data"]

    dwarf_three = await client.post(
        "/api/v1/characters",
        json=character_payload(species="Dwarf", level=3, name="Thorin"),
    )
    assert dwarf_three.status_code == 201, dwarf_three.text
    three = dwarf_three.json()
    assert three["max_hp"] == 23
    assert three["current_hp"] == 23

    elf = await client.post(
        "/api/v1/characters",
        json=character_payload(species="Elf", level=3, name="Legolas"),
    )
    assert elf.status_code == 201, elf.text
    assert elf.json()["max_hp"] == 17


async def test_dwarven_toughness_recalculates_and_keeps_current_hp_policy(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "dwarf-patch@example.com")
    created = await client.post(
        "/api/v1/characters",
        json=character_payload(species="Elf", level=1),
    )
    assert created.status_code == 201, created.text
    character_id = created.json()["id"]
    url = f"/api/v1/characters/{character_id}"
    assert created.json()["max_hp"] == 7

    async def set_current_hp(value: int) -> None:
        row = await db_session.get(Character, uuid.UUID(character_id))
        assert row is not None
        row.current_hp = value
        await db_session.commit()

    await set_current_hp(4)

    response = await client.patch(url, json={"species": "Dwarf"})
    assert response.status_code == 200, response.text
    assert response.json()["max_hp"] == 9
    assert response.json()["current_hp"] == 4

    response = await client.patch(url, json={"level": 3})
    assert response.status_code == 200, response.text
    assert response.json()["max_hp"] == 23
    assert response.json()["current_hp"] == 4

    response = await client.patch(url, json={"notes": "same"})
    assert response.status_code == 200, response.text
    assert response.json()["max_hp"] == 23
    assert response.json()["current_hp"] == 4

    response = await client.patch(url, json={"constitution": 16})
    assert response.status_code == 200, response.text
    assert response.json()["max_hp"] == 29
    assert response.json()["current_hp"] == 4

    await set_current_hp(29)
    response = await client.patch(url, json={"species": "Elf"})
    assert response.status_code == 200, response.text
    assert response.json()["max_hp"] == 23
    assert response.json()["current_hp"] == 23

    detail = await client.get(url)
    assert detail.status_code == 200, detail.text
    assert detail.json()["max_hp"] == 23
    listing = await client.get("/api/v1/characters")
    assert listing.status_code == 200, listing.text
    assert listing.json()[0]["max_hp"] == 23
