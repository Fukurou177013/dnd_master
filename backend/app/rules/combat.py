from __future__ import annotations

import re
from typing import Any

from app.rules.character_options import CharacterRulesError
from app.rules.combat_events import (
    DamageEvent,
    DamageRoll,
    DeathSaveEvent,
)

NAT20 = 20
NAT1 = 1
DEATH_SAVE_DC = 10
CONCENTRATION_DC_MIN = 10
CONCENTRATION_DC_MAX = 30

DICE_EXPR_RE = re.compile(
    r"^(?P<count>\d+)d(?P<sides>\d+)(?:\s*(?P<sign>[+-])\s*(?P<flat>\d+))?$"
)
FLAT_EXPR_RE = re.compile(r"^[+-]?\d+$")

CHECK_MODES = ("normal", "advantage", "disadvantage")


def parse_dice_expression(expression: str) -> tuple[int, int, int]:
    text = expression.strip().replace(" ", "")
    if FLAT_EXPR_RE.fullmatch(text):
        flat = int(text)
        if abs(flat) > 1000:
            raise CharacterRulesError(
                f"Некорректное выражение урона: {expression}"
            )
        return 0, 0, flat
    match = DICE_EXPR_RE.match(text)
    if match is None:
        raise CharacterRulesError(
            f"Некорректное выражение урона: {expression}"
        )
    count = int(match.group("count"))
    sides = int(match.group("sides"))
    flat = int(match.group("flat") or 0)
    if match.group("sign") == "-":
        flat = -flat
    if count < 1 or count > 100:
        raise CharacterRulesError(
            f"Некорректное число костей: {expression}"
        )
    if sides < 2 or sides > 100:
        raise CharacterRulesError(
            f"Некорректное число граней: {expression}"
        )
    return count, sides, flat


def roll_damage(
    generator: Any,
    expression: str,
    *,
    critical: bool = False,
    die_minimum: int | None = None,
) -> DamageRoll:
    if die_minimum is not None and (
        not isinstance(die_minimum, int)
        or isinstance(die_minimum, bool)
        or die_minimum < 1
    ):
        raise CharacterRulesError("Некорректный минимум кости урона")
    count, sides, flat = parse_dice_expression(expression)
    if critical:
        count *= 2
    rolls = []
    for _ in range(count):
        value = generator.roll_die(sides)
        if not 1 <= value <= sides:
            raise CharacterRulesError(
                "Генератор броска вернул недопустимое значение"
            )
        if die_minimum is not None and value < die_minimum:
            value = min(die_minimum, sides)
        rolls.append(value)
    amount = sum(rolls) + flat
    return DamageRoll(
        dice=expression,
        amount=max(amount, 0),
        damage_type=None,
        critical=critical,
    )


def scaled_cantrip_dice(
    structured: dict[str, Any],
    *,
    character_level: int,
) -> str:
    """Кости заговора с учётом масштабирования по уровню персонажа.

    Порог ``cantrip_scaling[].level``, не превышающий уровень персонажа,
    заменяет базовые кости; без данных масштабирования — базовые кости.
    """
    base = str(structured.get("dice") or "")
    scaling = structured.get("cantrip_scaling")
    if not isinstance(scaling, list):
        return base
    best_dice: str | None = None
    best_level = 0
    for entry in scaling:
        if not isinstance(entry, dict):
            continue
        level = entry.get("level")
        dice = entry.get("dice")
        if (
            isinstance(level, int)
            and not isinstance(level, bool)
            and 0 < level <= character_level
            and level > best_level
            and isinstance(dice, str)
            and dice
        ):
            best_level = level
            best_dice = dice
    return best_dice if best_dice is not None else base


def upcast_bonus_expression(
    structured: dict[str, Any],
    *,
    effective_level: int,
) -> str | None:
    """Выражение дополнительных костей upcast или None.

    ``upcast_dice_per_slot`` — кости на каждый уровень ячейки выше
    ``above_level``; некорректные данные игнорируются (fail-closed).
    """
    if effective_level is None or effective_level <= 0:
        return None
    upcast = structured.get("upcast_dice_per_slot")
    if not isinstance(upcast, dict):
        return None
    above_level = upcast.get("above_level")
    dice = upcast.get("dice")
    if (
        not isinstance(above_level, int)
        or isinstance(above_level, bool)
        or not isinstance(dice, str)
    ):
        return None
    steps = effective_level - above_level
    if steps <= 0:
        return None
    try:
        count, sides, _flat = parse_dice_expression(dice)
    except CharacterRulesError:
        return None
    return f"{count * steps}d{sides}"


def attack_outcome(
    attack_bonus: int,
    d20: int,
    target_ac: int | None,
    *,
    mode: str = "normal",
    critical_on_nat20: bool = True,
) -> dict[str, Any]:
    if mode not in CHECK_MODES:
        raise CharacterRulesError(f"Недопустимый режим броска: {mode}")
    if not NAT1 <= d20 <= NAT20:
        raise CharacterRulesError("Значение d20 вне диапазона")
    total = attack_bonus + d20
    hit: bool
    critical = False
    if d20 == NAT20:
        hit = True
        critical = critical_on_nat20
    elif d20 == NAT1:
        hit = False
    elif target_ac is None:
        hit = True
    else:
        hit = total >= target_ac
    return {
        "d20": d20,
        "mode": mode,
        "attack_bonus": attack_bonus,
        "attack_total": total,
        "target_ac": target_ac,
        "hit": hit,
        "critical": critical,
    }


def apply_damage(
    target: dict[str, Any],
    amount: int,
    *,
    damage_type: str | None,
) -> tuple[dict[str, Any], DamageEvent]:
    if amount < 0:
        raise CharacterRulesError("Урон не может быть отрицательным")
    hp_before = int(target.get("hp", 0))
    temp_before = int(target.get("temp_hp", 0))
    remaining = amount
    temp_after = temp_before
    if temp_before > 0:
        absorbed = min(temp_before, remaining)
        temp_after = temp_before - absorbed
        remaining -= absorbed
    hp_after = max(hp_before - remaining, 0)
    updated = {
        **target,
        "hp": hp_after,
        "temp_hp": temp_after,
    }
    knocked_out = hp_before > 0 and hp_after == 0
    dead = False
    if knocked_out and bool(target.get("is_monster")):
        dead = True
        knocked_out = False
        updated["dead"] = True
    event = DamageEvent(
        target=str(target.get("name", "")),
        hp_before=hp_before,
        hp_after=hp_after,
        temp_hp_before=temp_before,
        temp_hp_after=temp_after,
        damage_amount=amount,
        damage_type=damage_type,
        knocked_out=knocked_out,
        dead=dead,
    )
    return updated, event


def apply_heal(
    target: dict[str, Any],
    amount: int,
) -> tuple[dict[str, Any], Any]:
    from app.rules.combat_events import HealEvent

    if amount < 0:
        raise CharacterRulesError("Лечение не может быть отрицательным")
    hp_before = int(target.get("hp", 0))
    max_hp = int(target.get("max_hp", hp_before))
    hp_after = min(hp_before + amount, max_hp)
    updated = {**target, "hp": hp_after}
    event = HealEvent(
        target=str(target.get("name", "")),
        amount=hp_after - hp_before,
        hp_before=hp_before,
        hp_after=hp_after,
    )
    return updated, event


def grant_temp_hp(
    target: dict[str, Any],
    amount: int,
) -> tuple[dict[str, Any], Any]:
    from app.rules.combat_events import TempHpEvent

    if amount <= 0:
        raise CharacterRulesError(
            "Временные хиты должны быть положительным числом"
        )
    temp_before = int(target.get("temp_hp", 0))
    temp_after = max(temp_before, amount)
    updated = {**target, "temp_hp": temp_after}
    event = TempHpEvent(
        target=str(target.get("name", "")),
        amount=temp_after - temp_before,
        temp_hp_before=temp_before,
        temp_hp_after=temp_after,
    )
    return updated, event


def resolve_death_save(
    *,
    d20: int,
    successes: int,
    failures: int,
    stable: bool,
    dead: bool,
) -> tuple[dict[str, Any], DeathSaveEvent]:
    if not NAT1 <= d20 <= NAT20:
        raise CharacterRulesError("Значение d20 вне диапазона")
    if stable or dead:
        raise CharacterRulesError(
            "Спасброски от смерти недоступны: персонаж стабилен или мёртв"
        )
    hp_regained = 0
    outcome: str
    if d20 == NAT20:
        outcome = "critical_success"
        hp_regained = 1
        successes = 0
        failures = 0
        stable = False
        dead = False
    elif d20 == NAT1:
        outcome = "critical_failure"
        successes = 0
        failures = 0
        stable = False
        dead = True
    elif d20 >= DEATH_SAVE_DC:
        outcome = "success"
        successes += 1
        if successes >= 3:
            outcome = "stabilized"
            successes = 0
            failures = 0
            stable = True
    else:
        outcome = "failure"
        failures += 1
        if failures >= 3:
            outcome = "dead"
            successes = 0
            failures = 0
            dead = True
    event = DeathSaveEvent(
        actor="",
        d20=d20,
        outcome=outcome,
        successes=successes,
        failures=failures,
        stable=stable,
        dead=dead,
        hp_regained=hp_regained,
    )
    state = {
        "successes": successes,
        "failures": failures,
        "stable": stable,
        "dead": dead,
    }
    return state, event


def concentration_save_dc(damage_amount: int) -> int:
    if damage_amount < 0:
        raise CharacterRulesError("Урон не может быть отрицательным")
    return min(
        max(CONCENTRATION_DC_MIN, damage_amount // 2),
        CONCENTRATION_DC_MAX,
    )


def resolve_concentration_save(
    *,
    d20: int,
    modifier: int,
    damage_amount: int,
) -> bool:
    if not NAT1 <= d20 <= NAT20:
        raise CharacterRulesError("Значение d20 вне диапазона")
    dc = concentration_save_dc(damage_amount)
    return d20 + modifier >= dc


def _damage_potential(damage: list[Any]) -> int:
    potential = 0
    for entry in damage:
        if not isinstance(entry, dict):
            return 0
        try:
            count, sides, flat = parse_dice_expression(
                str(entry.get("dice", ""))
            )
        except CharacterRulesError:
            return 0
        if count > 0:
            potential += count * sides // 2 + 1 + flat
        else:
            potential += flat
    return potential


def monster_best_attack(properties: dict[str, Any]) -> dict[str, Any] | None:
    """Выбирает детерминированную политику лучшей атаки монстра."""
    actions = properties.get("actions") or []
    melee: tuple[dict[str, Any], int] | None = None
    ranged: tuple[dict[str, Any], int] | None = None
    for action in actions:
        if not isinstance(action, dict):
            continue
        kind = action.get("kind")
        if kind not in ("melee", "melee_or_ranged", "ranged"):
            continue
        potential = _damage_potential(action.get("damage") or [])
        if potential <= 0:
            continue
        if kind in ("melee", "melee_or_ranged") and (
            melee is None or potential > melee[1]
        ):
            melee = (action, potential)
        if kind in ("ranged", "melee_or_ranged") and (
            ranged is None or potential > ranged[1]
        ):
            ranged = (action, potential)
    if melee is not None:
        return melee[0]
    if ranged is not None:
        return ranged[0]
    return None


def monster_save_action(properties: dict[str, Any]) -> dict[str, Any] | None:
    """Save-действие с уроном или простыми состояниями провала.

    Приоритет: первое по порядку статблока действие с уроном, иначе первое
    с conditions_on_fail."""
    with_damage: dict[str, Any] | None = None
    with_conditions: dict[str, Any] | None = None
    for action in properties.get("actions") or []:
        if not isinstance(action, dict) or action.get("kind") != "save":
            continue
        if with_damage is None and _damage_potential(
            action.get("damage") or []
        ) > 0:
            with_damage = action
        if (
            with_conditions is None
            and not (action.get("damage") or [])
            and action.get("conditions_on_fail")
        ):
            with_conditions = action
        if with_damage is not None and with_conditions is not None:
            break
    if with_damage is not None:
        return with_damage
    return with_conditions


def _is_limited_action(action: dict[str, Any]) -> bool:
    """Действие с ограничением: recharge-кубик или лимит (N/Day)."""
    recharge = action.get("recharge")
    if isinstance(recharge, list) and len(recharge) == 2:
        return True
    uses = action.get("uses_per_day")
    return isinstance(uses, int) and not isinstance(uses, bool)


def monster_action_candidates(
    properties: dict[str, Any],
) -> list[dict[str, Any]]:
    """Кандидаты хода монстра в порядке политики.

    1. Ограниченные save-действия (recharge/(N/Day)) — пробуются первыми:
       бросок d6 и счётчик использования решают, доступно ли действие;
       недоступно — fallback к атаке.
    2. Структурированный Multiattack → последовательность атак (каждая
       атака обязана существовать среди действий статблока).
    3. Лучшая одиночная атака.
    4. Save-действие без ограничений с уроном или простым
       conditions_on_fail.
    """
    actions = [
        action
        for action in (properties.get("actions") or [])
        if isinstance(action, dict)
    ]
    candidates: list[dict[str, Any]] = []
    for action in actions:
        if action.get("kind") == "save" and _is_limited_action(action):
            candidates.append({"plan": "save", "action": action})
    multiattack = next(
        (
            action
            for action in actions
            if action.get("kind") == "multiattack"
        ),
        None,
    )
    if multiattack is not None:
        by_name = {
            str(action.get("name", "")).casefold(): action for action in actions
        }
        sequence: list[dict[str, Any]] = []
        resolved = True
        for entry in multiattack.get("attacks") or []:
            if not isinstance(entry, dict):
                resolved = False
                break
            attack = by_name.get(str(entry.get("name", "")).casefold())
            count = int(entry.get("count") or 1)
            if attack is None or count < 1:
                resolved = False
                break
            sequence.extend([attack] * count)
        if resolved and sequence:
            candidates.append({"plan": "attacks", "actions": sequence})
    best = monster_best_attack(properties)
    if best is not None:
        candidates.append({"plan": "attack", "action": best})
    save_action = monster_save_action(properties)
    if save_action is not None and not _is_limited_action(save_action):
        candidates.append({"plan": "save", "action": save_action})
    return candidates


def action_available(
    action: dict[str, Any],
    *,
    recharge_value: int | None = None,
    uses_left: int | None = None,
) -> bool:
    """Доступность действия: recharge-кубик и счётчик использований."""
    recharge = action.get("recharge")
    if isinstance(recharge, list) and len(recharge) == 2:
        low = int(recharge[0])
        high = int(recharge[1])
        if recharge_value is None:
            return False
        if not low <= int(recharge_value) <= high:
            return False
    uses = action.get("uses_per_day")
    if isinstance(uses, int) and not isinstance(uses, bool):
        return uses_left is not None and int(uses_left) > 0
    return True


def creature_uses_from_statblock(
    statblock: dict[str, Any],
) -> dict[str, int]:
    """Счётчики использований действий с (N/Day) на текущий бой."""
    uses: dict[str, int] = {}
    for action in statblock.get("actions") or []:
        if not isinstance(action, dict):
            continue
        name = action.get("name")
        per_day = action.get("uses_per_day")
        if (
            isinstance(name, str)
            and name.strip()
            and isinstance(per_day, int)
            and not isinstance(per_day, bool)
            and per_day > 0
        ):
            uses[name.strip()] = per_day
    return uses


def creature_state_from_statblock(
    statblock: dict[str, Any],
    *,
    instance_id: str,
    display_name: str | None = None,
) -> dict[str, Any]:
    hp = statblock.get("hp") or {}
    return {
        "id": instance_id,
        "key": statblock.get("key", instance_id),
        "name": display_name or statblock.get("name", instance_id),
        "is_monster": True,
        "ac": int(statblock.get("ac", 10)),
        "hp": int(hp.get("average", 1)),
        "max_hp": int(hp.get("average", 1)),
        "temp_hp": 0,
        "initiative_bonus": int(statblock.get("initiative", 0)),
        "conditions": {},
        "uses_left": creature_uses_from_statblock(statblock),
    }


def initiative_order_entry(
    *,
    entity_id: str,
    kind: str,
    name: str,
    d20: int,
    bonus: int,
) -> dict[str, Any]:
    if kind not in ("character", "creature"):
        raise CharacterRulesError(f"Недопустимый тип бойца: {kind}")
    if not NAT1 <= d20 <= NAT20:
        raise CharacterRulesError("Значение d20 вне диапазона")
    return {
        "id": entity_id,
        "kind": kind,
        "name": name,
        "d20": d20,
        "bonus": bonus,
        "total": d20 + bonus,
    }


def sort_initiative_order(
    order: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Порядок инициативы: итог по убыванию, бонус по убыванию, имя по возрастанию."""
    return sorted(
        order,
        key=lambda entry: (
            -int(entry["total"]),
            -int(entry["bonus"]),
            str(entry["name"]),
        ),
    )


def choose_advantage_d20(first: int, second: int) -> int:
    if not (NAT1 <= first <= NAT20 and NAT1 <= second <= NAT20):
        raise CharacterRulesError("Значение d20 вне диапазона")
    return max(first, second)


def damage_kills_instantly(
    *,
    hp_before: int,
    damage_amount: int,
    temp_hp_before: int,
    max_hp: int,
) -> bool:
    """Мгновенная смерть по канону 5.2.1: остаточный урон при падении до 0
    не меньше максимума хитов, либо урон по существу с 0 хитов не меньше
    максимума хитов."""
    if hp_before > 0:
        carried = damage_amount - max(temp_hp_before, 0) - hp_before
        return carried >= max_hp
    return damage_amount >= max_hp


def death_save_failures_from_damage(
    *,
    damage_critical: bool,
    successes: int,
    failures: int,
    stable: bool,
    dead: bool,
) -> tuple[dict[str, Any], int]:
    """Урон по персонажу с 0 хитов: провал без броска (крит — два провала).
    Стабильный персонаж при уроне снова начинает умирать."""
    if dead:
        return (
            {
                "successes": successes,
                "failures": failures,
                "stable": stable,
                "dead": True,
            },
            0,
        )
    added = 2 if damage_critical else 1
    if stable:
        stable = False
        successes = 0
        failures = 0
    failures += added
    dead = failures >= 3
    if dead:
        successes = 0
        failures = 0
        stable = False
    return (
        {
            "successes": successes,
            "failures": failures,
            "stable": stable,
            "dead": dead,
        },
        added,
    )
