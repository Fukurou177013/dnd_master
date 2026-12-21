from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.models import MonsterStatblock
from app.scripts.import_monsters import load_monsters
from app.scripts.parse_monsters import (
    MONSTERS_FILE,
    MonsterRow,
    load_monsters_file,
    parse_monster,
    parse_monsters,
    read_monsters,
    write_monsters,
)

PASSWORD = "correct horse battery staple"

STATBLOCK_MD = """# Monsters A-Z

### Goblin Warrior

_Small Fey (Goblinoid), Chaotic Neutral_

- **AC** 15
- **HP** 10 (3d6)
- **Speed** 30 ft.

|                  |   Str. |   Dex. |   Con. |   Int. |   Wis. |   Cha. |
|------------------|--------|--------|--------|--------|--------|--------|
| **Score**        |      8 |     14 |     10 |     10 |      8 |      8 |
| **Modifier**     |     -1 |     +2 |     +0 |     +0 |     -1 |     -1 |
| **Saving Throw** |     -1 |     +2 |     +0 |     +0 |     -1 |     -1 |

- **Gear** Scimitar, Shortbow
- **Senses** Darkvision 60 ft.; Passive Perception 9
- **Languages** Common, Goblin
- **CR** 1/4 (XP 50; PB +2)

#### Actions

_**Scimitar.**_ _Melee Attack Roll:_ +4, reach 5 ft. _Hit:_ 5 (1d6 + 2) Slashing damage, plus 2 (1d4) Slashing damage if the attack roll had Advantage.

_**Shortbow.**_ _Ranged Attack Roll:_ +4, range 80/320 ft. _Hit:_ 5 (1d6 + 2) Piercing damage.

### Mind Eater

_Large Aberration, Lawful Evil_

- **AC** 17
- **Initiative** +7
- **HP** 150 (20d10 + 40)
- **Speed** 10 ft., Swim 40 ft.

|                  |   Str. |   Dex. |   Con. |   Int. |   Wis. |   Cha. |
|------------------|--------|--------|--------|--------|--------|--------|
| **Score**        |     21 |      9 |     15 |     18 |     15 |     18 |
| **Modifier**     |     +5 |     -1 |     +2 |     +4 |     +2 |     +4 |
| **Saving Throw** |     +6 |     -1 |     +3 |     +8 |     +4 |     +4 |

- **Skills** History +12, Perception +10
- **Resistances** Bludgeoning, Piercing, Slashing
- **Immunities** Psychic; Charmed, Frightened
- **Senses** Darkvision 120 ft.; Passive Perception 20
- **Languages** Deep Speech; telepathy 120 ft.
- **CR** 10 (XP 5,900, or 7,200 in lair; PB +4)

#### Actions

_**Tentacle.**_ _Melee Attack Roll:_ +9, reach 15 ft. _Hit:_ 12 (2d6 + 5) Bludgeoning damage. If the target is a Large or smaller creature, it has the Grappled condition (escape DC 14).

_**Consume Memories.**_ _Intelligence Saving Throw:_ DC 16, one creature within 30 feet. _Failure:_ 10 (3d6) Psychic damage. _Success:_ Half damage.

### Multi Wyrm

_Large Dragon, Unaligned_

- **AC** 17
- **Initiative** +3
- **HP** 100 (10d10 + 45)
- **Speed** 40 ft., Fly 80 ft.

|                  |   Str. |   Dex. |   Con. |   Int. |   Wis. |   Cha. |
|------------------|--------|--------|--------|--------|--------|--------|
| **Score**        |     19 |     10 |     19 |     12 |     12 |     12 |
| **Modifier**     |     +4 |     +0 |     +4 |     +1 |     +1 |     +1 |
| **Saving Throw** |     +7 |     +0 |     +7 |     +1 |     +4 |     +4 |

- **Senses** Darkvision 60 ft.; Passive Perception 11
- **Languages** Common
- **CR** 5 (XP 1,800; PB +3)

#### Actions

_**Multiattack.**_ The wyrm makes three Rend attacks.

_**Rend.**_ _Melee Attack Roll:_ +7, reach 5 ft. _Hit:_ 9 (2d4 + 4) Slashing damage.

_**Breath Weapon (Recharge 5-6).**_ _Dexterity Saving Throw:_ DC 15, each creature in a 15-foot Cone. _Failure:_ 10 (3d6) Fire damage, and the target has the Prone condition. _Success:_ Half damage.

_**Frightful Presence (3/Day).**_ _Wisdom Saving Throw:_ DC 13, each creature in a 30-foot-radius Sphere. _Failure:_ The target has the Frightened condition until the end of its next turn, at which point it repeats the save.

_**Dominate (1/Day).**_ _Wisdom Saving Throw:_ DC 15, one creature. _Failure:_ The target has the Charmed condition and is under the caster's control.

### Twin Wyrm

_Large Dragon, Unaligned_

- **AC** 17
- **HP** 100 (10d10 + 45)
- **Speed** 40 ft., Fly 80 ft.

|                  |   Str. |   Dex. |   Con. |   Int. |   Wis. |   Cha. |
|------------------|--------|--------|--------|--------|--------|--------|
| **Score**        |     19 |     10 |     19 |     12 |     12 |     12 |
| **Modifier**     |     +4 |     +0 |     +4 |     +1 |     +1 |     +1 |
| **Saving Throw** |     +7 |     +0 |     +7 |     +1 |     +4 |     +4 |

- **Senses** Darkvision 60 ft.; Passive Perception 11
- **Languages** Common
- **CR** 5 (XP 1,800; PB +3)

#### Actions

_**Multiattack.**_ The wyrm makes two Rend attacks. It can replace one attack with a use of Spellcasting.

_**Rend.**_ _Melee Attack Roll:_ +7, reach 5 ft. _Hit:_ 9 (2d4 + 4) Slashing damage.
"""


def monster_row(
    key: str,
    *,
    properties: dict | None = None,
) -> MonsterRow:
    return MonsterRow(
        key=key,
        name=key,
        properties={
            "ac": 10,
            "initiative": 2,
            "attribution": "test",
            **(properties or {}),
        },
    )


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


def test_parse_monsters_extracts_statblocks() -> None:
    rows = parse_monsters(STATBLOCK_MD, validate_complete=False)
    by_key = {row.key: row for row in rows}
    assert set(by_key) == {
        "Goblin Warrior",
        "Mind Eater",
        "Multi Wyrm",
        "Twin Wyrm",
    }

    goblin = by_key["Goblin Warrior"]
    assert goblin.properties["size"] == "Small"
    assert goblin.properties["type"] == "Fey (Goblinoid)"
    assert goblin.properties["alignment"] == "Chaotic Neutral"
    assert goblin.properties["ac"] == 15
    assert goblin.properties["hp"] == {"average": 10, "dice": "3d6"}
    assert goblin.properties["initiative"] == 2
    assert goblin.properties["abilities"]["dexterity"] == 14
    assert goblin.properties["saving_throws"]["dexterity"] == 2
    assert goblin.properties["senses"]["passive_perception"] == 9
    assert goblin.properties["challenge"] == {
        "rating": "1/4",
        "xp": 50,
        "proficiency_bonus": 2,
    }
    assert "attribution" in goblin.properties

    mind_eater = by_key["Mind Eater"]
    assert mind_eater.properties["initiative"] == 7
    assert mind_eater.properties["speed"] == {"walk": 10, "swim": 40}
    assert mind_eater.properties["damage_resistances"] == [
        "Bludgeoning",
        "Piercing",
        "Slashing",
    ]
    assert mind_eater.properties["damage_immunities"] == ["Psychic"]
    assert mind_eater.properties["condition_immunities"] == [
        "Charmed",
        "Frightened",
    ]
    assert mind_eater.properties["challenge"] == {
        "rating": "10",
        "xp": 5900,
        "proficiency_bonus": 4,
    }

    tentacle = mind_eater.properties["actions"][0]
    assert tentacle["kind"] == "melee"
    assert tentacle["attack_bonus"] == 9
    assert tentacle["reach"] == 15
    assert tentacle["damage"] == [{"dice": "2d6+5", "type": "Bludgeoning"}]
    assert tentacle["condition_on_hit"] == "Grappled"

    consume = mind_eater.properties["actions"][1]
    assert consume["kind"] == "save"
    assert consume["ability"] == "Intelligence"
    assert consume["dc"] == 16
    assert consume["damage"] == [{"dice": "3d6", "type": "Psychic"}]
    assert consume["save_effect"] == "half"

    shortbow = goblin.properties["actions"][1]
    assert shortbow["kind"] == "ranged"
    assert shortbow["range"] == [80, 320]


def test_parse_monsters_requires_complete_count() -> None:
    with pytest.raises(ValueError):
        parse_monsters(STATBLOCK_MD)


def test_parse_monster_rejects_missing_bullet() -> None:
    markdown = """### Broken

_Small Beast, Unaligned_

- **HP** 10 (3d6)
- **Speed** 30 ft.
"""
    with pytest.raises(ValueError):
        parse_monster("Broken", markdown)


def test_committed_monsters_file_is_canonical() -> None:
    rows = load_monsters_file(MONSTERS_FILE)
    assert len(rows) == 330
    assert all(row.license == "CC BY 4.0" for row in rows)
    assert all(row.properties.get("attribution") for row in rows)
    assert all(isinstance(row.properties.get("ac"), int) for row in rows)
    by_key = {row.key: row for row in rows}
    goblin = by_key["Goblin Warrior"]
    assert "гоблин" in goblin.properties["aliases_ru"]
    aboleth = by_key["Aboleth"].properties
    assert aboleth["actions"][1]["attack_bonus"] == 9
    assert aboleth["actions"][2]["dc"] == 16

    animated = by_key["Animated Armor"].properties
    multiattack = next(
        action
        for action in animated["actions"]
        if action["name"] == "Multiattack"
    )
    assert multiattack["kind"] == "multiattack"
    assert multiattack["attacks"] == [{"name": "Slam", "count": 2}]

    black = by_key["Adult Black Dragon"].properties
    breath = next(
        action for action in black["actions"] if action["name"] == "Acid Breath"
    )
    assert breath["recharge"] == [5, 6]

    bronze = by_key["Adult Bronze Dragon"].properties
    repulsion = next(
        action
        for action in bronze["actions"]
        if action["name"] == "Repulsion Breath"
    )
    assert repulsion["conditions_on_fail"] == ["Prone"]

    archmage = by_key["Archmage"].properties
    misty = next(
        action
        for action in archmage["bonus_actions"]
        if action["name"] == "Misty Step"
    )
    assert misty["uses_per_day"] == 3


def test_write_and_read_monsters_roundtrip(tmp_path: Path) -> None:
    rows = parse_monsters(STATBLOCK_MD, validate_complete=False)
    path = write_monsters(rows, tmp_path / "monsters")
    restored = read_monsters(path)
    assert [row.key for row in restored] == [
        "Goblin Warrior",
        "Mind Eater",
        "Multi Wyrm",
        "Twin Wyrm",
    ]
    assert restored[0].chunk_key == rows[0].chunk_key
    with pytest.raises(ValueError):
        load_monsters_file(tmp_path / "missing")


def test_multiattack_recharge_and_save_conditions_parsing() -> None:
    rows = parse_monsters(STATBLOCK_MD, validate_complete=False)
    by_key = {row.key: row for row in rows}
    multi = by_key["Multi Wyrm"].properties["actions"]
    multiattack = multi[0]
    assert multiattack["kind"] == "multiattack"
    assert multiattack["attacks"] == [{"name": "Rend", "count": 3}]

    breath = next(a for a in multi if a["name"] == "Breath Weapon")
    assert breath["recharge"] == [5, 6]
    assert breath["kind"] == "save"
    assert breath["conditions_on_fail"] == ["Prone"]

    presence = next(a for a in multi if a["name"] == "Frightful Presence")
    assert presence["uses_per_day"] == 3
    assert "conditions_on_fail" not in presence

    dominate = next(a for a in multi if a["name"] == "Dominate")
    assert dominate["uses_per_day"] == 1
    assert "conditions_on_fail" not in dominate

    twin_actions = by_key["Twin Wyrm"].properties["actions"]
    twin_multiattack = twin_actions[0]
    assert "kind" not in twin_multiattack
    assert "attacks" not in twin_multiattack
    assert "Spellcasting" in twin_multiattack["text"]


async def _restore_canonical(db_session) -> None:
    await load_monsters(db_session, load_monsters_file(MONSTERS_FILE), prune=True)


async def test_load_monsters_is_idempotent(db_session) -> None:
    rows = [monster_row("Alpha"), monster_row("Beta")]
    assert await load_monsters(db_session, rows) == (2, 0, 0)
    assert await load_monsters(db_session, rows) == (0, 2, 0)
    alpha = await db_session.scalar(
        select(func.count()).select_from(MonsterStatblock).where(
            MonsterStatblock.key.in_(("Alpha", "Beta"))
        )
    )
    assert alpha == 2
    await _restore_canonical(db_session)


async def test_load_monsters_prunes_stale_rows(db_session) -> None:
    await load_monsters(
        db_session,
        [monster_row("Alpha"), monster_row("Beta")],
    )
    created, updated, deleted = await load_monsters(
        db_session,
        [monster_row("Alpha")],
        prune=True,
    )
    assert (created, updated) == (0, 1)
    assert deleted >= 1
    keys = set(
        (
            await db_session.scalars(
                select(MonsterStatblock.key).where(
                    MonsterStatblock.key.in_(("Alpha", "Beta"))
                )
            )
        ).all()
    )
    assert keys == {"Alpha"}
    await _restore_canonical(db_session)


async def test_load_monsters_refuses_prune_on_empty(db_session) -> None:
    with pytest.raises(ValueError):
        await load_monsters(db_session, [], prune=True)


async def test_monsters_endpoint_requires_authentication(
    client: AsyncClient,
) -> None:
    response = await client.get("/api/v1/rules/monsters")
    assert response.status_code == 401


async def test_monsters_endpoints_list_and_detail(
    client: AsyncClient,
    db_session,
) -> None:
    await register_and_login(client, "monsters@example.com")
    await load_monsters(db_session, load_monsters_file(MONSTERS_FILE))

    response = await client.get("/api/v1/rules/monsters", params={"limit": 5})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 5
    summary = items[0]
    assert summary["challenge"]["rating"]
    assert summary["ac"] >= 0
    assert "aliases_ru" in summary

    response = await client.get(
        "/api/v1/rules/monsters", params={"q": "goblin"}
    )
    names = [item["name"] for item in response.json()["items"]]
    assert "Goblin Warrior" in names
    assert "Goblin Minion" in names

    response = await client.get("/api/v1/rules/monsters", params={"q": "волк"})
    assert "Wolf" in [item["name"] for item in response.json()["items"]]

    response = await client.get("/api/v1/rules/monsters/goblin warrior")
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["key"] == "Goblin Warrior"
    assert "actions" in detail["properties"]
    assert "attribution" not in detail["properties"]

    response = await client.get("/api/v1/rules/monsters/missing-monster")
    assert response.status_code == 404
