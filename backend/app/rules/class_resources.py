"""Классовые ресурсы: тоталы, восстановление и transient-состояния.

Канон — строки ``resource_table`` (``"<Class> Features``) из
``character_rules.jsonl``. Ячейки человеческие: ``"-"`` (недоступно),
``"+2"`` (Rage Damage), ``"D6"``/``"D8"`` (Bardic Die), ``"1d6"``
(Martial Arts), ``"2"`` (Second Wind и др.) — парсер толерантен к
всем этим форматам (fail-closed: нераспознанная ячейка = ресурс
недоступен).

Отложенные (арбитрские) ресурсы не попадают в data: Druid Wild Shape,
Ranger Favored Enemy, Fighter Action Surge и неклассовые способности.
Информационные ячейки (martial_arts, sneak_attack) хранят только описательные
поля без total/remaining.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services.rules_catalog import RulesIndex

MAX_ROUNDS = 100

_PLAIN_INT_RE = re.compile(r"^\d+$")
_SIGNED_INT_RE = re.compile(r"^[+-]\d+$")
_DIE_CELL_RE = re.compile(r"^(\d*)d(\d+)$", re.IGNORECASE)
SNEAK_ATTACK_MAX_DICE = 10

DICE_CELLS_KEYS = ("die",)


def _features_table(
    rules: RulesIndex,
    character_class: str,
) -> Any:
    return rules.get("resource_table", f"{character_class} Features")


def _level_row(table: Any, level: int) -> list[Any] | None:
    if table is None or not isinstance(table.properties, dict):
        return None
    rows = table.properties.get("rows") or []
    for row in rows:
        if not row:
            continue
        if str(row[0]).strip() == str(level):
            return row
    return None


def _cell(
    table: Any,
    *,
    column: str,
    level: int,
) -> str | None:
    if table is None or not isinstance(table.properties, dict):
        return None
    columns = table.properties.get("columns") or []
    if column not in columns:
        return None
    row = _level_row(table, level)
    if row is None:
        return None
    offset = columns.index(column)
    if offset >= len(row):
        return None
    value = row[offset]
    return str(value).strip() if value is not None else None


def _int_cell(value: str | None) -> int | None:
    """«2» → 2, «+2» → 2, «-»/пусто → None."""
    if value is None or value in {"-", ""}:
        return None
    if _PLAIN_INT_RE.fullmatch(value):
        return int(value)
    if _SIGNED_INT_RE.fullmatch(value):
        return int(value)
    return None


def _die_cell(value: str | None) -> str | None:
    """«D6» → «d6», «1d6» → «1d6», «-» → None."""
    if value is None or value in {"-", ""}:
        return None
    match = _DIE_CELL_RE.fullmatch(value)
    if match is None:
        return None
    count = match.group(1)
    return f"{count}d{int(match.group(2))}" if count else f"d{int(match.group(2))}"


def sneak_attack_dice_value(raw: Any) -> str | None:
    """Валидная кость Sneak Attack: явное число костей 1..10 и только d6."""
    if isinstance(raw, dict):
        raw = raw.get("dice")
    if not isinstance(raw, str):
        return None
    match = _DIE_CELL_RE.fullmatch(raw.strip())
    if match is None:
        return None
    count_raw = match.group(1)
    if not count_raw:
        return None
    count = int(count_raw)
    sides = int(match.group(2))
    if not 1 <= count <= SNEAK_ATTACK_MAX_DICE or sides != 6:
        return None
    return f"{count}d6"


def _feature_level(
    rules: RulesIndex,
    character_class: str,
    keyword: str,
) -> int | None:
    table = _features_table(rules, character_class)
    if table is None or not isinstance(table.properties, dict):
        return None
    needle = keyword.casefold()
    levels: list[int] = []
    for row in table.properties.get("rows") or []:
        if not row:
            continue
        try:
            row_level = int(str(row[0]).strip())
        except ValueError:
            continue
        if any(needle in str(cell).casefold() for cell in row):
            levels.append(row_level)
    return min(levels) if levels else None


def compute_class_resources(
    rules: RulesIndex,
    *,
    character_class: str,
    level: int,
    charisma_mod: int,
) -> dict[str, dict[str, Any]]:
    """Тоталы классовых ресурсов персонажа по канону таблиц.

    Возвращает записи ``{"total": N, "remaining": N}`` (+ extras); для
    информационных ячеек — только описательная часть (``martial_arts``)."""
    table = _features_table(rules, character_class)
    resources: dict[str, dict[str, Any]] = {}

    def uses(key: str, total: int | None, **extras: Any) -> None:
        if total is not None and total > 0:
            resources[key] = {"total": total, "remaining": total, **extras}

    if character_class == "Barbarian":
        rages = _int_cell(_cell(table, column="Rages", level=level))
        damage = _int_cell(
            _cell(table, column="Rage Damage", level=level)
        )
        uses("rages", rages, damage_bonus=damage or 0)
    elif character_class == "Bard":
        die = _die_cell(_cell(table, column="Bardic Die", level=level))
        uses("bardic_inspiration", max(charisma_mod, 1), die=die or "d6")
    elif character_class == "Cleric":
        uses(
            "channel_divinity",
            _int_cell(_cell(table, column="Channel Divinity", level=level)),
        )
    elif character_class == "Fighter":
        uses(
            "second_wind",
            _int_cell(_cell(table, column="Second Wind", level=level)),
        )
    elif character_class == "Monk":
        uses(
            "focus_points",
            _int_cell(_cell(table, column="Focus Points", level=level)),
        )
        die = _die_cell(_cell(table, column="Martial Arts", level=level))
        if die is not None:
            resources["martial_arts"] = {"die": die}
    elif character_class == "Paladin":
        uses(
            "channel_divinity",
            _int_cell(_cell(table, column="Channel Divinity", level=level)),
        )
        uses("lay_on_hands", 5 * level)
    elif character_class == "Rogue":
        die = sneak_attack_dice_value(
            _cell(table, column="Sneak Attack", level=level)
        )
        if die is not None:
            resources["sneak_attack"] = {"dice": die}
    elif character_class == "Sorcerer":
        sorcery = _int_cell(_cell(table, column="Sorcery Points", level=level))
        uses("sorcery_points", sorcery)
        feature = _feature_level(
            rules, character_class, "Sorcerous Restoration"
        )
        if (
            feature is not None
            and level >= feature
            and "sorcery_points" in resources
        ):
            resources["sorcery_points"]["sorcerous_restoration_used"] = False
    elif character_class == "Warlock":
        available = _feature_level(rules, character_class, "Magical Cunning")
        if available is not None and level >= available:
            uses("magical_cunning", 1)
    return resources


def preserve_remaining(
    computed: dict[str, dict[str, Any]],
    previous: Any,
    *,
    class_changed: bool,
) -> dict[str, dict[str, Any]]:
    """Пересоздание data: remaining сохраняется при неизменном классе
    и уровне, зажимается в [0, total]."""
    if class_changed or not isinstance(previous, dict):
        return computed
    preserved: dict[str, dict[str, Any]] = {}
    for key, entry in computed.items():
        if not isinstance(entry, dict):
            continue
        total = entry.get("total")
        if not isinstance(total, int):
            preserved[key] = entry
            continue
        previous_entry = previous.get(key)
        if (
            isinstance(previous_entry, dict)
            and isinstance(previous_entry.get("total"), int)
            and isinstance(previous_entry.get("remaining"), int)
        ):
            previous_total = previous_entry["total"]
            remaining = min(
                max(
                    previous_entry["remaining"]
                    + max(total - previous_total, 0),
                    0,
                ),
                total,
            )
            preserved_entry = {**entry, "remaining": remaining}
            if isinstance(entry.get("sorcerous_restoration_used"), bool):
                preserved_entry["sorcerous_restoration_used"] = bool(
                    previous_entry.get("sorcerous_restoration_used", False)
                )
            preserved[key] = preserved_entry
        else:
            preserved[key] = entry
    return preserved


SHORT_REST_FULL_KEYS = ("focus_points",)
SHORT_REST_PLUS_ONE_KEYS = ("second_wind", "channel_divinity", "rages")
SORCERY_SLOT_COST: dict[int, int] = {1: 2, 2: 3, 3: 5, 4: 6, 5: 7}
SORCERY_SLOT_MAX_LEVEL = 5


def restored_on_short_rest(
    rules: RulesIndex,
    *,
    character_class: str,
    level: int,
    class_resources: Any,
) -> dict[str, int]:
    """Восстановление классовых ресурсов коротким отдыхом.

    Focus Points — полностью (Monk's Focus); Second Wind, Channel
    Divinity и Rages — по 1 (кап тотала); Bardic Inspiration — полностью с
    Font of Inspiration (уровень 5); Sorcery Points — не больше половины
    уровня чародея (вниз) с Sorcerous Restoration (уровень 5, один раз
    до долгого отдыха). Magical Cunning коротким отдыхом не
    восстанавливается."""
    if not isinstance(class_resources, dict):
        return {}
    restored: dict[str, int] = {}

    def remaining(key: str) -> int | None:
        entry = class_resources.get(key)
        if not isinstance(entry, dict):
            return None
        total = entry.get("total")
        value = entry.get("remaining")
        if (
            not isinstance(total, int)
            or isinstance(total, bool)
            or not isinstance(value, int)
            or isinstance(value, bool)
        ):
            return None
        return value

    for key in SHORT_REST_FULL_KEYS:
        value = remaining(key)
        if value is None:
            continue
        total = class_resources[key]["total"]
        if value < total:
            restored[key] = total - value
    for key in SHORT_REST_PLUS_ONE_KEYS:
        value = remaining(key)
        if value is None:
            continue
        total = class_resources[key]["total"]
        if value < total:
            restored[key] = 1
    if character_class == "Bard":
        feature = _feature_level(rules, character_class, "Font of Inspiration")
        if feature is not None and level >= feature:
            value = remaining("bardic_inspiration")
            if value is not None:
                total = class_resources["bardic_inspiration"]["total"]
                if value < total:
                    restored["bardic_inspiration"] = total - value
    if character_class == "Sorcerer":
        feature = _feature_level(
            rules, character_class, "Sorcerous Restoration"
        )
        if feature is not None and level >= feature:
            resource = class_resources.get("sorcery_points")
            if (
                isinstance(resource, dict)
                and not resource.get("sorcerous_restoration_used")
            ):
                value = remaining("sorcery_points")
                if value is not None:
                    total = resource["total"]
                    amount = min(level // 2, total - value)
                    if amount > 0:
                        restored["sorcery_points"] = amount
    return restored


def restored_on_long_rest(class_resources: Any) -> dict[str, int]:
    """Долгий отдых восстанавливает все классовые ресурсы полностью."""
    if not isinstance(class_resources, dict):
        return {}
    restored: dict[str, int] = {}
    for key, entry in class_resources.items():
        if not isinstance(entry, dict):
            continue
        total = entry.get("total")
        value = entry.get("remaining")
        if (
            not isinstance(total, int)
            or isinstance(total, bool)
            or not isinstance(value, int)
            or isinstance(value, bool)
            or value >= total
        ):
            continue
        restored[key] = total - value
    return restored


def validate_rage(raw: Any) -> dict[str, Any] | None:
    """Проверка transient-состояния ярости (data.rage)."""
    if not isinstance(raw, dict):
        return None
    rounds_left = raw.get("rounds_left")
    damage_bonus = raw.get("damage_bonus")
    if (
        not isinstance(rounds_left, int)
        or isinstance(rounds_left, bool)
        or not 1 <= rounds_left <= MAX_ROUNDS
        or not isinstance(damage_bonus, int)
        or isinstance(damage_bonus, bool)
        or damage_bonus < 0
    ):
        return None
    attacked = raw.get("attacked")
    damaged = raw.get("damaged")
    return {
        "rounds_left": rounds_left,
        "damage_bonus": damage_bonus,
        "attacked": attacked if isinstance(attacked, bool) else False,
        "damaged": damaged if isinstance(damaged, bool) else False,
    }


def validate_dodge(raw: Any) -> dict[str, Any] | None:
    """Проверка transient-состояния уклонения (data.dodge)."""
    if not isinstance(raw, dict):
        return None
    if raw.get("until") != "start_of_next_turn":
        return None
    round_number = raw.get("round")
    if (
        not isinstance(round_number, int)
        or isinstance(round_number, bool)
        or not 1 <= round_number <= MAX_ROUNDS
    ):
        return None
    return {"until": "start_of_next_turn", "round": round_number}
