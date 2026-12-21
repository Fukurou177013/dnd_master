from __future__ import annotations

from typing import Any

from app.rules.character_options import CharacterRulesError
from app.rules.combat import parse_dice_expression
from app.rules.combat_events import LongRestEvent, ShortRestEvent

SHORT_REST_MIN_HP = 1
SHORT_REST_MIN_HEAL_PER_DIE = 1


def resolve_short_rest(
    *,
    hp: int,
    max_hp: int,
    hit_dice_remaining: int,
    hit_die: int,
    constitution_modifier: int,
    dice: list[int],
) -> dict[str, Any]:
    """Короткий отдых: трата кость хитов, минимум 1 HP за кость.

    ``dice`` — значения, выпавшие на костях хитов; их число определяет,
    сколько костей потрачено (и не больше остатка).
    """
    if hp < SHORT_REST_MIN_HP:
        raise CharacterRulesError(
            "Короткий отдых требует как минимум 1 хит"
        )
    if hit_dice_remaining < 0:
        raise CharacterRulesError(
            "Остаток костей хитов не может быть отрицательным"
        )
    if not dice:
        raise CharacterRulesError(
            "Не указаны кости хитов для короткого отдыха"
        )
    if len(dice) > hit_dice_remaining:
        raise CharacterRulesError(
            "Недостаточно костей хитов для короткого отдыха"
        )
    per_die_floor = SHORT_REST_MIN_HEAL_PER_DIE
    healed = 0
    for value in dice:
        if not 1 <= value <= hit_die:
            raise CharacterRulesError(
                "Генератор броска вернул недопустимое значение"
            )
        healed += max(value + constitution_modifier, per_die_floor)
    hp_after = min(hp + healed, max_hp)
    return {
        "hp": hp_after,
        "healed": hp_after - hp,
        "hit_dice_spent": len(dice),
        "hit_dice_remaining": hit_dice_remaining - len(dice),
        "event": ShortRestEvent(
            actor="",
            hp_before=hp,
            hp_after=hp_after,
            hit_dice_spent=len(dice),
            hit_dice_remaining=hit_dice_remaining - len(dice),
        ),
    }


def resolve_long_rest(
    *,
    hp: int,
    max_hp: int,
    hit_dice_total: int,
    temp_hp: int,
) -> dict[str, Any]:
    """Долгий отдых: полные хиты, все кости хитов, снятие временных хитов."""
    if hp < SHORT_REST_MIN_HP:
        raise CharacterRulesError(
            "Долгий отдых требует как минимум 1 хит"
        )
    return {
        "hp": max_hp,
        "hit_dice_remaining": hit_dice_total,
        "temp_hp": 0,
        "event": LongRestEvent(
            actor="",
            hp_before=hp,
            hp_after=max_hp,
            hit_dice_total=hit_dice_total,
            temp_hp_removed=temp_hp,
        ),
    }


def hit_die_expression(hit_die: int) -> str:
    if hit_die < 4 or hit_die > 12:
        raise CharacterRulesError("Некорректная кость хитов")
    return f"1d{hit_die}"


def validate_hit_die_expression(expression: str) -> tuple[int, int, int]:
    return parse_dice_expression(expression)
