from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CharacterCondition, MonsterStatblock
from app.rules.attacks import derive_attacks
from app.rules.character_options import CharacterRulesError
from app.rules.checks import has_gnomish_cunning_save
from app.rules.class_resources import (
    SORCERY_SLOT_COST,
    SORCERY_SLOT_MAX_LEVEL,
    compute_class_resources,
    restored_on_long_rest,
    restored_on_short_rest,
    sneak_attack_dice_value,
)
from app.rules.combat import (
    action_available,
    apply_damage,
    apply_heal,
    attack_outcome,
    choose_advantage_d20,
    concentration_save_dc,
    creature_state_from_statblock,
    damage_kills_instantly,
    death_save_failures_from_damage,
    initiative_order_entry,
    monster_action_candidates,
    parse_dice_expression,
    resolve_concentration_save,
    resolve_death_save,
    roll_damage,
    scaled_cantrip_dice,
    sort_initiative_order,
    upcast_bonus_expression,
)
from app.rules.combat_events import (
    AbilityEvent,
    AttackEvent,
    CombatEvent,
    ConcentrationBreakEvent,
    ConcentrationSaveEvent,
    ConditionEvent,
    DamageRoll,
    DeathSaveEvent,
    DeathSaveFailureEvent,
    HealEvent,
    InitiativeEntry,
    RageEvent,
    ResourceEvent,
    SaveEvent,
)
from app.rules.conditions import (
    aggregate_flags,
    attacks_against_mode,
    condition_roll_mode,
    crit_on_hit,
    dies_from_exhaustion,
    remove_combat_durations,
    remove_condition,
    remove_until_damage,
    save_auto_fail,
    tick_durations,
    upsert_condition,
    validate_condition_key,
)
from app.rules.feats import feat_effects_from_data
from app.rules.intent import TurnIntent
from app.rules.rests import resolve_long_rest, resolve_short_rest
from app.services.campaigns import next_sequence
from app.services.conditions import (
    character_condition_flags,
    condition_effects,
)
from app.services.dice import RollGenerator
from app.services.rules_catalog import get_rules_index
from app.services.scene_state import get_or_create_scene_state, read_scene_state

SPELL_ALIASES_RU: dict[str, tuple[str, ...]] = {
    "Acid Splash": ("кислотный всплеск",),
    "Burning Hands": ("горящие руки",),
    "Chill Touch": ("холодное касание", "ледяное касание"),
    "Chromatic Orb": ("хроматическая сфера",),
    "Cure Wounds": ("лечение ран", "лечу раны", "исцеление ран"),
    "Eldritch Blast": ("колдовской заряд", "элдрич бласт"),
    "Fire Bolt": ("огненный снаряд", "огненный луч", "фаер болт"),
    "Fireball": ("огненный шар",),
    "Frostbite": ("обморожение",),
    "Healing Word": ("лечащее слово", "лечащее слово"),
    "Hold Person": ("удержание личности", "удержание человека"),
    "Lightning Bolt": ("молния", "ливень молний"),
    "Magic Missile": ("магическая ракета", "магические стрелы"),
    "Poison Spray": ("облако яда", "ядовитое облако"),
    "Ray of Frost": ("луч мороза", "ледяной луч"),
    "Sacred Flame": ("священное пламя", "святое пламя"),
    "Sleep": ("сон", "усыпление"),
    "Shocking Grasp": ("шокирующее касание", "электрическое касание"),
    "Thunderclap": ("гром хлопок", "громовой хлопок"),
    "Vicious Mockery": ("злая насмешка", "гнусная насмешка"),
    "Toll the Dead": ("звон по усопшим", "погребальный звон"),
}

HEAL_SPELLS: dict[str, dict[str, Any]] = {
    "Cure Wounds": {"dice": "2d8"},
    "Healing Word": {"dice": "2d4"},
}

MAX_DISPLAY_NAME_LENGTH = 100
CHARACTER_COMBAT_ID = "character"


@dataclass(frozen=True)
class CombatTurnResult:
    combat: dict[str, Any] | None
    deferred_reason: str | None
    intent_kind: str
    scene_state: dict[str, Any] | None = None


@dataclass(frozen=True)
class _TargetRef:
    creature_id: str
    creature: dict[str, Any] | None
    statblock: MonsterStatblock | None


@dataclass(frozen=True)
class _PreparedAttack:
    attack: dict[str, Any]
    target: _TargetRef
    damage_expr: str
    damage_type: str | None
    die_minimum: int | None = None
    is_weapon: bool = False
    sneak_attack_dice: str | None = None


@dataclass
class _TurnAttackState:
    savage_attacker_used: bool = False
    sneak_attack_used: bool = False


@dataclass(frozen=True)
class _PreparedCast:
    catalog: Any
    effect: str
    properties: dict[str, Any]
    damage_structured: dict[str, Any] | None
    saving_throw: str | None
    target: _TargetRef | None
    slot_level: int | None = None


@dataclass(frozen=True)
class _PreparedAbility:
    key: str
    amount: int | None = None
    mode: str | None = None
    target: _TargetRef | None = None


RAGE_MAX_ROUNDS = 100
RAGE_RESIST_TYPES = frozenset({"bludgeoning", "piercing", "slashing"})


_DAMAGE_SPLIT_RE = re.compile(r"^\s*(\d+d\d+(?:\s*[+-]\s*\d+)?)\s*(.*)$")


def split_damage_expression(expression: str) -> tuple[str, str | None]:
    match = _DAMAGE_SPLIT_RE.match(expression.strip())
    if match is None:
        return expression.strip(), None
    dice = re.sub(r"\s+", "", match.group(1))
    damage_type = match.group(2).strip() or None
    return dice, damage_type


def _deferred(reason: str, intent_kind: str) -> CombatTurnResult:
    return CombatTurnResult(
        combat=None,
        deferred_reason=reason,
        intent_kind=intent_kind,
    )


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.casefold().replace("ё", "е")).strip()


def _attack_matches(attack: dict[str, Any], normalized: str) -> bool:
    names = [str(attack.get("name") or "")]
    aliases = attack.get("aliases")
    if isinstance(aliases, list):
        names.extend(str(alias) for alias in aliases)
    return any(
        name.strip() and name.strip().casefold() in normalized
        for name in names
    )


def match_attack(
    attacks: list[dict[str, Any]],
    normalized: str,
) -> dict[str, Any] | None:
    matches = [
        attack for attack in attacks if _attack_matches(attack, normalized)
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches and len(attacks) == 1:
        return attacks[0]
    return None


_ORDINALS_RU: dict[str, int] = {
    "первого": 1,
    "первый": 1,
    "1-го": 1,
    "1-й": 1,
    "второго": 2,
    "второй": 2,
    "2-го": 2,
    "2-й": 2,
    "третьего": 3,
    "третий": 3,
    "3-го": 3,
    "3-й": 3,
    "четвертого": 4,
    "четвертый": 4,
    "4-го": 4,
    "4-й": 4,
}


def _ordinal_number(
    normalized: str,
    *,
    names: list[str],
) -> int | None:
    """Порядковый номер цели: словоформы, «№N», «номер N», «гоблин N»."""
    for token, ordinal in _ORDINALS_RU.items():
        if token in normalized:
            return ordinal
    explicit = re.search(r"№\s*(\d+)|\bномер\s+(\d+)", normalized)
    if explicit is not None:
        return int(explicit.group(1) or explicit.group(2))
    for name in names:
        needle = re.escape(_normalize_text(name))
        if not needle:
            continue
        suffix = re.search(rf"(?<!\w){needle}\w*\s+(\d+)\b", normalized)
        if suffix is not None:
            return int(suffix.group(1))
    return None


def match_creature(
    normalized: str,
    *,
    creatures: dict[str, dict[str, Any]],
    monsters: list[MonsterStatblock],
) -> tuple[str, dict[str, Any] | None, MonsterStatblock | None, str | None]:
    """Ищет цель: сперва активные существа сцены, затем каталог монстров.

    Несколько живых одноимённых существ: выбор по порядковому слову
    («первого», «№2», «гоблин 2») или уточняющий вопрос (ambiguous_reason)."""
    matched: list[tuple[str, dict[str, Any]]] = []
    for creature_id, creature in creatures.items():
        if creature.get("dead"):
            continue
        name = str(creature.get("name", "")).casefold()
        if name and name in normalized:
            matched.append((creature_id, creature))
    if len(matched) == 1:
        creature_id, creature = matched[0]
        return creature_id, creature, None, None
    if len(matched) > 1:
        names = sorted({str(c["name"]) for _, c in matched})
        ordinal = _ordinal_number(normalized, names=names)
        if ordinal is not None and 1 <= ordinal <= len(matched):
            creature_id, creature = matched[ordinal - 1]
            return creature_id, creature, None, None
        hint = ", ".join(f"{i + 1}-й" for i in range(len(matched)))
        return (
            "",
            None,
            None,
            "уточни цель: несколько существ"
            + (" " + " / ".join(names) if len(names) > 1 else f" «{names[0]}»")
            + f" — {hint}",
        )
    best_alias: str | None = None
    best_statblock: MonsterStatblock | None = None
    for monster in monsters:
        properties = (
            monster.properties if isinstance(monster.properties, dict) else {}
        )
        candidates = [
            str(alias) for alias in properties.get("aliases_ru", []) or []
        ]
        candidates.append(str(monster.name).casefold())
        for alias in candidates:
            needle = _normalize_text(alias)
            if needle and needle in normalized and (
                best_alias is None or len(needle) > len(best_alias)
            ):
                best_alias = needle
                best_statblock = monster
    if best_statblock is not None:
        return best_alias or "", None, best_statblock, None
    return "", None, None, None


def match_spell(
    normalized: str,
    character_spells: list[Any],
) -> tuple[str, Any] | None:
    """Ищет заклинание: имена строк листа и русские алиасы каталога."""
    for spell in character_spells:
        name = str(getattr(spell, "name", "")).strip()
        if name and name.casefold() in normalized:
            catalog = getattr(spell, "catalog_item", None)
            return name, catalog
    for catalog_name, aliases in SPELL_ALIASES_RU.items():
        candidates = [catalog_name.casefold(), *(_normalize_text(a) for a in aliases)]
        for candidate in candidates:
            if candidate and candidate in normalized:
                for spell in character_spells:
                    catalog = getattr(spell, "catalog_item", None)
                    if (
                        catalog is not None
                        and str(getattr(catalog, "name", "")).casefold()
                        == catalog_name.casefold()
                    ):
                        return str(spell.name), catalog
                return catalog_name, None
    return None


def creature_instance_id() -> str:
    return f"c-{uuid4().hex[:8]}"


async def load_monsters(db: AsyncSession) -> list[MonsterStatblock]:
    return list(await db.scalars(select(MonsterStatblock)))


async def load_character_items(
    db: AsyncSession,
    character_id: Any,
) -> list[Any]:
    from sqlalchemy.orm import joinedload

    from app.models import CharacterItem

    result = await db.scalars(
        select(CharacterItem)
        .where(CharacterItem.character_id == character_id)
        .options(joinedload(CharacterItem.catalog_item))
    )
    return list(result)


async def load_character_spells(
    db: AsyncSession,
    character_id: Any,
) -> list[Any]:
    from sqlalchemy.orm import joinedload

    from app.models import CharacterSpell

    result = await db.scalars(
        select(CharacterSpell)
        .where(CharacterSpell.character_id == character_id)
        .options(joinedload(CharacterSpell.catalog_item))
    )
    return list(result)


async def load_character_attacks(
    db: AsyncSession,
    character_id: Any,
) -> list[Any]:
    from app.models import CharacterAttack

    result = await db.scalars(
        select(CharacterAttack).where(
            CharacterAttack.character_id == character_id
        )
    )
    return list(result)


def attack_candidates(
    character: Any,
    items: list[Any],
    spells: list[Any],
    manual_rows: list[Any],
) -> list[dict[str, Any]]:
    """derived_attacks плюс ручные строки атак листа персонажа."""
    candidates = derive_attacks(character, items=items, spells=spells)
    for row in manual_rows:
        candidates.append(
            {
                "name": row.name,
                "attack_bonus": int(row.attack_bonus),
                "damage": str(row.damage),
                "ability": None,
                "kind": "weapon",
                "ranged": False,
                "catalog_item_id": None,
                "is_weapon": False,
                "weapon_traits": [],
                "versatile_damage": None,
                "applied_feats": [],
            }
        )
    unarmed = _unarmed_attack(character)
    if unarmed is not None:
        candidates.append(unarmed)
    return candidates


def _ability_modifier(character: Any, ability: str) -> int:
    data = character.data if isinstance(character.data, dict) else {}
    modifiers = data.get("ability_modifiers") or {}
    mod = modifiers.get(ability)
    if isinstance(mod, int) and not isinstance(mod, bool):
        return mod
    score = getattr(character, ability, 10)
    return (int(score) - 10) // 2


def _unarmed_attack(character: Any) -> dict[str, Any] | None:
    """Безоружный удар монаха: кость Martial Arts + DEX, бонус PB + DEX."""
    data = character.data if isinstance(character.data, dict) else {}
    resources = data.get("class_resources") or {}
    arts = resources.get("martial_arts")
    die = arts.get("die") if isinstance(arts, dict) else None
    if not isinstance(die, str) or not die.strip():
        return None
    dex_mod = _ability_modifier(character, "dexterity")
    proficiency = _proficiency(character)
    damage = (
        f"{die.strip()}{dex_mod:+d} Bludgeoning"
        if dex_mod
        else f"{die.strip()} Bludgeoning"
    )
    return {
        "name": "Безоружный удар",
        "aliases": ["безоружн"],
        "attack_bonus": proficiency + dex_mod,
        "damage": damage,
        "ability": "dexterity",
        "kind": "weapon",
        "ranged": False,
        "catalog_item_id": None,
        "is_weapon": False,
        "weapon_traits": [],
        "versatile_damage": None,
        "applied_feats": [],
    }


def _spell_ability_modifier(character: Any) -> tuple[str, int]:
    data = character.data if isinstance(character.data, dict) else {}
    modifiers = data.get("ability_modifiers") or {}
    spell_class = str(getattr(character, "character_class", "")).casefold()
    from app.rules.attacks import _SPELL_ABILITY_BY_CLASS

    ability = _SPELL_ABILITY_BY_CLASS.get(spell_class)
    if ability is None:
        candidates = ("intelligence", "wisdom", "charisma")
        ability = max(
            candidates,
            key=lambda item: int(modifiers.get(item, 0)),
        )
    return ability, int(modifiers.get(ability, 0))


def _proficiency(character: Any) -> int:
    data = character.data if isinstance(character.data, dict) else {}
    stored = data.get("proficiency_bonus")
    if isinstance(stored, int) and not isinstance(stored, bool):
        return stored
    from app.rules.character_options import proficiency_bonus

    return proficiency_bonus(character.level)


def _character_state(character: Any) -> dict[str, Any]:
    return {
        "name": character.name,
        "hp": character.current_hp,
        "max_hp": character.max_hp,
        "temp_hp": getattr(character, "temp_hp", 0),
    }


def _apply_character_state(character: Any, state: dict[str, Any]) -> None:
    character.current_hp = int(state["hp"])
    character.temp_hp = int(state.get("temp_hp", 0))


def _character_initiative_bonus(character: Any) -> int:
    data = character.data if isinstance(character.data, dict) else {}
    stored = data.get("initiative")
    if isinstance(stored, int) and not isinstance(stored, bool):
        return stored
    modifiers = data.get("ability_modifiers") or {}
    stored = modifiers.get("dexterity")
    if isinstance(stored, int) and not isinstance(stored, bool):
        return stored
    return (int(character.dexterity) - 10) // 2


def _character_save_modifier(character: Any, ability: str) -> int:
    """Модификатор спасброска персонажа: сохранённый итог или модификатор
    характеристики."""
    data = character.data if isinstance(character.data, dict) else {}
    stored = (data.get("saving_throws") or {}).get(ability)
    if isinstance(stored, int) and not isinstance(stored, bool):
        return stored
    modifiers = data.get("ability_modifiers") or {}
    mod = modifiers.get(ability)
    if isinstance(mod, int) and not isinstance(mod, bool):
        return mod
    score = getattr(character, ability, 10)
    return (int(score) - 10) // 2


def _constitution_save_modifier(character: Any) -> int:
    return _character_save_modifier(character, "constitution")


def _character_data(character: Any) -> dict[str, Any]:
    return character.data if isinstance(character.data, dict) else {}


def _character_dead(character: Any) -> bool:
    return bool((_character_data(character).get("death_saves") or {}).get("dead"))


def _set_death_saves(character: Any, saves: dict[str, Any]) -> None:
    character.data = {**_character_data(character), "death_saves": saves}


def _monsters_by_key(
    monsters: list[MonsterStatblock],
) -> dict[str, MonsterStatblock]:
    return {str(monster.key): monster for monster in monsters}


def _new_creature_from_statblock(
    statblock: MonsterStatblock,
    *,
    matched_alias: str,
) -> dict[str, Any]:
    properties = (
        statblock.properties if isinstance(statblock.properties, dict) else {}
    )
    display_name = (
        matched_alias[:1].upper() + matched_alias[1:]
        if matched_alias
        else statblock.name
    )
    return creature_state_from_statblock(
        {
            "key": statblock.key,
            "name": statblock.name,
            "ac": properties.get("ac"),
            "hp": properties.get("hp"),
            "initiative": properties.get("initiative"),
            "actions": properties.get("actions"),
        },
        instance_id=creature_instance_id(),
        display_name=display_name,
    )


def _roll_creature_initiative(
    creature: dict[str, Any],
    generator: RollGenerator,
) -> dict[str, Any]:
    d20 = generator.roll_d20()
    bonus = int(creature.get("initiative_bonus") or 0)
    initiative = {"d20": d20, "bonus": bonus, "total": d20 + bonus}
    creature["initiative"] = initiative
    return initiative


def _start_combat(
    character: Any,
    *,
    state: dict[str, Any],
    generator: RollGenerator,
    exhaustion_penalty: int = 0,
) -> dict[str, Any]:
    """Бросает инициативу персонажа и всех живых существ сцены, раунд = 1."""
    order: list[dict[str, Any]] = []
    d20 = generator.roll_d20()
    order.append(
        initiative_order_entry(
            entity_id=CHARACTER_COMBAT_ID,
            kind="character",
            name=character.name,
            d20=d20,
            bonus=_character_initiative_bonus(character) - exhaustion_penalty,
        )
    )
    for creature_id, creature in state["creatures"].items():
        if creature.get("dead"):
            continue
        initiative = _roll_creature_initiative(creature, generator)
        order.append(
            initiative_order_entry(
                entity_id=str(creature_id),
                kind="creature",
                name=str(creature["name"]),
                d20=int(initiative["d20"]),
                bonus=int(initiative["bonus"]),
            )
        )
    combat = {"round": 1, "order": sort_initiative_order(order)}
    state["combat"] = combat
    return combat


def _split_combat_order(
    combat: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Делит порядок инициативы на ходы до и после слота персонажа."""
    order = [
        entry
        for entry in (combat.get("order") or [])
        if isinstance(entry, dict)
    ]
    slot = next(
        (
            index
            for index, entry in enumerate(order)
            if entry.get("kind") == "character"
        ),
        0,
    )
    return order[:slot], order[slot + 1 :]


def _monsters_alive(state: dict[str, Any]) -> bool:
    return any(
        not creature.get("dead") for creature in state["creatures"].values()
    )


async def _upsert_character_condition(
    db: AsyncSession,
    character: Any,
    *,
    condition_key: str,
    source: str,
    applied_sequence: int,
    events: list[Any] | None = None,
    effects: dict[str, dict[str, Any]] | None = None,
    duration: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Записывает состояние персонажа в character_conditions (upsert по ключу).

    Неизвестный ключ или источник пропускается (fail-closed): ход монстра
    продолжается без состояния. Без явной длительности состояние получает
    боевую длительность (снимается в конце боя). Состояние с
    breaks_concentration сразу снимает концентрацию; истощение 6 уровня
    убивает персонажа."""
    rows = list(
        await db.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == character.id
            )
        )
    )
    active: dict[str, dict[str, Any]] = {}
    row_by_key: dict[str, CharacterCondition] = {}
    for row in rows:
        active[row.condition_key] = {
            "source": row.source,
            "level": row.level,
            "duration": row.duration,
            "applied_sequence": row.applied_sequence,
        }
        row_by_key[row.condition_key.casefold()] = row
    try:
        canonical = validate_condition_key(condition_key)
    except ValueError:
        return None
    effective_duration = duration
    if effective_duration is None and canonical != "Exhaustion":
        effective_duration = {"kind": "combat"}
    try:
        updated, _created = upsert_condition(
            active,
            condition_key=condition_key,
            source=source,
            applied_sequence=applied_sequence,
            duration=effective_duration,
        )
    except ValueError:
        return None
    entry = updated[canonical]
    existing = row_by_key.get(canonical.casefold())
    if existing is None:
        db.add(
            CharacterCondition(
                character_id=character.id,
                condition_key=canonical,
                source=str(entry["source"]),
                level=entry.get("level"),
                duration=entry.get("duration"),
                applied_sequence=entry.get("applied_sequence"),
            )
        )
    else:
        existing.source = str(entry["source"])
        existing.level = entry.get("level")
        existing.duration = entry.get("duration")
        existing.applied_sequence = entry.get("applied_sequence")
    if events is not None:
        condition_effects_map = effects or {}
        effect = condition_effects_map.get(canonical) or {}
        data = _character_data(character)
        if effect.get("breaks_concentration"):
            concentration = data.get("concentration")
            if isinstance(concentration, dict) and concentration.get("name"):
                events.append(
                    ConcentrationBreakEvent(
                        actor=character.name,
                        spell=str(concentration["name"]),
                    )
                )
                character.data = {**data, "concentration": None}
        if dies_from_exhaustion(updated) and not _character_dead(character):
            _set_death_saves(
                character,
                {"successes": 0, "failures": 0, "stable": False, "dead": True},
            )
            events.append(
                DeathSaveFailureEvent(
                    actor=character.name,
                    source=f"{source}: истощение",
                    failures_added=0,
                    successes=0,
                    failures=0,
                    dead=True,
                )
            )
        if effect.get("incapacitated") or effect.get("no_actions"):
            current = _character_data(character)
            if isinstance(current.get("rage"), dict):
                character.data = {**current, "rage": None}
                events.append(
                    RageEvent(
                        actor=character.name,
                        state="end",
                        rounds_left=0,
                        damage_bonus=0,
                        reason="персонаж обездвижен",
                    )
                )
    return {"condition": canonical, "level": entry.get("level")}


def _break_concentration_from_damage(
    character: Any,
    *,
    damage_amount: int,
    hp_after: int,
    events: list[Any],
    generator: RollGenerator,
    exhaustion_penalty: int = 0,
) -> None:
    """Урон при активной концентрации: падение до 0 снимает её без спасброска,
    иначе спасбросок CON против DC = max(10, урон/2), кап 30."""
    data = _character_data(character)
    concentration = data.get("concentration")
    if not isinstance(concentration, dict) or not concentration.get("name"):
        return
    spell_name = str(concentration["name"])
    if hp_after == 0:
        character.data = {**data, "concentration": None}
        events.append(
            ConcentrationBreakEvent(actor=character.name, spell=spell_name)
        )
        return
    modifier = _constitution_save_modifier(character) - exhaustion_penalty
    dc = concentration_save_dc(damage_amount)
    d20 = generator.roll_d20()
    success = resolve_concentration_save(
        d20=d20, modifier=modifier, damage_amount=damage_amount
    )
    events.append(
        ConcentrationSaveEvent(
            actor=character.name,
            ability="constitution",
            dc=dc,
            d20=d20,
            modifier=modifier,
            success=success,
            save_total=d20 + modifier,
            damage_amount=damage_amount,
        )
    )
    if not success:
        character.data = {**data, "concentration": None}
        events.append(
            ConcentrationBreakEvent(actor=character.name, spell=spell_name)
        )


def _combined_attack_mode(
    attacker_flags: dict[str, Any] | None,
    target_flags: dict[str, Any] | None,
    *,
    attack_kind: str,
) -> str:
    """Режим броска атаки: собственные состояния атакующего + состояния цели.

    Одновременные преимущество и помеха схлопываются в normal."""
    modes: list[str] = []
    attacker_mode = condition_roll_mode(
        attacker_flags or {}, kind="attack_roll"
    )
    if attacker_mode in ("advantage", "disadvantage"):
        modes.append(attacker_mode)
    target_mode = attacks_against_mode(
        target_flags or {}, attack_kind=attack_kind
    )
    if target_mode in ("advantage", "disadvantage"):
        modes.append(target_mode)
    if "advantage" in modes and "disadvantage" in modes:
        return "normal"
    if "advantage" in modes:
        return "advantage"
    if "disadvantage" in modes:
        return "disadvantage"
    return "normal"


async def _character_condition_rows(
    db: AsyncSession,
    character: Any,
) -> tuple[dict[str, dict[str, Any]], dict[str, CharacterCondition]]:
    active: dict[str, dict[str, Any]] = {}
    row_by_key: dict[str, CharacterCondition] = {}
    for row in await db.scalars(
        select(CharacterCondition).where(
            CharacterCondition.character_id == character.id
        )
    ):
        active[row.condition_key] = {
            "source": row.source,
            "level": row.level,
            "duration": row.duration,
            "applied_sequence": row.applied_sequence,
        }
        row_by_key[row.condition_key.casefold()] = row
    return active, row_by_key


def _emit_removals(
    events: list[Any],
    *,
    target: str,
    removed: list[str],
    active: dict[str, dict[str, Any]],
) -> None:
    for key in removed:
        entry = active.get(key) or {}
        events.append(
            ConditionEvent(
                target=target,
                condition=key,
                source=str(entry.get("source") or "истёкшая длительность"),
                reason="removed",
            )
        )


async def _remove_character_conditions_by_kind(
    db: AsyncSession,
    character: Any,
    *,
    events: list[Any],
    kind: str,
) -> None:
    """Снятие состояний персонажа с длительностью заданного вида."""
    active, row_by_key = await _character_condition_rows(db, character)
    matching = [
        key
        for key, entry in active.items()
        if isinstance(entry.get("duration"), dict)
        and entry["duration"].get("kind") == kind
    ]
    if not matching:
        return
    _emit_removals(events, target=character.name, removed=matching, active=active)
    for key in matching:
        row = row_by_key.get(key.casefold())
        if row is not None:
            await db.delete(row)


def _with_gnomish_cunning_save(
    species: Any,
    ability: str,
    current_mode: str | None,
) -> str | None:
    if not has_gnomish_cunning_save(species, ability):
        return current_mode
    if current_mode in (None, "advantage"):
        return "advantage"
    if current_mode in ("disadvantage", "normal"):
        return "normal"
    return current_mode


def _with_dwarven_resilience_save(
    species: Any,
    condition_keys: Any,
    current_mode: str | None,
) -> str | None:
    if str(species or "") != "Dwarf":
        return current_mode
    if not isinstance(condition_keys, (list, tuple, set, frozenset)):
        return current_mode
    if not any(
        isinstance(key, str) and key.strip().casefold() == "poisoned"
        for key in condition_keys
    ):
        return current_mode
    if current_mode in (None, "advantage"):
        return "advantage"
    if current_mode in ("disadvantage", "normal"):
        return "normal"
    return current_mode


async def _tick_condition_durations(
    db: AsyncSession,
    character: Any,
    *,
    state: dict[str, Any],
    monsters_by_key: dict[str, MonsterStatblock],
    effects: dict[str, dict[str, Any]],
    generator: RollGenerator,
    events: list[Any],
    round_now: int,
) -> None:
    """Тик длительностей в конце боевого раунда: персонаж и существа сцены.

    Упрощение: save_ends у существ бросается в конце раунда, а не их хода."""
    active, row_by_key = await _character_condition_rows(db, character)
    save_ends_keys = [
        key
        for key, entry in active.items()
        if isinstance(entry.get("duration"), dict)
        and entry["duration"].get("kind") == "save_ends"
    ]
    data = _character_data(character)
    saves = data.get("saving_throws") or {}
    modifiers = data.get("ability_modifiers") or {}
    for key in save_ends_keys:
        duration = active[key]["duration"]
        ability = str(duration.get("ability") or "constitution").casefold()
        dc = int(duration.get("dc") or 10)
        stored = saves.get(ability)
        modifier = (
            stored
            if isinstance(stored, int) and not isinstance(stored, bool)
            else int(modifiers.get(ability, 0))
        )
        save_mode = _with_gnomish_cunning_save(
            getattr(character, "species", None), ability, None
        )
        save_mode = _with_dwarven_resilience_save(
            getattr(character, "species", None), [key], save_mode
        )
        if save_mode == "advantage":
            first = generator.roll_d20()
            second = generator.roll_d20()
            d20 = max(first, second)
        elif save_mode == "disadvantage":
            first = generator.roll_d20()
            second = generator.roll_d20()
            d20 = min(first, second)
        else:
            d20 = generator.roll_d20()
        success = d20 + modifier >= dc
        events.append(
            SaveEvent(
                actor=character.name,
                ability=ability,
                dc=dc,
                d20=d20,
                modifier=modifier,
                success=success,
                save_total=d20 + modifier,
            )
        )
        if success:
            entry = dict(active.get(key) or {})
            active, _removed = remove_condition(active, key)
            events.append(
                ConditionEvent(
                    target=character.name,
                    condition=key,
                    source=str(entry.get("source") or "истёкшая длительность"),
                    reason="removed",
                )
            )
            row = row_by_key.get(key.casefold())
            if row is not None:
                await db.delete(row)
    updated, removed = tick_durations(active, round_now=round_now)
    if removed:
        _emit_removals(
            events, target=character.name, removed=removed, active=active
        )
        for key in removed:
            row = row_by_key.get(key.casefold())
            if row is not None:
                await db.delete(row)
    for key, entry in updated.items():
        previous = active.get(key) or {}
        if entry == previous:
            continue
        row = row_by_key.get(key.casefold())
        if row is not None:
            row.duration = entry.get("duration")

    for creature_id, creature in state["creatures"].items():
        conditions = creature.get("conditions") or {}
        if not conditions:
            continue
        creature_save_ends = [
            key
            for key, entry in conditions.items()
            if isinstance(entry.get("duration"), dict)
            and entry["duration"].get("kind") == "save_ends"
        ]
        statblock = monsters_by_key.get(str(creature.get("key") or ""))
        statblock_saves: dict[str, Any] = {}
        if statblock is not None and isinstance(statblock.properties, dict):
            statblock_saves = statblock.properties.get("saving_throws") or {}
        for key in creature_save_ends:
            duration = conditions[key]["duration"]
            ability = str(duration.get("ability") or "constitution").casefold()
            modifier = int(statblock_saves.get(ability, 0))
            dc = int(duration.get("dc") or 10)
            d20 = generator.roll_d20()
            success = d20 + modifier >= dc
            events.append(
                SaveEvent(
                    actor=str(creature["name"]),
                    ability=ability,
                    dc=dc,
                    d20=d20,
                    modifier=modifier,
                    success=success,
                    save_total=d20 + modifier,
                )
            )
            if success:
                conditions, _ = remove_condition(conditions, key)
                _emit_removals(
                    events,
                    target=str(creature["name"]),
                    removed=[key],
                    active=conditions,
                )
        creature_updated, creature_removed = tick_durations(
            conditions, round_now=round_now
        )
        if creature_removed:
            _emit_removals(
                events,
                target=str(creature["name"]),
                removed=creature_removed,
                active=conditions,
            )
        if creature_updated != conditions or creature_removed:
            state["creatures"] = {
                **state["creatures"],
                creature_id: {**creature, "conditions": creature_updated},
            }


async def _clear_combat_conditions(
    db: AsyncSession,
    character: Any,
    *,
    events: list[Any],
) -> None:
    """Конец боя: снимаются все состояния персонажа с боевой длительностью."""
    active, row_by_key = await _character_condition_rows(db, character)
    updated, removed = remove_combat_durations(active)
    if removed:
        _emit_removals(
            events, target=character.name, removed=removed, active=active
        )
        for key in removed:
            row = row_by_key.get(key.casefold())
            if row is not None:
                await db.delete(row)
        del updated


def _remove_creature_until_damage(
    creature: dict[str, Any],
    *,
    events: list[Any],
) -> dict[str, Any]:
    """Урон по существу снимает его состояния с длительностью until_damage."""
    conditions = creature.get("conditions") or {}
    updated, removed = remove_until_damage(conditions)
    if removed:
        _emit_removals(
            events,
            target=str(creature.get("name", "")),
            removed=removed,
            active=conditions,
        )
    return {**creature, "conditions": updated}


def _roll_attack_d20(
    generator: RollGenerator,
    mode: str,
) -> tuple[int, tuple[int, ...]]:
    if mode == "advantage":
        first = generator.roll_d20()
        second = generator.roll_d20()
        return max(first, second), (first, second)
    if mode == "disadvantage":
        first = generator.roll_d20()
        second = generator.roll_d20()
        return min(first, second), (first, second)
    d20 = generator.roll_d20()
    return d20, (d20,)


def _character_resistances(character: Any) -> set[str]:
    data = _character_data(character)
    passive = data.get("passive_effects")
    if not isinstance(passive, dict):
        return set()
    raw = passive.get("resistances")
    if not isinstance(raw, list):
        return set()
    return {
        item.strip().casefold()
        for item in raw
        if isinstance(item, str) and item.strip()
    }


async def _apply_character_damage(
    db: AsyncSession,
    character: Any,
    *,
    source: str,
    damage_rolls: list[DamageRoll],
    events: list[Any],
    generator: RollGenerator,
    character_flags: dict[str, Any] | None = None,
    critical: bool = False,
) -> bool:
    """Пропускает урон по персонажу через конвейер: сопротивления ярости,
    временные хиты, концентрация, правила 0 хитов, снятие until_damage.
    Возвращает True, если персонаж погиб."""
    raging = isinstance(_character_data(character).get("rage"), dict)
    resistances = _character_resistances(character)
    effective: list[tuple[DamageRoll, int]] = []
    for roll in damage_rolls:
        amount = roll.amount
        damage_type = str(roll.damage_type or "").casefold()
        resisted = damage_type in resistances or (
            raging and damage_type in RAGE_RESIST_TYPES
        )
        if resisted:
            amount = amount // 2
        if amount > 0:
            effective.append((roll, amount))
    total = sum(amount for _, amount in effective)
    if total <= 0:
        return False
    _mark_rage_flag(character, "damaged")
    hp_before = int(character.current_hp)
    temp_before = int(getattr(character, "temp_hp", 0) or 0)
    character_state = _character_state(character)
    for roll, amount in effective:
        character_state, damage_event = apply_damage(
            character_state,
            amount,
            damage_type=roll.damage_type,
        )
        events.append(damage_event)
    _apply_character_state(character, character_state)
    hp_after = int(character_state["hp"])
    knocked_out = hp_before > 0 and hp_after == 0
    _break_concentration_from_damage(
        character,
        damage_amount=total,
        hp_after=hp_after,
        events=events,
        generator=generator,
        exhaustion_penalty=int((character_flags or {}).get("d20_penalty", 0)),
    )
    if knocked_out and damage_kills_instantly(
        hp_before=hp_before,
        damage_amount=total,
        temp_hp_before=temp_before,
        max_hp=int(character.max_hp),
    ):
        _set_death_saves(
            character,
            {"successes": 0, "failures": 0, "stable": False, "dead": True},
        )
        events.append(
            DeathSaveFailureEvent(
                actor=character.name,
                source=f"{source}: массивный урон",
                failures_added=0,
                successes=0,
                failures=0,
                dead=True,
            )
        )
        return True
    if hp_after == 0 and hp_before == 0 and not _character_dead(character):
        death_saves = _character_data(character).get("death_saves") or {}
        new_saves, added = death_save_failures_from_damage(
            damage_critical=critical,
            successes=int(death_saves.get("successes", 0)),
            failures=int(death_saves.get("failures", 0)),
            stable=bool(death_saves.get("stable", False)),
            dead=bool(death_saves.get("dead", False)),
        )
        _set_death_saves(character, new_saves)
        events.append(
            DeathSaveFailureEvent(
                actor=character.name,
                source=source,
                failures_added=added,
                successes=new_saves["successes"],
                failures=new_saves["failures"],
                dead=new_saves["dead"],
            )
        )
        if new_saves["dead"]:
            return True
    await _remove_character_conditions_by_kind(
        db, character, events=events, kind="until_damage"
    )
    return False


async def _monster_attack(
    db: AsyncSession,
    character: Any,
    *,
    campaign_id: Any,
    creature: dict[str, Any],
    action: dict[str, Any],
    generator: RollGenerator,
    events: list[Any],
    character_flags: dict[str, Any] | None = None,
    effects: dict[str, dict[str, Any]] | None = None,
) -> bool:
    """Ход монстра: одна атака по персонажу. Возвращает True, если
    персонаж погиб."""
    attack_bonus = int(action.get("attack_bonus") or 0)
    action_name = str(action.get("name") or "атака")
    action_kind = str(action.get("kind") or "melee")
    attack_kind = "ranged" if action_kind == "ranged" else "melee"
    target_ac = int(character.armor_class)
    creature_flags = aggregate_flags(
        creature.get("conditions") or {}, effects or {}
    )
    mode = _combined_attack_mode(
        creature_flags,
        character_flags,
        attack_kind=attack_kind,
    )
    at_zero_hp = int(character.current_hp) <= 0
    if at_zero_hp:
        first = generator.roll_d20()
        second = generator.roll_d20()
        d20 = choose_advantage_d20(first, second)
        dice: tuple[int, ...] = (first, second)
        mode = "advantage"
    else:
        d20, dice = _roll_attack_d20(generator, mode)
    outcome = attack_outcome(attack_bonus, d20, target_ac, critical_on_nat20=True)
    critical = bool(outcome["critical"]) or (at_zero_hp and outcome["hit"])
    if outcome["hit"] and crit_on_hit(
        character_flags or {}, attack_kind=attack_kind
    ):
        critical = True
    damage_rolls: list[DamageRoll] = []
    if outcome["hit"]:
        for entry in action.get("damage") or []:
            if not isinstance(entry, dict):
                continue
            try:
                roll = roll_damage(
                    generator,
                    str(entry.get("dice") or ""),
                    critical=critical,
                )
            except CharacterRulesError:
                continue
            damage_rolls.append(
                DamageRoll(
                    dice=roll.dice,
                    amount=roll.amount,
                    damage_type=entry.get("type"),
                    critical=roll.critical,
                )
            )
    events.append(
        AttackEvent(
            attacker=str(creature["name"]),
            target=character.name,
            attack_bonus=attack_bonus,
            d20=d20,
            dice=dice,
            mode=mode,
            target_ac=target_ac,
            hit=bool(outcome["hit"]),
            critical=critical,
            attack_total=int(outcome["attack_total"]),
            damage=tuple(damage_rolls),
            attack_name=action_name,
        )
    )
    source = f"{creature['name']} ({action_name})"
    if not outcome["hit"]:
        return False
    died = await _apply_character_damage(
        db,
        character,
        source=source,
        damage_rolls=damage_rolls,
        events=events,
        generator=generator,
        character_flags=character_flags,
        critical=critical,
    )
    if died:
        return True
    raw_condition = action.get("condition_on_hit")
    if isinstance(raw_condition, str) and raw_condition.strip():
        applied = await _upsert_character_condition(
            db,
            character,
            condition_key=raw_condition,
            source=source,
            applied_sequence=await next_sequence(db, campaign_id),
            events=events,
            effects=effects,
        )
        if applied is not None:
            events.append(
                ConditionEvent(
                    target=character.name,
                    condition=str(applied["condition"]),
                    source=source,
                    level=applied.get("level"),
                )
            )
    return False


async def _monster_save_action(
    db: AsyncSession,
    character: Any,
    *,
    campaign_id: Any,
    creature: dict[str, Any],
    action: dict[str, Any],
    generator: RollGenerator,
    events: list[Any],
    character_flags: dict[str, Any] | None = None,
    effects: dict[str, dict[str, Any]] | None = None,
) -> bool:
    """Save-действие монстра: спасбросок персонажа против DC статблока.

    Провал — полный урон и состояния, успех — половина при
    save_effect="half", иначе ничего. Возвращает True, если персонаж
    погиб."""
    action_name = str(action.get("name") or "действие")
    ability = str(action.get("ability") or "constitution").casefold()
    dc = int(action.get("dc") or 10)
    flags = character_flags or {}
    exhaustion_penalty = int(flags.get("d20_penalty", 0))
    modifier = _character_save_modifier(character, ability) - exhaustion_penalty
    auto_fail = save_auto_fail(flags, ability)
    save_mode = _with_gnomish_cunning_save(
        getattr(character, "species", None),
        ability,
        condition_roll_mode(flags, kind="save", ability=ability),
    )
    save_mode = _with_dwarven_resilience_save(
        getattr(character, "species", None),
        action.get("conditions_on_fail"),
        save_mode,
    )
    if save_mode in ("advantage", "disadvantage"):
        first = generator.roll_d20()
        second = generator.roll_d20()
        d20 = (
            max(first, second)
            if save_mode == "advantage"
            else min(first, second)
        )
    else:
        d20 = generator.roll_d20()
    success = (not auto_fail) and d20 + modifier >= dc
    save_effect = action.get("save_effect")
    source = f"{creature['name']} ({action_name})"
    damage_rolls: list[DamageRoll] = []
    for entry in action.get("damage") or []:
        if not isinstance(entry, dict):
            continue
        try:
            roll = roll_damage(
                generator,
                str(entry.get("dice") or ""),
            )
        except CharacterRulesError:
            continue
        amount = roll.amount
        if success and save_effect == "half":
            amount = max(amount // 2, 0)
        elif success:
            continue
        damage_rolls.append(
            DamageRoll(
                dice=roll.dice,
                amount=amount,
                damage_type=entry.get("type"),
                critical=False,
            )
        )
    events.append(
        SaveEvent(
            actor=character.name,
            ability=ability,
            dc=dc,
            d20=d20,
            modifier=modifier,
            success=success,
            save_total=d20 + modifier,
            damage=tuple(damage_rolls),
            save_effect=save_effect if isinstance(save_effect, str) else None,
            action=action_name,
        )
    )
    if damage_rolls:
        died = await _apply_character_damage(
            db,
            character,
            source=source,
            damage_rolls=damage_rolls,
            events=events,
            generator=generator,
            character_flags=character_flags,
        )
        if died:
            return True
    if not success:
        for raw_condition in action.get("conditions_on_fail") or []:
            applied = await _upsert_character_condition(
                db,
                character,
                condition_key=str(raw_condition),
                source=source,
                applied_sequence=await next_sequence(db, campaign_id),
                events=events,
                effects=effects,
            )
            if applied is not None:
                events.append(
                    ConditionEvent(
                        target=character.name,
                        condition=str(applied["condition"]),
                        source=source,
                        level=applied.get("level"),
                    )
                )
    return False


async def _run_monster_turns(
    db: AsyncSession,
    character: Any,
    *,
    campaign_id: Any,
    state: dict[str, Any],
    entries: list[dict[str, Any]],
    monsters_by_key: dict[str, MonsterStatblock],
    generator: RollGenerator,
    events: list[Any],
    notes: list[str],
    character_flags: dict[str, Any] | None = None,
    effects: dict[str, dict[str, Any]] | None = None,
) -> bool:
    """Ходы монстров в порядке инициативы. Возвращает True, если персонаж
    погиб."""
    for entry in entries:
        if entry.get("kind") != "creature":
            continue
        creature = state["creatures"].get(str(entry.get("id")))
        if creature is None or creature.get("dead"):
            continue
        creature_flags = aggregate_flags(
            creature.get("conditions") or {}, effects or {}
        )
        if creature_flags.get("no_actions"):
            notes.append(
                f"{creature['name']} пропускает ход: бездействует"
            )
            continue
        statblock = monsters_by_key.get(str(creature.get("key") or ""))
        if statblock is None:
            notes.append(f"{creature['name']} пропускает ход: статблок недоступен")
            continue
        properties = (
            statblock.properties if isinstance(statblock.properties, dict) else {}
        )
        uses_left = dict(creature.get("uses_left") or {})
        candidates = monster_action_candidates(properties)
        chosen: dict[str, Any] | None = None
        for candidate in candidates:
            actions = (
                candidate["actions"]
                if candidate["plan"] == "attacks"
                else [candidate["action"]]
            )
            pending_uses = dict(uses_left)
            gated = []
            for action in actions:
                recharge = action.get("recharge")
                recharge_value: int | None = None
                if isinstance(recharge, list) and len(recharge) == 2:
                    recharge_value = generator.roll_d6()
                name = str(action.get("name") or "")
                if not action_available(
                    action,
                    recharge_value=recharge_value,
                    uses_left=pending_uses.get(name),
                ):
                    gated = []
                    break
                if name in pending_uses:
                    pending_uses[name] = max(int(pending_uses[name]) - 1, 0)
                gated.append(action)
            if gated:
                chosen = {
                    "plan": candidate["plan"],
                    "actions": gated,
                }
                uses_left = pending_uses
                break
        if chosen is None:
            notes.append(f"{creature['name']} пропускает ход: нет доступного действия")
            continue
        character_died = False
        for action in chosen["actions"]:
            if chosen["plan"] == "save" or action.get("kind") == "save":
                character_died = await _monster_save_action(
                    db,
                    character,
                    campaign_id=campaign_id,
                    creature=creature,
                    action=action,
                    generator=generator,
                    events=events,
                    character_flags=character_flags,
                    effects=effects,
                )
            else:
                character_died = await _monster_attack(
                    db,
                    character,
                    campaign_id=campaign_id,
                    creature=creature,
                    action=action,
                    generator=generator,
                    events=events,
                    character_flags=character_flags,
                    effects=effects,
                )
            if character_died:
                break
        if uses_left != dict(creature.get("uses_left") or {}):
            state["creatures"] = {
                **state["creatures"],
                str(creature["id"]): {**creature, "uses_left": uses_left},
            }
        if character_died:
            return True
    return False


async def resolve_combat_turn(
    db: AsyncSession,
    *,
    campaign_id: Any,
    character: Any,
    intent: TurnIntent,
    text: str,
    generator: RollGenerator,
) -> CombatTurnResult:
    normalized = _normalize_text(text)
    scene = await get_or_create_scene_state(db, campaign_id)
    state = read_scene_state(scene)

    if intent.kind == "rest":
        if state["combat"] is not None:
            return _deferred("нельзя отдыхать в активном бою", "rest")
        effects = await condition_effects(db)
        rest_flags = await character_condition_flags(db, character)
        if rest_flags.get("no_actions"):
            return _deferred(
                "персонаж бездействует: отдых недоступен",
                "rest",
            )
        return await _resolve_rest(db, character, intent, generator=generator)

    if intent.kind == "death_save":
        return await _resolve_death_save_turn(
            db,
            character,
            campaign_id=campaign_id,
            state=state,
            generator=generator,
        )

    if intent.kind not in {"attack", "cast", "ability"}:
        return _deferred("неизвестный тип боевого хода", intent.kind)

    if character.current_hp <= 0 or _character_dead(character):
        return _deferred(
            "персонаж без сознания или мёртв: боевые действия недоступны",
            intent.kind,
        )

    await _ensure_class_resources(db, character)
    data_at_start = _character_data(character)
    if (
        intent.kind == "cast"
        and isinstance(data_at_start.get("rage"), dict)
    ):
        return _deferred("нельзя кастовать в ярости", "cast")

    effects = await condition_effects(db)
    base_flags = await character_condition_flags(db, character)
    character_flags = _merge_dodge_flags(base_flags, data_at_start)
    if character_flags.get("no_actions"):
        return _deferred(
            "персонаж бездействует: боевые действия недоступны",
            intent.kind,
        )

    if intent.kind == "attack" and intent.stunning_strike:
        if str(getattr(character, "character_class", "") or "") != "Monk":
            return _deferred(
                "оглушающий удар доступен только монаху", "attack"
            )
        if int(getattr(character, "level", 1) or 1) < 5:
            return _deferred(
                "оглушающий удар доступен монаху с 5 уровня", "attack"
            )
        focus = _resource_entry(data_at_start, "focus_points")
        if focus is None or focus["remaining"] <= 0:
            return _deferred(
                "нет очков фокуса для оглушающего удара", "attack"
            )

    monsters = await load_monsters(db)
    monsters_by_key = _monsters_by_key(monsters)

    prepared_ability: _PreparedAbility | None = None
    if intent.kind == "ability":
        prepared_ability, reason = _prepare_ability(
            intent,
            character=character,
            state=state,
            normalized=normalized,
            monsters=monsters,
            monsters_by_key=monsters_by_key,
        )
        prepared_attack = None
        prepared_cast = None
    elif intent.kind == "attack":
        manual_attacks = await load_character_attacks(db, character.id)
        item_rows = await load_character_items(db, character.id)
        spell_rows = await load_character_spells(db, character.id)
        attacks = attack_candidates(
            character, item_rows, spell_rows, manual_attacks
        )
        prepared_attack, reason = _prepare_attack(
            normalized,
            attacks=attacks,
            state=state,
            monsters=monsters,
            character=character,
            weapon_grip=intent.weapon_grip,
        )
        prepared_cast = None
    else:
        spell_rows = await load_character_spells(db, character.id)
        prepared_cast, reason = _prepare_cast(
            normalized,
            spell_rows=spell_rows,
            state=state,
            monsters=monsters,
            character=character,
            slot_level=intent.slot_level,
        )
        prepared_attack = None
    if (
        prepared_attack is None
        and prepared_cast is None
        and prepared_ability is None
    ):
        return _deferred(reason or "боевой ход не распознан", intent.kind)

    target = (
        prepared_attack.target
        if prepared_attack is not None
        else (
            prepared_cast.target
            if prepared_cast is not None
            else (
                prepared_ability.target
                if prepared_ability is not None
                else None
            )
        )
    )
    events: list[Any] = []
    notes: list[str] = []
    initiative_entries: list[InitiativeEntry] = []
    turn_state = _TurnAttackState()
    combat = state["combat"]
    materialized: dict[str, Any] | None = None

    if combat is None:
        if target is not None:
            if target.statblock is not None:
                materialized = _new_creature_from_statblock(
                    target.statblock,
                    matched_alias=target.creature_id,
                )
                state["creatures"] = {
                    **state["creatures"],
                    str(materialized["id"]): materialized,
                }
            combat = _start_combat(
                character,
                state=state,
                generator=generator,
                exhaustion_penalty=int(
                    character_flags.get("d20_penalty", 0)
                ),
            )
            initiative_entries = [
                InitiativeEntry(
                    combatant=str(entry["name"]),
                    bonus=int(entry["bonus"]),
                    d20=int(entry["d20"]),
                    total=int(entry["total"]),
                )
                for entry in combat["order"]
            ]
    else:
        if target is not None and target.statblock is not None:
            materialized = _new_creature_from_statblock(
                target.statblock,
                matched_alias=target.creature_id,
            )
            initiative = _roll_creature_initiative(materialized, generator)
            state["creatures"] = {
                **state["creatures"],
                str(materialized["id"]): materialized,
            }
            combat["order"] = sort_initiative_order(
                [
                    *combat["order"],
                    initiative_order_entry(
                        entity_id=str(materialized["id"]),
                        kind="creature",
                        name=str(materialized["name"]),
                        d20=int(initiative["d20"]),
                        bonus=int(initiative["bonus"]),
                    ),
                ]
            )
            initiative_entries.append(
                InitiativeEntry(
                    combatant=str(materialized["name"]),
                    bonus=int(initiative["bonus"]),
                    d20=int(initiative["d20"]),
                    total=int(initiative["total"]),
                )
            )

    round_now: int | None = int(combat["round"]) if combat is not None else None
    character_died = False
    if combat is not None:
        pre_entries, post_entries = _split_combat_order(combat)
        if pre_entries:
            character_died = await _run_monster_turns(
                db,
                character,
                campaign_id=campaign_id,
                state=state,
                entries=pre_entries,
                monsters_by_key=monsters_by_key,
                generator=generator,
                events=events,
                notes=notes,
                character_flags=character_flags,
                effects=effects,
            )

    deferred_reason: str | None = None
    if character_died:
        deferred_reason = "персонаж погиб до своего хода, действие пропущено"
    else:
        if character.current_hp <= 0:
            deferred_reason = "персонаж без сознания, действие пропущено"
        else:
            data_now = _character_data(character)
            if combat is not None:
                _expire_dodge(character, data_now, round_now, notes)
            await db.refresh(character, ["conditions"])
            base_flags = await character_condition_flags(db, character)
            character_flags = _merge_dodge_flags(
                base_flags, _character_data(character)
            )
            if character_flags.get("no_actions"):
                deferred_reason = (
                    "персонаж бездействует: боевые действия недоступны"
                )
            else:
                if target is not None:
                    if target.creature is not None:
                        target_creature_id = str(target.creature["id"])
                        target_creature = target.creature
                    else:
                        target_creature_id = str(materialized["id"])
                        target_creature = materialized
                else:
                    target_creature_id = ""
                    target_creature = None
                if prepared_ability is not None:
                    await _execute_ability(
                        db,
                        character,
                        campaign_id=campaign_id,
                        state=state,
                        prepared=prepared_ability,
                        creature_id=target_creature_id or None,
                        creature=target_creature,
                        monsters_by_key=monsters_by_key,
                        generator=generator,
                        events=events,
                        notes=notes,
                        effects=effects,
                        character_flags=character_flags,
                        turn_state=turn_state,
                    )
                    character_flags = _merge_dodge_flags(
                        base_flags, _character_data(character)
                    )
                elif prepared_attack is not None:
                    target_statblock = None
                    if target_creature is not None:
                        target_statblock = monsters_by_key.get(
                            str(target_creature.get("key") or "")
                        )
                    _execute_attack(
                        character,
                        attack=prepared_attack.attack,
                        creature_id=target_creature_id,
                        creature=target_creature,
                        state=state,
                        generator=generator,
                        events=events,
                        character_flags=character_flags,
                        effects=effects,
                        stunning_strike=intent.stunning_strike,
                        round_now=round_now,
                        target_statblock=target_statblock,
                        damage_expr=prepared_attack.damage_expr,
                        damage_type=prepared_attack.damage_type,
                        die_minimum=prepared_attack.die_minimum,
                        is_weapon=prepared_attack.is_weapon,
                        sneak_attack_dice=prepared_attack.sneak_attack_dice,
                        turn_state=turn_state,
                    )
                elif prepared_cast is not None:
                    _execute_cast(
                        character,
                        prepared=prepared_cast,
                        creature_id=target_creature_id or None,
                        creature=target_creature,
                        state=state,
                        monsters_by_key=monsters_by_key,
                        generator=generator,
                        events=events,
                        character_flags=character_flags,
                        effects=effects,
                        notes=notes,
                    )
        if combat is not None:
            _, post_entries = _split_combat_order(combat)
            if post_entries:
                character_died = await _run_monster_turns(
                    db,
                    character,
                    campaign_id=campaign_id,
                    state=state,
                    entries=post_entries,
                    monsters_by_key=monsters_by_key,
                    generator=generator,
                    events=events,
                    notes=notes,
                    character_flags=character_flags,
                    effects=effects,
                )

    combat_over = False
    if combat is not None:
        if character_died or _character_dead(character) or not _monsters_alive(
            state
        ):
            combat_over = True
            state["creatures"] = {}
            state["combat"] = None
            await _clear_combat_conditions(db, character, events=events)
            _clear_transient_combat_state(character, events=events)
        else:
            state["combat"] = {**combat, "round": int(combat["round"]) + 1}
            await _tick_condition_durations(
                db,
                character,
                state=state,
                monsters_by_key=monsters_by_key,
                effects=effects,
                generator=generator,
                events=events,
                round_now=int(round_now or combat["round"]),
            )
            _tick_rage_rounds(character, events=events)

    payload = CombatEvent(
        initiative=tuple(initiative_entries),
        events=tuple(events),
        note="; ".join(notes) if notes else None,
        round=round_now,
        combat_over=True if combat_over else None,
    ).to_payload()
    return CombatTurnResult(
        combat=payload,
        deferred_reason=deferred_reason,
        intent_kind=intent.kind,
        scene_state=(
            state
            if combat is not None or prepared_ability is not None
            else None
        ),
    )


def _prepare_attack(
    normalized: str,
    *,
    attacks: list[dict[str, Any]],
    state: dict[str, Any],
    monsters: list[MonsterStatblock],
    character: Any,
    weapon_grip: str | None = None,
) -> tuple[_PreparedAttack | None, str | None]:
    """Чистая валидация атаки: без кубика и без изменения состояния."""
    creature_id, creature, statblock, ambiguous = match_creature(
        normalized, creatures=state["creatures"], monsters=monsters
    )
    if ambiguous is not None:
        return None, ambiguous
    if creature is None and statblock is None:
        return None, "цель боя не распознана"
    if not attacks:
        return None, "у персонажа нет оружия для атаки"
    attack = match_attack(attacks, normalized)
    if attack is None:
        return None, "оружие атаки не распознано"
    raw_damage = str(attack.get("damage") or "")
    dice_expr, damage_type = split_damage_expression(raw_damage)
    try:
        parse_dice_expression(dice_expr)
    except CharacterRulesError:
        return None, f"не удалось разобрать урон оружия: {raw_damage}"
    is_weapon = attack.get("is_weapon") is True
    raw_traits = attack.get("weapon_traits")
    traits = [
        str(trait).strip().casefold()
        for trait in (raw_traits if isinstance(raw_traits, list) else [])
        if isinstance(trait, str) and trait.strip()
    ]
    two_handed_trait = any(
        trait.startswith("two-handed") for trait in traits
    )
    versatile_trait = any(
        trait.startswith("versatile") for trait in traits
    )
    if weapon_grip not in (None, "one_handed", "two_handed"):
        return None, "недопустимый хват оружия"
    if weapon_grip is not None and not is_weapon:
        return None, "хват оружия доступен только для оружия из каталога"
    if weapon_grip == "one_handed" and two_handed_trait:
        return None, (
            f"оружие «{attack.get('name')}» требует хвата двумя руками"
        )
    if weapon_grip == "two_handed" and not (
        two_handed_trait or versatile_trait
    ):
        return None, (
            f"оружие «{attack.get('name')}» нельзя удержать двумя руками"
        )
    damage_expr = dice_expr
    if (
        weapon_grip == "two_handed"
        and versatile_trait
        and not two_handed_trait
    ):
        versatile_damage = attack.get("versatile_damage")
        if not isinstance(versatile_damage, str) or not versatile_damage.strip():
            return None, (
                "не удалось разобрать урон оружия двумя руками: "
                f"{raw_damage}"
            )
        versatile_expr = versatile_damage.strip()
        try:
            parse_dice_expression(versatile_expr)
        except CharacterRulesError:
            return None, (
                "не удалось разобрать урон оружия двумя руками: "
                f"{versatile_damage}"
            )
        damage_expr = versatile_expr
    actual_two_handed = two_handed_trait or weapon_grip == "two_handed"
    feat_effects = feat_effects_from_data(
        character.data if isinstance(character.data, dict) else {}
    )
    die_minimum_raw = feat_effects.get("weapon_damage_die_minimum")
    die_minimum: int | None = None
    if (
        is_weapon
        and not attack.get("ranged")
        and actual_two_handed
        and (two_handed_trait or versatile_trait)
        and isinstance(die_minimum_raw, int)
        and not isinstance(die_minimum_raw, bool)
        and die_minimum_raw >= 1
    ):
        die_minimum = die_minimum_raw
    sneak_attack_dice: str | None = None
    if is_weapon and (
        bool(attack.get("ranged"))
        or any(trait.startswith("finesse") for trait in traits)
    ):
        character_class = str(getattr(character, "character_class", "") or "")
        resources = (
            character.data.get("class_resources")
            if isinstance(character.data, dict)
            else None
        )
        if character_class == "Rogue" and isinstance(resources, dict):
            sneak_attack_dice = sneak_attack_dice_value(
                resources.get("sneak_attack")
            )
    target = _TargetRef(
        creature_id=creature_id,
        creature=creature,
        statblock=statblock,
    )
    return (
        _PreparedAttack(
            attack=attack,
            target=target,
            damage_expr=damage_expr,
            damage_type=damage_type,
            die_minimum=die_minimum,
            is_weapon=is_weapon,
            sneak_attack_dice=sneak_attack_dice,
        ),
        None,
    )


def _resource_entry(data: dict[str, Any], key: str) -> dict[str, Any] | None:
    entry = (data.get("class_resources") or {}).get(key)
    if (
        not isinstance(entry, dict)
        or not isinstance(entry.get("total"), int)
        or isinstance(entry.get("total"), bool)
        or not isinstance(entry.get("remaining"), int)
        or isinstance(entry.get("remaining"), bool)
    ):
        return None
    return entry


def _spend_class_resource(
    character: Any,
    key: str,
    *,
    amount: int = 1,
) -> dict[str, Any] | None:
    """Тратит классовый ресурс и возвращает обновлённую запись."""
    data = _character_data(character)
    entry = _resource_entry(data, key)
    if entry is None or entry["remaining"] < amount:
        return None
    remaining = entry["remaining"] - amount
    character.data = {
        **data,
        "class_resources": {
            **(data.get("class_resources") or {}),
            key: {**entry, "remaining": remaining},
        },
    }
    return {**entry, "remaining": remaining}


def _merge_dodge_flags(
    flags: dict[str, Any],
    data: dict[str, Any],
) -> dict[str, Any]:
    """Dodge: помеха атакам по персонажу и преимущество DEX-спасбросков."""
    if not isinstance(data.get("dodge"), dict):
        return flags
    advantage_on = set(flags.get("advantage_on") or ())
    advantage_on.add("saves_dex")
    return {
        **flags,
        "attacks_against_disadvantage": True,
        "advantage_on": sorted(advantage_on),
    }


def _expire_dodge(
    character: Any,
    data: dict[str, Any],
    round_now: int | None,
    notes: list[str],
) -> None:
    """Уклонение действует до начала следующего хода персонажа."""
    dodge = data.get("dodge")
    if not isinstance(dodge, dict):
        return
    dodge_round = dodge.get("round")
    if (
        isinstance(dodge_round, int)
        and not isinstance(dodge_round, bool)
        and isinstance(round_now, int)
        and dodge_round < round_now
    ):
        character.data = {**data, "dodge": None}
        notes.append("уклонение закончилось")
    elif not isinstance(dodge_round, int):
        character.data = {**data, "dodge": None}


def _clear_transient_combat_state(
    character: Any,
    *,
    events: list[Any],
) -> None:
    """Конец боя: ярость и уклонение прекращаются."""
    data = _character_data(character)
    rage = data.get("rage")
    if isinstance(rage, dict):
        events.append(
            RageEvent(
                actor=character.name,
                state="end",
                rounds_left=0,
                damage_bonus=0,
                reason="бой окончен",
            )
        )
    character.data = {**data, "rage": None, "dodge": None}


def _mark_rage_flag(character: Any, flag: str) -> None:
    """Отмечает в data.rage, что персонаж атаковал или получал урон."""
    data = _character_data(character)
    rage = data.get("rage")
    if not isinstance(rage, dict) or rage.get(flag) is True:
        return
    character.data = {**data, "rage": {**rage, flag: True}}


def _tick_rage_rounds(character: Any, *, events: list[Any]) -> None:
    """Конец боевого раунда: ярость гаснет, если персонаж не атаковал и не
    получал урон; иначе rounds_left −1 (10 минут ≈ 100 раундов), конец на 0."""
    data = _character_data(character)
    rage = data.get("rage")
    if not isinstance(rage, dict):
        return
    rounds_left = rage.get("rounds_left")
    if not isinstance(rounds_left, int) or isinstance(rounds_left, bool):
        return
    attacked = bool(rage.get("attacked"))
    damaged = bool(rage.get("damaged"))
    if not attacked and not damaged:
        character.data = {**data, "rage": None}
        events.append(
            RageEvent(
                actor=character.name,
                state="end",
                rounds_left=0,
                damage_bonus=0,
                reason="угасла: персонаж не атаковал и не получал урон",
            )
        )
        return
    if rounds_left <= 1:
        character.data = {**data, "rage": None}
        events.append(
            RageEvent(
                actor=character.name,
                state="end",
                rounds_left=0,
                damage_bonus=0,
                reason="истекла",
            )
        )
        return
    character.data = {
        **data,
        "rage": {
            **rage,
            "rounds_left": rounds_left - 1,
            "attacked": False,
            "damaged": False,
        },
    }


def _creature_type(
    monsters_by_key: dict[str, MonsterStatblock],
    creature: dict[str, Any],
) -> str:
    statblock = monsters_by_key.get(str(creature.get("key") or ""))
    if statblock is None or not isinstance(statblock.properties, dict):
        return ""
    return str(statblock.properties.get("type") or "").casefold()


async def _ensure_class_resources(db: AsyncSession, character: Any) -> None:
    """Ленивая инициализация legacy-персонажей без data.class_resources.

    Для Rogue с существующим словарём дополняет только информационную
    sneak_attack из канонической таблицы, не трогая остатки других ресурсов.
    """
    data = _character_data(character)
    character_class = str(getattr(character, "character_class", "") or "")
    resources = data.get("class_resources")
    if isinstance(resources, dict):
        if character_class != "Rogue":
            return
        if sneak_attack_dice_value(resources.get("sneak_attack")) is not None:
            return
        rules = await get_rules_index(db, categories=("resource_table",))
        computed = compute_class_resources(
            rules,
            character_class=character_class,
            level=int(getattr(character, "level", 1) or 1),
            charisma_mod=0,
        )
        updated = dict(resources)
        if "sneak_attack" in computed:
            updated["sneak_attack"] = computed["sneak_attack"]
        else:
            updated.pop("sneak_attack", None)
        character.data = {**data, "class_resources": updated}
        return
    if not character_class:
        return
    rules = await get_rules_index(db, categories=("resource_table",))
    modifiers = data.get("ability_modifiers") or {}
    charisma = modifiers.get("charisma")
    charisma_mod = (
        charisma
        if isinstance(charisma, int) and not isinstance(charisma, bool)
        else 0
    )
    computed = compute_class_resources(
        rules,
        character_class=character_class,
        level=int(getattr(character, "level", 1) or 1),
        charisma_mod=charisma_mod,
    )
    character.data = {
        **_character_data(character),
        "class_resources": computed,
    }


def _prepared_target(
    normalized: str,
    *,
    state: dict[str, Any],
    monsters: list[MonsterStatblock],
) -> tuple[_TargetRef | None, str | None]:
    creature_id, creature, statblock, ambiguous = match_creature(
        normalized, creatures=state["creatures"], monsters=monsters
    )
    if ambiguous is not None:
        return None, ambiguous
    if creature is None and statblock is None:
        return None, None
    return (
        _TargetRef(
            creature_id=creature_id,
            creature=creature,
            statblock=statblock,
        ),
        None,
    )


def _prepare_ability(
    intent: TurnIntent,
    *,
    character: Any,
    state: dict[str, Any],
    normalized: str,
    monsters: list[MonsterStatblock],
    monsters_by_key: dict[str, MonsterStatblock],
) -> tuple[_PreparedAbility | None, str | None]:
    """Чистая валидация классовой способности: без кубика и без мутаций."""
    data = _character_data(character)
    key = str(intent.ability_key or "")
    character_class = str(getattr(character, "character_class", "") or "")
    if key == "rage":
        if isinstance(data.get("rage"), dict):
            return None, "персонаж уже в ярости"
        entry = _resource_entry(data, "rages")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет доступных применений ярости"
        return _PreparedAbility("rage"), None
    if key == "rage_end":
        if not isinstance(data.get("rage"), dict):
            return None, "персонаж не в ярости"
        return _PreparedAbility("rage_end"), None
    if key == "dodge":
        if state["combat"] is None:
            return None, "уклонение доступно только в бою"
        entry = _resource_entry(data, "focus_points")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет очков фокуса для уклонения"
        return _PreparedAbility("dodge"), None
    if key == "second_wind":
        entry = _resource_entry(data, "second_wind")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет доступных применений второго дыхания"
        return _PreparedAbility("second_wind"), None
    if key == "lay_on_hands":
        entry = _resource_entry(data, "lay_on_hands")
        if entry is None:
            return None, "нет запаса наложения рук"
        if intent.amount is None:
            return None, "укажи, сколько хитов потратить наложением рук"
        if intent.amount <= 0:
            return None, "некорректное число хитов наложения рук"
        if intent.amount > entry["remaining"]:
            return None, "недостаточно хитов в запасе наложения рук"
        target, target_reason = _prepared_target(
            normalized,
            state=state,
            monsters=monsters,
        )
        if target_reason is not None:
            return None, target_reason
        if target is not None:
            return None, "лечение другого существа пока арбитрское"
        return _PreparedAbility("lay_on_hands", amount=intent.amount), None
    if key == "divine_spark":
        if character_class != "Cleric":
            return None, "божественная искра доступна только жрецу"
        entry = _resource_entry(data, "channel_divinity")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет применений божественного канала"
        mode = str(intent.ability_mode or "")
        if mode == "heal":
            target, target_reason = _prepared_target(
                normalized,
                state=state,
                monsters=monsters,
            )
            if target_reason is not None:
                return None, target_reason
            if target is not None:
                return None, "лечение другого существа пока арбитрское"
            return _PreparedAbility("divine_spark", mode="heal"), None
        if mode == "damage":
            target, target_reason = _prepared_target(
                normalized,
                state=state,
                monsters=monsters,
            )
            if target_reason is not None:
                return None, target_reason
            if target is None:
                return None, "цель божественной искры не распознана"
            return (
                _PreparedAbility("divine_spark", mode="damage", target=target),
                None,
            )
        return None, "уточни, божественная искра лечит или наносит урон"
    if key == "turn_undead":
        if character_class not in {"Cleric", "Paladin"}:
            return None, "изгнание нежити доступно жрецу или паладину"
        entry = _resource_entry(data, "channel_divinity")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет применений божественного канала"
        has_undead = any(
            not creature.get("dead")
            and _creature_type(monsters_by_key, creature) == "undead"
            for creature in state["creatures"].values()
        )
        if not has_undead:
            return None, "в сцене нет нежити"
        return _PreparedAbility("turn_undead"), None
    if key == "flurry":
        if character_class != "Monk":
            return None, "шквал ударов доступен только монаху"
        entry = _resource_entry(data, "focus_points")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет очков фокуса для шквала ударов"
        if _unarmed_attack(character) is None:
            return None, "нет данных о кости боевых искусств"
        target, target_reason = _prepared_target(
            normalized,
            state=state,
            monsters=monsters,
        )
        if target_reason is not None:
            return None, target_reason
        if target is None:
            return None, "цель шквала ударов не распознана"
        return _PreparedAbility("flurry", target=target), None
    if key == "step_of_the_wind":
        if character_class != "Monk":
            return None, "шаг ветра доступен только монаху"
        entry = _resource_entry(data, "focus_points")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет очков фокуса для шага ветра"
        return _PreparedAbility("step_of_the_wind"), None
    if key == "bardic_inspiration":
        entry = _resource_entry(data, "bardic_inspiration")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет использований бардовского вдохновения"
        return _PreparedAbility("bardic_inspiration"), None
    if key == "magical_cunning":
        entry = _resource_entry(data, "magical_cunning")
        if entry is None or entry["remaining"] <= 0:
            return None, "нет применений магической хитрости"
        slots = data.get("spell_slots") or {}
        if slots.get("progression") != "warlock":
            return None, "магическая хитрость доступна только колдуну"
        total = slots.get("total")
        remaining = slots.get("remaining")
        if (
            isinstance(total, int)
            and not isinstance(total, bool)
            and isinstance(remaining, int)
            and not isinstance(remaining, bool)
            and remaining >= total
        ):
            return None, "все pact-ячейки уже полны"
        return _PreparedAbility("magical_cunning"), None
    if key == "sorcery_conversion":
        if character_class != "Sorcerer":
            return None, "конвертация чародейства доступна только чародею"
        resource = _resource_entry(data, "sorcery_points")
        if resource is None:
            return None, "нет очков чародейства"
        mode = str(intent.ability_mode or "")
        level = int(intent.amount or 0)
        if level < 1 or level > SORCERY_SLOT_MAX_LEVEL:
            return None, "уровень ячейки для конвертации не распознан"
        slots = data.get("spell_slots") or {}
        if slots.get("progression") not in ("full", "half"):
            return None, "конвертация чародейства требует ячеек заклинаний"
        if mode == "slot_from_points":
            cost = SORCERY_SLOT_COST[level]
            if resource["remaining"] < cost:
                return None, "недостаточно очков чародейства"
            return (
                _PreparedAbility(
                    "sorcery_conversion",
                    amount=level,
                    mode="slot_from_points",
                ),
                None,
            )
        if mode == "points_from_slot":
            slot_entry = (slots.get("slots") or {}).get(str(level))
            if (
                not isinstance(slot_entry, dict)
                or int(slot_entry.get("remaining") or 0) < 1
            ):
                return None, f"нет свободной ячейки {level}-го уровня"
            if resource["remaining"] >= resource["total"]:
                return None, "очки чародейства уже на максимуме"
            return (
                _PreparedAbility(
                    "sorcery_conversion",
                    amount=level,
                    mode="points_from_slot",
                ),
                None,
            )
        return None, "уточни направление конвертации чародейства"
    return None, "способность пока арбитрская"


async def _execute_ability(
    db: AsyncSession,
    character: Any,
    *,
    campaign_id: Any,
    state: dict[str, Any],
    prepared: _PreparedAbility,
    creature_id: str | None = None,
    creature: dict[str, Any] | None = None,
    monsters_by_key: dict[str, MonsterStatblock],
    generator: RollGenerator,
    events: list[Any],
    notes: list[str],
    effects: dict[str, dict[str, Any]],
    character_flags: dict[str, Any] | None = None,
    turn_state: _TurnAttackState | None = None,
) -> None:
    del db, campaign_id
    key = prepared.key
    if key == "rage":
        entry = _spend_class_resource(character, "rages")
        if entry is None:
            return
        damage_bonus = entry.get("damage_bonus")
        damage_bonus = (
            int(damage_bonus)
            if isinstance(damage_bonus, int)
            and not isinstance(damage_bonus, bool)
            else 0
        )
        data = _character_data(character)
        concentration = data.get("concentration")
        if isinstance(concentration, dict) and concentration.get("name"):
            events.append(
                ConcentrationBreakEvent(
                    actor=character.name,
                    spell=str(concentration["name"]),
                )
            )
            data = {**data, "concentration": None}
        character.data = {
            **data,
            "rage": {
                "rounds_left": RAGE_MAX_ROUNDS,
                "damage_bonus": damage_bonus,
                "attacked": True,
                "damaged": False,
            },
        }
        events.append(
            RageEvent(
                actor=character.name,
                state="start",
                rounds_left=RAGE_MAX_ROUNDS,
                damage_bonus=damage_bonus,
            )
        )
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="rages",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(AbilityEvent(actor=character.name, ability="rage"))
        return
    if key == "rage_end":
        data = _character_data(character)
        character.data = {**data, "rage": None}
        events.append(
            RageEvent(
                actor=character.name,
                state="end",
                rounds_left=0,
                damage_bonus=0,
                reason="завершена игроком",
            )
        )
        return
    if key == "dodge":
        entry = _spend_class_resource(character, "focus_points")
        if entry is None:
            return
        combat_round = int((state.get("combat") or {}).get("round") or 1)
        data = _character_data(character)
        character.data = {
            **data,
            "dodge": {"until": "start_of_next_turn", "round": combat_round},
        }
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="focus_points",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(
            AbilityEvent(
                actor=character.name,
                ability="dodge",
                detail="до начала следующего хода",
            )
        )
        return
    if key == "second_wind":
        entry = _spend_class_resource(character, "second_wind")
        if entry is None:
            return
        level = int(getattr(character, "level", 1) or 1)
        heal_die = generator.roll_die(10)
        amount = heal_die + level
        character_state = _character_state(character)
        updated, heal_event = apply_heal(character_state, amount)
        _apply_character_state(character, updated)
        events.append(
            HealEvent(
                target=character.name,
                amount=heal_event.amount,
                hp_before=heal_event.hp_before,
                hp_after=heal_event.hp_after,
            )
        )
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="second_wind",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(AbilityEvent(actor=character.name, ability="second_wind"))
        return
    if key == "lay_on_hands":
        amount = int(prepared.amount or 0)
        entry = _spend_class_resource(
            character, "lay_on_hands", amount=amount
        )
        if entry is None:
            return
        character_state = _character_state(character)
        updated, heal_event = apply_heal(character_state, amount)
        _apply_character_state(character, updated)
        events.append(
            HealEvent(
                target=character.name,
                amount=heal_event.amount,
                hp_before=heal_event.hp_before,
                hp_after=heal_event.hp_after,
            )
        )
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="lay_on_hands",
                spent=amount,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(
            AbilityEvent(actor=character.name, ability="lay_on_hands")
        )
        return
    if key == "divine_spark":
        entry = _spend_class_resource(character, "channel_divinity")
        if entry is None:
            return
        wis_mod = _ability_modifier(character, "wisdom")
        character_level = int(getattr(character, "level", 1) or 1)
        dice_count = (
            1
            + (1 if character_level >= 7 else 0)
            + (1 if character_level >= 13 else 0)
            + (1 if character_level >= 18 else 0)
        )
        dice_expr = (
            f"{dice_count}d8{wis_mod:+d}" if wis_mod else f"{dice_count}d8"
        )
        roll = roll_damage(generator, dice_expr)
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="channel_divinity",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        if prepared.mode == "heal":
            character_state = _character_state(character)
            updated, heal_event = apply_heal(character_state, roll.amount)
            _apply_character_state(character, updated)
            events.append(
                HealEvent(
                    target=character.name,
                    amount=heal_event.amount,
                    hp_before=heal_event.hp_before,
                    hp_after=heal_event.hp_after,
                )
            )
            if heal_event.hp_before == 0 and heal_event.hp_after > 0:
                data = _character_data(character)
                if data.get("death_saves"):
                    character.data = {
                        **data,
                        "death_saves": {
                            "successes": 0,
                            "failures": 0,
                            "stable": False,
                            "dead": False,
                        },
                    }
            events.append(
                AbilityEvent(
                    actor=character.name,
                    ability="divine_spark",
                    detail="лечение",
                )
            )
            return
        if creature is None or creature_id is None:
            return
        dc = 8 + _proficiency(character) + wis_mod
        statblock = monsters_by_key.get(str(creature.get("key") or ""))
        statblock_saves: dict[str, Any] = {}
        if statblock is not None and isinstance(statblock.properties, dict):
            statblock_saves = statblock.properties.get("saving_throws") or {}
        modifier = int(statblock_saves.get("constitution", 0))
        d20 = generator.roll_d20()
        success = d20 + modifier >= dc
        amount = roll.amount // 2 if success else roll.amount
        damage_rolls: tuple[DamageRoll, ...] = ()
        if amount > 0:
            damage_rolls = (
                DamageRoll(
                    dice=roll.dice,
                    amount=amount,
                    damage_type="Necrotic",
                    critical=False,
                ),
            )
            creature, damage_event = apply_damage(
                creature,
                amount,
                damage_type="Necrotic",
            )
            creature = _remove_creature_until_damage(creature, events=events)
            state["creatures"] = {
                **state["creatures"],
                creature_id: creature,
            }
            events.append(damage_event)
        events.append(
            AbilityEvent(
                actor=character.name,
                ability="divine_spark",
                target=str(creature["name"]),
                detail=f"спасбросок телосложения против DC {dc}",
            )
        )
        events.append(
            SaveEvent(
                actor=str(creature["name"]),
                ability="constitution",
                dc=dc,
                d20=d20,
                modifier=modifier,
                success=success,
                save_total=d20 + modifier,
                damage=damage_rolls,
                save_effect="half",
                action="Divine Spark",
            )
        )
        return
    if key == "flurry":
        unarmed = _unarmed_attack(character)
        if unarmed is None or creature is None or creature_id is None:
            return
        entry = _spend_class_resource(character, "focus_points")
        if entry is None:
            return
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="focus_points",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(
            AbilityEvent(
                actor=character.name,
                ability="flurry",
                target=str(creature["name"]),
                detail="два безоружных удара",
            )
        )
        current_creature = creature
        strike_count = (
            3 if int(getattr(character, "level", 1) or 1) >= 10 else 2
        )
        for _ in range(strike_count):
            _execute_attack(
                character,
                attack=unarmed,
                creature_id=creature_id,
                creature=current_creature,
                state=state,
                generator=generator,
                events=events,
                character_flags=character_flags,
                effects=effects,
                turn_state=turn_state,
            )
            updated_creature = state["creatures"].get(creature_id)
            if updated_creature is None or int(
                updated_creature.get("hp") or 0
            ) <= 0:
                break
            current_creature = updated_creature
        return
    if key == "step_of_the_wind":
        entry = _spend_class_resource(character, "focus_points")
        if entry is None:
            return
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="focus_points",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(
            AbilityEvent(
                actor=character.name,
                ability="step_of_the_wind",
                detail="рывок или отход (перемещение нарративно)",
            )
        )
        return
    if key == "bardic_inspiration":
        entry = _spend_class_resource(character, "bardic_inspiration")
        if entry is None:
            return
        die = entry.get("die")
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="bardic_inspiration",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        detail = f"кость {die}" if isinstance(die, str) and die else None
        events.append(
            AbilityEvent(
                actor=character.name,
                ability="bardic_inspiration",
                detail=detail,
            )
        )
        return
    if key == "sorcery_conversion":
        _execute_sorcery_conversion(
            character,
            prepared=prepared,
            events=events,
        )
        return
    if key == "turn_undead":
        entry = _spend_class_resource(character, "channel_divinity")
        if entry is None:
            return
        _spell_ability, spell_mod = _spell_ability_modifier(character)
        dc = 8 + _proficiency(character) + spell_mod
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="channel_divinity",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(
            AbilityEvent(
                actor=character.name,
                ability="turn_undead",
                detail=f"спасбросок мудрости против DC {dc}",
            )
        )
        undead_seen = False
        for target_creature_id, target_creature in state["creatures"].items():
            if target_creature.get("dead"):
                continue
            statblock = monsters_by_key.get(
                str(target_creature.get("key") or "")
            )
            properties = (
                statblock.properties
                if statblock is not None
                and isinstance(statblock.properties, dict)
                else {}
            )
            if str(properties.get("type") or "").casefold() != "undead":
                continue
            undead_seen = True
            statblock_saves = properties.get("saving_throws") or {}
            modifier = int(statblock_saves.get("wisdom", 0))
            d20 = generator.roll_d20()
            success = d20 + modifier >= dc
            events.append(
                SaveEvent(
                    actor=str(target_creature["name"]),
                    ability="wisdom",
                    dc=dc,
                    d20=d20,
                    modifier=modifier,
                    success=success,
                    save_total=d20 + modifier,
                    action="Turn Undead",
                )
            )
            if success:
                continue
            immunities = {
                str(item).casefold()
                for item in properties.get("condition_immunities") or []
            }
            creature_conditions = target_creature.get("conditions") or {}
            for condition_key in ("Frightened", "Incapacitated"):
                if condition_key.casefold() in immunities:
                    continue
                creature_conditions, _ = upsert_condition(
                    creature_conditions,
                    condition_key=condition_key,
                    source="изгнание нежити",
                    duration={"kind": "until_damage", "rounds": 10},
                )
                events.append(
                    ConditionEvent(
                        target=str(target_creature["name"]),
                        condition=condition_key,
                        source="изгнание нежити",
                    )
                )
            state["creatures"] = {
                **state["creatures"],
                target_creature_id: {
                    **target_creature,
                    "conditions": creature_conditions,
                },
            }
        if not undead_seen:
            notes.append("нежити в сцене нет")
        return
    if key == "magical_cunning":
        entry = _spend_class_resource(character, "magical_cunning")
        if entry is None:
            return
        data = _character_data(character)
        slots = data.get("spell_slots") or {}
        total = slots.get("total")
        remaining = slots.get("remaining")
        if (
            slots.get("progression") == "warlock"
            and isinstance(total, int)
            and not isinstance(total, bool)
            and isinstance(remaining, int)
            and not isinstance(remaining, bool)
        ):
            character_level = int(getattr(character, "level", 1) or 1)
            if character_level >= 20:
                restored = total - remaining
            else:
                restored = min((total + 1) // 2, total - remaining)
            if restored > 0:
                character.data = {
                    **data,
                    "spell_slots": {**slots, "remaining": remaining + restored},
                }
                notes.append(
                    f"магическая хитрость: восстановлено pact-ячеек — {restored}"
                )
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="magical_cunning",
                spent=1,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(
            AbilityEvent(actor=character.name, ability="magical_cunning")
        )
        return


def _execute_sorcery_conversion(
    character: Any,
    *,
    prepared: _PreparedAbility,
    events: list[Any],
) -> None:
    """Конвертация чародейства: очки → ячейка и ячейка → очки.

    Созданные ячейки могут превышать total (нормализуются долгим
    отдыхом); очки при обмене ячейки не превышают total."""
    data = _character_data(character)
    level = int(prepared.amount or 0)
    slots = data.get("spell_slots") or {}
    slot_map = dict(slots.get("slots") or {})
    key_level = str(level)
    if prepared.mode == "slot_from_points":
        cost = SORCERY_SLOT_COST.get(level)
        if cost is None:
            return
        entry = _spend_class_resource(character, "sorcery_points", amount=cost)
        if entry is None:
            return
        data = _character_data(character)
        slots = data.get("spell_slots") or {}
        slot_map = dict(slots.get("slots") or {})
        existing = slot_map.get(key_level)
        if (
            isinstance(existing, dict)
            and isinstance(existing.get("total"), int)
            and isinstance(existing.get("remaining"), int)
        ):
            slot_map[key_level] = {
                **existing,
                "remaining": int(existing["remaining"]) + 1,
            }
        else:
            slot_map[key_level] = {"total": 0, "remaining": 1}
        character.data = {
            **data,
            "spell_slots": {**slots, "slots": slot_map},
        }
        events.append(
            ResourceEvent(
                actor=character.name,
                resource="sorcery_points",
                spent=cost,
                remaining=entry["remaining"],
                total=entry["total"],
            )
        )
        events.append(
            AbilityEvent(
                actor=character.name,
                ability="sorcery_conversion",
                detail=f"создана ячейка {level}-го уровня",
            )
        )
        return
    existing = slot_map.get(key_level)
    if not isinstance(existing, dict) or int(existing.get("remaining") or 0) < 1:
        return
    resource = _resource_entry(data, "sorcery_points")
    if resource is None:
        return
    gained = min(level, resource["total"] - resource["remaining"])
    if gained <= 0:
        return
    slot_map[key_level] = {
        **existing,
        "remaining": int(existing["remaining"]) - 1,
    }
    remaining = resource["remaining"] + gained
    character.data = {
        **data,
        "class_resources": {
            **(data.get("class_resources") or {}),
            "sorcery_points": {**resource, "remaining": remaining},
        },
        "spell_slots": {**slots, "slots": slot_map},
    }
    events.append(
        ResourceEvent(
            actor=character.name,
            resource="sorcery_points",
            restored=gained,
            remaining=remaining,
            total=resource["total"],
        )
    )
    events.append(
        AbilityEvent(
            actor=character.name,
            ability="sorcery_conversion",
            detail=f"ячейка {level}-го уровня обменяна на очки",
        )
    )


def _resolve_effective_slot(
    character: Any,
    *,
    spell_name: str,
    level: int,
    declared: int | None,
) -> tuple[int | None, str | None]:
    """Эффективный уровень ячейки или причина отказа (fail-closed).

    Warlock кастует всегда на уровень pact-ячеек; full/half — объявленный
    уровень (не ниже уровня заклинания) или уровень заклинания без объявления.
    """
    data = character.data if isinstance(character.data, dict) else {}
    slots = data.get("spell_slots") or {}
    progression = slots.get("progression")
    if level == 0:
        if declared is not None:
            return None, "заговоры не требуют ячеек"
        return None, None
    if progression == "warlock":
        remaining = slots.get("remaining")
        if not isinstance(remaining, int) or remaining <= 0:
            return None, f"нет свободных pact-ячеек для {spell_name}"
        slot_level = slots.get("slot_level")
        if not isinstance(slot_level, int) or isinstance(slot_level, bool):
            return None, "нет данных об уровне pact-ячеек"
        if level > slot_level:
            return None, f"заклинание {spell_name} выше уровня pact-ячеек"
        if declared is not None and declared != slot_level:
            return None, f"pact-ячейки имеют уровень {slot_level}"
        return slot_level, None
    if progression in ("full", "half"):
        if declared is not None and declared < level:
            return None, (
                f"ячейка {declared}-го уровня ниже уровня заклинания "
                f"{spell_name}"
            )
        effective = declared if declared is not None else level
        if not _peek_spell_slot(character, effective):
            return None, f"нет свободных ячеек {effective}-го уровня для {spell_name}"
        return effective, None
    return None, f"нет свободных ячеек {level}-го уровня для {spell_name}"


def _prepare_cast(
    normalized: str,
    *,
    spell_rows: list[Any],
    state: dict[str, Any],
    monsters: list[MonsterStatblock],
    character: Any,
    slot_level: int | None = None,
) -> tuple[_PreparedCast | None, str | None]:
    """Чистая валидация заклинания: без кубика и без изменения состояния."""
    matched = match_spell(normalized, spell_rows)
    if matched is None:
        return None, "заклинание не распознано"
    spell_name, catalog = matched
    if catalog is None:
        return None, f"заклинание {spell_name} не связано с каталогом"
    properties = (
        catalog.properties if isinstance(catalog.properties, dict) else {}
    )
    level = int(getattr(catalog, "level", 0) or 0)
    effective_slot, slot_reason = _resolve_effective_slot(
        character,
        spell_name=spell_name,
        level=level,
        declared=slot_level,
    )
    if slot_reason is not None:
        return None, slot_reason
    damage_structured = properties.get("damage_structured")
    saving_throw = properties.get("saving_throw")
    effect: str | None = None
    if bool(properties.get("requires_attack_roll")) and isinstance(
        damage_structured, dict
    ):
        effect = "attack"
    elif saving_throw and isinstance(damage_structured, dict):
        effect = "save"
    elif str(catalog.name) in HEAL_SPELLS:
        effect = "heal"
    else:
        return None, f"эффекты заклинания {catalog.name} пока арбитрские"
    target: _TargetRef | None = None
    if effect in ("attack", "save"):
        dice_expr = str((damage_structured or {}).get("dice") or "")
        try:
            parse_dice_expression(dice_expr)
        except CharacterRulesError:
            return None, f"не удалось разобрать урон заклинания: {dice_expr}"
        creature_id, creature, statblock, ambiguous = match_creature(
            normalized, creatures=state["creatures"], monsters=monsters
        )
        if ambiguous is not None:
            return None, ambiguous
        if creature is None and statblock is None:
            return None, "цель заклинания не распознана"
        target = _TargetRef(
            creature_id=creature_id,
            creature=creature,
            statblock=statblock,
        )
    else:
        named_creature_id, named_creature, _, named_ambiguous = match_creature(
            normalized, creatures=state["creatures"], monsters=monsters
        )
        if named_ambiguous is not None:
            return None, named_ambiguous
        if named_creature is not None or named_creature_id:
            return None, "лечение другого существа пока арбитрское"
    return (
        _PreparedCast(
            catalog=catalog,
            effect=effect,
            properties=properties,
            damage_structured=(
                damage_structured if isinstance(damage_structured, dict) else None
            ),
            saving_throw=str(saving_throw) if saving_throw else None,
            target=target,
            slot_level=effective_slot,
        ),
        None,
    )


def _rage_damage_bonus(character: Any, *, attack: dict[str, Any]) -> int:
    """Бонус урона ярости к ближним оружейным STR-атакам (без ranged)."""
    rage = _character_data(character).get("rage")
    if not isinstance(rage, dict):
        return 0
    if attack.get("kind") != "weapon" or attack.get("ranged"):
        return 0
    if attack.get("ability") != "strength":
        return 0
    bonus = rage.get("damage_bonus")
    if isinstance(bonus, int) and not isinstance(bonus, bool) and bonus > 0:
        return bonus
    return 0


def _execute_attack(
    character: Any,
    *,
    attack: dict[str, Any],
    creature_id: str,
    creature: dict[str, Any],
    state: dict[str, Any],
    generator: RollGenerator,
    events: list[Any],
    character_flags: dict[str, Any] | None = None,
    effects: dict[str, dict[str, Any]] | None = None,
    stunning_strike: bool = False,
    round_now: int | None = None,
    target_statblock: MonsterStatblock | None = None,
    damage_expr: str | None = None,
    damage_type: str | None = None,
    die_minimum: int | None = None,
    is_weapon: bool | None = None,
    sneak_attack_dice: str | None = None,
    turn_state: _TurnAttackState | None = None,
) -> None:
    attack_kind = "ranged" if attack.get("ranged") else "melee"
    effective_is_weapon = (
        bool(attack.get("is_weapon")) if is_weapon is None else is_weapon
    )
    creature_flags = aggregate_flags(
        creature.get("conditions") or {}, effects or {}
    )
    mode = _combined_attack_mode(
        character_flags,
        creature_flags,
        attack_kind=attack_kind,
    )
    exhaustion_penalty = int((character_flags or {}).get("d20_penalty", 0))
    effective_bonus = int(attack["attack_bonus"]) - exhaustion_penalty
    d20, dice = _roll_attack_d20(generator, mode)
    outcome = attack_outcome(
        effective_bonus,
        d20,
        int(creature["ac"]),
        critical_on_nat20=True,
    )
    if outcome["hit"] and crit_on_hit(creature_flags, attack_kind=attack_kind):
        outcome["critical"] = True
    _mark_rage_flag(character, "attacked")
    damage_rolls: tuple[DamageRoll, ...] = ()
    damage_event = None
    if outcome["hit"]:
        if damage_expr is None:
            raw_damage = str(attack.get("damage") or "")
            expr_to_roll, resolved_damage_type = split_damage_expression(
                raw_damage
            )
        else:
            expr_to_roll = damage_expr
            resolved_damage_type = damage_type
        critical = bool(outcome["critical"])
        roll = roll_damage(
            generator,
            expr_to_roll,
            critical=critical,
            die_minimum=die_minimum,
        )
        applied_feats: list[str] = []
        if die_minimum is not None:
            applied_feats.append("Great Weapon Fighting")
        feat_effects = feat_effects_from_data(_character_data(character))
        savage_enabled = (
            feat_effects.get("weapon_damage_reroll_once_per_turn") is True
        )
        chosen_roll = roll
        alternate_amount: int | None = None
        if (
            savage_enabled
            and effective_is_weapon
            and turn_state is not None
            and not turn_state.savage_attacker_used
        ):
            second_roll = roll_damage(
                generator,
                expr_to_roll,
                critical=critical,
                die_minimum=die_minimum,
            )
            turn_state.savage_attacker_used = True
            if second_roll.amount > chosen_roll.amount:
                alternate_amount = chosen_roll.amount
                chosen_roll = second_roll
            else:
                alternate_amount = second_roll.amount
            applied_feats.append("Savage Attacker")
        roll = replace(
            chosen_roll,
            damage_type=resolved_damage_type,
            applied_feats=applied_feats,
            alternate_amount=alternate_amount,
        )
        damage_rolls = (roll,)
        valid_sneak_dice = sneak_attack_dice_value(sneak_attack_dice)
        if (
            valid_sneak_dice is not None
            and effective_is_weapon
            and mode == "advantage"
            and turn_state is not None
            and not turn_state.sneak_attack_used
        ):
            sneak_roll = roll_damage(
                generator,
                valid_sneak_dice,
                critical=critical,
            )
            sneak_roll = replace(
                sneak_roll,
                damage_type=resolved_damage_type,
                feature="Sneak Attack",
            )
            turn_state.sneak_attack_used = True
            damage_rolls = damage_rolls + (sneak_roll,)
        rage_bonus = _rage_damage_bonus(character, attack=attack)
        if rage_bonus > 0:
            damage_rolls = damage_rolls + (
                DamageRoll(
                    dice=f"+{rage_bonus}",
                    amount=rage_bonus,
                    damage_type=None,
                    critical=False,
                ),
            )
        creature, damage_event = apply_damage(
            creature,
            sum(item.amount for item in damage_rolls),
            damage_type=resolved_damage_type,
        )
        if sum(item.amount for item in damage_rolls) > 0:
            creature = _remove_creature_until_damage(
                creature, events=events
            )
        state["creatures"] = {**state["creatures"], creature_id: creature}
    events.append(
        AttackEvent(
            attacker=character.name,
            target=str(creature["name"]),
            attack_bonus=int(attack["attack_bonus"]),
            d20=d20,
            dice=dice,
            mode=mode,
            target_ac=int(creature["ac"]),
            hit=bool(outcome["hit"]),
            critical=bool(outcome["critical"]),
            attack_total=int(outcome["attack_total"]),
            damage=damage_rolls,
            exhaustion_penalty=exhaustion_penalty or None,
        )
    )
    if damage_event is not None:
        events.append(damage_event)
    if (
        stunning_strike
        and outcome["hit"]
        and attack.get("kind") == "weapon"
        and not attack.get("ranged")
        and int(creature.get("hp") or 0) > 0
    ):
        _execute_stunning_strike(
            character,
            creature=creature,
            creature_id=creature_id,
            state=state,
            generator=generator,
            events=events,
            round_now=round_now,
            target_statblock=target_statblock,
        )


def _execute_stunning_strike(
    character: Any,
    *,
    creature: dict[str, Any],
    creature_id: str,
    state: dict[str, Any],
    generator: RollGenerator,
    events: list[Any],
    round_now: int | None,
    target_statblock: MonsterStatblock | None,
) -> None:
    """Оглушающий удар монаха: трата 1 очка фокуса, спасбросок CON
    существа против DC = 8 + PB + мод WIS; провал — Stunned до конца
    следующего хода монаха."""
    focus = _spend_class_resource(character, "focus_points")
    if focus is None:
        return
    events.append(
        ResourceEvent(
            actor=character.name,
            resource="focus_points",
            spent=1,
            remaining=focus["remaining"],
            total=focus["total"],
        )
    )
    events.append(
        AbilityEvent(
            actor=character.name,
            ability="stunning_strike",
            target=str(creature["name"]),
            detail="спасбросок телосложения",
        )
    )
    dc = 8 + _proficiency(character) + _ability_modifier(character, "wisdom")
    statblock_saves: dict[str, Any] = {}
    if target_statblock is not None and isinstance(
        target_statblock.properties, dict
    ):
        statblock_saves = target_statblock.properties.get("saving_throws") or {}
    modifier = int(statblock_saves.get("constitution", 0))
    d20 = generator.roll_d20()
    success = d20 + modifier >= dc
    events.append(
        SaveEvent(
            actor=str(creature["name"]),
            ability="constitution",
            dc=dc,
            d20=d20,
            modifier=modifier,
            success=success,
            save_total=d20 + modifier,
            action="Stunning Strike",
        )
    )
    if success:
        return
    creature_conditions, _ = upsert_condition(
        creature.get("conditions") or {},
        condition_key="Stunned",
        source="оглушающий удар",
        duration={
            "kind": "end_of_next_turn",
            "applied_round": int(round_now or 1),
        },
    )
    creature = {**creature, "conditions": creature_conditions}
    state["creatures"] = {**state["creatures"], creature_id: creature}
    events.append(
        ConditionEvent(
            target=str(creature["name"]),
            condition="Stunned",
            source="оглушающий удар",
        )
    )


def _execute_cast(
    character: Any,
    *,
    prepared: _PreparedCast,
    creature_id: str | None,
    creature: dict[str, Any] | None,
    state: dict[str, Any],
    monsters_by_key: dict[str, MonsterStatblock],
    generator: RollGenerator,
    events: list[Any],
    character_flags: dict[str, Any] | None = None,
    effects: dict[str, dict[str, Any]] | None = None,
    notes: list[str] | None = None,
) -> None:
    catalog = prepared.catalog
    properties = prepared.properties
    ability, spell_mod = _spell_ability_modifier(character)
    proficiency = _proficiency(character)
    character_level = int(getattr(character, "level", 1) or 1)
    if prepared.effect == "attack":
        _execute_cast_attack(
            character,
            creature_id=creature_id,
            creature=creature,
            state=state,
            generator=generator,
            proficiency=proficiency,
            spell_mod=spell_mod,
            damage_structured=prepared.damage_structured or {},
            character_level=character_level,
            slot_level=prepared.slot_level,
            events=events,
            character_flags=character_flags,
            effects=effects,
            attack_kind=(
                "melee"
                if properties.get("attack_type") == "melee"
                else "ranged"
            ),
        )
    elif prepared.effect == "save":
        statblock_saves: dict[str, Any] = {}
        condition_immunities: list[str] = []
        statblock = monsters_by_key.get(str((creature or {}).get("key") or ""))
        if statblock is not None and isinstance(statblock.properties, dict):
            statblock_saves = statblock.properties.get("saving_throws") or {}
            immunities = statblock.properties.get("condition_immunities")
            if isinstance(immunities, list):
                condition_immunities = [
                    str(item).strip()
                    for item in immunities
                    if isinstance(item, str) and item.strip()
                ]
        _execute_cast_save(
            character,
            creature_id=creature_id,
            creature=creature,
            state=state,
            generator=generator,
            proficiency=proficiency,
            spell_mod=spell_mod,
            properties=properties,
            damage_structured=prepared.damage_structured or {},
            saving_throw=prepared.saving_throw or "",
            statblock_saves=statblock_saves,
            condition_immunities=condition_immunities,
            catalog_name=str(catalog.name),
            character_level=character_level,
            slot_level=prepared.slot_level,
            events=events,
            effects=effects,
            notes=notes,
        )
    else:
        _execute_cast_heal(
            character,
            catalog_name=str(catalog.name),
            spell_mod=spell_mod,
            generator=generator,
            healing_structured=properties.get("healing_structured"),
            slot_level=prepared.slot_level,
            events=events,
        )
    del ability
    if prepared.slot_level is not None:
        _spend_spell_slot(character, prepared.slot_level)
    data = _character_data(character)
    if bool(properties.get("concentration")):
        previous = data.get("concentration")
        if isinstance(previous, dict) and previous.get("name"):
            events.append(
                ConcentrationBreakEvent(
                    actor=character.name,
                    spell=str(previous.get("name")),
                )
            )
        character.data = {
            **data,
            "concentration": {
                "catalog_item_id": str(catalog.id),
                "name": str(catalog.name),
            },
        }


def _execute_cast_attack(
    character: Any,
    *,
    creature_id: str | None,
    creature: dict[str, Any] | None,
    state: dict[str, Any],
    generator: RollGenerator,
    proficiency: int,
    spell_mod: int,
    damage_structured: dict[str, Any],
    character_level: int,
    slot_level: int | None,
    events: list[Any],
    character_flags: dict[str, Any] | None = None,
    effects: dict[str, dict[str, Any]] | None = None,
    attack_kind: str = "ranged",
) -> None:
    if creature is None or creature_id is None:
        return
    attack_bonus = proficiency + spell_mod
    creature_flags = aggregate_flags(
        creature.get("conditions") or {}, effects or {}
    )
    mode = _combined_attack_mode(
        character_flags,
        creature_flags,
        attack_kind=attack_kind,
    )
    exhaustion_penalty = int((character_flags or {}).get("d20_penalty", 0))
    effective_bonus = attack_bonus - exhaustion_penalty
    d20, dice = _roll_attack_d20(generator, mode)
    outcome = attack_outcome(
        effective_bonus,
        d20,
        int(creature["ac"]),
        critical_on_nat20=True,
    )
    if outcome["hit"] and crit_on_hit(creature_flags, attack_kind=attack_kind):
        outcome["critical"] = True
    damage_rolls: tuple[DamageRoll, ...] = ()
    damage_events: list[Any] = []
    if outcome["hit"]:
        dice_expr = scaled_cantrip_dice(
            damage_structured,
            character_level=character_level,
        )
        base_roll = roll_damage(
            generator,
            dice_expr,
            critical=outcome["critical"],
        )
        rolls = [
            DamageRoll(
                dice=base_roll.dice,
                amount=base_roll.amount,
                damage_type=damage_structured.get("type"),
                critical=base_roll.critical,
            )
        ]
        upcast_expr = upcast_bonus_expression(
            damage_structured,
            effective_level=slot_level,
        )
        if upcast_expr is not None:
            upcast_roll = roll_damage(
                generator,
                upcast_expr,
                critical=outcome["critical"],
            )
            rolls.append(
                DamageRoll(
                    dice=upcast_expr,
                    amount=upcast_roll.amount,
                    damage_type=damage_structured.get("type"),
                    critical=upcast_roll.critical,
                )
            )
        damage_rolls = tuple(rolls)
        for roll in damage_rolls:
            creature, damage_event = apply_damage(
                creature,
                roll.amount,
                damage_type=roll.damage_type,
            )
            damage_events.append(damage_event)
        if any(roll.amount > 0 for roll in damage_rolls):
            creature = _remove_creature_until_damage(
                creature, events=events
            )
        state["creatures"] = {**state["creatures"], creature_id: creature}
    events.append(
        AttackEvent(
            attacker=character.name,
            target=str(creature["name"]),
            attack_bonus=attack_bonus,
            d20=d20,
            dice=dice,
            mode=mode,
            target_ac=int(creature["ac"]),
            hit=bool(outcome["hit"]),
            critical=bool(outcome["critical"]),
            attack_total=int(outcome["attack_total"]),
            damage=damage_rolls,
            slot_level=slot_level,
            exhaustion_penalty=exhaustion_penalty or None,
        )
    )
    events.extend(damage_events)


def _execute_cast_save(
    character: Any,
    *,
    creature_id: str | None,
    creature: dict[str, Any] | None,
    state: dict[str, Any],
    generator: RollGenerator,
    proficiency: int,
    spell_mod: int,
    properties: dict[str, Any],
    damage_structured: dict[str, Any],
    saving_throw: str,
    statblock_saves: dict[str, Any],
    condition_immunities: list[str] | None = None,
    catalog_name: str,
    character_level: int,
    slot_level: int | None,
    events: list[Any],
    effects: dict[str, dict[str, Any]] | None = None,
    notes: list[str] | None = None,
) -> None:
    del character
    if creature is None or creature_id is None:
        return
    dc = 8 + proficiency + spell_mod
    save_ability = saving_throw.casefold()
    creature_flags = aggregate_flags(
        creature.get("conditions") or {}, effects or {}
    )
    auto_fail = save_auto_fail(creature_flags, save_ability)
    save_mode = condition_roll_mode(
        creature_flags, kind="save", ability=save_ability
    )
    if save_mode in ("advantage", "disadvantage"):
        first = generator.roll_d20()
        second = generator.roll_d20()
        d20 = (
            max(first, second)
            if save_mode == "advantage"
            else min(first, second)
        )
    else:
        d20 = generator.roll_d20()
    modifier = int(statblock_saves.get(saving_throw, 0))
    success = (not auto_fail) and d20 + modifier >= dc
    save_effect = properties.get("save_effect")
    damage_rolls: tuple[DamageRoll, ...] = ()
    dice_expr = scaled_cantrip_dice(
        damage_structured,
        character_level=character_level,
    )
    rolls: list[DamageRoll] = []
    if dice_expr:
        base_roll = roll_damage(generator, dice_expr)
        rolls.append(
            DamageRoll(
                dice=base_roll.dice,
                amount=base_roll.amount,
                damage_type=damage_structured.get("type"),
                critical=False,
            )
        )
        upcast_expr = upcast_bonus_expression(
            damage_structured,
            effective_level=slot_level,
        )
        if upcast_expr is not None:
            upcast_roll = roll_damage(generator, upcast_expr)
            rolls.append(
                DamageRoll(
                    dice=upcast_expr,
                    amount=upcast_roll.amount,
                    damage_type=damage_structured.get("type"),
                    critical=False,
                )
            )
    if success:
        if save_effect == "half":
            rolls = [
                DamageRoll(
                    dice=roll.dice,
                    amount=max(roll.amount // 2, 0),
                    damage_type=roll.damage_type,
                    critical=False,
                )
                for roll in rolls
            ]
        else:
            rolls = []
    damage_rolls = tuple(rolls)
    if damage_rolls:
        for roll in damage_rolls:
            creature, damage_event = apply_damage(
                creature,
                roll.amount,
                damage_type=roll.damage_type,
            )
            events.append(damage_event)
        if any(roll.amount > 0 for roll in damage_rolls):
            creature = _remove_creature_until_damage(
                creature, events=events
            )
        state["creatures"] = {**state["creatures"], creature_id: creature}
    if not success:
        immunities = {
            item.casefold() for item in condition_immunities or []
        }
        for condition_key in properties.get("conditions_on_fail") or []:
            try:
                canonical = validate_condition_key(condition_key)
            except ValueError:
                continue
            if canonical.casefold() in immunities:
                if notes is not None:
                    notes.append(
                        f"{creature['name']} невосприимчив"
                        f" к состоянию {canonical}"
                    )
                continue
            creature_conditions, _ = upsert_condition(
                creature.get("conditions") or {},
                condition_key=condition_key,
                source=catalog_name,
                duration={"kind": "combat"},
            )
            creature = {**creature, "conditions": creature_conditions}
            state["creatures"] = {
                **state["creatures"],
                creature_id: creature,
            }
            events.append(
                ConditionEvent(
                    target=str(creature["name"]),
                    condition=canonical,
                    source=catalog_name,
                )
            )
    save_event = SaveEvent(
        actor=str(creature["name"]),
        ability=saving_throw,
        dc=dc,
        d20=d20,
        modifier=modifier,
        success=success,
        save_total=d20 + modifier,
        damage=damage_rolls,
        save_effect=save_effect,
        slot_level=slot_level,
    )
    events.append(save_event)


def _execute_cast_heal(
    character: Any,
    *,
    catalog_name: str,
    spell_mod: int,
    generator: RollGenerator,
    healing_structured: dict[str, Any] | None,
    slot_level: int | None,
    events: list[Any],
) -> None:
    healing = (
        healing_structured if isinstance(healing_structured, dict) else None
    )
    dice_expr = str(
        (healing or {}).get("dice")
        or HEAL_SPELLS.get(catalog_name, {}).get("dice")
        or ""
    )
    roll = roll_damage(generator, dice_expr)
    amount = roll.amount + spell_mod
    upcast_expr = upcast_bonus_expression(
        healing or {},
        effective_level=slot_level,
    )
    if upcast_expr is not None:
        upcast_roll = roll_damage(generator, upcast_expr)
        amount += upcast_roll.amount
    hp_before = int(character.current_hp)
    character_state = _character_state(character)
    updated, heal_event = apply_heal(character_state, amount)
    _apply_character_state(character, updated)
    events.append(
        HealEvent(
            target=character.name,
            amount=heal_event.amount,
            hp_before=heal_event.hp_before,
            hp_after=heal_event.hp_after,
        )
    )
    if hp_before == 0 and heal_event.hp_after > 0:
        data = _character_data(character)
        if data.get("death_saves"):
            character.data = {
                **data,
                "death_saves": {
                    "successes": 0,
                    "failures": 0,
                    "stable": False,
                    "dead": False,
                },
            }


async def _resolve_death_save_turn(
    db: AsyncSession,
    character: Any,
    *,
    campaign_id: Any,
    state: dict[str, Any],
    generator: RollGenerator,
) -> CombatTurnResult:
    data = _character_data(character)
    death_saves = data.get("death_saves") or {}
    if character.current_hp > 0:
        return _deferred(
            "персонаж в сознании, спасброски от смерти не нужны", "death_save"
        )
    if bool(death_saves.get("stable")) or bool(death_saves.get("dead")):
        return _deferred(
            "персонаж стабилен или мёртв: спасброски от смерти не нужны",
            "death_save",
        )
    combat = state["combat"]
    events: list[Any] = []
    notes: list[str] = []
    round_now: int | None = None
    died_in_monster_turns = False
    character_died = False
    monsters_by_key: dict[str, MonsterStatblock] = {}
    pre_entries: list[dict[str, Any]] = []
    post_entries: list[dict[str, Any]] = []
    effects: dict[str, dict[str, Any]] = {}
    character_flags: dict[str, Any] = {}
    if combat is not None:
        round_now = int(combat["round"])
        monsters_by_key = _monsters_by_key(await load_monsters(db))
        effects = await condition_effects(db)
        character_flags = _merge_dodge_flags(
            await character_condition_flags(db, character),
            _character_data(character),
        )
        pre_entries, post_entries = _split_combat_order(combat)
        if pre_entries:
            died_in_monster_turns = await _run_monster_turns(
                db,
                character,
                campaign_id=campaign_id,
                state=state,
                entries=pre_entries,
                monsters_by_key=monsters_by_key,
                generator=generator,
                events=events,
                notes=notes,
                character_flags=character_flags,
                effects=effects,
            )
            character_died = died_in_monster_turns
    if not character_died:
        current_data = _character_data(character)
        current_saves = current_data.get("death_saves") or {}
        d20 = generator.roll_d20()
        try:
            new_state, save_result = resolve_death_save(
                d20=d20,
                successes=int(current_saves.get("successes", 0)),
                failures=int(current_saves.get("failures", 0)),
                stable=bool(current_saves.get("stable", False)),
                dead=bool(current_saves.get("dead", False)),
            )
        except CharacterRulesError as exc:
            return _deferred(str(exc), "death_save")
        event = DeathSaveEvent(
            actor=character.name,
            d20=save_result.d20,
            outcome=save_result.outcome,
            successes=save_result.successes,
            failures=save_result.failures,
            stable=save_result.stable,
            dead=save_result.dead,
            hp_regained=save_result.hp_regained,
        )
        if event.hp_regained:
            character.current_hp = 1
        character.data = {**current_data, "death_saves": new_state}
        events.append(event)
        if event.dead:
            character_died = True
        elif combat is not None and post_entries:
            character_died = await _run_monster_turns(
                db,
                character,
                campaign_id=campaign_id,
                state=state,
                entries=post_entries,
                monsters_by_key=monsters_by_key,
                generator=generator,
                events=events,
                notes=notes,
                character_flags=character_flags,
                effects=effects,
            )
    combat_over = False
    if combat is not None:
        if character_died or not _monsters_alive(state):
            combat_over = True
            state["creatures"] = {}
            state["combat"] = None
            await _clear_combat_conditions(db, character, events=events)
            _clear_transient_combat_state(character, events=events)
        else:
            state["combat"] = {**combat, "round": int(combat["round"]) + 1}
            await _tick_condition_durations(
                db,
                character,
                state=state,
                monsters_by_key=monsters_by_key,
                effects=effects,
                generator=generator,
                events=events,
                round_now=int(round_now or combat["round"]),
            )
    payload = CombatEvent(
        events=tuple(events),
        note="; ".join(notes) if notes else None,
        round=round_now,
        combat_over=True if combat_over else None,
    ).to_payload()
    return CombatTurnResult(
        combat=payload,
        deferred_reason=(
            "персонаж погиб от ударов монстров до спасброска"
            if died_in_monster_turns
            else None
        ),
        intent_kind="death_save",
        scene_state=state if combat is not None else None,
    )


async def _resolve_rest(
    db: AsyncSession,
    character: Any,
    intent: TurnIntent,
    *,
    generator: RollGenerator,
) -> CombatTurnResult:
    await _ensure_class_resources(db, character)
    data = character.data if isinstance(character.data, dict) else {}
    hit_dice = data.get("hit_dice") or {}
    die = hit_dice.get("die")
    remaining = hit_dice.get("remaining")
    if not isinstance(die, int) or not isinstance(remaining, int):
        return _deferred("нет данных о костях хитов", "rest")
    if intent.rest_kind == "short":
        dice_count = intent.hit_dice_count
        if dice_count is None:
            dice_count = 1
        if dice_count > remaining:
            return _deferred("недостаточно костей хитов", "rest")
        dice_values = [generator.roll_die(die) for _ in range(dice_count)]
        try:
            result = resolve_short_rest(
                hp=character.current_hp,
                max_hp=character.max_hp,
                hit_dice_remaining=remaining,
                hit_die=die,
                constitution_modifier=int(
                    (data.get("ability_modifiers") or {}).get("constitution", 0)
                ),
                dice=dice_values,
            )
        except CharacterRulesError as exc:
            return _deferred(str(exc), "rest")
        character.current_hp = result["hp"]
        updated_data = dict(data)
        updated_hit_dice = dict(updated_data.get("hit_dice") or {})
        updated_hit_dice["remaining"] = result["hit_dice_remaining"]
        updated_data["hit_dice"] = updated_hit_dice
        slots = updated_data.get("spell_slots") or {}
        slots_restored: dict[str, int] | None = None
        if slots.get("progression") == "warlock":
            total = slots.get("total")
            slots_remaining = slots.get("remaining")
            if (
                isinstance(total, int)
                and not isinstance(total, bool)
                and isinstance(slots_remaining, int)
                and slots_remaining < total
            ):
                updated_data["spell_slots"] = {
                    **slots,
                    "remaining": total,
                }
                slots_restored = {"pact": total - slots_remaining}
        restored = await _restored_resources(
            db, character, updated_data, rest_kind="short"
        )
        resources_restored: dict[str, int] | None = None
        if restored:
            applied_resources = _apply_resource_restore(
                updated_data.get("class_resources"), restored
            )
            if "sorcery_points" in restored:
                sorcery_entry = applied_resources.get("sorcery_points")
                if isinstance(sorcery_entry, dict):
                    applied_resources["sorcery_points"] = {
                        **sorcery_entry,
                        "sorcerous_restoration_used": True,
                    }
            updated_data["class_resources"] = applied_resources
            resources_restored = restored
        if updated_data.get("rage") is not None:
            updated_data["rage"] = None
        if updated_data.get("dodge") is not None:
            updated_data["dodge"] = None
        character.data = updated_data
        event = result["event"]
        if slots_restored is not None:
            event = replace(event, slots_restored=slots_restored)
        if resources_restored is not None:
            event = replace(event, resources_restored=resources_restored)
        return CombatTurnResult(
            combat=CombatEvent(events=(event,)).to_payload(),
            deferred_reason=None,
            intent_kind="rest",
        )
    if intent.rest_kind == "long":
        try:
            result = resolve_long_rest(
                hp=character.current_hp,
                max_hp=character.max_hp,
                hit_dice_total=int(hit_dice.get("total", remaining)),
                temp_hp=character.temp_hp,
            )
        except CharacterRulesError as exc:
            return _deferred(str(exc), "rest")
        character.current_hp = result["hp"]
        character.temp_hp = 0
        updated_data = dict(data)
        hit_dice_total = int(hit_dice.get("total", remaining))
        updated_hit_dice = dict(updated_data.get("hit_dice") or {})
        hit_dice_restored = max(hit_dice_total - remaining, 0)
        updated_hit_dice["remaining"] = result["hit_dice_remaining"]
        updated_data["hit_dice"] = updated_hit_dice
        slots = updated_data.get("spell_slots") or {}
        slots_restored: dict[str, int] | None = None
        if slots.get("progression") == "warlock":
            total = slots.get("total")
            slots_remaining = slots.get("remaining")
            if isinstance(total, int) and not isinstance(total, bool) and isinstance(
                slots_remaining, int
            ):
                restored = max(total - slots_remaining, 0)
                updated_data["spell_slots"] = {**slots, "remaining": total}
                if restored > 0:
                    slots_restored = {"pact": restored}
        elif slots.get("progression") in ("full", "half"):
            level_slots = slots.get("slots") or {}
            restored_by_level: dict[str, int] = {}
            updated_entries: dict[str, dict[str, int]] = {}
            for slot_level_key, entry in level_slots.items():
                total = (entry or {}).get("total")
                slot_remaining = (entry or {}).get("remaining")
                if not isinstance(total, int) or not isinstance(
                    slot_remaining, int
                ):
                    updated_entries[str(slot_level_key)] = dict(entry or {})
                    continue
                updated_entries[str(slot_level_key)] = {
                    **(entry or {}),
                    "remaining": total,
                }
                if total - slot_remaining > 0:
                    restored_by_level[str(slot_level_key)] = (
                        total - slot_remaining
                    )
            updated_data["spell_slots"] = {**slots, "slots": updated_entries}
            if restored_by_level:
                slots_restored = restored_by_level
        death_saves = updated_data.get("death_saves") or {}
        death_saves_reset = False
        if isinstance(death_saves, dict) and (
            death_saves.get("successes")
            or death_saves.get("failures")
            or death_saves.get("stable")
            or death_saves.get("dead")
        ):
            death_saves_reset = True
        updated_data["death_saves"] = {
            "successes": 0,
            "failures": 0,
            "stable": False,
            "dead": False,
        }
        long_restored = await _restored_resources(
            db, character, updated_data, rest_kind="long"
        )
        long_resources_restored: dict[str, int] | None = None
        applied_resources = updated_data.get("class_resources")
        if long_restored:
            applied_resources = _apply_resource_restore(
                applied_resources, long_restored
            )
            long_resources_restored = long_restored
        if isinstance(applied_resources, dict):
            sorcery_entry = applied_resources.get("sorcery_points")
            if (
                isinstance(sorcery_entry, dict)
                and "sorcerous_restoration_used" in sorcery_entry
            ):
                applied_resources = {
                    **applied_resources,
                    "sorcery_points": {
                        **sorcery_entry,
                        "sorcerous_restoration_used": False,
                    },
                }
            updated_data["class_resources"] = applied_resources
        updated_data["rage"] = None
        updated_data["dodge"] = None
        rest_events: list[Any] = []
        concentration = updated_data.get("concentration")
        if isinstance(concentration, dict) and concentration.get("name"):
            rest_events.append(
                ConcentrationBreakEvent(
                    actor=character.name,
                    spell=str(concentration["name"]),
                )
            )
            updated_data["concentration"] = None
        character.data = updated_data
        rest_condition_rows = list(
            await db.scalars(
                select(CharacterCondition).where(
                    CharacterCondition.character_id == character.id
                )
            )
        )
        for condition_row in rest_condition_rows:
            if condition_row.condition_key.casefold() == "exhaustion":
                continue
            if condition_row.duration is None:
                continue
            rest_events.append(
                ConditionEvent(
                    target=character.name,
                    condition=condition_row.condition_key,
                    source=str(condition_row.source),
                    reason="removed",
                )
            )
            await db.delete(condition_row)
        exhaustion_row = await _find_exhaustion_row(db, character)
        if exhaustion_row is not None:
            current_level = exhaustion_row.level
            if not isinstance(current_level, int) or isinstance(
                current_level, bool
            ):
                current_level = 1
            new_level = current_level - 1
            if new_level <= 0:
                await db.delete(exhaustion_row)
                rest_events.append(
                    ConditionEvent(
                        target=character.name,
                        condition="Exhaustion",
                        source="долгий отдых",
                        reason="removed",
                    )
                )
            else:
                exhaustion_row.level = new_level
                rest_events.append(
                    ConditionEvent(
                        target=character.name,
                        condition="Exhaustion",
                        source="долгий отдых",
                        level=new_level,
                        reason="reduced",
                    )
                )
        event = replace(
            result["event"],
            hit_dice_restored=hit_dice_restored or None,
            slots_restored=slots_restored,
            death_saves_reset=True if death_saves_reset else None,
            resources_restored=long_resources_restored,
        )
        if str(getattr(character, "species", "") or "") == "Human":
            character.inspiration = True
            rest_events.append(
                AbilityEvent(
                    actor=character.name,
                    ability="resourceful",
                    detail="героическое вдохновение получено",
                )
            )
        return CombatTurnResult(
            combat=CombatEvent(events=(event, *rest_events)).to_payload(),
            deferred_reason=None,
            intent_kind="rest",
        )
    return _deferred("не уточнено, какой отдых", "rest")


async def _restored_resources(
    db: AsyncSession,
    character: Any,
    updated_data: dict[str, Any],
    *,
    rest_kind: str,
) -> dict[str, int]:
    class_resources = updated_data.get("class_resources")
    if not isinstance(class_resources, dict) or not class_resources:
        return {}
    if rest_kind == "short":
        rules = await get_rules_index(db, categories=("resource_table",))
        return restored_on_short_rest(
            rules,
            character_class=str(getattr(character, "character_class", "") or ""),
            level=int(getattr(character, "level", 1) or 1),
            class_resources=class_resources,
        )
    return restored_on_long_rest(class_resources)


def _apply_resource_restore(
    class_resources: Any,
    restored: dict[str, int],
) -> dict[str, Any]:
    updated = dict(class_resources or {})
    for key, amount in restored.items():
        entry = updated.get(key)
        if not isinstance(entry, dict):
            continue
        total = entry.get("total")
        value = entry.get("remaining")
        if (
            not isinstance(total, int)
            or isinstance(total, bool)
            or not isinstance(value, int)
            or isinstance(value, bool)
        ):
            continue
        updated[key] = {
            **entry,
            "remaining": min(value + amount, total),
        }
    return updated


async def _find_exhaustion_row(
    db: AsyncSession,
    character: Any,
) -> CharacterCondition | None:
    rows = list(
        await db.scalars(
            select(CharacterCondition).where(
                CharacterCondition.character_id == character.id
            )
        )
    )
    for row in rows:
        if row.condition_key.casefold() == "exhaustion":
            return row
    return None


def _peek_spell_slot(character: Any, level: int) -> bool:
    data = character.data if isinstance(character.data, dict) else {}
    slots = data.get("spell_slots") or {}
    entry = (slots.get("slots") or {}).get(str(level))
    if isinstance(entry, dict):
        remaining = entry.get("remaining")
        return isinstance(remaining, int) and remaining > 0
    return False


def _spend_spell_slot(character: Any, level: int) -> bool:
    data = character.data if isinstance(character.data, dict) else {}
    slots = data.get("spell_slots") or {}
    progression = slots.get("progression")
    if progression == "warlock":
        remaining = slots.get("remaining")
        if isinstance(remaining, int) and remaining > 0:
            character.data = {
                **data,
                "spell_slots": {**slots, "remaining": remaining - 1},
            }
            return True
        return False
    level_slots = slots.get("slots") or {}
    entry = level_slots.get(str(level))
    if isinstance(entry, dict):
        remaining = entry.get("remaining")
        if isinstance(remaining, int) and remaining > 0:
            updated = {
                **data,
                "spell_slots": {
                    **slots,
                    "slots": {
                        **level_slots,
                        str(level): {**entry, "remaining": remaining - 1},
                    },
                },
            }
            character.data = updated
            return True
    return False


def allowed_numbers_from_events(combat: dict[str, Any] | None) -> set[int]:
    """Числа, разрешённые в ответе мастера при серверных боевых событиях."""
    if not isinstance(combat, dict):
        return set()
    numbers: set[int] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, bool):
            return
        elif isinstance(node, int):
            numbers.add(node)
        elif isinstance(node, str):
            for match in re.findall(r"\d+", node):
                numbers.add(int(match))

    for entry in combat.get("initiative") or []:
        walk(entry)
    for event in combat.get("events") or []:
        walk(event)
    round_number = combat.get("round")
    if isinstance(round_number, int) and not isinstance(round_number, bool):
        numbers.add(round_number)
    if isinstance(combat.get("note"), str):
        walk(combat["note"])
    return numbers
