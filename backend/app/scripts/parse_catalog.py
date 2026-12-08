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

EXPECTED_COUNTS = {"weapon": 38, "armor": 13, "gear": 82, "spell": 342}
EXPECTED_SPELL_LISTS = 70
SPELL_FLAG_TOKENS = {"C", "R", "M"}

SPELL_CANTRIP_RE = re.compile(r"^### Cantrips \(Level 0 ([A-Za-z]+) Spells\)$")
SPELL_LEVEL_RE = re.compile(r"^### Level (\d+) ([A-Za-z]+) Spells$")
SPELL_BOLD_RE = re.compile(r"^\*\*Level (\d+) ([A-Za-z]+) Spells\*\*$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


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


def _split_row(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped.startswith("|"):
        return []
    return [cell.strip() for cell in stripped.strip("|").split("|")]


def _is_separator(cells: list[str]) -> bool:
    return bool(cells) and all(
        re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells
    )


def _is_italic_marker(cell: str) -> bool:
    value = cell.strip()
    return len(value) > 2 and value.startswith("*") and value.endswith("*") and not value.startswith("**")


def _is_bold_marker(cell: str) -> bool:
    value = cell.strip()
    return len(value) > 4 and value.startswith("**") and value.endswith("**")


def _strip_emphasis(cell: str) -> str:
    value = cell.strip()
    while len(value) >= 2 and value[0] == "*" and value[-1] == "*":
        value = value[1:-1].strip()
    return value


def _section(markdown: str, heading: str) -> str:
    lines = markdown.splitlines()
    level = len(heading) - len(heading.lstrip("#"))
    start: int | None = None
    for index, line in enumerate(lines):
        if line.strip() == heading:
            start = index + 1
            break
    if start is None:
        raise ValueError(f"Не найден раздел SRD: {heading}")
    end = len(lines)
    for index in range(start, len(lines)):
        match = HEADING_RE.match(lines[index])
        if match and len(match.group(1)) <= level:
            end = index
            break
    return "\n".join(lines[start:end])


def _find_table(lines: list[str], predicate) -> int:
    for index, line in enumerate(lines):
        cells = _split_row(line)
        if cells and predicate(cells):
            return index
    raise ValueError("Не найдена ожидаемая таблица SRD")


def _table_rows(lines: list[str], header_index: int) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in lines[header_index + 1 :]:
        cells = _split_row(line)
        if not cells:
            break
        if _is_separator(cells):
            continue
        rows.append(cells)
    return rows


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


def _trait_name(trait: str) -> str:
    return trait.split("(", 1)[0].strip().casefold()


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
    header_index = _find_table(
        lines,
        lambda cells: (
            "**Name**" in cells
            and "**Damage**" in cells
            and "**Properties**" in cells
            and "**Mastery**" in cells
        ),
    )
    rows = _table_rows(lines, header_index)
    result: list[CatalogRow] = []
    category_name = ""
    for cells in rows:
        if len(cells) < 6:
            raise ValueError(f"Неожиданная строка таблицы оружия: {cells}")
        first = cells[0]
        if _is_italic_marker(first):
            category_name = _strip_emphasis(first).removesuffix(" Weapons").strip()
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
                        _trait_name(trait) == "finesse" for trait in traits
                    ),
                    "requires_attunement": False,
                },
                license=license,
            )
        )
    if not result:
        raise ValueError("Таблица оружия SRD не дала ни одной записи")
    return result


def parse_armor(text: str, *, license: str = CATALOG_LICENSE) -> list[CatalogRow]:
    lines = text.splitlines()
    header_index = _find_table(
        lines,
        lambda cells: (
            "**Armor**" in cells
            and "**Armor Class (AC)**" in cells
            and "**Strength**" in cells
            and "**Stealth**" in cells
        ),
    )
    rows = _table_rows(lines, header_index)
    result: list[CatalogRow] = []
    category_name = ""
    for cells in rows:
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
    if not result:
        raise ValueError("Таблица доспехов SRD не дала ни одной записи")
    return result


def parse_gear(text: str, *, license: str = CATALOG_LICENSE) -> list[CatalogRow]:
    lines = text.splitlines()
    header_index = _find_table(
        lines,
        lambda cells: (
            cells[0] == "**Item**"
            and "**Weight**" in cells
            and "**Cost**" in cells
        ),
    )
    rows = _table_rows(lines, header_index)
    result: list[CatalogRow] = []
    for cells in rows:
        if len(cells) < 3:
            raise ValueError(f"Неожиданная строка таблицы снаряжения: {cells}")
        name = _strip_emphasis(cells[0])
        if not name:
            continue
        result.append(
            _row(
                "gear",
                name,
                properties={
                    "weight": cells[1].strip() or None,
                    "cost": cells[2].strip() or None,
                    "requires_attunement": False,
                },
                license=license,
            )
        )
    if not result:
        raise ValueError("Таблица снаряжения SRD не дала ни одной записи")
    return result


def _is_spell_header(cells: list[str]) -> bool:
    return [
        _strip_emphasis(cell) for cell in cells[:3]
    ] == ["Spell", "School", "Special"]


def _spell_flags(cell: str) -> dict[str, bool]:
    tokens = {
        token.strip().upper()
        for token in cell.split(",")
        if token.strip() not in {"", "-"}
    }
    unknown = tokens - SPELL_FLAG_TOKENS
    if unknown:
        raise ValueError(
            f"Неизвестные обозначения в колонке Special: {sorted(unknown)}"
        )
    return {
        "concentration": "C" in tokens,
        "ritual": "R" in tokens,
        "material": "M" in tokens,
    }


def parse_spells(
    text: str,
    *,
    license: str = CATALOG_LICENSE,
    expected_sections: int | None = None,
) -> list[CatalogRow]:
    lines = text.splitlines()
    spells: dict[tuple[str, int], dict[str, Any]] = {}
    sections = 0
    for index, line in enumerate(lines):
        match = SPELL_CANTRIP_RE.match(line)
        if match is not None:
            level = 0
            spell_class = match.group(1)
        else:
            match = SPELL_LEVEL_RE.match(line) or SPELL_BOLD_RE.match(line)
            if match is None:
                continue
            level = int(match.group(1))
            spell_class = match.group(2)
        sections += 1
        table_index = index + 1
        while table_index < len(lines) and not lines[table_index].strip():
            table_index += 1
        if table_index >= len(lines):
            raise ValueError(
                f"Для раздела {line.strip()} не найдена таблица заклинаний"
            )
        header = _split_row(lines[table_index])
        if not _is_spell_header(header):
            raise ValueError(
                f"Для раздела {line.strip()} не найдена таблица заклинаний"
            )
        for cells in _table_rows(lines, table_index):
            if len(cells) < 2:
                raise ValueError(f"Неожиданная строка таблицы заклинаний: {cells}")
            name = _strip_emphasis(cells[0])
            if not name:
                continue
            school = cells[1].strip() or None
            flags = _spell_flags(cells[2] if len(cells) > 2 else "")
            key = (name, level)
            existing = spells.get(key)
            if existing is None:
                spells[key] = {
                    "school": school,
                    "classes": {spell_class},
                    "flags": flags,
                }
                continue
            if existing["school"] != school:
                raise ValueError(
                    f"У заклинания {name} (уровень {level}) различаются школы"
                )
            existing["classes"].add(spell_class)
            for flag, value in flags.items():
                existing["flags"][flag] = existing["flags"][flag] or value
    if expected_sections is not None and sections != expected_sections:
        raise ValueError(
            f"Найдено {sections} списков заклинаний, ожидалось "
            f"{expected_sections}"
        )
    if not spells:
        raise ValueError("Списки заклинаний SRD не дали ни одной записи")
    result: list[CatalogRow] = []
    for (name, level), data in spells.items():
        result.append(
            _row(
                "spell",
                name,
                level=level,
                school=data["school"],
                properties={
                    "classes": sorted(data["classes"]),
                    **data["flags"],
                },
                license=license,
            )
        )
    return result


def parse_catalog(
    markdown: str,
    *,
    license: str = CATALOG_LICENSE,
    validate_complete: bool = True,
) -> list[CatalogRow]:
    weapons = parse_weapons(_section(markdown, "## Weapons"), license=license)
    armor = parse_armor(_section(markdown, "## Armor"), license=license)
    gear = parse_gear(_section(markdown, "## Adventuring Gear"), license=license)
    spells = parse_spells(
        markdown,
        license=license,
        expected_sections=EXPECTED_SPELL_LISTS if validate_complete else None,
    )
    rows = [*weapons, *armor, *gear, *spells]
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


def _dump_rows(rows: Iterable[CatalogRow]) -> str:
    return "".join(
        json.dumps(row.to_dict(), ensure_ascii=False, sort_keys=True) + "\n"
        for row in rows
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
                f"properties должен быть объектом в {path.name}, "
                f"строка {line_number}"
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
