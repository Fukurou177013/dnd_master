from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.rules.class_resources import (
    compute_class_resources,
    preserve_remaining,
    validate_dodge,
    validate_rage,
)
from app.rules.errors import CharacterRulesError
from app.rules.feats import (
    ASI_FEAT_KEY,
    aggregate_asi_bonuses,
    aggregate_feat_effects,
    asi_levels,
    available_asi_slots,
    effective_feat_keys,
    feat_api_details,
    feat_mechanics_status,
    normalize_asi_allocations,
)
from app.rules.rules_catalog import (
    LANGUAGE_KEYS,
    RARE_LANGUAGE_KEYS,
    STANDARD_LANGUAGES,
)

if TYPE_CHECKING:
    from app.services.rules_catalog import RulesIndex

ABILITIES = (
    "strength",
    "dexterity",
    "constitution",
    "intelligence",
    "wisdom",
    "charisma",
)

ABILITY_LABELS = {
    "strength": "Сила",
    "dexterity": "Ловкость",
    "constitution": "Телосложение",
    "intelligence": "Интеллект",
    "wisdom": "Мудрость",
    "charisma": "Харизма",
}

SKILL_ABILITIES = {
    "Acrobatics": "dexterity",
    "Animal Handling": "wisdom",
    "Arcana": "intelligence",
    "Athletics": "strength",
    "Deception": "charisma",
    "History": "intelligence",
    "Insight": "wisdom",
    "Intimidation": "charisma",
    "Investigation": "intelligence",
    "Medicine": "wisdom",
    "Nature": "intelligence",
    "Perception": "wisdom",
    "Performance": "charisma",
    "Persuasion": "charisma",
    "Religion": "intelligence",
    "Sleight of Hand": "dexterity",
    "Stealth": "dexterity",
    "Survival": "wisdom",
}

ABILITY_SCORE_METHODS = ("manual", "standard_array", "point_buy", "roll_4d6")
STANDARD_ARRAY = (15, 14, 13, 12, 10, 8)
ROLL_STAT_DICE_COUNT = 4
ROLL_STAT_DICE_SIDES = 6
ROLL_STAT_DICE_DROP_LOWEST = 1
POINT_BUY_BUDGET = 27
POINT_BUY_MIN = 8
POINT_BUY_MAX = 15
POINT_BUY_COSTS = {
    8: 0,
    9: 1,
    10: 2,
    11: 3,
    12: 4,
    13: 5,
    14: 7,
    15: 9,
}

BACKGROUND_BONUS_MODES = (
    {"key": "two_one", "label": "+2 / +1", "values": (2, 1)},
    {"key": "one_one_one", "label": "+1 / +1 / +1", "values": (1, 1, 1)},
)
BACKGROUND_BONUS_MAX_SCORE = 20
MAX_SELECTED_FEATS = 20
STANDARD_LANGUAGE_CHOICES = 2
ORIGIN_FEAT_TRAIT = "Versatile"
CLASS_LANGUAGE_GRANTS: dict[str, dict[str, tuple[tuple[Any, ...], ...]]] = {
    "Druid": {
        "fixed": (("Druidic", 1),),
        "choices": (),
    },
    "Rogue": {
        "fixed": (("Thieves' Cant", 1),),
        "choices": ((1, 1),),
    },
    "Ranger": {
        "fixed": (),
        "choices": ((2, 2),),
    },
}

SPELL_SLOT_PROGRESSIONS: dict[str, str] = {
    "Bard": "full",
    "Cleric": "full",
    "Druid": "full",
    "Sorcerer": "full",
    "Wizard": "full",
    "Paladin": "half",
    "Ranger": "half",
    "Warlock": "warlock",
}


def ability_modifier(score: int) -> int:
    return (score - 10) // 2


def proficiency_bonus(level: int) -> int:
    return 2 + (level - 1) // 4


def _canonical_option(value: str, options: dict[str, Any] | tuple[str, ...]) -> str:
    normalized = value.strip().casefold()
    for option in options:
        if option.casefold() == normalized:
            return option
    raise CharacterRulesError(f"Недопустимое значение: {value}")


def _canonical_skill(value: str) -> str:
    return _canonical_option(value, SKILL_ABILITIES)


def ability_generation_options() -> dict[str, Any]:
    return {
        "score_range": {"min": 3, "max": 18},
        "methods": [
            {
                "key": "point_buy",
                "label": "Покупка очков",
                "budget": POINT_BUY_BUDGET,
                "min": POINT_BUY_MIN,
                "max": POINT_BUY_MAX,
                "costs": {str(score): cost for score, cost in POINT_BUY_COSTS.items()},
            },
            {
                "key": "standard_array",
                "label": "Стандартный массив",
                "values": list(STANDARD_ARRAY),
            },
            {
                "key": "roll_4d6",
                "label": "Бросок 4d6 (без худшего)",
                "dice": {
                    "count": ROLL_STAT_DICE_COUNT,
                    "sides": ROLL_STAT_DICE_SIDES,
                    "drop_lowest": ROLL_STAT_DICE_DROP_LOWEST,
                },
            },
            {"key": "manual", "label": "Вручную"},
        ],
    }


def _class_feature_level(
    rules: RulesIndex,
    character_class: str,
    keyword: str,
) -> int | None:
    table = rules.get("resource_table", f"{character_class} Features")
    if table is None:
        return None
    rows = table.properties.get("rows") or []
    needle = keyword.casefold()
    levels: list[int] = []
    for row in rows:
        if not row:
            continue
        try:
            row_level = int(str(row[0]).strip())
        except ValueError:
            continue
        if any(needle in str(cell).casefold() for cell in row):
            levels.append(row_level)
    return min(levels) if levels else None


def _class_language_grants(character_class: str) -> dict[str, Any]:
    grants = CLASS_LANGUAGE_GRANTS.get(character_class, {})
    fixed = [
        {"language": language, "level": level}
        for language, level in grants.get("fixed", ())
    ]
    choices = [
        {"count": count, "level": level}
        for level, count in grants.get("choices", ())
    ]
    return {
        "fixed_languages": fixed,
        "extra_language_choices": choices,
    }


def _background_origin_feat_key(
    rules: RulesIndex,
    background_props: dict[str, Any],
) -> str | None:
    raw = background_props.get("feat")
    if not raw:
        return None
    base_name = re.sub(r"\s*\(.*\)\s*$", "", str(raw)).strip()
    if not base_name:
        return None
    try:
        return rules.canonical("feat", base_name)
    except CharacterRulesError:
        return None


def character_options(rules: RulesIndex) -> dict[str, Any]:
    species_rows = rules.list("species")
    class_rows = rules.list("class")
    background_rows = rules.list("background")
    return {
        "abilities": [
            {"key": key, "label": ABILITY_LABELS[key]} for key in ABILITIES
        ],
        "species": [
            {
                "name": row.key,
                "speed": row.properties.get("speed", 30),
                "darkvision": row.properties.get("darkvision", 0),
                "bonus_origin_feat": (
                    ORIGIN_FEAT_TRAIT in row.properties.get("traits", [])
                ),
            }
            for row in species_rows
        ],
        "classes": [
            {
                "name": row.key,
                "hit_die": row.properties["hit_die"],
                "saving_throws": list(row.properties["saving_throws"]),
                "skill_choices": list(row.properties["skill_choices"]),
                "skill_count": row.properties["skill_count"],
                "fighting_style_level": _class_feature_level(
                    rules, row.key, "Fighting Style"
                ),
                "asi_levels": asi_levels(rules, row.key),
                **_class_language_grants(row.key),
            }
            for row in class_rows
        ],
        "backgrounds": [
            {
                "name": row.key,
                "skills": list(row.properties["skills"]),
                "ability_scores": list(row.properties["ability_scores"]),
                "feat": row.properties.get("feat"),
                "origin_feat": _background_origin_feat_key(
                    rules, row.properties
                ),
            }
            for row in background_rows
        ],
        "subspecies": [
            {
                "key": row.key,
                "name": row.name,
                "parent_key": row.properties.get("parent_key"),
                "speed": row.properties.get("effects", {}).get("speed"),
                "darkvision": row.properties.get("effects", {}).get("darkvision"),
                "resistances": list(
                    row.properties.get("effects", {}).get("resistances", [])
                ),
            }
            for row in rules.list("subspecies")
        ],
        "subclasses": [
            {
                "key": row.key,
                "name": row.name,
                "parent_key": row.properties.get("parent_key"),
                "level_requirement": row.properties.get("level_requirement", 3),
            }
            for row in rules.list("subclass")
        ],
        "feats": [
            {
                "key": row.key,
                "name": row.name,
                "category": row.properties.get("feat_category"),
                "level_requirement": row.properties.get("level_requirement", 1),
                "prerequisites": row.properties.get("prerequisites"),
                "repeatable": row.properties.get("repeatable", False),
                **feat_api_details(row),
            }
            for row in rules.list("feat")
        ],
        "conditions": [
            {
                "key": row.key,
                "name": row.name,
                "name_ru": row.name_ru,
                "effects": row.properties.get("effects", {}),
            }
            for row in rules.list("condition")
        ],
        "spell_slot_tables": {
            row.key: {
                "columns": list(row.properties.get("columns", [])),
                "rows": [list(row) for row in row.properties.get("rows", [])],
            }
            for row in rules.list("spell_slot_table")
        },
        "language_rules": {
            "fixed": ["Common"],
            "standard": [
                language
                for language in STANDARD_LANGUAGES
                if language != "Common"
            ],
            "rare": list(RARE_LANGUAGE_KEYS.values()),
            "standard_choices": STANDARD_LANGUAGE_CHOICES,
        },
        "skills": [
            {"name": name, "ability": ability}
            for name, ability in sorted(SKILL_ABILITIES.items())
        ],
        "level": {"min": 1, "max": 20},
        "background_ability_bonus": {
            "max_score": BACKGROUND_BONUS_MAX_SCORE,
            "modes": [
                {
                    "key": mode["key"],
                    "label": mode["label"],
                    "values": list(mode["values"]),
                }
                for mode in BACKGROUND_BONUS_MODES
            ],
        },
        "ability_generation": ability_generation_options(),
        "starting_equipment": {
            "classes": {
                row.key: {
                    "items": list(row.properties.get("starting_equipment", [])),
                    "currency": dict(
                        row.properties.get("starting_currency", {})
                    ),
                }
                for row in class_rows
            },
            "backgrounds": {
                row.key: {
                    "items": list(row.properties.get("starting_equipment", [])),
                    "currency": dict(
                        row.properties.get("starting_currency", {})
                    ),
                }
                for row in background_rows
            },
        },
    }


def _read_skill_proficiencies(data: dict[str, Any]) -> list[str]:
    raw = data.get("skill_proficiencies", data.get("skills", []))
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise CharacterRulesError("Навыки персонажа должны быть списком строк")
    return raw


def _validate_skills(
    character_class: str,
    background: str,
    data: dict[str, Any],
    rules: RulesIndex,
) -> list[str]:
    skills: list[str] = []
    seen: set[str] = set()
    for raw_skill in _read_skill_proficiencies(data):
        skill = _canonical_skill(raw_skill)
        if skill in seen:
            raise CharacterRulesError(f"Навык {skill} указан дважды")
        seen.add(skill)
        skills.append(skill)

    background_skills = list(
        rules.require("background", background).properties["skills"]
    )
    background_set = set(background_skills)
    class_props = rules.require("class", character_class).properties
    class_choices = set(class_props["skill_choices"])
    allowed = background_set | class_choices
    class_selected: list[str] = []
    for skill in skills:
        if skill not in allowed:
            raise CharacterRulesError(
                f"Навык {skill} недоступен для {character_class} / {background}"
            )
        if skill not in background_set and skill not in class_selected:
            class_selected.append(skill)

    max_class_skills = class_props["skill_count"]
    if len(class_selected) > max_class_skills:
        raise CharacterRulesError(
            f"{character_class} может выбрать не более {max_class_skills} классовых навыков"
        )

    result = list(background_skills)
    for skill in class_selected:
        if skill not in result:
            result.append(skill)
    return result


def _derive_max_hp(
    level: int,
    hit_die: int,
    constitution_modifier: int,
    *,
    bonus_per_level: int = 0,
) -> int:
    level_one = max(1, hit_die + constitution_modifier)
    per_level = max(1, hit_die // 2 + 1 + constitution_modifier)
    return level_one + per_level * (level - 1) + bonus_per_level * level


def _species_hp_bonus_per_level(species_props: dict[str, Any]) -> int:
    traits = species_props.get("traits")
    if isinstance(traits, list) and "Dwarven Toughness" in traits:
        return 2
    return 0


def _canonical_ability_score_method(value: str) -> str:
    return _canonical_option(value, ABILITY_SCORE_METHODS)


def _read_stored_background_bonus(data: Any) -> dict[str, int]:
    if not isinstance(data, dict):
        return {}
    raw = data.get("background_ability_bonus")
    if not isinstance(raw, dict):
        return {}
    bonus: dict[str, int] = {}
    for ability in ABILITIES:
        value = raw.get(ability)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2:
            bonus[ability] = value
    return bonus


def _validate_background_ability_bonus(
    background: str,
    raw: Any,
    rules: RulesIndex,
) -> dict[str, int]:
    if not isinstance(raw, dict):
        raise CharacterRulesError(
            "Бонусы характеристик от предыстории должны быть объектом"
        )
    allowed = set(rules.require("background", background).properties["ability_scores"])
    bonus: dict[str, int] = {}
    for key, value in raw.items():
        if key not in ABILITIES:
            raise CharacterRulesError(
                f"Неизвестная характеристика в бонусе предыстории: {key}"
            )
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not 0 <= value <= 2
        ):
            raise CharacterRulesError(
                "Бонус характеристики от предыстории должен быть от 0 до 2"
            )
        if value > 0 and key not in allowed:
            raise CharacterRulesError(
                f"Предыстория {background} не даёт бонус к характеристике "
                f"{ABILITY_LABELS[key]}"
            )
        bonus[key] = value

    positive = sorted(score for score in bonus.values() if score > 0)
    if positive not in ([1, 1, 1], [1, 2]):
        raise CharacterRulesError(
            f"Бонусы предыстории {background}: выберите +2/+1 или +1/+1/+1"
        )
    return {ability: bonus.get(ability, 0) for ability in ABILITIES}


def _validate_ability_scores(
    method: str,
    scores: dict[str, int],
) -> None:
    if method in ("manual", "roll_4d6"):
        return

    if method == "standard_array":
        if sorted(scores.values()) != sorted(STANDARD_ARRAY):
            raise CharacterRulesError(
                "Стандартный массив требует ровно значения 15, 14, 13, 12, 10, 8"
            )
        return

    if method == "point_buy":
        total = 0
        for ability, score in scores.items():
            if not POINT_BUY_MIN <= score <= POINT_BUY_MAX:
                raise CharacterRulesError(
                    f"При покупке очков {ABILITY_LABELS[ability]} "
                    f"должна быть от {POINT_BUY_MIN} до {POINT_BUY_MAX}"
                )
            total += POINT_BUY_COSTS[score]
        if total > POINT_BUY_BUDGET:
            raise CharacterRulesError(
                f"Перерасход очков характеристик: {total} из {POINT_BUY_BUDGET}"
            )


def _resolve_ability_score_method(
    values: dict[str, Any],
    *,
    existing: Any | None,
    existing_method: str | None,
    scores: dict[str, int],
) -> str | None:
    method = values.get("ability_score_method", existing_method)
    if method is None:
        if existing is None:
            raise CharacterRulesError("Укажите метод генерации характеристик")
        if any(ability in values for ability in ABILITIES):
            raise CharacterRulesError("Укажите метод генерации характеристик")
        return None

    method = _canonical_ability_score_method(str(method))
    _validate_ability_scores(method, scores)
    return method


def _stored_selections(existing_data: Any) -> dict[str, Any]:
    if not isinstance(existing_data, dict):
        return {}
    stored = existing_data.get("rule_options")
    if not isinstance(stored, dict):
        return {}
    return {
        "subspecies": stored.get("subspecies"),
        "subclass": stored.get("subclass"),
        "feats": _string_list(
            stored.get("feats"),
            "Черты персонажа должны быть списком строк",
            max_items=MAX_SELECTED_FEATS,
        ),
        "languages": _string_list(
            stored.get("languages"), "Языки персонажа должны быть списком строк"
        ),
        "asi_allocations": stored.get("asi_allocations"),
    }


def _read_rule_selections(
    data: dict[str, Any],
    *,
    existing_data: Any,
) -> dict[str, Any]:
    raw = data.get("rule_selections")
    if raw is not None and not isinstance(raw, dict):
        raise CharacterRulesError("Выборы правил должны быть объектом")
    merged = _stored_selections(existing_data)
    if isinstance(raw, dict):
        merged.update(raw)
    return merged


def _string_list(
    raw: Any,
    message: str,
    *,
    max_items: int = 64,
    max_length: int = 120,
) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise CharacterRulesError(message)
    if len(raw) > max_items:
        raise CharacterRulesError(f"{message}: не более {max_items} значений")
    if any(len(item) > max_length for item in raw):
        raise CharacterRulesError(
            f"{message}: значение длиннее {max_length} символов"
        )
    return raw


def _canonical_languages(raw: Any) -> list[str]:
    languages: list[str] = []
    for value in _string_list(
        raw, "Языки персонажа должны быть списком строк"
    ):
        key = LANGUAGE_KEYS.get(value.strip().casefold())
        if key is None:
            raise CharacterRulesError(f"Недопустимый язык: {value}")
        if key not in languages:
            languages.append(key)
    return languages


def _class_fixed_languages(
    character_class: str,
    level: int,
) -> list[str]:
    grants = CLASS_LANGUAGE_GRANTS.get(character_class, {})
    fixed = ["Common"]
    for language, required_level in grants.get("fixed", ()):
        if level >= required_level and language not in fixed:
            fixed.append(language)
    return fixed


def _class_extra_language_choices(
    character_class: str,
    level: int,
) -> int:
    grants = CLASS_LANGUAGE_GRANTS.get(character_class, {})
    return sum(
        count
        for required_level, count in grants.get("choices", ())
        if level >= required_level
    )


def _validate_languages(
    raw: Any,
    *,
    character_class: str,
    level: int,
) -> list[str]:
    selected = _canonical_languages(raw)
    fixed = _class_fixed_languages(character_class, level)
    extra_choices = _class_extra_language_choices(character_class, level)
    chosen = [language for language in selected if language not in fixed]
    rare = [
        language
        for language in chosen
        if language.casefold() in RARE_LANGUAGE_KEYS
    ]
    max_choices = STANDARD_LANGUAGE_CHOICES + extra_choices
    if len(chosen) > max_choices:
        raise CharacterRulesError(
            f"Можно выбрать не более {max_choices} языков"
        )
    if len(rare) > extra_choices:
        raise CharacterRulesError(
            "Редкие языки недоступны без соответствующей классовой "
            "особенности"
        )
    return [*fixed, *chosen]


def _class_has_feature(
    rules: RulesIndex,
    character_class: str,
    keyword: str,
    *,
    level: int,
) -> bool:
    required_level = _class_feature_level(rules, character_class, keyword)
    return required_level is not None and level >= required_level


def _check_feat_prerequisites(
    feat_name: str,
    prerequisites: str | None,
    *,
    scores: dict[str, int],
    rules: RulesIndex,
    character_class: str,
    level: int,
) -> None:
    if not prerequisites:
        return
    remaining = prerequisites
    ability_pattern = (
        r"(?:Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma)"
    )
    for match in re.finditer(
        rf"({ability_pattern}(?:\s+or\s+{ability_pattern})*)\s+(\d+)\+",
        prerequisites,
    ):
        abilities = [
            ability.casefold()
            for ability in re.findall(
                r"Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma",
                match.group(1),
            )
        ]
        required = int(match.group(2))
        if max(scores.get(ability, 0) for ability in abilities) < required:
            raise CharacterRulesError(
                f"Черта {feat_name} требует одну из характеристик "
                f"({', '.join(ABILITY_LABELS[ability] for ability in abilities)}) "
                f"{required}+"
            )
        remaining = remaining.replace(match.group(0), " ")

    remaining = re.sub(r"Level\s+\d+\+", " ", remaining, flags=re.IGNORECASE)

    feature_checks = (
        (r"Fighting Style Feature", "Fighting Style"),
        (r"Spellcasting Feature", "Spellcasting"),
    )
    for pattern, keyword in feature_checks:
        if re.search(pattern, remaining, flags=re.IGNORECASE):
            if not _class_has_feature(
                rules, character_class, keyword, level=level
            ):
                raise CharacterRulesError(
                    f"Черта {feat_name} требует особенность "
                    f"«{keyword}», недоступную классу {character_class} "
                    f"на уровне {level}"
                )
            remaining = re.sub(pattern, " ", remaining, flags=re.IGNORECASE)

    leftover = re.sub(r"[\s,;()]+", "", remaining)
    if leftover:
        raise CharacterRulesError(
            f"Черта {feat_name} имеет неподдерживаемое условие: {prerequisites}"
        )


def build_character_values(
    values: dict[str, Any],
    *,
    rules: RulesIndex,
    existing: Any | None = None,
) -> dict[str, Any]:
    existing_method: str | None = None
    existing_bonus: dict[str, int] = {}
    existing_data: Any = None
    base: dict[str, Any] = {}
    if existing is not None:
        existing_data = getattr(existing, "data", None)
        if isinstance(existing_data, dict):
            existing_method = existing_data.get("ability_score_method")
            existing_bonus = _read_stored_background_bonus(existing_data)
        for field in (
            "name",
            "level",
            "species",
            "character_class",
            "background",
            *ABILITIES,
            "notes",
            "data",
        ):
            base[field] = getattr(existing, field)
    base.update(values)

    for field in ("name", "species", "character_class", "background", *ABILITIES):
        if base.get(field) is None:
            raise CharacterRulesError(f"Поле {field} обязательно")

    level = base["level"]
    if not isinstance(level, int) or not 1 <= level <= 20:
        raise CharacterRulesError("Уровень должен быть от 1 до 20")

    species = rules.canonical("species", str(base["species"]))
    character_class = rules.canonical("class", str(base["character_class"]))
    background = rules.canonical("background", str(base["background"]))
    species_props = rules.require("species", species).properties
    class_props = rules.require("class", character_class).properties
    background_props = rules.require("background", background).properties

    if "background_ability_bonus" in values:
        background_bonus = _validate_background_ability_bonus(
            background, values["background_ability_bonus"], rules
        )
    elif existing is None:
        raise CharacterRulesError(
            "Укажите бонусы характеристик от предыстории"
        )
    elif existing.background != background:
        raise CharacterRulesError(
            "Укажите бонусы характеристик для новой предыстории"
        )
    elif not any(existing_bonus.values()):
        background_bonus = {ability: 0 for ability in ABILITIES}
    else:
        background_bonus = _validate_background_ability_bonus(
            background, existing_bonus, rules
        )

    incoming_data = base.get("data")
    if incoming_data is None:
        incoming = {}
    elif isinstance(incoming_data, dict):
        incoming = dict(incoming_data)
    else:
        raise CharacterRulesError("Поле data должно быть объектом")
    if existing is not None and isinstance(existing_data, dict):
        data = dict(existing_data)
        data.update(incoming)
    else:
        data = incoming
    selections = _read_rule_selections(
        data, existing_data=existing_data
    )

    subspecies = None
    subspecies_key: str | None = None
    raw_subspecies = selections.get("subspecies")
    if raw_subspecies:
        subspecies_key = rules.canonical("subspecies", str(raw_subspecies))
        subspecies = rules.require(
            "subspecies", subspecies_key, label="подвид"
        )
        if subspecies.properties.get("parent_key") != species:
            raise CharacterRulesError(
                f"Подвид {subspecies_key} не относится к виду {species}"
            )
        required_level = subspecies.properties.get("level_requirement", 1)
        if level < required_level:
            raise CharacterRulesError(
                f"Подвид {subspecies_key} доступен с уровня {required_level}"
            )

    subclass_key: str | None = None
    raw_subclass = selections.get("subclass")
    if raw_subclass:
        subclass_key = rules.canonical("subclass", str(raw_subclass))
        subclass = rules.require(
            "subclass", subclass_key, label="подкласс"
        )
        if subclass.properties.get("parent_key") != character_class:
            raise CharacterRulesError(
                f"Подкласс {subclass_key} не относится к классу {character_class}"
            )
        required_level = subclass.properties.get("level_requirement", 3)
        if level < required_level:
            raise CharacterRulesError(
                f"Подкласс {subclass_key} доступен с уровня {required_level}"
            )

    background_feature = background_props.get("feat")
    background_feat_key = _background_origin_feat_key(rules, background_props)
    can_choose_origin_feat = (
        ORIGIN_FEAT_TRAIT in species_props.get("traits", [])
    )
    parsed_feats: list[tuple[str, Any]] = []
    seen_feats: set[str] = set()
    for raw_feat in _string_list(
        selections.get("feats"),
        "Черты персонажа должны быть списком строк",
        max_items=MAX_SELECTED_FEATS,
    ):
        feat_key = rules.canonical("feat", raw_feat)
        feat = rules.require("feat", feat_key, label="черта")
        repeatable = bool(feat.properties.get("repeatable"))
        if feat_key in seen_feats and not repeatable:
            raise CharacterRulesError(f"Черта {feat_key} указана дважды")
        seen_feats.add(feat_key)
        parsed_feats.append((feat_key, feat))

    feat_keys: list[str] = []
    origin_feats_selected = 0
    background_feat_matched = False
    fighting_styles_selected = 0
    general_feats_selected = 0
    asi_selected = 0
    for feat_key, feat in parsed_feats:
        category = feat.properties.get("feat_category")
        if category == "Origin":
            if feat_key == background_feat_key and not background_feat_matched:
                background_feat_matched = True
            else:
                if not can_choose_origin_feat:
                    raise CharacterRulesError(
                        f"Черта происхождения {feat_key} недоступна: "
                        f"предыстория {background} даёт "
                        f"«{background_feature or '—'}», а вид {species} "
                        "не даёт дополнительную черту происхождения"
                    )
                origin_feats_selected += 1
                if origin_feats_selected > 1:
                    raise CharacterRulesError(
                        "Можно выбрать только одну дополнительную черту "
                        "происхождения"
                    )
        if category == "Fighting Style":
            fighting_styles_selected += 1
            if fighting_styles_selected > 1:
                raise CharacterRulesError(
                    "Можно выбрать только один боевой стиль"
                )
        if category == "General":
            general_feats_selected += 1
        if feat_key == ASI_FEAT_KEY:
            asi_selected += 1
        required_level = feat.properties.get("level_requirement", 1)
        if level < required_level:
            raise CharacterRulesError(
                f"Черта {feat_key} доступна с уровня {required_level}"
            )
        feat_keys.append(feat_key)

    general_feat_slots = available_asi_slots(
        rules,
        character_class=character_class,
        level=level,
    )
    if general_feats_selected > general_feat_slots:
        raise CharacterRulesError(
            f"Количество общих черт ({general_feats_selected}) превышает "
            "число слотов Ability Score Improvement класса "
            f"{character_class} на уровне {level} "
            f"({general_feat_slots})"
        )

    allocations = normalize_asi_allocations(
        selections.get("asi_allocations"),
        expected_count=asi_selected,
    )
    feat_ability_bonus = aggregate_asi_bonuses(allocations)

    scores: dict[str, int] = {}
    base_scores: dict[str, int] = {}
    for ability in ABILITIES:
        if ability in values:
            final_score = values[ability]
        elif existing is not None:
            final_score = getattr(existing, ability)
        else:
            final_score = base[ability]
        if (
            not isinstance(final_score, int)
            or isinstance(final_score, bool)
            or not 3 <= final_score <= BACKGROUND_BONUS_MAX_SCORE
        ):
            raise CharacterRulesError(
                f"Характеристика {ABILITY_LABELS[ability]} с бонусами "
                f"должна быть от 3 до {BACKGROUND_BONUS_MAX_SCORE}"
            )
        base_score = (
            final_score
            - background_bonus[ability]
            - feat_ability_bonus[ability]
        )
        if not 3 <= base_score <= 18:
            raise CharacterRulesError(
                f"Характеристика {ABILITY_LABELS[ability]} до бонусов "
                "предыстории и черт должна быть от 3 до 18"
            )
        scores[ability] = final_score
        base_scores[ability] = base_score

    ability_score_method = _resolve_ability_score_method(
        values,
        existing=existing,
        existing_method=existing_method,
        scores=base_scores,
    )
    data.pop("ability_score_method", None)
    if ability_score_method is not None:
        data["ability_score_method"] = ability_score_method
    data["background_ability_bonus"] = background_bonus

    skill_proficiencies = _validate_skills(
        character_class, background, data, rules
    )

    for feat_key, feat in parsed_feats:
        _check_feat_prerequisites(
            feat_key,
            feat.properties.get("prerequisites"),
            scores=scores,
            rules=rules,
            character_class=character_class,
            level=level,
        )
        if feat_mechanics_status(feat.properties) == "deferred":
            raise CharacterRulesError(
                f"Черта {feat_key} пока не поддерживается механикой"
            )

    languages = _validate_languages(
        selections.get("languages"),
        character_class=character_class,
        level=level,
    )

    sub_effects = (
        dict(subspecies.properties.get("effects") or {})
        if subspecies is not None
        else {}
    )
    speed = int(sub_effects.get("speed", species_props.get("speed", 30)))
    darkvision = int(
        sub_effects.get("darkvision", species_props.get("darkvision", 0))
    )
    resistances = sorted(
        set(species_props.get("resistances", []))
        | set(sub_effects.get("resistances", []))
    )

    modifiers = {ability: ability_modifier(score) for ability, score in scores.items()}
    proficiency = proficiency_bonus(level)
    max_hp = _derive_max_hp(
        level,
        class_props["hit_die"],
        modifiers["constitution"],
        bonus_per_level=_species_hp_bonus_per_level(species_props),
    )
    armor_class = 10 + modifiers["dexterity"]

    skill_modifiers = {}
    for skill, ability in SKILL_ABILITIES.items():
        modifier = modifiers[ability]
        if skill in skill_proficiencies:
            modifier += proficiency
        skill_modifiers[skill] = modifier

    saving_throws = {}
    for ability in ABILITIES:
        modifier = modifiers[ability]
        if ability in class_props["saving_throws"]:
            modifier += proficiency
        saving_throws[ability] = modifier

    class_currency = class_props.get("starting_currency") or {}
    background_currency = background_props.get("starting_currency") or {}
    currency = {
        "gp": int(class_currency.get("gp", 0))
        + int(background_currency.get("gp", 0)),
        "sp": int(class_currency.get("sp", 0))
        + int(background_currency.get("sp", 0)),
        "cp": int(class_currency.get("cp", 0))
        + int(background_currency.get("cp", 0)),
    }

    tool_proficiencies: list[str] = []
    for tool in (
        class_props.get("tool_proficiencies"),
        background_props.get("tool_proficiency"),
    ):
        if tool and tool not in tool_proficiencies:
            tool_proficiencies.append(tool)

    effective_feats = effective_feat_keys(feat_keys, background_feat_key)
    feat_effects = aggregate_feat_effects(rules, effective_feats)

    passive_effects = {
        "speed": speed,
        "darkvision": darkvision,
        "resistances": resistances,
        "languages": languages,
        "weapon_proficiencies": class_props.get("weapon_proficiencies"),
        "armor_training": class_props.get("armor_training"),
        "tool_proficiencies": tool_proficiencies,
        "background_feature": background_props.get("feat"),
        "subclass": subclass_key,
        "feats": effective_feats,
        "feat_effects": feat_effects,
    }

    passive_skills = {
        skill: 10 + modifier for skill, modifier in skill_modifiers.items()
    }

    data.pop("skills", None)
    data.pop("rule_selections", None)
    data.pop("rule_options", None)
    data.pop("currency", None)
    data.pop("passive_effects", None)
    data.pop("passive_skills", None)
    data.pop("hit_dice", None)
    data.pop("spell_slots", None)
    data.pop("class_resources", None)
    data.pop("rage", None)
    data.pop("dodge", None)
    data.pop("concentration", None)
    data.pop("death_saves", None)
    data.pop("feat_ability_bonuses", None)
    data.pop("asi_allocations", None)

    previous_data = existing_data if isinstance(existing_data, dict) else {}
    class_changed = (
        existing is None
        or str(getattr(existing, "character_class", "") or "") != character_class
    )

    hit_die = int(class_props["hit_die"])
    previous_hit_dice = previous_data.get("hit_dice")
    if (
        not class_changed
        and isinstance(previous_hit_dice, dict)
        and previous_hit_dice.get("die") == hit_die
        and isinstance(previous_hit_dice.get("remaining"), int)
    ):
        hit_dice_remaining = min(max(previous_hit_dice["remaining"], 0), level)
    else:
        hit_dice_remaining = level
    data["hit_dice"] = {
        "die": hit_die,
        "total": level,
        "remaining": hit_dice_remaining,
    }

    progression = SPELL_SLOT_PROGRESSIONS.get(character_class)
    if progression is None:
        data["spell_slots"] = None
    else:
        slot_table = rules.get("spell_slot_table", progression)
        slot_rows = (
            slot_table.properties.get("rows") if slot_table is not None else []
        )
        level_row = next(
            (
                row
                for row in slot_rows
                if row and str(row[0]).strip() == str(level)
            ),
            None,
        )
        if progression == "warlock":
            total = int(level_row[1]) if level_row and len(level_row) > 1 else 0
            slot_level = (
                int(level_row[2]) if level_row and len(level_row) > 2 else 1
            )
            previous_slots = previous_data.get("spell_slots")
            remaining = total
            if (
                not class_changed
                and isinstance(previous_slots, dict)
                and previous_slots.get("progression") == "warlock"
                and isinstance(previous_slots.get("total"), int)
                and isinstance(previous_slots.get("remaining"), int)
            ):
                remaining = min(
                    max(
                        previous_slots["remaining"]
                        + max(total - previous_slots["total"], 0),
                        0,
                    ),
                    total,
                )
            data["spell_slots"] = {
                "progression": "warlock",
                "total": total,
                "remaining": remaining,
                "slot_level": slot_level,
            }
        else:
            columns = (
                slot_table.properties.get("columns") if slot_table else []
            )
            spell_levels = [
                int(column.removeprefix("slots_"))
                for column in columns[1:]
                if str(column).startswith("slots_")
            ]
            previous_slots = previous_data.get("spell_slots")
            previous_valid = (
                not class_changed
                and isinstance(previous_slots, dict)
                and previous_slots.get("progression") == progression
                and isinstance(previous_slots.get("slots"), dict)
            )
            slots: dict[str, dict[str, int]] = {}
            for offset, spell_level in enumerate(spell_levels):
                total = (
                    int(level_row[offset + 1])
                    if level_row and offset + 1 < len(level_row)
                    else 0
                )
                if total <= 0:
                    continue
                remaining = total
                if previous_valid:
                    previous_entry = previous_slots["slots"].get(
                        str(spell_level)
                    )
                    if isinstance(previous_entry, dict) and isinstance(
                        previous_entry.get("total"), int
                    ) and isinstance(previous_entry.get("remaining"), int):
                        remaining = min(
                            max(
                                previous_entry["remaining"]
                                + max(total - previous_entry["total"], 0),
                                0,
                            ),
                            total,
                        )
                slots[str(spell_level)] = {
                    "total": total,
                    "remaining": remaining,
                }
            data["spell_slots"] = {"progression": progression, "slots": slots}

    level_changed = (
        existing is None
        or int(getattr(existing, "level", 0) or 0) != level
    )
    data["class_resources"] = preserve_remaining(
        compute_class_resources(
            rules,
            character_class=character_class,
            level=level,
            charisma_mod=modifiers["charisma"],
        ),
        previous_data.get("class_resources"),
        class_changed=class_changed or level_changed,
    )
    data["rage"] = validate_rage(previous_data.get("rage"))
    data["dodge"] = validate_dodge(previous_data.get("dodge"))

    previous_concentration = previous_data.get("concentration")
    data["concentration"] = (
        previous_concentration
        if isinstance(previous_concentration, dict)
        and isinstance(previous_concentration.get("catalog_item_id"), str)
        else None
    )

    previous_death_saves = previous_data.get("death_saves")
    death_saves: dict[str, Any] = {
        "successes": 0,
        "failures": 0,
        "stable": False,
        "dead": False,
    }
    if isinstance(previous_death_saves, dict) and all(
        isinstance(previous_death_saves.get(key), int)
        and not isinstance(previous_death_saves.get(key), bool)
        and 0 <= previous_death_saves[key] <= 3
        for key in ("successes", "failures")
    ) and isinstance(previous_death_saves.get("stable"), bool) and isinstance(
        previous_death_saves.get("dead"), bool
    ):
        death_saves = {
            "successes": previous_death_saves["successes"],
            "failures": previous_death_saves["failures"],
            "stable": previous_death_saves["stable"],
            "dead": previous_death_saves["dead"],
        }
    data["death_saves"] = death_saves

    data["rule_options"] = {
        "species": species,
        "subspecies": subspecies_key,
        "background": background,
        "class": character_class,
        "subclass": subclass_key,
        "feats": feat_keys,
        "languages": languages,
        "asi_allocations": allocations,
    }
    data["feat_ability_bonuses"] = feat_ability_bonus
    data["currency"] = currency
    data["passive_effects"] = passive_effects
    initiative_bonus = modifiers["dexterity"]
    if feat_effects.get("initiative_proficiency") is True:
        initiative_bonus += proficiency
    data.update(
        {
            "ability_modifiers": modifiers,
            "proficiency_bonus": proficiency,
            "initiative": initiative_bonus,
            "passive_perception": passive_skills["Perception"],
            "passive_skills": passive_skills,
            "skill_proficiencies": skill_proficiencies,
            "skill_modifiers": skill_modifiers,
            "saving_throws": saving_throws,
            "species_speed": speed,
            "darkvision": darkvision,
        }
    )

    result = {
        "name": base["name"],
        "level": level,
        "species": species,
        "character_class": character_class,
        "background": background,
        **scores,
        "max_hp": max_hp,
        "armor_class": armor_class,
        "speed": speed,
        "notes": base.get("notes"),
        "data": data,
    }

    current_hp = values.get("current_hp")
    if current_hp is None:
        current_hp = (
            existing.current_hp
            if existing is not None and existing.current_hp <= max_hp
            else max_hp
        )
    if current_hp > max_hp:
        raise CharacterRulesError(
            f"Текущие хиты не могут превышать максимум ({max_hp})"
        )
    result["current_hp"] = current_hp
    return result
