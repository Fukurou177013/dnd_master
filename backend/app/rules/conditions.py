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
MAX_DURATION_ROUNDS = 100
MAX_APPLIED_ROUND = 1000

DURATION_KINDS = (
    "combat",
    "rounds",
    "end_of_next_turn",
    "save_ends",
    "until_damage",
)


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


def validate_duration(raw: Any) -> dict[str, Any] | None:
    """Нормализует длительность состояния; None — постоянное состояние.

    Невалидная форма вызывает ValueError (fail-closed у вызывающего кода).
    ``combat`` — боевая длительность по умолчанию для источников без
    структурированной длительности (снимается в конце боя).
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError("Некорректная длительность состояния")
    kind = raw.get("kind")
    if kind == "combat":
        return {"kind": "combat"}
    if kind == "rounds":
        rounds = raw.get("rounds")
        if (
            not isinstance(rounds, int)
            or isinstance(rounds, bool)
            or not 1 <= rounds <= MAX_DURATION_ROUNDS
        ):
            raise ValueError("Некорректное число раундов длительности")
        return {"kind": "rounds", "rounds": rounds}
    if kind == "end_of_next_turn":
        applied_round = raw.get("applied_round")
        if applied_round is not None and (
            not isinstance(applied_round, int)
            or isinstance(applied_round, bool)
            or not 1 <= applied_round <= MAX_APPLIED_ROUND
        ):
            raise ValueError("Некорректный раунд применения состояния")
        duration: dict[str, Any] = {"kind": "end_of_next_turn"}
        if isinstance(applied_round, int):
            duration["applied_round"] = applied_round
        return duration
    if kind == "save_ends":
        ability = raw.get("ability")
        if not isinstance(ability, str) or ability.strip().casefold() not in (
            "strength",
            "dexterity",
            "constitution",
            "intelligence",
            "wisdom",
            "charisma",
        ):
            raise ValueError("Некорректная характеристика спасброска")
        dc = raw.get("dc")
        if (
            not isinstance(dc, int)
            or isinstance(dc, bool)
            or not 5 <= dc <= 30
        ):
            raise ValueError("Некорректная сложность спасброска")
        return {
            "kind": "save_ends",
            "ability": ability.strip().casefold(),
            "dc": dc,
        }
    if kind == "until_damage":
        rounds = raw.get("rounds")
        if rounds is not None and (
            not isinstance(rounds, int)
            or isinstance(rounds, bool)
            or not 1 <= rounds <= MAX_DURATION_ROUNDS
        ):
            raise ValueError("Некорректное число раундов длительности")
        duration = {"kind": "until_damage"}
        if isinstance(rounds, int):
            duration["rounds"] = rounds
        return duration
    raise ValueError(f"Неизвестный вид длительности: {kind}")


def _rounds_left(duration: dict[str, Any]) -> int | None:
    rounds = duration.get("rounds")
    if isinstance(rounds, int) and not isinstance(rounds, bool):
        return rounds
    return None


def tick_durations(
    active: dict[str, dict[str, Any]],
    *,
    round_now: int,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Тик конца раунда: rounds −1 (снятие на 0); end_of_next_turn снимается
    после хода, следующего за раундом применения; until_damage с капом
    rounds тратит раунд. Возвращает обновлённый словарь и снятые ключи."""
    updated = dict(active)
    removed: list[str] = []
    for key, entry in active.items():
        duration = entry.get("duration") if isinstance(entry, dict) else None
        if not isinstance(duration, dict):
            continue
        kind = duration.get("kind")
        if kind == "rounds":
            rounds_left = _rounds_left(duration)
            if rounds_left is None:
                continue
            if rounds_left <= 1:
                removed.append(key)
                updated.pop(key, None)
            else:
                updated[key] = {
                    **entry,
                    "duration": {**duration, "rounds": rounds_left - 1},
                }
        elif kind == "end_of_next_turn":
            applied_round = duration.get("applied_round")
            if (
                isinstance(applied_round, int)
                and not isinstance(applied_round, bool)
                and applied_round < round_now
            ):
                removed.append(key)
                updated.pop(key, None)
        elif kind == "until_damage":
            rounds_left = _rounds_left(duration)
            if rounds_left is not None:
                if rounds_left <= 1:
                    removed.append(key)
                    updated.pop(key, None)
                else:
                    updated[key] = {
                        **entry,
                        "duration": {**duration, "rounds": rounds_left - 1},
                    }
    return updated, removed


def remove_until_damage(
    active: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Снятие состояний с длительностью until_damage при получении урона."""
    updated = dict(active)
    removed = [
        key
        for key, entry in active.items()
        if isinstance(entry, dict)
        and isinstance(entry.get("duration"), dict)
        and entry["duration"].get("kind") == "until_damage"
    ]
    for key in removed:
        updated.pop(key, None)
    return updated, removed


def remove_combat_durations(
    active: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Конец боя: снимаются все состояния с боевой длительностью,
    постоянные (duration = None) остаются."""
    updated = dict(active)
    removed = [
        key
        for key, entry in active.items()
        if isinstance(entry, dict) and isinstance(entry.get("duration"), dict)
    ]
    for key in removed:
        updated.pop(key, None)
    return updated, removed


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
    attacks_against_advantage = False
    attacks_against_disadvantage = False
    attacks_against_melee_advantage = False
    attacks_against_ranged_disadvantage = False
    crit_melee_within_5ft = False
    attack_source_restrictions: set[str] = set()
    death_at_level: int | None = None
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
        unconscious = unconscious or bool(
            condition_effects.get("unconscious")
        )
        no_actions = no_actions or bool(condition_effects.get("no_actions"))
        breaks_concentration = breaks_concentration or bool(
            condition_effects.get("breaks_concentration")
        )
        attacks_against_advantage = attacks_against_advantage or bool(
            condition_effects.get("attacks_against_advantage")
        )
        attacks_against_disadvantage = (
            attacks_against_disadvantage
            or bool(condition_effects.get("attacks_against_disadvantage"))
        )
        attacks_against_melee_advantage = (
            attacks_against_melee_advantage
            or bool(condition_effects.get("attacks_against_melee_advantage"))
        )
        attacks_against_ranged_disadvantage = (
            attacks_against_ranged_disadvantage
            or bool(
                condition_effects.get("attacks_against_ranged_disadvantage")
            )
        )
        crit_melee_within_5ft = crit_melee_within_5ft or bool(
            condition_effects.get("crit_melee_within_5ft")
        )
        restriction = condition_effects.get("attack_source_restriction")
        if isinstance(restriction, str) and restriction.strip():
            attack_source_restrictions.add(restriction.strip())
        fatal_level = condition_effects.get("death_at_level")
        if (
            isinstance(fatal_level, int)
            and not isinstance(fatal_level, bool)
            and fatal_level > 0
            and (death_at_level is None or fatal_level < death_at_level)
        ):
            death_at_level = fatal_level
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
        "attacks_against_advantage": attacks_against_advantage,
        "attacks_against_disadvantage": attacks_against_disadvantage,
        "attacks_against_melee_advantage": attacks_against_melee_advantage,
        "attacks_against_ranged_disadvantage": (
            attacks_against_ranged_disadvantage
        ),
        "crit_melee_within_5ft": crit_melee_within_5ft,
        "attack_source_restrictions": sorted(attack_source_restrictions),
        "death_at_level": death_at_level,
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


ROLL_KINDS = ("attack_roll", "check", "save")


def condition_roll_mode(
    flags: dict[str, Any],
    *,
    kind: str,
    ability: str | None = None,
) -> str | None:
    """Режим броска из состояний: advantage/disadvantage или None.

    Упрощение: ``ability_checks`` действует только на проверки, не на
    спасброски и не на броски атак; ``saves_<ability>`` — на спасброски.
    """
    if kind not in ROLL_KINDS:
        return None
    disadvantage_on = set(flags.get("disadvantage_on") or [])
    advantage_on = set(flags.get("advantage_on") or [])
    disadvantage = False
    advantage = False
    if kind == "attack_roll":
        disadvantage = "attack_roll" in disadvantage_on
        advantage = "attack_roll" in advantage_on
    elif kind == "check":
        disadvantage = "ability_checks" in disadvantage_on
        advantage = "ability_checks" in advantage_on
    elif ability is not None:
        short = ability[:3]
        disadvantage = (
            f"saves_{ability}" in disadvantage_on
            or f"saves_{short}" in disadvantage_on
        )
        advantage = (
            f"saves_{ability}" in advantage_on
            or f"saves_{short}" in advantage_on
        )
    if advantage and disadvantage:
        return "normal"
    if advantage:
        return "advantage"
    if disadvantage:
        return "disadvantage"
    return None


def save_auto_fail(
    flags: dict[str, Any],
    ability: str | None,
) -> bool:
    """Авто-провал спасброска STR/DEX (Paralyzed/Petrified/Stunned/Unconscious)."""
    if ability == "strength":
        return "str_saves" in set(flags.get("auto_fail") or [])
    if ability == "dexterity":
        return "dex_saves" in set(flags.get("auto_fail") or [])
    return False


def perception_auto_fail(flags: dict[str, Any]) -> bool:
    """Упрощение: sight/hearing авто-провал применяется к проверкам Perception."""
    auto_fail = set(flags.get("auto_fail") or [])
    return "sight_checks" in auto_fail or "hearing_checks" in auto_fail


def attacks_against_mode(
    flags: dict[str, Any],
    *,
    attack_kind: str,
) -> str | None:
    """Режим атак ПО владельцу состояний: преимущество/помеха или None.

    ``attack_kind`` — вид атаки (melee/ranged), не дистанция.
    Упрощение: melee_or_ranged считается ближней атакой.
    """
    advantage = bool(flags.get("attacks_against_advantage")) or (
        attack_kind == "melee"
        and bool(flags.get("attacks_against_melee_advantage"))
    )
    disadvantage = bool(flags.get("attacks_against_disadvantage")) or (
        attack_kind == "ranged"
        and bool(flags.get("attacks_against_ranged_disadvantage"))
    )
    if advantage and disadvantage:
        return "normal"
    if advantage:
        return "advantage"
    if disadvantage:
        return "disadvantage"
    return None


def crit_on_hit(
    flags: dict[str, Any],
    *,
    attack_kind: str,
) -> bool:
    """Упрощение: Paralyzed/Unconscious — любое попадание ближней атакой крит."""
    return attack_kind == "melee" and bool(
        flags.get("crit_melee_within_5ft")
    )


def exhaustion_level(active: dict[str, dict[str, Any]]) -> int:
    entry = active.get("Exhaustion")
    if entry is None:
        return 0
    return int(entry.get("level") or 1)


def dies_from_exhaustion(active: dict[str, dict[str, Any]]) -> bool:
    return exhaustion_level(active) >= EXHAUSTION_MAX_LEVEL
