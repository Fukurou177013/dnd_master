from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MonsterStatblock
from app.rules.attacks import derive_attacks
from app.rules.character_options import CharacterRulesError
from app.rules.combat import (
    apply_damage,
    apply_heal,
    attack_outcome,
    creature_state_from_statblock,
    resolve_death_save,
    roll_damage,
)
from app.rules.combat_events import (
    AttackEvent,
    CombatEvent,
    ConcentrationBreakEvent,
    ConditionEvent,
    DamageRoll,
    DeathSaveEvent,
    HealEvent,
    InitiativeEntry,
    SaveEvent,
)
from app.rules.conditions import upsert_condition
from app.rules.intent import TurnIntent
from app.rules.rests import resolve_long_rest, resolve_short_rest
from app.services.dice import RollGenerator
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
    "Cure Wounds": {"dice": "1d8"},
    "Healing Word": {"dice": "1d4"},
}

MAX_DISPLAY_NAME_LENGTH = 100


@dataclass(frozen=True)
class CombatTurnResult:
    combat: dict[str, Any] | None
    deferred_reason: str | None
    intent_kind: str
    scene_state: dict[str, Any] | None = None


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


def match_attack(
    attacks: list[dict[str, Any]],
    normalized: str,
) -> dict[str, Any] | None:
    matches = [
        attack
        for attack in attacks
        if attack.get("name")
        and str(attack["name"]).strip().casefold() in normalized
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches and len(attacks) == 1:
        return attacks[0]
    return None


def match_creature(
    normalized: str,
    *,
    creatures: dict[str, dict[str, Any]],
    monsters: list[MonsterStatblock],
) -> tuple[str, dict[str, Any] | None, MonsterStatblock | None]:
    """Ищет цель: сперва активные существа сцены, затем каталог монстров."""
    for creature_id, creature in creatures.items():
        if creature.get("dead"):
            continue
        name = str(creature.get("name", "")).casefold()
        if name and name in normalized:
            return creature_id, creature, None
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
        return best_alias or "", None, best_statblock
    return "", None, None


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
                "catalog_item_id": None,
            }
        )
    return candidates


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
    monsters = await load_monsters(db)
    manual_attacks = await load_character_attacks(db, character.id)
    item_rows = await load_character_items(db, character.id)
    spell_rows = await load_character_spells(db, character.id)

    if intent.kind == "rest":
        return _resolve_rest(character, intent, generator=generator)
    if intent.kind == "death_save":
        return _resolve_death_save(character, generator=generator)
    if intent.kind == "attack":
        result = _resolve_attack(
            character,
            attacks=attack_candidates(
                character, item_rows, spell_rows, manual_attacks
            ),
            state=state,
            normalized=normalized,
            monsters=monsters,
            generator=generator,
        )
        return CombatTurnResult(
            combat=result.combat,
            deferred_reason=result.deferred_reason,
            intent_kind=result.intent_kind,
            scene_state=state,
        )
    if intent.kind == "cast":
        result = await _resolve_cast(
            character,
            spell_rows=spell_rows,
            state=state,
            normalized=normalized,
            monsters=monsters,
            generator=generator,
        )
        return CombatTurnResult(
            combat=result.combat,
            deferred_reason=result.deferred_reason,
            intent_kind=result.intent_kind,
            scene_state=state,
        )
    return _deferred("неизвестный тип боевого хода", intent.kind)


def _resolve_rest(
    character: Any,
    intent: TurnIntent,
    *,
    generator: RollGenerator,
) -> CombatTurnResult:
    data = character.data if isinstance(character.data, dict) else {}
    hit_dice = data.get("hit_dice") or {}
    die = hit_dice.get("die")
    remaining = hit_dice.get("remaining")
    if not isinstance(die, int) or not isinstance(remaining, int):
        return _deferred("нет данных о костях хитов", "rest")
    if intent.rest_kind == "short":
        if remaining < 1:
            return _deferred("кости хитов на исходе", "rest")
        dice_value = generator.roll_die(die)
        try:
            result = resolve_short_rest(
                hp=character.current_hp,
                max_hp=character.max_hp,
                hit_dice_remaining=remaining,
                hit_die=die,
                constitution_modifier=int(
                    (data.get("ability_modifiers") or {}).get("constitution", 0)
                ),
                dice=[dice_value],
            )
        except CharacterRulesError as exc:
            return _deferred(str(exc), "rest")
        character.current_hp = result["hp"]
        updated_data = dict(data)
        updated_hit_dice = dict(updated_data.get("hit_dice") or {})
        updated_hit_dice["remaining"] = result["hit_dice_remaining"]
        updated_data["hit_dice"] = updated_hit_dice
        character.data = updated_data
        event = result["event"]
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
        event = result["event"]
        return CombatTurnResult(
            combat=CombatEvent(events=(event,)).to_payload(),
            deferred_reason=None,
            intent_kind="rest",
        )
    return _deferred("не уточнено, какой отдых", "rest")


def _resolve_death_save(
    character: Any,
    *,
    generator: RollGenerator,
) -> CombatTurnResult:
    data = character.data if isinstance(character.data, dict) else {}
    death_saves = data.get("death_saves") or {}
    if character.current_hp > 0:
        return _deferred("персонаж в сознании, спасброски от смерти не нужны", "death_save")
    d20 = generator.roll_d20()
    try:
        state, event = resolve_death_save(
            d20=d20,
            successes=int(death_saves.get("successes", 0)),
            failures=int(death_saves.get("failures", 0)),
            stable=bool(death_saves.get("stable", False)),
            dead=bool(death_saves.get("dead", False)),
        )
    except CharacterRulesError as exc:
        return _deferred(str(exc), "death_save")
    event = DeathSaveEvent(
        actor=character.name,
        d20=event.d20,
        outcome=event.outcome,
        successes=event.successes,
        failures=event.failures,
        stable=event.stable,
        dead=event.dead,
        hp_regained=event.hp_regained,
    )
    if event.hp_regained:
        character.current_hp = 1
    updated_data = dict(data)
    updated_data["death_saves"] = state
    character.data = updated_data
    return CombatTurnResult(
        combat=CombatEvent(events=(event,)).to_payload(),
        deferred_reason=None,
        intent_kind="death_save",
    )


def _resolve_attack(
    character: Any,
    *,
    attacks: list[dict[str, Any]],
    state: dict[str, Any],
    normalized: str,
    monsters: list[MonsterStatblock],
    generator: RollGenerator,
) -> CombatTurnResult:
    creatures = state["creatures"]
    creature_id, creature, statblock = match_creature(
        normalized, creatures=creatures, monsters=monsters
    )
    initiative_entries: list[InitiativeEntry] = []
    if creature is None and statblock is None:
        return _deferred("цель боя не распознана", "attack")
    if creature is None:
        properties = (
            statblock.properties
            if isinstance(statblock.properties, dict)
            else {}
        )
        matched_alias = creature_id.strip()
        display_name = (
            matched_alias[:1].upper() + matched_alias[1:]
            if matched_alias
            else statblock.name
        )
        d20 = generator.roll_d20()
        bonus = int(properties.get("initiative", 0))
        creature = creature_state_from_statblock(
            {
                "key": statblock.key,
                "name": statblock.name,
                "ac": properties.get("ac"),
                "hp": properties.get("hp"),
                "initiative": bonus,
            },
            instance_id=creature_instance_id(),
            display_name=display_name,
        )
        creature_id = creature["id"]
        creatures = {**creatures, creature_id: creature}
        initiative_entries.append(
            InitiativeEntry(
                combatant=creature["name"],
                bonus=bonus,
                d20=d20,
                total=d20 + bonus,
            )
        )
        creature["initiative"] = {
            "d20": d20,
            "bonus": bonus,
            "total": d20 + bonus,
        }

    attacks_list = attacks
    if not attacks_list:
        return _deferred("у персонажа нет оружия для атаки", "attack")
    attack = match_attack(attacks_list, normalized)
    if attack is None:
        return _deferred("оружие атаки не распознано", "attack")

    d20 = generator.roll_d20()
    outcome = attack_outcome(
        int(attack["attack_bonus"]),
        d20,
        int(creature["ac"]),
        critical_on_nat20=True,
    )
    damage_rolls: tuple[DamageRoll, ...] = ()
    if outcome["hit"]:
        raw_damage = str(attack.get("damage") or "")
        dice_expr, damage_type = split_damage_expression(raw_damage)
        try:
            roll = roll_damage(
                generator, dice_expr, critical=outcome["critical"]
            )
        except CharacterRulesError:
            return _deferred(
                f"не удалось разобрать урон оружия: {raw_damage}", "attack"
            )
        roll = DamageRoll(
            dice=roll.dice,
            amount=roll.amount,
            damage_type=damage_type,
            critical=roll.critical,
        )
        damage_rolls = (roll,)
        creature, damage_event = apply_damage(
            creature,
            roll.amount,
            damage_type=roll.damage_type,
        )
        creatures = {**creatures, creature_id: creature}
    else:
        damage_event = None

    attack_event = AttackEvent(
        attacker=character.name,
        target=creature["name"],
        attack_bonus=int(attack["attack_bonus"]),
        d20=d20,
        dice=(d20,),
        mode="normal",
        target_ac=int(creature["ac"]),
        hit=outcome["hit"],
        critical=outcome["critical"],
        attack_total=outcome["attack_total"],
        damage=damage_rolls,
    )
    events: tuple[Any, ...] = (attack_event,)
    if damage_event is not None:
        events = (*events, damage_event)
    state["creatures"] = creatures
    payload = CombatEvent(
        initiative=tuple(initiative_entries),
        events=events,
    ).to_payload()
    return CombatTurnResult(
        combat=payload,
        deferred_reason=None,
        intent_kind="attack",
    )


async def _resolve_cast(
    character: Any,
    *,
    spell_rows: list[Any],
    state: dict[str, Any],
    normalized: str,
    monsters: list[MonsterStatblock],
    generator: RollGenerator,
) -> CombatTurnResult:
    character_spells = spell_rows
    matched = match_spell(normalized, character_spells)
    if matched is None:
        return _deferred("заклинание не распознано", "cast")
    spell_name, catalog = matched
    if catalog is None:
        return _deferred(
            f"заклинание {spell_name} не связано с каталогом", "cast"
        )
    properties = (
        catalog.properties if isinstance(catalog.properties, dict) else {}
    )
    level = int(getattr(catalog, "level", 0) or 0)
    if level > 0 and not _peek_spell_slot(character, level):
        return _deferred(
            f"нет свободных ячеек {level}-го уровня для {spell_name}", "cast"
        )

    ability, spell_mod = _spell_ability_modifier(character)
    proficiency = _proficiency(character)
    events: list[Any] = []

    damage_structured = properties.get("damage_structured")
    saving_throw = properties.get("saving_throw")
    requires_attack = bool(properties.get("requires_attack_roll"))

    if requires_attack and isinstance(damage_structured, dict):
        resolution = _cast_attack_roll(
            character,
            state=state,
            normalized=normalized,
            monsters=monsters,
            generator=generator,
            ability=ability,
            spell_mod=spell_mod,
            proficiency=proficiency,
            damage_structured=damage_structured,
            spell_name=str(catalog.name),
        )
        if resolution is None:
            return _deferred("цель заклинания не распознана", "cast")
        attack_event, extra_events = resolution
        events.append(attack_event)
        events.extend(extra_events)
    elif saving_throw and isinstance(damage_structured, dict):
        resolution = await _cast_save(
            character,
            state=state,
            normalized=normalized,
            monsters=monsters,
            generator=generator,
            proficiency=proficiency,
            spell_mod=spell_mod,
            properties=properties,
            damage_structured=damage_structured,
            saving_throw=str(saving_throw),
            catalog_name=str(catalog.name),
        )
        if resolution is None:
            return _deferred("цель заклинания не распознана", "cast")
        events.extend(resolution)
    elif str(catalog.name) in HEAL_SPELLS:
        named_creature_id, named_creature, _ = match_creature(
            normalized,
            creatures=state["creatures"],
            monsters=monsters,
        )
        if named_creature is not None or named_creature_id:
            return _deferred(
                "лечение другого существа пока арбитрское", "cast"
            )
        dice_expr = str(HEAL_SPELLS[str(catalog.name)]["dice"])
        try:
            roll = roll_damage(generator, dice_expr)
        except CharacterRulesError:
            return _deferred(
                f"не удалось разобрать лечение: {dice_expr}", "cast"
            )
        amount = roll.amount + spell_mod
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
    else:
        return _deferred(
            f"эффекты заклинания {catalog.name} пока арбитрские", "cast"
        )

    if level > 0:
        _spend_spell_slot(character, level)
    data = character.data if isinstance(character.data, dict) else {}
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
    return CombatTurnResult(
        combat=CombatEvent(events=tuple(events)).to_payload(),
        deferred_reason=None,
        intent_kind="cast",
    )


def _ensure_creature(
    state: dict[str, Any],
    normalized: str,
    monsters: list[MonsterStatblock],
    generator: RollGenerator,
    statblock_saves_out: dict[str, dict[str, Any]] | None = None,
) -> tuple[str, dict[str, Any], MonsterStatblock | None] | None:
    creature_id, creature, statblock = match_creature(
        normalized, creatures=state["creatures"], monsters=monsters
    )
    if creature is None and statblock is None:
        return None
    if creature is None:
        sp = (
            statblock.properties
            if isinstance(statblock.properties, dict)
            else {}
        )
        matched_alias = creature_id.strip()
        display_name = (
            matched_alias[:1].upper() + matched_alias[1:]
            if matched_alias
            else statblock.name
        )
        creature = creature_state_from_statblock(
            {
                "key": statblock.key,
                "name": statblock.name,
                "ac": sp.get("ac"),
                "hp": sp.get("hp"),
                "initiative": sp.get("initiative"),
            },
            instance_id=creature_instance_id(),
            display_name=display_name,
        )
        creature_id = creature["id"]
        d20 = generator.roll_d20()
        bonus = int(sp.get("initiative", 0))
        creature["initiative"] = {"d20": d20, "bonus": bonus, "total": d20 + bonus}
        state["creatures"] = {**state["creatures"], creature_id: creature}
    if statblock_saves_out is not None and statblock is not None:
        sp = statblock.properties if isinstance(statblock.properties, dict) else {}
        statblock_saves_out["saves"] = sp.get("saving_throws") or {}
    return creature_id, creature, statblock


def _cast_attack_roll(
    character: Any,
    *,
    state: dict[str, Any],
    normalized: str,
    monsters: list[MonsterStatblock],
    generator: RollGenerator,
    ability: str,
    spell_mod: int,
    proficiency: int,
    damage_structured: dict[str, Any],
    spell_name: str,
) -> tuple[AttackEvent, list[Any]] | None:
    del ability, spell_name
    resolved = _ensure_creature(state, normalized, monsters, generator)
    if resolved is None:
        return None
    creature_id, creature, _ = resolved
    attack_bonus = proficiency + spell_mod
    d20 = generator.roll_d20()
    outcome = attack_outcome(
        attack_bonus,
        d20,
        int(creature["ac"]),
        critical_on_nat20=True,
    )
    damage_rolls: tuple[DamageRoll, ...] = ()
    extra_events: list[Any] = []
    if outcome["hit"]:
        dice_expr = str(damage_structured.get("dice") or "")
        try:
            roll = roll_damage(
                generator,
                dice_expr,
                critical=outcome["critical"],
            )
        except CharacterRulesError:
            return None
        roll = DamageRoll(
            dice=roll.dice,
            amount=roll.amount,
            damage_type=damage_structured.get("type"),
            critical=roll.critical,
        )
        damage_rolls = (roll,)
        creature, damage_event = apply_damage(
            creature,
            roll.amount,
            damage_type=roll.damage_type,
        )
        state["creatures"] = {**state["creatures"], creature_id: creature}
        extra_events.append(damage_event)
    attack_event = AttackEvent(
        attacker=character.name,
        target=creature["name"],
        attack_bonus=attack_bonus,
        d20=d20,
        dice=(d20,),
        mode="normal",
        target_ac=int(creature["ac"]),
        hit=outcome["hit"],
        critical=outcome["critical"],
        attack_total=outcome["attack_total"],
        damage=damage_rolls,
    )
    return attack_event, extra_events


async def _cast_save(
    character: Any,
    *,
    state: dict[str, Any],
    normalized: str,
    monsters: list[MonsterStatblock],
    generator: RollGenerator,
    proficiency: int,
    spell_mod: int,
    properties: dict[str, Any],
    damage_structured: dict[str, Any],
    saving_throw: str,
    catalog_name: str,
) -> list[Any] | None:
    del character
    saves_out: dict[str, dict[str, Any]] = {}
    resolved = _ensure_creature(
        state, normalized, monsters, generator, statblock_saves_out=saves_out
    )
    if resolved is None:
        return None
    creature_id, creature, _ = resolved
    statblock_saves = saves_out.get("saves") or {}
    dc = 8 + proficiency + spell_mod
    d20 = generator.roll_d20()
    modifier = int(statblock_saves.get(saving_throw, 0))
    success = d20 + modifier >= dc
    damage_rolls: tuple[DamageRoll, ...] = ()
    events: list[Any] = []
    if not success:
        dice_expr = str(damage_structured.get("dice") or "")
        try:
            roll = roll_damage(generator, dice_expr)
        except CharacterRulesError:
            return None
        roll = DamageRoll(
            dice=roll.dice,
            amount=roll.amount,
            damage_type=damage_structured.get("type"),
            critical=False,
        )
        if properties.get("save_effect") == "half":
            roll = DamageRoll(
                dice=roll.dice,
                amount=max(roll.amount // 2, 0),
                damage_type=roll.damage_type,
                critical=False,
            )
        damage_rolls = (roll,)
        creature, damage_event = apply_damage(
            creature,
            roll.amount,
            damage_type=roll.damage_type,
        )
        state["creatures"] = {**state["creatures"], creature_id: creature}
        events.append(damage_event)
        for condition_key in properties.get("conditions_on_fail") or []:
            creature_conditions, _ = upsert_condition(
                creature.get("conditions") or {},
                condition_key=condition_key,
                source=catalog_name,
            )
            creature = {**creature, "conditions": creature_conditions}
            state["creatures"] = {
                **state["creatures"],
                creature_id: creature,
            }
            events.append(
                ConditionEvent(
                    target=creature["name"],
                    condition=condition_key,
                    source=catalog_name,
                )
            )
    save_event = SaveEvent(
        actor=creature["name"],
        ability=saving_throw,
        dc=dc,
        d20=d20,
        modifier=modifier,
        success=success,
        save_total=d20 + modifier,
        damage=damage_rolls,
        save_effect=properties.get("save_effect"),
    )
    events.append(save_event)
    return events


def _peek_spell_slot(character: Any, level: int) -> bool:
    data = character.data if isinstance(character.data, dict) else {}
    slots = data.get("spell_slots") or {}
    if slots.get("progression") == "warlock":
        remaining = slots.get("remaining")
        return isinstance(remaining, int) and remaining > 0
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
    return numbers
