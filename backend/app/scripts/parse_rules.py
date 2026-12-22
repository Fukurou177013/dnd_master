from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.rules.character_options import (
    ABILITIES,
    SKILL_ABILITIES,
    SPELL_SLOT_PROGRESSIONS,
)
from app.rules.rules_catalog import CATEGORY_ORDER, RULE_CATEGORIES, RULES_DIR
from app.scripts._markdown import (
    HEADING_RE,
)
from app.scripts._markdown import (
    dump_rows as _dump_rows,
)
from app.scripts._markdown import (
    find_table as _find_table,
)
from app.scripts._markdown import (
    section as _section,
)
from app.scripts._markdown import (
    split_row as _split_row,
)
from app.scripts._markdown import (
    strip_emphasis as _strip_emphasis,
)
from app.scripts._markdown import (
    table_rows as _table_rows,
)
from app.scripts.parse_catalog import CATALOG_LICENSE, SRD_ATTRIBUTION

DEFAULT_CORPUS = (
    Path(__file__).resolve().parents[2] / "data" / "srd" / "srd-5.2.1.md"
)
DEFAULT_OUTPUT = RULES_DIR
RULES_FILENAME = "character_rules.jsonl"

EXPECTED_COUNTS = {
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

ABILITY_SET = set(ABILITIES)

CONDITION_NAME_RU = {
    "Blinded": "Ослеплён",
    "Charmed": "Очарован",
    "Deafened": "Оглох",
    "Exhaustion": "Истощение",
    "Frightened": "Испуган",
    "Grappled": "Схвачен",
    "Incapacitated": "Недееспособен",
    "Invisible": "Невидим",
    "Paralyzed": "Парализован",
    "Petrified": "Окаменел",
    "Poisoned": "Отравлен",
    "Prone": "Сбит с ног",
    "Restrained": "Обездвижен",
    "Stunned": "Ошеломлён",
    "Unconscious": "Без сознания",
}

CONDITION_EFFECTS = {
    "Blinded": {
        "auto_fail": ["sight_checks"],
        "disadvantage_on": ["attack_roll"],
        "attacks_against_advantage": True,
    },
    "Charmed": {"attack_source_restriction": "charmer"},
    "Deafened": {"auto_fail": ["hearing_checks"]},
    "Exhaustion": {
        "d20_penalty_per_level": 2,
        "speed_penalty_per_level": 5,
        "death_at_level": 6,
    },
    "Frightened": {
        "disadvantage_on": ["ability_checks", "attack_roll"],
    },
    "Grappled": {"speed_multiplier": 0},
    "Incapacitated": {
        "incapacitated": True,
        "no_actions": True,
        "breaks_concentration": True,
    },
    "Invisible": {
        "advantage_on": ["attack_roll"],
        "attacks_against_disadvantage": True,
    },
    "Paralyzed": {
        "incapacitated": True,
        "no_actions": True,
        "breaks_concentration": True,
        "auto_fail": ["str_saves", "dex_saves"],
        "attacks_against_advantage": True,
        "crit_melee_within_5ft": True,
    },
    "Petrified": {
        "incapacitated": True,
        "no_actions": True,
        "breaks_concentration": True,
        "auto_fail": ["str_saves", "dex_saves"],
        "attacks_against_advantage": True,
        "speed_multiplier": 0,
    },
    "Poisoned": {
        "disadvantage_on": ["ability_checks", "attack_roll"],
    },
    "Prone": {
        "disadvantage_on": ["attack_roll"],
        "attacks_against_melee_advantage": True,
        "attacks_against_ranged_disadvantage": True,
    },
    "Restrained": {
        "speed_multiplier": 0,
        "disadvantage_on": ["attack_roll", "saves_dex"],
        "attacks_against_advantage": True,
    },
    "Stunned": {
        "incapacitated": True,
        "no_actions": True,
        "breaks_concentration": True,
        "auto_fail": ["str_saves", "dex_saves"],
        "attacks_against_advantage": True,
    },
    "Unconscious": {
        "incapacitated": True,
        "no_actions": True,
        "unconscious": True,
        "breaks_concentration": True,
        "auto_fail": ["str_saves", "dex_saves"],
        "attacks_against_advantage": True,
        "crit_melee_within_5ft": True,
    },
}

FEAT_METADATA: dict[str, dict[str, Any]] = {
    "Ability Score Improvement": {
        "effects": {"ability_score_improvement": True},
        "deferred_features": [],
    },
    "Alert": {
        "effects": {"initiative_proficiency": True},
        "deferred_features": ["Initiative Swap"],
    },
    "Archery": {
        "effects": {"ranged_weapon_attack_bonus": 2},
        "deferred_features": [],
    },
    "Boon of Combat Prowess": {"effects": {}, "deferred_features": []},
    "Boon of Dimensional Travel": {"effects": {}, "deferred_features": []},
    "Boon of Fate": {"effects": {}, "deferred_features": []},
    "Boon of Irresistible Offense": {"effects": {}, "deferred_features": []},
    "Boon of Spell Recall": {"effects": {}, "deferred_features": []},
    "Boon of the Night Spirit": {"effects": {}, "deferred_features": []},
    "Boon of Truesight": {"effects": {}, "deferred_features": []},
    "Defense": {"effects": {}, "deferred_features": []},
    "Grappler": {"effects": {}, "deferred_features": []},
    "Great Weapon Fighting": {
        "effects": {"weapon_damage_die_minimum": 3},
        "deferred_features": [],
    },
    "Magic Initiate": {"effects": {}, "deferred_features": []},
    "Savage Attacker": {
        "effects": {"weapon_damage_reroll_once_per_turn": True},
        "deferred_features": [],
    },
    "Skilled": {"effects": {}, "deferred_features": []},
    "Two-Weapon Fighting": {"effects": {}, "deferred_features": []},
}

SKILL_GLITCH_FIXES = {
    "Na ture": "Nature",
    "Persua sion": "Persuasion",
    "Athlet ics": "Athletics",
    "Ath letics": "Athletics",
    "Investi gation": "Investigation",
    "In sight": "Insight",
}

EQUIPMENT_GLITCH_FIXES = {
    "En tertainer's Pack": "Entertainer's Pack",
    "Leather Ar mor": "Leather Armor",
    "ar mor": "armor",
    "Fo cus": "Focus",
    "Jav elins": "Javelins",
    "Ar rows": "Arrows",
    "Ar cane": "Arcane",
}


def _repair_glitches(value: str) -> str:
    for broken, fixed in SKILL_GLITCH_FIXES.items():
        value = value.replace(broken, fixed)
    for broken, fixed in EQUIPMENT_GLITCH_FIXES.items():
        value = value.replace(broken, fixed)
    return value


@dataclass(frozen=True)
class RuleRow:
    category: str
    key: str
    name: str
    properties: dict[str, Any] = field(default_factory=dict)
    name_ru: str | None = None
    license: str = CATALOG_LICENSE

    @property
    def chunk_key(self) -> str:
        return hashlib.sha256(
            f"{self.category}|{self.key}".encode()
        ).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "key": self.key,
            "name": self.name,
            "name_ru": self.name_ru,
            "properties": self.properties,
            "chunk_key": self.chunk_key,
            "license": self.license,
        }


def _blocks(text: str, level: int) -> list[tuple[str, str]]:
    lines = text.splitlines()
    result: list[tuple[str, str]] = []
    title: str | None = None
    start = 0
    for index, line in enumerate(lines):
        match = HEADING_RE.match(line)
        if match and len(match.group(1)) == level:
            if title is not None:
                result.append((title, "\n".join(lines[start:index])))
            title = match.group(2).strip()
            start = index + 1
        elif match and len(match.group(1)) < level and title is not None:
            result.append((title, "\n".join(lines[start:index])))
            title = None
    if title is not None:
        result.append((title, "\n".join(lines[start:])))
    return result


def _row(
    category: str,
    key: str,
    *,
    name: str | None = None,
    name_ru: str | None = None,
    properties: dict[str, Any],
    license: str,
) -> RuleRow:
    return RuleRow(
        category=category,
        key=key,
        name=name or key,
        name_ru=name_ru,
        properties={**properties, "attribution": SRD_ATTRIBUTION},
        license=license,
    )


def _ability_list(value: str) -> list[str]:
    names = [
        part.strip()
        for part in re.split(r",|\band\b", value)
        if part.strip()
    ]
    abilities = [name.casefold() for name in names]
    if any(ability not in ABILITY_SET for ability in abilities):
        raise ValueError(f"Неизвестная характеристика в правиле: {value}")
    return abilities


def _parse_skill_choices(value: str) -> tuple[int, list[str]]:
    any_match = re.search(r"Choose any (\d+) skills?\)?", value)
    if any_match:
        return int(any_match.group(1)), list(SKILL_ABILITIES)
    match = re.search(r"Choose (\d+):\s*(.+)", value)
    if match is None:
        raise ValueError(f"Не удалось разобрать навыки класса: {value}")
    count = int(match.group(1))
    rest = match.group(2).split("(see")[0]
    names = [
        part.strip().rstrip(".")
        for part in re.split(r",|\bor\b", rest)
        if part.strip()
    ]
    unknown = [name for name in names if name not in SKILL_ABILITIES]
    if unknown:
        raise ValueError(f"Неизвестные навыки класса: {unknown}")
    return count, names


def _currency_from_text(text: str) -> dict[str, int]:
    currency = {"gp": 0, "sp": 0, "cp": 0}
    match = re.search(r"(\d+)\s*GP", text)
    if match:
        currency["gp"] = int(match.group(1))
    match = re.search(r"(\d+)\s*SP", text)
    if match:
        currency["sp"] = int(match.group(1))
    match = re.search(r"(\d+)\s*CP", text)
    if match:
        currency["cp"] = int(match.group(1))
    return currency


def _parse_equipment_items(text: str) -> list[dict[str, Any]]:
    cleaned = re.sub(r",?\s*(?:and\s+)?\d+\s*GP\s*$", "", text.strip())
    cleaned = re.sub(r",?\s*and\s*$", "", cleaned.strip())
    items: list[dict[str, Any]] = []
    for chunk in cleaned.split(","):
        name = chunk.strip()
        if not name:
            continue
        quantity = 1
        match = re.match(r"^(\d+)\s+(.+)$", name)
        if match:
            quantity = int(match.group(1))
            name = match.group(2).strip()
        items.append({"name": name, "quantity": quantity})
    return items


def _parse_starting_equipment(value: str) -> dict[str, Any]:
    match = re.search(r"\(A\)\s*(.+?)(?:;\s*(?:or\s*)?\(B\)|$)", value)
    if match is None:
        raise ValueError(f"Не удалось разобрать стартовое снаряжение: {value}")
    option_a = match.group(1).strip()
    return {
        "items": _parse_equipment_items(option_a),
        "currency": _currency_from_text(option_a),
    }


def _clean_proficiency_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"\(see[^)]*\)", "", value, flags=re.IGNORECASE)
    cleaned = re.sub(r"[*_]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or None


def parse_species(markdown: str, *, license: str = CATALOG_LICENSE) -> list[RuleRow]:
    text = _section(markdown, "### Species Descriptions")
    result: list[RuleRow] = []
    for name, block in _blocks(text, 4):
        speed_match = re.search(r"\*\*Speed:\*\*\s*(\d+) feet", block)
        if speed_match is None:
            raise ValueError(f"У вида {name} не найдена скорость")
        darkvision_match = re.search(
            r"Darkvision with a range of (\d+) feet", block
        )
        size_match = re.search(r"\*\*Size:\*\*\s*(.+)", block)
        type_match = re.search(r"\*\*Creature Type:\*\*\s*(.+)", block)
        non_table = "\n".join(
            line for line in block.splitlines() if not line.lstrip().startswith("|")
        )
        resistances = sorted(
            {
                match.group(1).strip()
                for match in re.finditer(
                    r"Resistance to ([A-Z][a-z]+) damage", non_table
                )
            }
        )
        traits = re.findall(r"(?:_\*\*|\*\*\*)(.+?)\.\*+(?:_\*)?", block)
        result.append(
            _row(
                "species",
                name,
                properties={
                    "speed": int(speed_match.group(1)),
                    "darkvision": (
                        int(darkvision_match.group(1))
                        if darkvision_match is not None
                        else 0
                    ),
                    "size": size_match.group(1).strip() if size_match else None,
                    "creature_type": (
                        type_match.group(1).strip() if type_match else None
                    ),
                    "resistances": resistances,
                    "traits": traits,
                },
                license=license,
            )
        )
    if not result:
        raise ValueError("Раздел видов SRD не дал ни одной записи")
    return result


def _text_effects(text: str) -> dict[str, Any]:
    effects: dict[str, Any] = {}
    darkvision = re.search(
        r"Darkvision increases to (\d+) feet|range of your Darkvision increases to (\d+) feet",
        text,
    )
    if darkvision is not None:
        effects["darkvision"] = int(darkvision.group(1) or darkvision.group(2))
    speed = re.search(r"Speed increases to (\d+) feet", text)
    if speed is not None:
        effects["speed"] = int(speed.group(1))
    resistances = sorted(
        {
            match.group(1).strip()
            for match in re.finditer(
                r"Resistance to ([A-Z][a-z]+) damage", text
            )
        }
    )
    if resistances:
        effects["resistances"] = resistances
    return effects


def _subspecies_row(
    parent: str,
    name: str,
    *,
    effects: dict[str, Any],
    description: str,
    license: str,
) -> RuleRow:
    return _row(
        "subspecies",
        name,
        properties={
            "parent_key": parent,
            "level_requirement": 1,
            "effects": effects,
            "description": description.strip(),
        },
        license=license,
    )


def parse_subspecies(
    markdown: str, *, license: str = CATALOG_LICENSE
) -> list[RuleRow]:
    text = _section(markdown, "### Species Descriptions")
    blocks = dict(_blocks(text, 4))
    result: list[RuleRow] = []

    dragonborn = blocks.get("Dragonborn", "")
    lines = dragonborn.splitlines()
    table_index = _find_table(
        lines,
        lambda cells: len(cells) > 1
        and _strip_emphasis(cells[0]) == "Dragon"
        and _strip_emphasis(cells[1]) == "Damage Type",
    )
    for cells in _table_rows(lines, table_index):
        if len(cells) < 2:
            raise ValueError(f"Неожиданная строка драконьих родов: {cells}")
        name = _strip_emphasis(cells[0])
        damage = cells[1].strip()
        if not name or not damage:
            continue
        result.append(
            _subspecies_row(
                "Dragonborn",
                name,
                effects={"resistances": [damage]},
                description=f"Draconic ancestor: {name} ({damage}).",
                license=license,
            )
        )

    elf = blocks.get("Elf", "")
    lines = elf.splitlines()
    table_index = _find_table(
        lines,
        lambda cells: cells and _strip_emphasis(cells[0]) == "Lineage",
    )
    for cells in _table_rows(lines, table_index):
        if len(cells) < 2:
            raise ValueError(f"Неожиданная строка эльфийских линий: {cells}")
        name = _strip_emphasis(cells[0])
        if not name:
            continue
        result.append(
            _subspecies_row(
                "Elf",
                name,
                effects=_text_effects(cells[1]),
                description=cells[1],
                license=license,
            )
        )

    gnome = blocks.get("Gnome", "")
    for match in re.finditer(r"^\*\*([A-Za-z ]+?)\.\*\*\s*(.+)$", gnome, re.MULTILINE):
        result.append(
            _subspecies_row(
                "Gnome",
                match.group(1).strip(),
                effects={},
                description=match.group(2),
                license=license,
            )
        )

    goliath = blocks.get("Goliath", "")
    for match in re.finditer(
        r"^\*\*(.+?) \(([A-Za-z]+ Giant)\)\.\*\*\s*(.+)$", goliath, re.MULTILINE
    ):
        result.append(
            _subspecies_row(
                "Goliath",
                match.group(2).strip(),
                effects={},
                description=f"{match.group(1)}: {match.group(3)}",
                license=license,
            )
        )

    tiefling = blocks.get("Tiefling", "")
    lines = tiefling.splitlines()
    table_index = _find_table(
        lines,
        lambda cells: cells and _strip_emphasis(cells[0]) == "Legacy",
    )
    for cells in _table_rows(lines, table_index):
        if len(cells) < 2:
            raise ValueError(f"Неожиданная строка бесовских наследий: {cells}")
        name = _strip_emphasis(cells[0])
        if not name:
            continue
        result.append(
            _subspecies_row(
                "Tiefling",
                name,
                effects=_text_effects(cells[1]),
                description=cells[1],
                license=license,
            )
        )

    if not result:
        raise ValueError("Раздел подвидов SRD не дал ни одной записи")
    return result


def parse_backgrounds(
    markdown: str, *, license: str = CATALOG_LICENSE
) -> list[RuleRow]:
    text = _section(markdown, "### Background Descriptions")
    result: list[RuleRow] = []
    for name, block in _blocks(text, 4):
        scores = re.search(r"\*\*Ability Scores:\*\*\s*(.+)", block)
        feat = re.search(r"\*\*Feat:\*\*\s*(.+)", block)
        skills = re.search(r"\*\*Skill Proficiencies:\*\*\s*(.+)", block)
        tool = re.search(r"\*\*Tool Proficiency:\*\*\s*(.+)", block)
        equipment = re.search(r"\*\*Equipment:\*\*\s*(.+)", block)
        if not scores or not skills or not equipment:
            raise ValueError(f"Предыстория {name} неполная в SRD")
        skill_names = [
            part.strip()
            for part in re.split(r"\band\b", skills.group(1))
            if part.strip()
        ]
        unknown = [skill for skill in skill_names if skill not in SKILL_ABILITIES]
        if unknown:
            raise ValueError(
                f"Неизвестные навыки предыстории {name}: {unknown}"
            )
        starting = _parse_starting_equipment(equipment.group(1))
        result.append(
            _row(
                "background",
                name,
                properties={
                    "ability_scores": _ability_list(scores.group(1)),
                    "skills": skill_names,
                    "feat": (
                        feat.group(1).split("(see")[0].strip()
                        if feat is not None
                        else None
                    ),
                    "tool_proficiency": _clean_proficiency_text(
                        tool.group(1) if tool is not None else None
                    ),
                    "starting_equipment": starting["items"],
                    "starting_currency": starting["currency"],
                },
                license=license,
            )
        )
    if not result:
        raise ValueError("Раздел предысторий SRD не дал ни одной записи")
    return result


def _parse_class_traits(block: str) -> dict[str, str]:
    head = block.split("### Becoming", 1)[0]
    traits: dict[str, str] = {}
    for line in head.splitlines():
        cells = _split_row(line)
        if len(cells) < 2:
            continue
        key = _strip_emphasis(cells[0])
        if not key or re.fullmatch(r":?-{3,}:?", cells[0].replace(" ", "")):
            continue
        traits[key] = _repair_glitches(cells[1].strip())
    return traits


def _parse_feature_table(block: str, class_name: str) -> dict[str, Any] | None:
    lines = block.splitlines()
    heading = f"### {class_name} Class Features"
    heading_index = None
    for index, line in enumerate(lines):
        if line.strip() == heading:
            heading_index = index
            break
    if heading_index is None:
        return None
    header_index = None
    for offset in range(heading_index + 1, len(lines)):
        cells = _split_row(lines[offset])
        if cells:
            header_index = offset
            break
    if header_index is None:
        return None
    columns = [_strip_emphasis(cell) for cell in _split_row(lines[header_index])]
    rows: list[list[str]] = []
    for cells in _table_rows(lines, header_index):
        rows.append([_strip_emphasis(cell) for cell in cells])
    return {"columns": columns, "rows": rows}


def parse_classes(
    markdown: str, *, license: str = CATALOG_LICENSE
) -> list[RuleRow]:
    text = _section(markdown, "# Classes")
    result: list[RuleRow] = []
    for name, block in _blocks(text, 2):
        traits = _parse_class_traits(block)
        hit_die = re.search(r"D(\d+)", traits.get("Hit Point Die", ""))
        if hit_die is None:
            raise ValueError(f"Класс {name}: не найден кубик хитов")
        saving = _ability_list(traits.get("Saving Throw Proficiencies", ""))
        skill_count, skill_choices = _parse_skill_choices(
            traits.get("Skill Proficiencies", "")
        )
        starting = _parse_starting_equipment(traits.get("Starting Equipment", ""))
        primary = [
            value.strip().casefold()
            for value in re.split(
                r",|\band\b|\bor\b", traits.get("Primary Ability", "")
            )
            if value.strip()
        ]
        unknown_primary = [
            ability for ability in primary if ability not in ABILITY_SET
        ]
        if unknown_primary:
            raise ValueError(
                f"Класс {name}: неизвестные характеристики {unknown_primary}"
            )
        result.append(
            _row(
                "class",
                name,
                properties={
                    "hit_die": int(hit_die.group(1)),
                    "saving_throws": saving,
                    "skill_choices": skill_choices,
                    "skill_count": skill_count,
                    "primary_ability": primary,
                    "weapon_proficiencies": traits.get("Weapon Proficiencies"),
                    "armor_training": traits.get("Armor Training"),
                    "tool_proficiencies": _clean_proficiency_text(
                        traits.get("Tool Proficiencies")
                    ),
                    "starting_equipment": starting["items"],
                    "starting_currency": starting["currency"],
                },
                license=license,
            )
        )
    if not result:
        raise ValueError("Раздел классов SRD не дал ни одной записи")
    return result


def parse_subclasses(
    markdown: str, *, license: str = CATALOG_LICENSE
) -> list[RuleRow]:
    text = _section(markdown, "# Classes")
    result: list[RuleRow] = []
    for class_name, block in _blocks(text, 2):
        for title, sub_block in _blocks(block, 3):
            prefix = f"{class_name} Subclass:"
            if not title.startswith(prefix):
                continue
            name = title[len(prefix) :].strip()
            levels = [
                int(value)
                for value in re.findall(r"#### Level (\d+):", sub_block)
            ]
            traits = [
                value.strip()
                for value in re.findall(r"#### Level \d+: (.+)", sub_block)
            ]
            result.append(
                _row(
                    "subclass",
                    name,
                    properties={
                        "parent_key": class_name,
                        "level_requirement": min(levels) if levels else 3,
                        "traits": traits,
                    },
                    license=license,
                )
            )
    if not result:
        raise ValueError("Раздел подклассов SRD не дал ни одной записи")
    return result


def parse_feats(markdown: str, *, license: str = CATALOG_LICENSE) -> list[RuleRow]:
    text = _section(markdown, "# Feats")
    result: list[RuleRow] = []
    for category_title, category_block in _blocks(text, 3):
        category = category_title.removesuffix(" Feats").strip()
        for name, block in _blocks(category_block, 4):
            if name not in FEAT_METADATA:
                raise ValueError(
                    f"Черта {name} не описана в FEAT_METADATA"
                )
            meta = re.search(r"^_([^_]+)_\s*$", block, re.MULTILINE)
            meta_text = meta.group(1).strip() if meta is not None else ""
            prerequisite = re.search(r"Prerequisite:\s*([^)]+)", meta_text)
            level = re.search(r"Level (\d+)\+", meta_text)
            benefit = re.sub(r"^_[^_]+_\s*$", "", block, count=1, flags=re.MULTILINE)
            benefit = re.sub(r"[*_]", "", benefit)
            metadata = FEAT_METADATA[name]
            result.append(
                _row(
                    "feat",
                    name,
                    properties={
                        "feat_category": category,
                        "prerequisites": (
                            prerequisite.group(1).strip()
                            if prerequisite is not None
                            else None
                        ),
                        "level_requirement": (
                            int(level.group(1)) if level is not None else 1
                        ),
                        "repeatable": re.search(
                            r"_\*\*Repeatable\.\*\*_", block
                        )
                        is not None,
                        "benefit": _repair_glitches(benefit.strip())[:4000],
                        "effects": dict(metadata["effects"]),
                        "deferred_features": list(
                            metadata["deferred_features"]
                        ),
                    },
                    license=license,
                )
            )
    if not result:
        raise ValueError("Раздел черт SRD не дал ни одной записи")
    return result


def parse_conditions(
    markdown: str, *, license: str = CATALOG_LICENSE
) -> list[RuleRow]:
    text = _section(markdown, "# Rules Glossary")
    lines = text.splitlines()
    result: list[RuleRow] = []
    index = 0
    condition_re = re.compile(r"^### (.+) \\?\[Condition\\?\]\s*$")
    while index < len(lines):
        match = condition_re.match(lines[index])
        if match is None:
            index += 1
            continue
        name = match.group(1).strip()
        end = index + 1
        while end < len(lines) and not HEADING_RE.match(lines[end]):
            end += 1
        description = "\n".join(lines[index + 1 : end]).strip()
        if name not in CONDITION_EFFECTS:
            raise ValueError(f"Неизвестное состояние SRD: {name}")
        result.append(
            _row(
                "condition",
                name,
                name_ru=CONDITION_NAME_RU[name],
                properties={
                    "description": description,
                    "effects": CONDITION_EFFECTS[name],
                },
                license=license,
            )
        )
        index = end
    if not result:
        raise ValueError("Раздел состояний SRD не дал ни одной записи")
    return result


def parse_equipment_packs(
    classes: list[RuleRow],
    backgrounds: list[RuleRow],
    *,
    license: str = CATALOG_LICENSE,
) -> list[RuleRow]:
    result: list[RuleRow] = []
    for parent, source in ((row, "class") for row in classes):
        result.append(
            _row(
                "equipment_pack",
                f"{parent.key} Equipment",
                properties={
                    "parent_key": parent.key,
                    "source": source,
                    "items": parent.properties["starting_equipment"],
                    "currency": parent.properties["starting_currency"],
                },
                license=license,
            )
        )
    for parent, source in ((row, "background") for row in backgrounds):
        result.append(
            _row(
                "equipment_pack",
                f"{parent.key} Equipment",
                properties={
                    "parent_key": parent.key,
                    "source": source,
                    "items": parent.properties["starting_equipment"],
                    "currency": parent.properties["starting_currency"],
                },
                license=license,
            )
        )
    return result


def parse_resource_tables(
    markdown: str, *, license: str = CATALOG_LICENSE
) -> list[RuleRow]:
    text = _section(markdown, "# Classes")
    result: list[RuleRow] = []
    for class_name, block in _blocks(text, 2):
        table = _parse_feature_table(block, class_name)
        if table is None:
            raise ValueError(f"Класс {class_name}: не найдена таблица умений")
        result.append(
            _row(
                "resource_table",
                f"{class_name} Features",
                properties={
                    "parent_key": class_name,
                    **table,
                },
                license=license,
            )
        )
    return result


SPELL_SLOT_TABLE_CLASSES: dict[str, tuple[str, ...]] = {
    progression: tuple(
        class_name
        for class_name, table in SPELL_SLOT_PROGRESSIONS.items()
        if table == progression
    )
    for progression in ("full", "half", "warlock")
}


def _slot_columns(header: list[str]) -> dict[int, int]:
    first = next(
        (
            index
            for index, cell in enumerate(header)
            if cell.startswith("Spell Slots")
        ),
        None,
    )
    if first is None:
        raise ValueError("Не найдены колонки ячеек заклинаний")
    slots = {1: first}
    level = 1
    for cell in header[first + 1 :]:
        match = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", cell)
        if match is None:
            break
        level = int(match.group(1))
        slots[level] = first + level - 1
    return slots


def parse_spell_slot_tables(
    markdown: str, *, license: str = CATALOG_LICENSE
) -> list[RuleRow]:
    text = _section(markdown, "# Classes")
    class_blocks = dict(_blocks(text, 2))
    result: list[RuleRow] = []
    for progression, classes in SPELL_SLOT_TABLE_CLASSES.items():
        reference: list[list[str]] | None = None
        columns: list[str] | None = None
        for class_name in classes:
            table = _parse_feature_table(class_blocks[class_name], class_name)
            if table is None:
                raise ValueError(
                    f"Класс {class_name}: не найдена таблица умений"
                )
            if progression == "warlock":
                header = table["columns"]
                slots_index = header.index("Spell Slots")
                slot_level_index = header.index("Slot Level")
                rows = [
                    [
                        row[0].strip(),
                        "0" if row[slots_index].strip() == "-"
                        else row[slots_index].strip(),
                        row[slot_level_index].strip(),
                    ]
                    for row in table["rows"]
                ]
                warlock_columns = ["level", "slots", "slot_level"]
            else:
                slots = _slot_columns(table["columns"])
                rows = []
                for row in table["rows"]:
                    cells = [row[0].strip()]
                    for spell_level in sorted(slots):
                        index = slots[spell_level]
                        value = row[index].strip() if index < len(row) else "-"
                        cells.append("0" if value == "-" else value)
                    rows.append(cells)
                warlock_columns = [
                    "level",
                    *(f"slots_{level}" for level in sorted(slots)),
                ]
            if reference is None:
                reference = rows
                columns = warlock_columns
            elif reference != rows:
                raise ValueError(
                    f"Класс {class_name}: таблица ячеек отличается от "
                    f"{classes[0]}"
                )
        if reference is None or columns is None:
            raise ValueError("Не найдены классы заклинателей")
        result.append(
            _row(
                "spell_slot_table",
                progression,
                properties={"columns": columns, "rows": reference},
                license=license,
            )
        )
    if not result:
        raise ValueError("Таблицы ячеек заклинаний SRD не дали ни одной записи")
    return result


def parse_rules(
    markdown: str,
    *,
    license: str = CATALOG_LICENSE,
    validate_complete: bool = True,
) -> list[RuleRow]:
    species = parse_species(markdown, license=license)
    subspecies = parse_subspecies(markdown, license=license)
    backgrounds = parse_backgrounds(markdown, license=license)
    classes = parse_classes(markdown, license=license)
    subclasses = parse_subclasses(markdown, license=license)
    feats = parse_feats(markdown, license=license)
    conditions = parse_conditions(markdown, license=license)
    packs = parse_equipment_packs(classes, backgrounds, license=license)
    resource_tables = parse_resource_tables(markdown, license=license)
    slot_tables = parse_spell_slot_tables(markdown, license=license)
    rows = [
        *species,
        *subspecies,
        *backgrounds,
        *classes,
        *subclasses,
        *feats,
        *conditions,
        *packs,
        *resource_tables,
        *slot_tables,
    ]
    keys = [row.chunk_key for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("В каталоге правил обнаружены повторяющиеся chunk_key")
    if validate_complete:
        for category, expected in EXPECTED_COUNTS.items():
            count = sum(1 for row in rows if row.category == category)
            if count != expected:
                raise ValueError(
                    f"Каталог правил неполный или изменился: {category} = "
                    f"{count}, ожидалось {expected}"
                )
    return sorted(
        rows,
        key=lambda row: (
            CATEGORY_ORDER[row.category],
            row.key.casefold(),
        ),
    )


def write_rules(rows: Iterable[RuleRow], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / RULES_FILENAME
    path.write_text(_dump_rows(rows), encoding="utf-8", newline="\n")
    return path


def read_rules(path: Path) -> list[RuleRow]:
    rows: list[RuleRow] = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Некорректный JSON в {path.name}, строка {line_number}"
            ) from exc
        category = str(data.get("category", "")).strip()
        if category not in RULE_CATEGORIES:
            raise ValueError(
                f"Неизвестная категория правил в {path.name}, "
                f"строка {line_number}"
            )
        properties = data.get("properties") or {}
        if not isinstance(properties, dict):
            raise TypeError(
                f"properties должен быть объектом в {path.name}, "
                f"строка {line_number}"
            )
        key = str(data.get("key", "")).strip()
        if not key:
            raise ValueError(f"Пустой ключ в {path.name}, строка {line_number}")
        row = RuleRow(
            category=category,
            key=key,
            name=str(data.get("name", key)).strip() or key,
            name_ru=data.get("name_ru"),
            properties=dict(properties),
            license=str(data.get("license", CATALOG_LICENSE)),
        )
        stored_key = data.get("chunk_key")
        if stored_key is not None and stored_key != row.chunk_key:
            raise ValueError(
                f"chunk_key не совпадает с данными в {path.name}, "
                f"строка {line_number}"
            )
        rows.append(row)
    return rows


def validate_rules_rows(rows: Iterable[RuleRow]) -> None:
    items = list(rows)
    counts: dict[str, int] = {}
    for row in items:
        counts[row.category] = counts.get(row.category, 0) + 1
    for category, expected in EXPECTED_COUNTS.items():
        count = counts.get(category, 0)
        if count != expected:
            raise ValueError(
                f"Каталог правил неполный или изменился: {category} = "
                f"{count}, ожидалось {expected}"
            )
    for row in items:
        if row.license != CATALOG_LICENSE:
            raise ValueError(
                f"Неверная лицензия правила {row.category}/{row.key}"
            )
        if not row.properties.get("attribution"):
            raise ValueError(
                f"Нет атрибуции у правила {row.category}/{row.key}"
            )


def load_rules_file(path: Path) -> list[RuleRow]:
    if path.is_dir():
        path = path / RULES_FILENAME
    if not path.exists():
        raise ValueError(f"Не найден файл правил: {path}")
    rows = read_rules(path)
    validate_rules_rows(rows)
    return rows


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Разбирает SRD 5.2.1 в детерминированный JSONL правил."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_CORPUS,
        help="Путь к srd-5.2.1.md",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Каталог для character_rules.jsonl",
    )
    parser.add_argument(
        "--license",
        default=CATALOG_LICENSE,
        help="Лицензия каталога правил",
    )
    return parser


def _main() -> None:
    args = _build_parser().parse_args()
    if not args.source.exists():
        raise SystemExit(f"Файл не найден: {args.source}")
    rows = parse_rules(
        args.source.read_text(encoding="utf-8"),
        license=args.license,
    )
    path = write_rules(rows, args.out)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.category] = counts.get(row.category, 0) + 1
    print(f"Записей правил: {len(rows)} ({counts})")
    print(f"Файл: {path}")


if __name__ == "__main__":
    _main()
