from __future__ import annotations

import secrets
from typing import Any

from app.models import Character
from app.rules.character_options import (
    ABILITIES,
    ABILITY_LABELS,
    ROLL_STAT_DICE_COUNT,
    ROLL_STAT_DICE_DROP_LOWEST,
    ROLL_STAT_DICE_SIDES,
    SKILL_ABILITIES,
    CharacterRulesError,
    ability_modifier,
    proficiency_bonus,
)
from app.rules.checks import (
    CHECK_MODES,
    CheckDecision,
    normalize_scene_state,
)

CHECK_KINDS = ("ability", "skill", "saving_throw", "tool")


class RollGenerator:
    def roll_d20(self) -> int:
        return secrets.randbelow(20) + 1

    def roll_d6(self) -> int:
        return secrets.randbelow(6) + 1

    def roll_die(self, sides: int) -> int:
        if sides < 2:
            raise CharacterRulesError("Кость должна иметь минимум 2 грани")
        return secrets.randbelow(sides) + 1


_default_generator = RollGenerator()


def get_roll_generator() -> RollGenerator:
    return _default_generator


def roll_ability_scores(generator: RollGenerator) -> dict[str, int]:
    scores: dict[str, int] = {}
    for ability in ABILITIES:
        rolls = []
        for _ in range(ROLL_STAT_DICE_COUNT):
            value = generator.roll_d6()
            if not 1 <= value <= ROLL_STAT_DICE_SIDES:
                raise CharacterRulesError(
                    "Генератор броска вернул недопустимое значение"
                )
            rolls.append(value)
        rolls.sort(reverse=True)
        scores[ability] = sum(rolls[: ROLL_STAT_DICE_COUNT - ROLL_STAT_DICE_DROP_LOWEST])
    return scores


def _canonical_ability(value: str) -> str:
    normalized = value.strip().casefold()
    for ability in ABILITY_LABELS:
        if ability == normalized:
            return ability
    raise CharacterRulesError(f"Недопустимая характеристика: {value}")


def _canonical_skill(value: str) -> str:
    normalized = value.strip().casefold()
    for skill in SKILL_ABILITIES:
        if skill.casefold() == normalized:
            return skill
    raise CharacterRulesError(f"Недопустимый навык: {value}")


def _roll_validated_d20(generator: RollGenerator) -> int:
    value = generator.roll_d20()
    if not 1 <= value <= 20:
        raise CharacterRulesError("Генератор броска вернул недопустимое значение")
    return value


def _roll_check_dice(
    generator: RollGenerator,
    mode: str,
) -> tuple[int, list[int]]:
    if mode not in CHECK_MODES:
        raise CharacterRulesError(f"Недопустимый режим броска: {mode}")
    if mode == "normal":
        value = _roll_validated_d20(generator)
        return value, [value]
    dice = [_roll_validated_d20(generator), _roll_validated_d20(generator)]
    chosen = max(dice) if mode == "advantage" else min(dice)
    return chosen, dice


def resolve_check(
    character: Character,
    *,
    ability: str,
    skill: str | None,
    dc: int,
    generator: RollGenerator,
    kind: str | None = None,
    tool: str | None = None,
    mode: str = "normal",
    label: str | None = None,
    difficulty: str | None = None,
    dc_source: str | None = None,
    mode_source: str | None = None,
    exhaustion_penalty: int = 0,
    auto_fail: bool = False,
) -> dict[str, Any]:
    ability_key = _canonical_ability(ability)
    check_kind = kind or ("tool" if tool else "skill" if skill else "ability")
    if check_kind not in CHECK_KINDS:
        raise CharacterRulesError(f"Недопустимый тип проверки: {check_kind}")
    if mode not in CHECK_MODES:
        raise CharacterRulesError(f"Недопустимый режим броска: {mode}")

    score = getattr(character, ability_key)
    modifier = ability_modifier(score)
    proficient = False
    skill_name: str | None = None
    tool_name: str | None = None
    data = character.data or {}

    if check_kind == "skill":
        if skill is None:
            raise CharacterRulesError("Для проверки навыка не указан навык")
        skill_name = _canonical_skill(skill)
        skill_ability = SKILL_ABILITIES[skill_name]
        if skill_ability != ability_key:
            raise CharacterRulesError(
                f"Навык {skill_name} относится к характеристике "
                f"{ABILITY_LABELS[skill_ability]}"
            )
        proficiencies = data.get("skill_proficiencies", [])
        proficient = skill_name in proficiencies
        if proficient:
            modifier += proficiency_bonus(character.level)
    elif check_kind == "saving_throw":
        stored = (data.get("saving_throws") or {}).get(ability_key)
        if isinstance(stored, int) and not isinstance(stored, bool):
            modifier = stored
            proficient = stored - ability_modifier(score) == proficiency_bonus(
                character.level
            )
    elif check_kind == "tool":
        if not tool or not tool.strip():
            raise CharacterRulesError("Для проверки инструмента не указан инструмент")
        tool_name = tool.strip()
        passive_effects = data.get("passive_effects") or {}
        tool_proficiencies = passive_effects.get("tool_proficiencies") or []
        proficient = any(
            isinstance(item, str) and item.casefold() == tool_name.casefold()
            for item in tool_proficiencies
        )
        if proficient:
            modifier += proficiency_bonus(character.level)

    if not 5 <= dc <= 30:
        raise CharacterRulesError("Сложность проверки должна быть от 5 до 30")

    d20, dice = _roll_check_dice(generator, mode)
    total = d20 + modifier
    if exhaustion_penalty:
        if (
            not isinstance(exhaustion_penalty, int)
            or isinstance(exhaustion_penalty, bool)
            or exhaustion_penalty < 0
        ):
            raise CharacterRulesError("Некорректный штраф истощения")
        total -= exhaustion_penalty
    result: dict[str, Any] = {
        "kind": check_kind,
        "ability": ability_key,
        "ability_label": ABILITY_LABELS[ability_key],
        "skill": skill_name,
        "tool": tool_name,
        "d20": d20,
        "dice": dice,
        "modifier": modifier,
        "proficient": proficient,
        "dc": dc,
        "total": total,
        "success": (not auto_fail) and total >= dc,
        "mode": mode,
    }
    if auto_fail:
        result["auto_fail"] = True
    if exhaustion_penalty:
        result["exhaustion_penalty"] = exhaustion_penalty
    if label is not None:
        result["label"] = label
    if difficulty is not None:
        result["difficulty"] = difficulty
    if dc_source is not None:
        result["dc_source"] = dc_source
    if mode_source is not None:
        result["mode_source"] = mode_source
    return result


def resolve_contest(
    *,
    decision: CheckDecision,
    roll: dict[str, Any],
    generator: RollGenerator,
    scene_state: dict[str, Any] | None,
) -> dict[str, Any]:
    if decision.contest == "hide":
        opposition = decision.opposition
        if not opposition:
            return roll
        opponent = opposition["name"]
        modifier = opposition["perception_modifier"]
        if opposition.get("active"):
            opponent_d20: int | None = _roll_validated_d20(generator)
            opponent_total = opponent_d20 + modifier
            resolution = "contest:active"
        else:
            opponent_d20 = None
            opponent_total = opposition["passive_perception"]
            resolution = "contest:passive"
        target = opponent_total
        contest_success = bool(roll["success"]) and roll["total"] > target
        return {
            **roll,
            "success": contest_success,
            "contest": {
                "opponent": opponent,
                "resolution": resolution,
                "target": target,
                "opponent_d20": opponent_d20,
                "opponent_modifier": modifier,
                "opponent_total": opponent_total,
                "success": contest_success,
            },
        }
    if decision.contest == "perceive":
        state = normalize_scene_state(scene_state)
        hidden_total = state["hidden_total"]
        if hidden_total is None:
            return roll
        opposition = decision.opposition or state["opposition"]
        resolution = "contest:passive"
        opponent = opposition["name"] if opposition else "Скрытая цель"
        if decision.dc_source in {"contest:active", "contest:passive"}:
            target = hidden_total
        else:
            target = roll["dc"]
        contest_success = bool(roll["success"])
        return {
            **roll,
            "success": contest_success,
            "contest": {
                "opponent": opponent,
                "resolution": resolution,
                "target": target,
                "opponent_d20": None,
                "opponent_modifier": None,
                "opponent_total": target,
                "success": contest_success,
            },
        }
    return roll
