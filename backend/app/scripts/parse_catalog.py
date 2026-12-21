from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.rules.catalog import CATALOG_CATEGORIES, CATEGORY_ORDER
from app.scripts._markdown import (
    dump_rows as _dump_rows,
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

CATALOG_LICENSE = "CC BY 4.0"
SRD_ATTRIBUTION = (
    "This work includes material from the System Reference Document 5.2.1 "
    '("SRD 5.2.1") by Wizards of the Coast LLC, available at '
    "https://www.dndbeyond.com/srd. The SRD 5.2.1 is licensed under the "
    "Creative Commons Attribution 4.0 International License, available at "
    "https://creativecommons.org/licenses/by/4.0/legalcode."
)

DEFAULT_CORPUS = (
    Path(__file__).resolve().parents[2] / "data" / "srd" / "srd-5.2.1.md"
)
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "data" / "catalog"

EXPECTED_COUNTS = {"weapon": 38, "armor": 13, "gear": 82, "spell": 339}

DAMAGE_TYPES = (
    "Acid",
    "Bludgeoning",
    "Cold",
    "Fire",
    "Force",
    "Lightning",
    "Necrotic",
    "Piercing",
    "Poison",
    "Psychic",
    "Radiant",
    "Slashing",
    "Thunder",
)
SPELL_ABILITIES = (
    "strength",
    "dexterity",
    "constitution",
    "intelligence",
    "wisdom",
    "charisma",
)

DESCRIPTION_BLOCK_RE = re.compile(
    r"^(?:### |(?:> )?# )(.+?)\s*$", re.MULTILINE
)
SPELL_HEADER_LEVEL_RE = re.compile(r"^Level (\d+) ([A-Za-z]+) \((.+)\)$")
SPELL_HEADER_CANTRIP_RE = re.compile(r"^([A-Za-z]+) Cantrip \((.+)\)$")
META_BULLET_RE = re.compile(
    r"^(?:>\s*)?(?:-\s+)?\*{0,2}(Casting Time|Range|Components|Duration)"
    r"\*{0,2}:\*{0,2}\s*(.*)$"
)
DESCRIPTION_DAMAGE_RE = re.compile(
    r"(\d+d\d+(?:\s*[+-]\s*\d+)?)"
    r"(?:\s+(" + "|".join(DAMAGE_TYPES) + r"))?\s+damage\b",
    re.IGNORECASE,
)
SAVE_THROW_RE = re.compile(
    r"(" + "|".join(SPELL_ABILITIES) + r") [Ss]aving [Tt]hrow",
    re.IGNORECASE,
)
SAVE_EFFECT_HALF_RE = re.compile(
    r"(?:half as much damage|half damage|\bSuccess:\s*Half damage)",
    re.IGNORECASE,
)
SAVE_EFFECT_NONE_RE = re.compile(
    r"(?:saving throw or (?:take|h(?:as|ave)|be|become|gain|suffer)|"
    r"takes? no [A-Za-z]+ damage|\bSuccess:\s*(?:the target )?is unaffected)",
    re.IGNORECASE,
)
CONDITION_FAIL_RE = re.compile(
    r"(?:(?:[Oo]n a failed save|[Ff]ailure:)[^.;]{0,160}?"
    r"h(?:as|ave) the ([A-Za-z]+) condition"
    r"|[Ss]aving [Tt]hrow or h(?:as|ave) the ([A-Za-z]+) condition)"
)
CONDITION_SAVE_RE = re.compile(
    r"(?:[Oo]n a successful save|[Ss]uccess:)[^.;]{0,160}?"
    r"h(?:as|ave) the ([A-Za-z]+) condition"
)
CANTRIP_UPGRADE_RE = re.compile(
    r"Cantrip Upgrade\. (?:[^.]|\.\d)*?levels? ((?:\d+ \(\d+d\d+\)"
    r"(?:,? and |, )?)+)"
)
UPCAST_RE = re.compile(
    r"Using a Higher-Level Spell Slot\.[^.]*?"
    r"increases? by (\d+d\d+) for each spell slot level above (\d+)",
    re.IGNORECASE,
)
DESCRIPTION_HEAL_RE = re.compile(
    r"regains? (?:a number of )?Hit Points equal to (\d+d\d+)",
    re.IGNORECASE,
)
MATERIAL_COMPONENT_RE = re.compile(r"(?:^|[,;]\s*|\()\s*M\b")


@dataclass(frozen=True)
class CatalogRow:
    category: str
    name: str
    name_ru: str | None = None
    level: int | None = None
    school: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    license: str = CATALOG_LICENSE

    @property
    def chunk_key(self) -> str:
        parts = [
            self.category,
            self.name,
            "" if self.level is None else str(self.level),
            self.school or "",
        ]
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "name": self.name,
            "name_ru": self.name_ru,
            "level": self.level,
            "school": self.school,
            "properties": self.properties,
            "chunk_key": self.chunk_key,
            "license": self.license,
        }


def _is_italic_marker(cell: str) -> bool:
    value = cell.strip()
    return (
        len(value) > 2
        and value.startswith("*")
        and value.endswith("*")
        and not value.startswith("**")
    )


def _is_bold_marker(cell: str) -> bool:
    value = cell.strip()
    return len(value) > 4 and value.startswith("**") and value.endswith("**")


def _split_traits(cell: str) -> list[str]:
    value = cell.strip()
    if not value or value == "-":
        return []
    traits: list[str] = []
    depth = 0
    current = ""
    for char in value:
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
        if char == "," and depth == 0:
            trait = current.strip()
            if trait:
                traits.append(trait)
            current = ""
        else:
            current += char
    trait = current.strip()
    if trait:
        traits.append(trait)
    return traits


def _row(
    category: str,
    name: str,
    *,
    level: int | None = None,
    school: str | None = None,
    properties: dict[str, Any],
    license: str,
) -> CatalogRow:
    return CatalogRow(
        category=category,
        name=name,
        level=level,
        school=school,
        properties={**properties, "attribution": SRD_ATTRIBUTION},
        license=license,
    )


def parse_weapons(text: str, *, license: str = CATALOG_LICENSE) -> list[CatalogRow]:
    lines = text.splitlines()
    result: list[CatalogRow] = []
    for index, line in enumerate(lines):
        cells = _split_row(line)
        if len(cells) < 6:
            continue
        header = [_strip_emphasis(cell) for cell in cells]
        if (
            header[0].endswith("Weapons")
            and header[1] == "Damage"
            and header[2] == "Properties"
            and header[3] == "Mastery"
        ):
            category_name = header[0].removesuffix(" Weapons").strip()
            result.extend(
                _weapon_rows(lines, index, category_name, license=license)
            )
    if not result:
        raise ValueError("Таблица оружия SRD не дала ни одной записи")
    return result


def _weapon_rows(
    lines: list[str],
    header_index: int,
    category_name: str,
    *,
    license: str,
) -> list[CatalogRow]:
    result: list[CatalogRow] = []
    for cells in _table_rows(lines, header_index):
        if len(cells) < 6:
            raise ValueError(f"Неожиданная строка таблицы оружия: {cells}")
        first = cells[0]
        if _is_italic_marker(first):
            category_name = (
                _strip_emphasis(first).removesuffix(" Weapons").strip()
            )
            continue
        name = _strip_emphasis(first)
        if not name:
            continue
        traits = _split_traits(cells[2])
        result.append(
            _row(
                "weapon",
                name,
                properties={
                    "weapon_category": category_name,
                    "ranged": "Ranged" in category_name,
                    "damage": cells[1].strip() or None,
                    "traits": traits,
                    "mastery": cells[3].strip() or None,
                    "weight": cells[4].strip() or None,
                    "cost": cells[5].strip() or None,
                    "finesse": any(
                        trait.split("(", 1)[0].strip().casefold() == "finesse"
                        for trait in traits
                    ),
                    "requires_attunement": False,
                },
                license=license,
            )
        )
    return result


def parse_armor(text: str, *, license: str = CATALOG_LICENSE) -> list[CatalogRow]:
    lines = text.splitlines()
    result: list[CatalogRow] = []
    for index, line in enumerate(lines):
        cells = _split_row(line)
        if len(cells) < 4:
            continue
        header = [_strip_emphasis(cell) for cell in cells]
        if header[1] != "Armor Class (AC)":
            continue
        if len(cells) >= 6:
            category_name = header[0].split("(", 1)[0].strip()
            result.extend(
                _armor_rows(lines, index, category_name, license=license)
            )
        else:
            category_name = header[0].split("(", 1)[0].strip()
            for row_cells in _table_rows(lines, index):
                if len(row_cells) < 4:
                    raise ValueError(
                        f"Неожиданная строка таблицы щита: {row_cells}"
                    )
                name = _strip_emphasis(row_cells[0])
                if not name:
                    continue
                result.append(
                    _row(
                        "armor",
                        name,
                        properties={
                            "armor_category": category_name,
                            "armor_class": row_cells[1].strip() or None,
                            "strength": None,
                            "stealth_disadvantage": False,
                            "weight": row_cells[2].strip() or None,
                            "cost": row_cells[3].strip() or None,
                            "requires_attunement": False,
                        },
                        license=license,
                    )
                )
    if not result:
        raise ValueError("Таблица доспехов SRD не дала ни одной записи")
    return result


def _armor_rows(
    lines: list[str],
    header_index: int,
    category_name: str,
    *,
    license: str,
) -> list[CatalogRow]:
    result: list[CatalogRow] = []
    for cells in _table_rows(lines, header_index):
        if len(cells) < 6:
            raise ValueError(f"Неожиданная строка таблицы доспехов: {cells}")
        first = cells[0]
        if _is_bold_marker(first):
            category_name = _strip_emphasis(first).split("(", 1)[0].strip()
            continue
        name = _strip_emphasis(first)
        if not name:
            continue
        result.append(
            _row(
                "armor",
                name,
                properties={
                    "armor_category": category_name,
                    "armor_class": cells[1].strip() or None,
                    "strength": None if cells[2].strip() == "-" else cells[2].strip(),
                    "stealth_disadvantage": cells[3].strip().casefold()
                    == "disadvantage",
                    "weight": cells[4].strip() or None,
                    "cost": cells[5].strip() or None,
                    "requires_attunement": False,
                },
                license=license,
            )
        )
    return result


def parse_gear(text: str, *, license: str = CATALOG_LICENSE) -> list[CatalogRow]:
    lines = text.splitlines()
    result: list[CatalogRow] = []
    for index, line in enumerate(lines):
        cells = _split_row(line)
        if len(cells) < 3:
            continue
        header = [_strip_emphasis(cell) for cell in cells]
        if header[0] != "Item" or "Weight" not in header or "Cost" not in header:
            continue
        for row_cells in _table_rows(lines, index):
            if len(row_cells) < 3:
                raise ValueError(f"Неожиданная строка таблицы снаряжения: {row_cells}")
            name = _strip_emphasis(row_cells[0])
            if not name:
                continue
            result.append(
                _row(
                    "gear",
                    name,
                    properties={
                        "weight": row_cells[1].strip() or None,
                        "cost": row_cells[2].strip() or None,
                        "requires_attunement": False,
                    },
                    license=license,
                )
            )
        break
    if not result:
        raise ValueError("Таблица снаряжения SRD не дала ни одной записи")
    return result


def _strip_markdown_emphasis(text: str) -> str:
    return re.sub(r"[*_]+", "", text)


def _spell_attack(description: str) -> tuple[bool, str | None]:
    lowered = description.casefold()
    if "melee spell attack" in lowered:
        return True, "melee"
    if "ranged spell attack" in lowered:
        return True, "ranged"
    return False, None


def _spell_damage(description: str) -> str | None:
    match = DESCRIPTION_DAMAGE_RE.search(description)
    if match is None:
        return None
    dice = re.sub(r"\s+", " ", match.group(1).strip())
    damage_type = match.group(2)
    if damage_type:
        return f"{dice} {_strip_emphasis(damage_type)}"
    return dice


def _spell_saving_throw(description: str) -> str | None:
    abilities = {
        match.group(1).casefold() for match in SAVE_THROW_RE.finditer(description)
    }
    if len(abilities) == 1:
        return next(iter(abilities))
    return None


def _spell_save_effect(description: str) -> str | None:
    if SAVE_EFFECT_HALF_RE.search(description):
        return "half"
    if SAVE_EFFECT_NONE_RE.search(description):
        return "none"
    return None


def _spell_conditions(
    description: str, regex: re.Pattern[str]
) -> list[str] | None:
    found = {
        condition
        for groups in regex.findall(description)
        for condition in groups
        if condition
    }
    if not found:
        return None
    return sorted(found)


def _spell_damage_structured(description: str) -> dict[str, Any] | None:
    match = DESCRIPTION_DAMAGE_RE.search(description)
    if match is None:
        return None
    structured: dict[str, Any] = {
        "dice": re.sub(r"\s+", "", match.group(1)),
        "type": match.group(2) if match.group(2) else None,
    }
    upgrade_match = CANTRIP_UPGRADE_RE.search(description)
    if upgrade_match is not None:
        scaling = re.findall(r"(\d+) \((\d+d\d+)\)", upgrade_match.group(1))
        structured["cantrip_scaling"] = [
            {"level": int(level), "dice": dice} for level, dice in scaling
        ]
    upcast_match = UPCAST_RE.search(description)
    if upcast_match is not None:
        structured["upcast_dice_per_slot"] = {
            "dice": upcast_match.group(1),
            "above_level": int(upcast_match.group(2)),
        }
    return structured


def _spell_healing_structured(description: str) -> dict[str, Any] | None:
    match = DESCRIPTION_HEAL_RE.search(description)
    if match is None:
        return None
    structured: dict[str, Any] = {
        "dice": re.sub(r"\s+", "", match.group(1)),
    }
    upcast_match = UPCAST_RE.search(description)
    if upcast_match is not None:
        structured["upcast_dice_per_slot"] = {
            "dice": upcast_match.group(1),
            "above_level": int(upcast_match.group(2)),
        }
    return structured


def _spell_descriptions_section(markdown: str) -> str:
    start = markdown.find("## Spell Descriptions")
    if start == -1:
        raise ValueError("Не найден раздел SRD: ## Spell Descriptions")
    end = markdown.find("## Glossary Conventions", start)
    if end == -1:
        raise ValueError(
            "Не найден конец раздела Spell Descriptions: ## Glossary Conventions"
        )
    return markdown[start:end]


def _metadata_unbalanced(value: str) -> bool:
    return value.count("(") > value.count(")")


def parse_spell_descriptions(
    text: str,
    *,
    license: str = CATALOG_LICENSE,
    expected: int | None = None,
) -> dict[str, CatalogRow]:
    spells: dict[str, CatalogRow] = {}
    matches = list(DESCRIPTION_BLOCK_RE.finditer(text))
    for index, match in enumerate(matches):
        name = _strip_emphasis(match.group(1).strip())
        block_end = (
            matches[index + 1].start() if index + 1 < len(matches) else len(text)
        )
        block = text[match.end() : block_end]
        blockquote = match.group(0).lstrip().startswith(">")
        if blockquote:
            block = "\n".join(
                re.sub(r"^> ?", "", line) for line in block.splitlines()
            )
        lines = block.splitlines()
        header_index = next(
            (line_index for line_index, line in enumerate(lines) if line.strip()),
            None,
        )
        if header_index is None:
            continue
        header = _strip_markdown_emphasis(lines[header_index].strip())
        level_match = SPELL_HEADER_LEVEL_RE.match(header)
        if level_match is not None:
            level = int(level_match.group(1))
            school = level_match.group(2)
            classes = tuple(
                item.strip()
                for item in level_match.group(3).split(",")
                if item.strip()
            )
        else:
            cantrip_match = SPELL_HEADER_CANTRIP_RE.match(header)
            if cantrip_match is None:
                continue
            level = 0
            school = cantrip_match.group(1)
            classes = tuple(
                item.strip()
                for item in cantrip_match.group(2).split(",")
                if item.strip()
            )
        if not classes:
            raise ValueError(f"У заклинания {name} не указаны классы")

        metadata: dict[str, str] = {}
        description_lines: list[str] = []
        description_started = False
        current_key: str | None = None
        for line in lines[header_index + 1 :]:
            stripped = line.strip()
            if not description_started:
                meta_match = META_BULLET_RE.match(stripped)
                if meta_match is not None:
                    current_key = meta_match.group(1)
                    metadata[current_key] = meta_match.group(2).strip()
                    continue
                if current_key is not None and _metadata_unbalanced(
                    metadata.get(current_key, "")
                ):
                    if stripped:
                        metadata[current_key] = (
                            f"{metadata[current_key]} {stripped}".strip()
                        )
                    continue
                if not stripped:
                    continue
                description_started = True
            description_lines.append(stripped)
        description = re.sub(
            r"\n{3,}", "\n\n", "\n".join(description_lines)
        ).strip()
        if blockquote:
            description = re.split(r"\n## ", description, maxsplit=1)[0].strip()
        description = _strip_markdown_emphasis(description)

        if name in spells:
            raise ValueError(f"Повторяющееся описание заклинания: {name}")
        duration = metadata.get("Duration")
        casting_time = metadata.get("Casting Time")
        components = metadata.get("Components")
        concentration = bool(
            duration and duration.casefold().startswith("concentration")
        )
        ritual = bool(casting_time and "ritual" in casting_time.casefold())
        material = bool(components and MATERIAL_COMPONENT_RE.search(components))
        requires_attack_roll, attack_type = _spell_attack(description)
        spell_properties: dict[str, Any] = {
            "classes": sorted(classes),
            "casting_time": casting_time,
            "range": metadata.get("Range"),
            "components": components,
            "duration": duration,
            "description": description or None,
            "concentration": concentration,
            "ritual": ritual,
            "material": material,
            "requires_attack_roll": requires_attack_roll,
            "attack_type": attack_type,
            "damage": _spell_damage(description),
            "damage_structured": _spell_damage_structured(description),
            "saving_throw": _spell_saving_throw(description),
            "save_effect": _spell_save_effect(description),
            "conditions_on_fail": _spell_conditions(
                description, CONDITION_FAIL_RE
            ),
            "conditions_on_save": _spell_conditions(
                description, CONDITION_SAVE_RE
            ),
        }
        healing_structured = _spell_healing_structured(description)
        if healing_structured is not None:
            spell_properties["healing_structured"] = healing_structured
        spells[name] = _row(
            "spell",
            name,
            level=level,
            school=school,
            properties=spell_properties,
            license=license,
        )

    if expected is not None and len(spells) != expected:
        raise ValueError(
            f"Найдено {len(spells)} описаний заклинаний, ожидалось {expected}"
        )
    if not spells:
        raise ValueError("Раздел Spell Descriptions не дал ни одной записи")
    return spells


def parse_catalog(
    markdown: str,
    *,
    license: str = CATALOG_LICENSE,
    validate_complete: bool = True,
) -> list[CatalogRow]:
    weapons = parse_weapons(_section(markdown, "## Weapons"), license=license)
    armor = parse_armor(_section(markdown, "## Armor"), license=license)
    gear = parse_gear(_section(markdown, "## Adventuring Gear"), license=license)
    description_text = _spell_descriptions_section(markdown)
    spells = parse_spell_descriptions(
        description_text,
        license=license,
        expected=EXPECTED_COUNTS["spell"] if validate_complete else None,
    )
    rows = [*weapons, *armor, *gear, *spells.values()]
    keys = [row.chunk_key for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("В каталоге обнаружены повторяющиеся chunk_key")
    if validate_complete:
        for category, expected in EXPECTED_COUNTS.items():
            count = sum(1 for row in rows if row.category == category)
            if count != expected:
                raise ValueError(
                    f"Каталог SRD неполный или изменился: {category} = "
                    f"{count}, ожидалось {expected}"
                )
    return sorted(
        rows,
        key=lambda row: (
            CATEGORY_ORDER[row.category],
            -1 if row.level is None else row.level,
            row.name.casefold(),
        ),
    )


def write_catalog(rows: Iterable[CatalogRow], output_dir: Path) -> dict[str, Path]:
    items = list(rows)
    equipment = [row for row in items if row.category != "spell"]
    spells = [row for row in items if row.category == "spell"]
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "equipment": output_dir / "equipment.jsonl",
        "spells": output_dir / "spells.jsonl",
    }
    paths["equipment"].write_text(
        _dump_rows(equipment), encoding="utf-8", newline="\n"
    )
    paths["spells"].write_text(
        _dump_rows(spells), encoding="utf-8", newline="\n"
    )
    return paths


def read_catalog(path: Path) -> list[CatalogRow]:
    rows: list[CatalogRow] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Некорректный JSON в {path.name}, строка {line_number}"
            ) from exc
        category = str(data.get("category", "")).strip()
        if category not in CATALOG_CATEGORIES:
            raise ValueError(
                f"Неизвестная категория каталога в {path.name}, строка {line_number}"
            )
        properties = data.get("properties") or {}
        if not isinstance(properties, dict):
            raise TypeError(
                f"properties должен быть объектом в {path.name}, строка {line_number}"
            )
        row = CatalogRow(
            category=category,
            name=str(data.get("name", "")).strip(),
            name_ru=data.get("name_ru"),
            level=data.get("level"),
            school=data.get("school"),
            properties=dict(properties),
            license=str(data.get("license", CATALOG_LICENSE)),
        )
        if not row.name:
            raise ValueError(f"Пустое имя в {path.name}, строка {line_number}")
        stored_key = data.get("chunk_key")
        if stored_key is not None and stored_key != row.chunk_key:
            raise ValueError(
                f"chunk_key не совпадает с данными в {path.name}, "
                f"строка {line_number}"
            )
        rows.append(row)
    return rows


def load_catalog_files(directory: Path) -> list[CatalogRow]:
    rows: list[CatalogRow] = []
    for name in ("equipment.jsonl", "spells.jsonl"):
        path = directory / name
        if not path.exists():
            raise ValueError(f"Не найден файл каталога: {path}")
        rows.extend(read_catalog(path))
    return rows


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Разбирает SRD 5.2.1 в детерминированные JSONL-каталоги."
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
        help="Каталог для equipment.jsonl и spells.jsonl",
    )
    parser.add_argument(
        "--license",
        default=CATALOG_LICENSE,
        help="Лицензия каталога",
    )
    return parser


def _main() -> None:
    args = _build_parser().parse_args()
    if not args.source.exists():
        raise SystemExit(f"Файл не найден: {args.source}")
    rows = parse_catalog(
        args.source.read_text(encoding="utf-8"),
        license=args.license,
    )
    paths = write_catalog(rows, args.out)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.category] = counts.get(row.category, 0) + 1
    print(f"Записей каталога: {len(rows)} ({counts})")
    for name, path in paths.items():
        print(f"{name}: {path}")


if __name__ == "__main__":
    _main()
