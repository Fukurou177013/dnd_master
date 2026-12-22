from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.rules.character_options import (
    ABILITIES,
    ABILITY_LABELS,
    SKILL_ABILITIES,
)
from app.rules.conditions import (
    condition_roll_mode,
    perception_auto_fail,
    save_auto_fail,
    validate_condition_key,
    validate_duration,
)
from app.rules.intent import (
    ABILITY_CATEGORIES,
    SKILL_CATEGORIES,
    TOOL_ABILITIES,
    TOOL_CATEGORIES,
    TOOL_SKILLS,
    TurnIntent,
)

DIFFICULTY_CLASSES: dict[str, int] = {
    "very_easy": 5,
    "easy": 10,
    "medium": 15,
    "hard": 20,
    "very_hard": 25,
}

DIFFICULTY_LABELS_RU: dict[str, str] = {
    "very_easy": "очень лёгкая",
    "easy": "лёгкая",
    "medium": "средняя",
    "hard": "сложная",
    "very_hard": "очень сложная",
}

CHECK_MODES = ("normal", "advantage", "disadvantage")

GNOMISH_CUNNING_ABILITIES = frozenset({
    "intelligence",
    "wisdom",
    "charisma",
})


def has_gnomish_cunning_save(species: Any, ability: str) -> bool:
    return (
        isinstance(species, str)
        and species == "Gnome"
        and isinstance(ability, str)
        and ability in GNOMISH_CUNNING_ABILITIES
    )

SKILL_LABELS_RU: dict[str, str] = {
    "Acrobatics": "Акробатика",
    "Animal Handling": "Уход за животными",
    "Arcana": "Магия",
    "Athletics": "Атлетика",
    "Deception": "Обман",
    "History": "История",
    "Insight": "Проницательность",
    "Intimidation": "Запугивание",
    "Investigation": "Расследование",
    "Medicine": "Медицина",
    "Nature": "Природа",
    "Perception": "Восприятие",
    "Performance": "Выступление",
    "Persuasion": "Убеждение",
    "Religion": "Религия",
    "Sleight of Hand": "Ловкость рук",
    "Stealth": "Скрытность",
    "Survival": "Выживание",
}

TOOL_LABELS_RU: dict[str, str] = {
    "Thieves' Tools": "Воровские инструменты",
    "Herbalism Kit": "Набор травника",
    "Calligrapher's Supplies": "Писчие принадлежности",
}

DIFFICULTY_BY_CATEGORY: dict[str, str] = {
    "physical": "medium",
    "investigative": "medium",
    "social": "medium",
}

ACTION_CATEGORIES = ("physical", "investigative", "social", "combat", "magic")
HIDE_DIFFICULTY = "medium"


@dataclass(frozen=True)
class CheckDecision:
    kind: str
    ability: str
    skill: str | None
    tool: str | None
    category: str | None
    check_key: str
    difficulty: str | None
    dc: int
    dc_source: str
    mode: str
    mode_source: str | None
    opposition: dict[str, Any] | None
    label: str
    contest: str | None = None
    auto_fail: bool = False


def _valid_dc(value: Any) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 5 <= value <= 30
    )


def _valid_int(value: Any, minimum: int, maximum: int) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and minimum <= value <= maximum
    )


def clamp_hidden_total(value: Any) -> int | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return max(5, min(value, 30))


def _validate_override(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict) or not value:
        return None
    if not set(value) <= {"dc", "difficulty", "mode"}:
        return None
    cleaned: dict[str, Any] = {}
    if "dc" in value:
        if not _valid_dc(value["dc"]):
            return None
        cleaned["dc"] = value["dc"]
    if "difficulty" in value:
        if value["difficulty"] not in DIFFICULTY_CLASSES:
            return None
        cleaned["difficulty"] = value["difficulty"]
    if "mode" in value:
        if value["mode"] not in CHECK_MODES:
            return None
        cleaned["mode"] = value["mode"]
    return cleaned


def _validate_opposition(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    name = value.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        return None
    passive = value.get("passive_perception")
    if not _valid_int(passive, -10, 60):
        return None
    modifier = value.get("perception_modifier")
    if not _valid_int(modifier, -20, 30):
        return None
    active = value.get("active", False)
    if not isinstance(active, bool):
        return None
    return {
        "name": name.strip(),
        "passive_perception": passive,
        "perception_modifier": modifier,
        "active": active,
    }


def _valid_creature(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    creature_id = value.get("id")
    if not isinstance(creature_id, str) or not creature_id.strip():
        return None
    name = value.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        return None
    hp = value.get("hp")
    max_hp = value.get("max_hp")
    ac = value.get("ac")
    if not (
        _valid_int(hp, 0, 10000)
        and _valid_int(max_hp, 1, 10000)
        and _valid_int(ac, 0, 40)
    ):
        return None
    temp_hp = value.get("temp_hp", 0)
    if not _valid_int(temp_hp, 0, 10000):
        temp_hp = 0
    initiative_bonus = value.get("initiative_bonus", 0)
    if not _valid_int(initiative_bonus, -10, 30):
        initiative_bonus = 0
    initiative = value.get("initiative")
    if not isinstance(initiative, dict):
        initiative = None
    conditions = value.get("conditions")
    if not isinstance(conditions, dict):
        conditions = {}
    else:
        conditions = _valid_creature_conditions(conditions)
    uses_left = value.get("uses_left")
    if not isinstance(uses_left, dict):
        uses_left = {}
    else:
        uses_left = {
            str(name).strip(): count
            for name, count in uses_left.items()
            if isinstance(name, str)
            and name.strip()
            and isinstance(count, int)
            and not isinstance(count, bool)
            and 0 <= count <= 99
        }
    return {
        "id": creature_id,
        "key": value.get("key") if isinstance(value.get("key"), str) else None,
        "name": name.strip(),
        "is_monster": bool(value.get("is_monster", True)),
        "ac": ac,
        "hp": hp,
        "max_hp": max_hp,
        "temp_hp": temp_hp,
        "initiative_bonus": initiative_bonus,
        "initiative": initiative,
        "conditions": conditions,
        "uses_left": uses_left,
        "dead": bool(value.get("dead", False)),
    }


def _valid_creature_conditions(
    raw: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Валидирует состояния существа: канонический ключ, источник,
    длительность. Невалидные записи отбрасываются (fail-closed)."""
    cleaned: dict[str, dict[str, Any]] = {}
    for condition_key, entry in raw.items():
        if not isinstance(condition_key, str) or not isinstance(entry, dict):
            continue
        try:
            canonical = validate_condition_key(condition_key)
            duration = validate_duration(entry.get("duration"))
        except (TypeError, ValueError):
            continue
        source = entry.get("source")
        if not isinstance(source, str) or not source.strip():
            continue
        level = entry.get("level")
        cleaned[canonical] = {
            "source": source.strip()[:200],
            "level": (
                level
                if isinstance(level, int)
                and not isinstance(level, bool)
                and 1 <= level <= 6
                else None
            ),
            "duration": duration,
            "applied_sequence": entry.get("applied_sequence"),
        }
    return cleaned


COMBAT_KINDS = ("character", "creature")
COMBAT_MAX_ROUNDS = 1000


def _valid_combat_entry(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    entity_id = value.get("id")
    if not isinstance(entity_id, str) or not entity_id.strip():
        return None
    kind = value.get("kind")
    if kind not in COMBAT_KINDS:
        return None
    name = value.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        return None
    d20 = value.get("d20")
    bonus = value.get("bonus")
    total = value.get("total")
    if not (
        _valid_int(d20, 1, 20)
        and _valid_int(bonus, -10, 30)
        and _valid_int(total, -9, 50)
    ):
        return None
    if d20 + bonus != total:
        return None
    return {
        "id": entity_id,
        "kind": kind,
        "name": name.strip(),
        "d20": d20,
        "bonus": bonus,
        "total": total,
    }


def _validate_combat(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    round_number = value.get("round")
    if not _valid_int(round_number, 1, COMBAT_MAX_ROUNDS):
        return None
    order = value.get("order")
    if not isinstance(order, list):
        return None
    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for entry in order:
        cleaned = _valid_combat_entry(entry)
        if cleaned is None or cleaned["id"] in seen_ids:
            return None
        seen_ids.add(cleaned["id"])
        entries.append(cleaned)
    return {"round": round_number, "order": entries}


def normalize_scene_state(raw: Any) -> dict[str, Any]:
    normalized: dict[str, Any] = {
        "dc_overrides": {},
        "opposition": None,
        "hidden_total": None,
        "creatures": {},
        "combat": None,
    }
    if not isinstance(raw, dict):
        return normalized
    overrides = raw.get("dc_overrides")
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if not isinstance(key, str) or not key.strip():
                continue
            cleaned = _validate_override(value)
            if cleaned is not None:
                normalized["dc_overrides"][key] = cleaned
    normalized["opposition"] = _validate_opposition(raw.get("opposition"))
    clamped_hidden_total = clamp_hidden_total(raw.get("hidden_total"))
    if clamped_hidden_total is not None:
        normalized["hidden_total"] = clamped_hidden_total
    creatures = raw.get("creatures")
    if isinstance(creatures, dict):
        for key, value in creatures.items():
            if not isinstance(key, str) or not key.strip():
                continue
            cleaned = _valid_creature(value)
            if cleaned is not None:
                normalized["creatures"][key] = cleaned
    normalized["combat"] = _validate_combat(raw.get("combat"))
    return normalized


def passive_value(modifier: int, mode: str = "normal") -> int:
    if mode == "advantage":
        return 10 + modifier + 5
    if mode == "disadvantage":
        return 10 + modifier - 5
    return 10 + modifier


def _canonical_ability(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().casefold()
    if normalized in ABILITIES:
        return normalized
    return None


def _canonical_skill(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().casefold()
    for skill in SKILL_ABILITIES:
        if skill.casefold() == normalized:
            return skill
    return None


def _resolve_check_spec(
    intent: TurnIntent,
) -> tuple[str, str, str | None, str | None, str, str | None] | None:
    key = (intent.check_key or "").strip()
    skill = _canonical_skill(intent.skill)
    ability = _canonical_ability(intent.ability)
    tool = intent.tool.strip() if isinstance(intent.tool, str) else None

    if key.startswith("save:"):
        ability_key = _canonical_ability(key[5:]) or ability
        if ability_key is None:
            return None
        return (
            "saving_throw",
            ability_key,
            None,
            None,
            f"save:{ability_key}",
            None,
        )
    if key == "action:hide" or (intent.contest and skill == "Stealth"):
        return (
            "skill",
            "dexterity",
            "Stealth",
            None,
            "action:hide",
            "hide",
        )
    if key.startswith("tool:") or tool:
        tool_name = key[5:].strip() if key.startswith("tool:") else tool
        if not tool_name:
            return None
        ability_key = _canonical_ability(ability) or TOOL_ABILITIES.get(tool_name)
        if ability_key is None:
            return None
        return (
            "tool",
            ability_key,
            None,
            tool_name,
            f"tool:{tool_name}",
            None,
        )
    if key.startswith("action:") and skill is not None:
        return (
            "skill",
            SKILL_ABILITIES[skill],
            skill,
            None,
            key,
            None,
        )
    if key.startswith("skill:") or skill is not None:
        skill_name = skill or _canonical_skill(key[6:])
        if skill_name is None:
            return None
        return (
            "skill",
            SKILL_ABILITIES[skill_name],
            skill_name,
            None,
            f"skill:{skill_name}",
            None,
        )
    if key.startswith("ability:") or ability is not None:
        ability_key = ability or _canonical_ability(key[8:])
        if ability_key is None:
            return None
        return (
            "ability",
            ability_key,
            None,
            None,
            f"ability:{ability_key}",
            None,
        )
    return None


def _check_label(
    kind: str,
    ability: str,
    skill: str | None,
    tool: str | None,
) -> str:
    ability_label = ABILITY_LABELS[ability]
    if kind == "skill" and skill:
        return f"{ability_label} · {SKILL_LABELS_RU[skill]}"
    if kind == "saving_throw":
        return f"Спасбросок: {ability_label}"
    if kind == "tool" and tool:
        return f"Инструмент: {TOOL_LABELS_RU.get(tool, tool)}"
    return f"Проверка: {ability_label}"


def _resolve_category(
    intent: TurnIntent,
    kind: str,
    ability: str,
    skill: str | None,
    tool: str | None,
) -> str | None:
    category = intent.category if intent.category in ACTION_CATEGORIES else None
    if category is not None:
        return category
    if kind == "skill" and skill:
        return SKILL_CATEGORIES.get(skill)
    if kind == "tool" and tool:
        return TOOL_CATEGORIES.get(tool, "physical")
    return ABILITY_CATEGORIES.get(ability)


def decide_check(
    intent: TurnIntent,
    scene_state: dict[str, Any] | None,
    character_data: dict[str, Any] | None,
    *,
    condition_flags: dict[str, Any] | None = None,
    raging: bool = False,
    dodging: bool = False,
    species: str | None = None,
) -> CheckDecision | None:
    if intent.kind != "check":
        return None
    spec = _resolve_check_spec(intent)
    if spec is None:
        return None
    kind, ability, skill, tool, check_key, contest = spec
    category = _resolve_category(intent, kind, ability, skill, tool)
    if category is None or category in {"combat", "magic"}:
        return None

    state = normalize_scene_state(scene_state)
    opposition = state["opposition"]
    hidden_total = state["hidden_total"]
    if (
        contest is None
        and kind == "skill"
        and skill == "Perception"
        and hidden_total is not None
    ):
        contest = "perceive"

    candidate_keys: list[str] = []
    if intent.check_key:
        candidate_keys.append(intent.check_key)
    if kind == "skill" and skill:
        specific_key = f"skill:{skill}"
    elif kind == "saving_throw":
        specific_key = f"save:{ability}"
    elif kind == "tool" and tool:
        specific_key = f"tool:{tool}"
    else:
        specific_key = f"ability:{ability}"
    for key in (specific_key, f"action:{category}"):
        if key not in candidate_keys:
            candidate_keys.append(key)

    override: dict[str, Any] | None = None
    for key in candidate_keys:
        candidate = state["dc_overrides"].get(key)
        if candidate is not None:
            override = candidate
            break

    dc: int | None = None
    difficulty: str | None = None
    dc_source: str | None = None
    override_mode: str | None = None

    if override is not None:
        if "dc" in override:
            dc = override["dc"]
            difficulty = override.get("difficulty")
            dc_source = "scene"
        elif "difficulty" in override:
            difficulty = override["difficulty"]
            dc = DIFFICULTY_CLASSES[difficulty]
            dc_source = "scene"
        if "mode" in override and override["mode"] != "normal":
            override_mode = override["mode"]

    if dc is None:
        if contest == "perceive" and hidden_total is not None:
            dc = hidden_total
            difficulty = None
            dc_source = "contest:passive"
        elif check_key == "action:hide":
            difficulty = HIDE_DIFFICULTY
            dc = DIFFICULTY_CLASSES[difficulty]
            dc_source = "rule:hide"
        else:
            tier = DIFFICULTY_BY_CATEGORY.get(category)
            if tier is None:
                return None
            difficulty = tier
            dc = DIFFICULTY_CLASSES[tier]
            dc_source = f"difficulty_table:{tier}"

    mode = "normal"
    mode_source: str | None = None
    advantage_sources: list[str] = []
    disadvantage_sources: list[str] = []
    if override_mode == "advantage":
        advantage_sources.append("scene")
    elif override_mode == "disadvantage":
        disadvantage_sources.append("scene")

    data = character_data if isinstance(character_data, dict) else {}
    tool_mode: str | None = None
    if kind == "tool" and tool:
        passive_effects = data.get("passive_effects") or {}
        tool_proficiencies = passive_effects.get("tool_proficiencies") or []
        tool_proficient = any(
            isinstance(item, str) and item.casefold() == tool.casefold()
            for item in tool_proficiencies
        )
        linked_skill = TOOL_SKILLS.get(tool)
        skill_proficiencies = data.get("skill_proficiencies") or []
        linked_skill_proficient = bool(
            linked_skill
            and any(
                isinstance(item, str) and item.casefold() == linked_skill.casefold()
                for item in skill_proficiencies
            )
        )
        if tool_proficient and linked_skill_proficient:
            tool_mode = "advantage"

    if tool_mode == "advantage":
        advantage_sources.append("tool_and_skill")

    flags = condition_flags if isinstance(condition_flags, dict) else {}
    if dodging:
        flags = {
            **flags,
            "advantage_on": sorted(
                set(flags.get("advantage_on") or ()) | {"saves_dex"}
            ),
        }
    roll_kind = "save" if kind == "saving_throw" else "check"
    condition_mode = condition_roll_mode(flags, kind=roll_kind, ability=ability)
    if condition_mode == "advantage":
        advantage_sources.append("condition")
    elif condition_mode == "disadvantage":
        disadvantage_sources.append("condition")

    if kind == "saving_throw" and has_gnomish_cunning_save(species, ability):
        advantage_sources.append("gnomish_cunning")

    if raging and ability == "strength":
        advantage_sources.append("rage")

    auto_fail = False
    if kind == "saving_throw":
        auto_fail = save_auto_fail(flags, ability)
    elif kind == "skill" and skill == "Perception":
        auto_fail = perception_auto_fail(flags)

    if advantage_sources and disadvantage_sources:
        mode = "normal"
        mode_source = "cancelled"
    elif advantage_sources:
        mode = "advantage"
        mode_source = advantage_sources[0]
    elif disadvantage_sources:
        mode = "disadvantage"
        mode_source = disadvantage_sources[0]
    else:
        mode = "normal"
        mode_source = None

    return CheckDecision(
        kind=kind,
        ability=ability,
        skill=skill,
        tool=tool,
        category=category,
        check_key=check_key,
        difficulty=difficulty,
        dc=dc,
        dc_source=dc_source,
        mode=mode,
        mode_source=mode_source,
        opposition=opposition if contest else None,
        label=_check_label(kind, ability, skill, tool),
        contest=contest,
        auto_fail=auto_fail,
    )
