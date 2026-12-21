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
from app.rules.combat import (
    apply_damage,
    apply_heal,
    attack_outcome,
    choose_advantage_d20,
    concentration_save_dc,
    creature_state_from_statblock,
    damage_kills_instantly,
    death_save_failures_from_damage,
    initiative_order_entry,
    monster_best_attack,
    parse_dice_expression,
    resolve_concentration_save,
    resolve_death_save,
    roll_damage,
    scaled_cantrip_dice,
    sort_initiative_order,
    upcast_bonus_expression,
)
from app.rules.combat_events import (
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
    SaveEvent,
)
from app.rules.conditions import upsert_condition, validate_condition_key
from app.rules.intent import TurnIntent
from app.rules.rests import resolve_long_rest, resolve_short_rest
from app.services.campaigns import next_sequence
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


@dataclass(frozen=True)
class _PreparedCast:
    catalog: Any
    effect: str
    properties: dict[str, Any]
    damage_structured: dict[str, Any] | None
    saving_throw: str | None
    target: _TargetRef | None
    slot_level: int | None = None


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


def _character_initiative_bonus(character: Any) -> int:
    data = character.data if isinstance(character.data, dict) else {}
    modifiers = data.get("ability_modifiers") or {}
    stored = modifiers.get("dexterity")
    if isinstance(stored, int) and not isinstance(stored, bool):
        return stored
    return (int(character.dexterity) - 10) // 2


def _constitution_save_modifier(character: Any) -> int:
    data = character.data if isinstance(character.data, dict) else {}
    stored = (data.get("saving_throws") or {}).get("constitution")
    if isinstance(stored, int) and not isinstance(stored, bool):
        return stored
    modifiers = data.get("ability_modifiers") or {}
    mod = modifiers.get("constitution")
    if isinstance(mod, int) and not isinstance(mod, bool):
        return mod
    return (int(character.constitution) - 10) // 2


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
            bonus=_character_initiative_bonus(character),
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
) -> dict[str, Any] | None:
    """Записывает состояние персонажа в character_conditions (upsert по ключу).

    Неизвестный ключ или источник пропускается (fail-closed): ход монстра
    продолжается без состояния."""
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
        updated, _created = upsert_condition(
            active,
            condition_key=condition_key,
            source=source,
            applied_sequence=applied_sequence,
        )
        canonical = validate_condition_key(condition_key)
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
    return {"condition": canonical, "level": entry.get("level")}


def _break_concentration_from_damage(
    character: Any,
    *,
    damage_amount: int,
    hp_after: int,
    events: list[Any],
    generator: RollGenerator,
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
    modifier = _constitution_save_modifier(character)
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


async def _monster_attack(
    db: AsyncSession,
    character: Any,
    *,
    campaign_id: Any,
    creature: dict[str, Any],
    action: dict[str, Any],
    generator: RollGenerator,
    events: list[Any],
) -> bool:
    """Ход монстра: одна лучшая атака по персонажу. Возвращает True, если
    персонаж погиб."""
    attack_bonus = int(action.get("attack_bonus") or 0)
    action_name = str(action.get("name") or "атака")
    target_ac = int(character.armor_class)
    at_zero_hp = int(character.current_hp) <= 0
    if at_zero_hp:
        first = generator.roll_d20()
        second = generator.roll_d20()
        d20 = choose_advantage_d20(first, second)
        dice: tuple[int, ...] = (first, second)
        mode = "advantage"
    else:
        d20 = generator.roll_d20()
        dice = (d20,)
        mode = "normal"
    outcome = attack_outcome(attack_bonus, d20, target_ac, critical_on_nat20=True)
    critical = bool(outcome["critical"]) or (at_zero_hp and outcome["hit"])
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
    total = sum(roll.amount for roll in damage_rolls)
    if not outcome["hit"] or total <= 0:
        return False
    hp_before = int(character.current_hp)
    temp_before = int(getattr(character, "temp_hp", 0) or 0)
    source = f"{creature['name']} ({action_name})"
    character_state = _character_state(character)
    for roll in damage_rolls:
        if roll.amount <= 0:
            continue
        character_state, damage_event = apply_damage(
            character_state,
            roll.amount,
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
    if outcome["hit"]:
        raw_condition = action.get("condition_on_hit")
        if isinstance(raw_condition, str) and raw_condition.strip():
            applied = await _upsert_character_condition(
                db,
                character,
                condition_key=raw_condition,
                source=source,
                applied_sequence=await next_sequence(db, campaign_id),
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
) -> bool:
    """Ходы монстров в порядке инициативы. Возвращает True, если персонаж
    погиб."""
    for entry in entries:
        if entry.get("kind") != "creature":
            continue
        creature = state["creatures"].get(str(entry.get("id")))
        if creature is None or creature.get("dead"):
            continue
        statblock = monsters_by_key.get(str(creature.get("key") or ""))
        if statblock is None:
            notes.append(f"{creature['name']} пропускает ход: статблок недоступен")
            continue
        properties = (
            statblock.properties if isinstance(statblock.properties, dict) else {}
        )
        action = monster_best_attack(properties)
        if action is None:
            notes.append(f"{creature['name']} пропускает ход: нет разбираемой атаки")
            continue
        died = await _monster_attack(
            db,
            character,
            campaign_id=campaign_id,
            creature=creature,
            action=action,
            generator=generator,
            events=events,
        )
        if died:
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
        return await _resolve_rest(db, character, intent, generator=generator)

    if intent.kind == "death_save":
        return await _resolve_death_save_turn(
            db,
            character,
            campaign_id=campaign_id,
            state=state,
            generator=generator,
        )

    if intent.kind not in {"attack", "cast"}:
        return _deferred("неизвестный тип боевого хода", intent.kind)

    if character.current_hp <= 0 or _character_dead(character):
        return _deferred(
            "персонаж без сознания или мёртв: боевые действия недоступны",
            intent.kind,
        )

    monsters = await load_monsters(db)
    monsters_by_key = _monsters_by_key(monsters)

    if intent.kind == "attack":
        manual_attacks = await load_character_attacks(db, character.id)
        item_rows = await load_character_items(db, character.id)
        spell_rows = await load_character_spells(db, character.id)
        attacks = attack_candidates(
            character, item_rows, spell_rows, manual_attacks
        )
        prepared_attack, reason = _prepare_attack(
            normalized, attacks=attacks, state=state, monsters=monsters
        )
        prepared_cast: _PreparedCast | None = None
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
    if prepared_attack is None and prepared_cast is None:
        return _deferred(reason or "боевой ход не распознан", intent.kind)

    target = (
        prepared_attack.target
        if prepared_attack is not None
        else (prepared_cast.target if prepared_cast is not None else None)
    )
    events: list[Any] = []
    notes: list[str] = []
    initiative_entries: list[InitiativeEntry] = []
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
            combat = _start_combat(character, state=state, generator=generator)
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
            )

    deferred_reason: str | None = None
    if character_died:
        deferred_reason = "персонаж погиб до своего хода, действие пропущено"
    else:
        if character.current_hp <= 0:
            deferred_reason = "персонаж без сознания, действие пропущено"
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
            if prepared_attack is not None:
                _execute_attack(
                    character,
                    attack=prepared_attack.attack,
                    creature_id=target_creature_id,
                    creature=target_creature,
                    state=state,
                    generator=generator,
                    events=events,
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
                )

    combat_over = False
    if combat is not None:
        if character_died or _character_dead(character) or not _monsters_alive(
            state
        ):
            combat_over = True
            state["creatures"] = {}
            state["combat"] = None
        else:
            state["combat"] = {**combat, "round": int(combat["round"]) + 1}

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
        scene_state=state if combat is not None else None,
    )


def _prepare_attack(
    normalized: str,
    *,
    attacks: list[dict[str, Any]],
    state: dict[str, Any],
    monsters: list[MonsterStatblock],
) -> tuple[_PreparedAttack | None, str | None]:
    """Чистая валидация атаки: без кубика и без изменения состояния."""
    creature_id, creature, statblock = match_creature(
        normalized, creatures=state["creatures"], monsters=monsters
    )
    if creature is None and statblock is None:
        return None, "цель боя не распознана"
    if not attacks:
        return None, "у персонажа нет оружия для атаки"
    attack = match_attack(attacks, normalized)
    if attack is None:
        return None, "оружие атаки не распознано"
    raw_damage = str(attack.get("damage") or "")
    dice_expr, _ = split_damage_expression(raw_damage)
    try:
        parse_dice_expression(dice_expr)
    except CharacterRulesError:
        return None, f"не удалось разобрать урон оружия: {raw_damage}"
    target = _TargetRef(
        creature_id=creature_id,
        creature=creature,
        statblock=statblock,
    )
    return _PreparedAttack(attack=attack, target=target), None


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
        creature_id, creature, statblock = match_creature(
            normalized, creatures=state["creatures"], monsters=monsters
        )
        if creature is None and statblock is None:
            return None, "цель заклинания не распознана"
        target = _TargetRef(
            creature_id=creature_id,
            creature=creature,
            statblock=statblock,
        )
    else:
        named_creature_id, named_creature, _ = match_creature(
            normalized, creatures=state["creatures"], monsters=monsters
        )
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


def _execute_attack(
    character: Any,
    *,
    attack: dict[str, Any],
    creature_id: str,
    creature: dict[str, Any],
    state: dict[str, Any],
    generator: RollGenerator,
    events: list[Any],
) -> None:
    d20 = generator.roll_d20()
    outcome = attack_outcome(
        int(attack["attack_bonus"]),
        d20,
        int(creature["ac"]),
        critical_on_nat20=True,
    )
    damage_rolls: tuple[DamageRoll, ...] = ()
    damage_event = None
    if outcome["hit"]:
        raw_damage = str(attack.get("damage") or "")
        dice_expr, damage_type = split_damage_expression(raw_damage)
        roll = roll_damage(generator, dice_expr, critical=outcome["critical"])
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
        state["creatures"] = {**state["creatures"], creature_id: creature}
    events.append(
        AttackEvent(
            attacker=character.name,
            target=str(creature["name"]),
            attack_bonus=int(attack["attack_bonus"]),
            d20=d20,
            dice=(d20,),
            mode="normal",
            target_ac=int(creature["ac"]),
            hit=bool(outcome["hit"]),
            critical=bool(outcome["critical"]),
            attack_total=int(outcome["attack_total"]),
            damage=damage_rolls,
        )
    )
    if damage_event is not None:
        events.append(damage_event)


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
        )
    elif prepared.effect == "save":
        statblock_saves: dict[str, Any] = {}
        statblock = monsters_by_key.get(str((creature or {}).get("key") or ""))
        if statblock is not None and isinstance(statblock.properties, dict):
            statblock_saves = statblock.properties.get("saving_throws") or {}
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
            catalog_name=str(catalog.name),
            character_level=character_level,
            slot_level=prepared.slot_level,
            events=events,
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
) -> None:
    if creature is None or creature_id is None:
        return
    attack_bonus = proficiency + spell_mod
    d20 = generator.roll_d20()
    outcome = attack_outcome(
        attack_bonus,
        d20,
        int(creature["ac"]),
        critical_on_nat20=True,
    )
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
        state["creatures"] = {**state["creatures"], creature_id: creature}
    events.append(
        AttackEvent(
            attacker=character.name,
            target=str(creature["name"]),
            attack_bonus=attack_bonus,
            d20=d20,
            dice=(d20,),
            mode="normal",
            target_ac=int(creature["ac"]),
            hit=bool(outcome["hit"]),
            critical=bool(outcome["critical"]),
            attack_total=int(outcome["attack_total"]),
            damage=damage_rolls,
            slot_level=slot_level,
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
    catalog_name: str,
    character_level: int,
    slot_level: int | None,
    events: list[Any],
) -> None:
    del character
    if creature is None or creature_id is None:
        return
    dc = 8 + proficiency + spell_mod
    d20 = generator.roll_d20()
    modifier = int(statblock_saves.get(saving_throw, 0))
    success = d20 + modifier >= dc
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
        state["creatures"] = {**state["creatures"], creature_id: creature}
    if not success:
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
                    target=str(creature["name"]),
                    condition=condition_key,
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
    if combat is not None:
        round_now = int(combat["round"])
        monsters_by_key = _monsters_by_key(await load_monsters(db))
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
            )
    combat_over = False
    if combat is not None:
        if character_died or not _monsters_alive(state):
            combat_over = True
            state["creatures"] = {}
            state["combat"] = None
        else:
            state["combat"] = {**combat, "round": int(combat["round"]) + 1}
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
        character.data = updated_data
        event = result["event"]
        if slots_restored is not None:
            event = replace(event, slots_restored=slots_restored)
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
        )
        return CombatTurnResult(
            combat=CombatEvent(events=(event, *rest_events)).to_payload(),
            deferred_reason=None,
            intent_kind="rest",
        )
    return _deferred("не уточнено, какой отдых", "rest")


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
