from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.rules.errors import CharacterRulesError

if TYPE_CHECKING:
    from app.services.rules_catalog import RulesIndex

ASI_FEAT_KEY = "Ability Score Improvement"
FEAT_EFFECT_KEYS = (
    "ability_score_improvement",
    "initiative_proficiency",
    "ranged_weapon_attack_bonus",
    "weapon_damage_die_minimum",
    "weapon_damage_reroll_once_per_turn",
)
_BOOLEAN_EFFECTS = frozenset(
    {
        "ability_score_improvement",
        "initiative_proficiency",
        "weapon_damage_reroll_once_per_turn",
    }
)
_INTEGER_EFFECTS = frozenset(
    {
        "ranged_weapon_attack_bonus",
        "weapon_damage_die_minimum",
    }
)


def _abilities() -> tuple[str, ...]:
    from app.rules.character_options import ABILITIES

    return ABILITIES


def _properties(feat: Any) -> dict[str, Any]:
    properties = getattr(feat, "properties", feat)
    return properties if isinstance(properties, dict) else {}


def validated_feat_effects(
    properties: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    raw = properties.get("effects")
    if raw is None:
        return {}, False
    if not isinstance(raw, dict):
        return {}, True
    known: dict[str, Any] = {}
    has_unknown = False
    for key, value in raw.items():
        if key in _BOOLEAN_EFFECTS:
            if isinstance(value, bool):
                known[key] = value
            else:
                has_unknown = True
        elif key in _INTEGER_EFFECTS:
            if (
                isinstance(value, int)
                and not isinstance(value, bool)
                and value >= 0
            ):
                known[key] = value
            else:
                has_unknown = True
        else:
            has_unknown = True
    return known, has_unknown


def _deferred_features(properties: dict[str, Any]) -> list[str]:
    raw = properties.get("deferred_features")
    if not isinstance(raw, list):
        return []
    return [
        item.strip()
        for item in raw
        if isinstance(item, str) and item.strip()
    ]


def _effect_enabled(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value > 0
    return False


def feat_mechanics_status(properties: dict[str, Any]) -> str:
    known, has_unknown = validated_feat_effects(properties)
    deferred = _deferred_features(properties)
    has_effects = any(_effect_enabled(value) for value in known.values())
    if not has_effects and not deferred:
        return "deferred"
    if has_unknown or deferred:
        return "partial"
    return "supported"


def feat_api_details(feat: Any) -> dict[str, Any]:
    properties = _properties(feat)
    known, _ = validated_feat_effects(properties)
    return {
        "effects": {
            key: value for key, value in known.items() if _effect_enabled(value)
        },
        "deferred_features": _deferred_features(properties),
        "mechanics_status": feat_mechanics_status(properties),
    }


def feat_effects_from_data(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    passive = data.get("passive_effects")
    if not isinstance(passive, dict):
        return {}
    effects = passive.get("feat_effects")
    return effects if isinstance(effects, dict) else {}


def asi_levels(
    rules: RulesIndex,
    character_class: str,
) -> list[int]:
    table = rules.get("resource_table", f"{character_class} Features")
    if table is None:
        return []
    rows = table.properties.get("rows") or []
    needle = ASI_FEAT_KEY.casefold()
    levels: set[int] = set()
    for row in rows:
        if not row:
            continue
        try:
            row_level = int(str(row[0]).strip())
        except ValueError:
            continue
        if any(needle in str(cell).casefold() for cell in row):
            levels.add(row_level)
    return sorted(levels)


def available_asi_slots(
    rules: RulesIndex,
    *,
    character_class: str,
    level: int,
) -> int:
    return sum(
        1 for slot_level in asi_levels(rules, character_class) if slot_level <= level
    )


def _canonical_ability(value: Any) -> str:
    if not isinstance(value, str):
        raise CharacterRulesError(
            "Характеристика в распределении ASI должна быть строкой"
        )
    ability = value.strip().casefold()
    if ability not in _abilities():
        raise CharacterRulesError(
            f"Неизвестная характеристика в распределении ASI: {value}"
        )
    return ability


def normalize_asi_allocations(
    raw: Any,
    *,
    expected_count: int,
) -> list[dict[str, Any]]:
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise CharacterRulesError("Распределения ASI должны быть списком")
    if len(raw) != expected_count:
        raise CharacterRulesError(
            f"Число распределений ASI ({len(raw)}) должно совпадать с числом "
            f"выбранных ASI ({expected_count})"
        )
    allocations: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise CharacterRulesError(
                "Распределение ASI должно быть объектом"
            )
        mode = entry.get("mode")
        if mode == "single":
            if set(entry) != {"mode", "ability"}:
                raise CharacterRulesError(
                    "Распределение ASI single должно содержать только mode и ability"
                )
            allocations.append(
                {
                    "mode": "single",
                    "ability": _canonical_ability(entry["ability"]),
                }
            )
        elif mode == "split":
            if set(entry) != {"mode", "abilities"}:
                raise CharacterRulesError(
                    "Распределение ASI split должно содержать только mode и abilities"
                )
            abilities = entry["abilities"]
            if (
                not isinstance(abilities, list)
                or len(abilities) != 2
                or not all(isinstance(item, str) for item in abilities)
            ):
                raise CharacterRulesError(
                    "Распределение ASI split требует ровно две характеристики"
                )
            first = _canonical_ability(abilities[0])
            second = _canonical_ability(abilities[1])
            if first == second:
                raise CharacterRulesError(
                    "Распределение ASI split требует две разные характеристики"
                )
            allocations.append(
                {"mode": "split", "abilities": [first, second]}
            )
        else:
            raise CharacterRulesError(
                f"Недопустимый режим распределения ASI: {mode}"
            )
    return allocations


def aggregate_asi_bonuses(
    allocations: list[dict[str, Any]],
) -> dict[str, int]:
    bonuses = {ability: 0 for ability in _abilities()}
    for allocation in allocations:
        if allocation["mode"] == "single":
            bonuses[allocation["ability"]] += 2
        else:
            for ability in allocation["abilities"]:
                bonuses[ability] += 1
    return bonuses


def effective_feat_keys(
    manual_keys: list[str],
    background_feat_key: str | None,
) -> list[str]:
    result: list[str] = []
    if background_feat_key:
        result.append(background_feat_key)
    for key in manual_keys:
        if key not in result:
            result.append(key)
    return result


def aggregate_feat_effects(
    rules: RulesIndex,
    feat_keys: list[str],
) -> dict[str, Any]:
    aggregated: dict[str, Any] = {}
    for key in feat_keys:
        feat = rules.require("feat", key, label="черта")
        known, _ = validated_feat_effects(_properties(feat))
        for effect_key, value in known.items():
            if not _effect_enabled(value):
                continue
            if effect_key in _BOOLEAN_EFFECTS:
                aggregated[effect_key] = True
            else:
                previous = aggregated.get(effect_key)
                aggregated[effect_key] = (
                    max(previous, value)
                    if isinstance(previous, int)
                    else value
                )
    return aggregated
