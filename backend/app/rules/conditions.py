from __future__ import annotations

import re
from typing import Any

CONDITION_KEYS = (
    "Blinded",
    "Charmed",
    "Deafened",
    "Exhaustion",
    "Frightened",
    "Grappled",
    "Incapacitated",
    "Invisible",
    "Paralyzed",
    "Petrified",
    "Poisoned",
    "Prone",
    "Restrained",
    "Stunned",
    "Unconscious",
)

EXHAUSTION_MAX_LEVEL = 6
EXHAUSTION_D20_PENALTY = 2
EXHAUSTION_SPEED_PENALTY = 5

MAX_SOURCE_LENGTH = 200


def validate_condition_key(key: str) -> str:
    for known in CONDITION_KEYS:
        if known.casefold() == key.strip().casefold():
            return known
    raise ValueError(f"Неизвестное состояние: {key}")


def validate_source(source: str) -> str:
    cleaned = re.sub(r"\s+", " ", source).strip()
    if not cleaned:
        raise ValueError("Источник состояния не может быть пустым")
    return cleaned[:MAX_SOURCE_LENGTH]


def upsert_condition(
    active: dict[str, dict[str, Any]],
    *,
    condition_key: str,
    source: str,
    level: int | None = None,
    duration: dict[str, Any] | None = None,
    applied_sequence: int | None = None,
) -> tuple[dict[str, dict[str, Any]], bool]:
    """Возвращает обновлённый словарь активных состояний и флаг создания."""
    key = validate_condition_key(condition_key)
    clean_source = validate_source(source)
    if level is not None and not 1 <= level <= EXHAUSTION_MAX_LEVEL:
        raise ValueError(
            f"Уровень истощения должен быть от 1 до {EXHAUSTION_MAX_LEVEL}"
        )
    existing = active.get(key)
    if key == "Exhaustion" and existing is not None:
        previous_level = existing.get("level") or 1
        next_level = min(
            previous_level + (level or 1), EXHAUSTION_MAX_LEVEL
        )
        updated = dict(active)
        updated[key] = {
            "source": clean_source,
            "level": next_level,
            "duration": duration or existing.get("duration"),
            "applied_sequence": applied_sequence
            or existing.get("applied_sequence"),
        }
        return updated, False
    created = existing is None
    updated = dict(active)
    updated[key] = {
        "source": clean_source,
        "level": level,
        "duration": duration,
        "applied_sequence": applied_sequence,
    }
    return updated, created


def remove_condition(
    active: dict[str, dict[str, Any]],
    condition_key: str,
) -> tuple[dict[str, dict[str, Any]], bool]:
    key = validate_condition_key(condition_key)
    if key not in active:
        return dict(active), False
    updated = dict(active)
    del updated[key]
    return updated, True


def aggregate_flags(
    active: dict[str, dict[str, Any]],
    effects: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Сводит флаги эффектов активных состояний в один словарь."""
    disadvantage_on: set[str] = set()
    advantage_on: set[str] = set()
    auto_fail: set[str] = set()
    speed_multiplier: float | None = None
    speed_penalty = 0
    d20_penalty = 0
    incapacitated = False
    unconscious = False
    no_actions = False
    breaks_concentration = False
    for key, entry in active.items():
        condition_effects = effects.get(key) or {}
        if not isinstance(condition_effects, dict):
            continue
        for item in condition_effects.get("disadvantage_on") or []:
            disadvantage_on.add(item)
        for item in condition_effects.get("advantage_on") or []:
            advantage_on.add(item)
        for item in condition_effects.get("auto_fail") or []:
            auto_fail.add(item)
        multiplier = condition_effects.get("speed_multiplier")
        if multiplier is not None:
            speed_multiplier = (
                multiplier
                if speed_multiplier is None
                else min(speed_multiplier, multiplier)
            )
        if key == "Exhaustion":
            level = int(entry.get("level") or 1)
            d20_penalty += EXHAUSTION_D20_PENALTY * level
            speed_penalty += EXHAUSTION_SPEED_PENALTY * level
        incapacitated = incapacitated or bool(
            condition_effects.get("incapacitated")
        )
        unconscious = unconscious or bool(condition_effects.get("unconscious"))
        no_actions = no_actions or bool(condition_effects.get("no_actions"))
        breaks_concentration = breaks_concentration or bool(
            condition_effects.get("breaks_concentration")
        )
    return {
        "disadvantage_on": sorted(disadvantage_on),
        "advantage_on": sorted(advantage_on),
        "auto_fail": sorted(auto_fail),
        "speed_multiplier": speed_multiplier,
        "speed_penalty": speed_penalty,
        "d20_penalty": d20_penalty,
        "incapacitated": incapacitated,
        "unconscious": unconscious,
        "no_actions": no_actions,
        "breaks_concentration": breaks_concentration,
    }


def effective_speed(
    base_speed: int,
    flags: dict[str, Any],
) -> int:
    multiplier = flags.get("speed_multiplier")
    speed = base_speed
    if multiplier is not None:
        speed = int(base_speed * multiplier)
    speed -= int(flags.get("speed_penalty", 0))
    return max(speed, 0)
