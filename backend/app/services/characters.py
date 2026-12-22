import logging
import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload, selectinload

from app.models import (
    CatalogItem,
    Character,
    CharacterAttack,
    CharacterItem,
    CharacterSpell,
)
from app.rules.character_options import build_character_values
from app.rules.rules_catalog import CHARACTER_RUNTIME_CATEGORIES
from app.schemas.character import (
    CharacterAttackIn,
    CharacterCreate,
    CharacterItemIn,
    CharacterSheetUpdate,
    CharacterSpellIn,
    CharacterUpdate,
)
from app.services.catalog import validate_catalog_ids
from app.services.rules_catalog import RulesIndex, get_rules_index

logger = logging.getLogger(__name__)

GRANTED_CATEGORIES = ("weapon", "armor", "gear")


def _sheet_options() -> tuple:
    return (
        selectinload(Character.items).selectinload(CharacterItem.catalog_item),
        selectinload(Character.spells).selectinload(
            CharacterSpell.catalog_item
        ),
        selectinload(Character.attacks),
    )


async def list_characters(db: AsyncSession, user_id: uuid.UUID) -> list[Character]:
    result = await db.scalars(
        select(Character)
        .options(
            raiseload(Character.items),
            raiseload(Character.spells),
            raiseload(Character.attacks),
        )
        .where(Character.user_id == user_id)
        .order_by(Character.created_at.desc())
    )
    return list(result)


async def get_character(
    db: AsyncSession,
    user_id: uuid.UUID,
    character_id: uuid.UUID,
    *,
    with_sheet: bool = False,
    for_update: bool = False,
) -> Character | None:
    options = (
        _sheet_options()
        if with_sheet
        else (
            raiseload(Character.items),
            raiseload(Character.spells),
            raiseload(Character.attacks),
        )
    )
    statement = (
        select(Character)
        .options(*options)
        .where(
            Character.id == character_id,
            Character.user_id == user_id,
        )
    )
    if for_update:
        statement = statement.with_for_update()
    return await db.scalar(statement)


def _name_variants(name: str) -> list[str]:
    variants = [name.strip()]
    for candidate in list(variants):
        without_parenthetical = re.sub(
            r"\s*\([^)]*\)\s*$", "", candidate
        ).strip()
        if without_parenthetical and without_parenthetical != candidate:
            variants.append(without_parenthetical)
    for candidate in list(variants):
        if ", " in candidate:
            left, right = candidate.split(", ", 1)
            variants.append(f"{right} {left}".strip())
        elif " " in candidate:
            left, right = candidate.rsplit(" ", 1)
            variants.append(f"{right}, {left}".strip())
    for candidate in list(variants):
        if candidate.endswith("es"):
            variants.append(candidate[:-1])
            variants.append(candidate[:-2])
        elif candidate.endswith("s"):
            variants.append(candidate[:-1])
    result: list[str] = []
    seen: set[str] = set()
    for variant in variants:
        key = variant.casefold()
        if key and key not in seen:
            seen.add(key)
            result.append(variant)
    return result


async def _resolve_starting_items(
    db: AsyncSession,
    names: list[str],
) -> dict[str, CatalogItem]:
    rows = await db.scalars(
        select(CatalogItem)
        .where(CatalogItem.category.in_(GRANTED_CATEGORIES))
        .order_by(CatalogItem.name)
    )
    catalog: list[CatalogItem] = list(rows)
    by_variant: dict[str, CatalogItem] = {}
    for item in catalog:
        for variant in _name_variants(item.name):
            by_variant.setdefault(variant.casefold(), item)

    resolved: dict[str, CatalogItem] = {}
    for name in dict.fromkeys(names):
        for variant in _name_variants(name):
            item = by_variant.get(variant.casefold())
            if item is not None:
                resolved[name] = item
                break
        else:
            logger.warning(
                "Стартовый предмет %r не найден в catalog_items; пропущен",
                name,
            )
    return resolved


async def _granted_item_specs(
    db: AsyncSession,
    rules: RulesIndex,
    rule_options: dict,
) -> list[dict]:
    class_props = rules.require("class", rule_options["class"]).properties
    background_props = rules.require(
        "background", rule_options["background"]
    ).properties
    raw_items = [
        *class_props.get("starting_equipment", []),
        *background_props.get("starting_equipment", []),
    ]
    names = [str(spec.get("name", "")) for spec in raw_items]
    resolved = await _resolve_starting_items(db, names)

    aggregated: dict[uuid.UUID, dict] = {}
    order: list[uuid.UUID] = []
    for spec in raw_items:
        item = resolved.get(str(spec.get("name", "")))
        if item is None:
            continue
        quantity = int(spec.get("quantity", 1))
        if item.id in aggregated:
            aggregated[item.id]["quantity"] += quantity
        else:
            aggregated[item.id] = {
                "catalog_item": item,
                "quantity": quantity,
            }
            order.append(item.id)
    return [aggregated[item_id] for item_id in order]


def _set_items(
    character: Character,
    *,
    granted: list[CharacterItem],
    manual: list[CharacterItem],
) -> None:
    for index, item in enumerate(granted):
        item.position = index
    offset = len(granted)
    for index, item in enumerate(manual):
        item.position = offset + index
    character.items = granted + manual


def _regrant_items(character: Character, specs: list[dict]) -> None:
    granted = [
        CharacterItem(
            position=index,
            name=spec["catalog_item"].name,
            quantity=spec["quantity"],
            notes=None,
            catalog_item_id=spec["catalog_item"].id,
            source="granted",
        )
        for index, spec in enumerate(specs)
    ]
    manual = [item for item in character.items if item.source != "granted"]
    _set_items(character, granted=granted, manual=manual)


async def create_character(
    db: AsyncSession,
    user_id: uuid.UUID,
    payload: CharacterCreate,
) -> Character:
    rules = await get_rules_index(db, categories=CHARACTER_RUNTIME_CATEGORIES)
    values = build_character_values(
        payload.model_dump(exclude_none=True),
        rules=rules,
    )
    character = Character(user_id=user_id, **values)
    db.add(character)
    await db.flush()

    specs = await _granted_item_specs(
        db, rules, values["data"]["rule_options"]
    )
    for index, spec in enumerate(specs):
        db.add(
            CharacterItem(
                character_id=character.id,
                position=index,
                name=spec["catalog_item"].name,
                quantity=spec["quantity"],
                notes=None,
                catalog_item_id=spec["catalog_item"].id,
                source="granted",
            )
        )

    await db.commit()
    created = await get_character(db, user_id, character.id, with_sheet=True)
    assert created is not None
    return created


async def update_character(
    db: AsyncSession,
    user_id: uuid.UUID,
    character_id: uuid.UUID,
    payload: CharacterUpdate,
) -> Character | None:
    character = await get_character(
        db, user_id, character_id, with_sheet=True, for_update=True
    )
    if character is None:
        return None

    rules = await get_rules_index(db, categories=CHARACTER_RUNTIME_CATEGORIES)
    previous = (
        character.species,
        character.character_class,
        character.background,
    )
    values = build_character_values(
        payload.model_dump(exclude_unset=True),
        rules=rules,
        existing=character,
    )
    for field, value in values.items():
        setattr(character, field, value)

    current = (
        values["species"],
        values["character_class"],
        values["background"],
    )
    if current != previous:
        specs = await _granted_item_specs(
            db, rules, values["data"]["rule_options"]
        )
        _regrant_items(character, specs)

    await db.commit()
    return await get_character(db, user_id, character_id, with_sheet=True)


def _replace_manual_items(
    character: Character,
    inventory: list[CharacterItemIn],
    catalog: dict[uuid.UUID, CatalogItem],
) -> None:
    granted = [item for item in character.items if item.source == "granted"]
    manual = []
    for index, item in enumerate(inventory):
        catalog_item = (
            catalog.get(item.catalog_item_id)
            if item.catalog_item_id is not None
            else None
        )
        manual.append(
            CharacterItem(
                position=index,
                name=catalog_item.name if catalog_item else item.name,
                quantity=item.quantity,
                notes=item.notes,
                catalog_item_id=item.catalog_item_id,
                source="manual",
            )
        )
    _set_items(character, granted=granted, manual=manual)


def _replace_spells(
    character: Character,
    spells: list[CharacterSpellIn],
    catalog: dict[uuid.UUID, CatalogItem],
) -> None:
    rows: list[CharacterSpell] = []
    for index, spell in enumerate(spells):
        catalog_item = (
            catalog.get(spell.catalog_item_id)
            if spell.catalog_item_id is not None
            else None
        )
        rows.append(
            CharacterSpell(
                position=index,
                name=catalog_item.name if catalog_item else spell.name,
                level=(
                    catalog_item.level
                    if catalog_item is not None
                    and catalog_item.level is not None
                    else spell.level
                ),
                notes=spell.notes,
                catalog_item_id=spell.catalog_item_id,
            )
        )
    character.spells = rows


def _replace_attacks(character: Character, attacks: list[CharacterAttackIn]) -> None:
    character.attacks = [
        CharacterAttack(
            position=index,
            name=attack.name,
            attack_bonus=attack.attack_bonus,
            damage=attack.damage,
            notes=attack.notes,
        )
        for index, attack in enumerate(attacks)
    ]


async def update_character_sheet(
    db: AsyncSession,
    user_id: uuid.UUID,
    character_id: uuid.UUID,
    payload: CharacterSheetUpdate,
) -> Character | None:
    character = await get_character(
        db, user_id, character_id, with_sheet=True, for_update=True
    )
    if character is None:
        return None

    if payload.inspiration is not None:
        character.inspiration = payload.inspiration
    if payload.inventory is not None:
        inventory_catalog = await validate_catalog_ids(
            db,
            {
                item.catalog_item_id
                for item in payload.inventory
                if item.catalog_item_id is not None
            },
            categories=GRANTED_CATEGORIES,
        )
        _replace_manual_items(character, payload.inventory, inventory_catalog)
    if payload.spells is not None:
        spell_catalog = await validate_catalog_ids(
            db,
            {
                spell.catalog_item_id
                for spell in payload.spells
                if spell.catalog_item_id is not None
            },
            category="spell",
        )
        _replace_spells(character, payload.spells, spell_catalog)
    if payload.attacks is not None:
        _replace_attacks(character, payload.attacks)

    await db.commit()
    return await get_character(db, user_id, character_id, with_sheet=True)


async def delete_character(
    db: AsyncSession,
    user_id: uuid.UUID,
    character_id: uuid.UUID,
) -> bool:
    character = await get_character(db, user_id, character_id, with_sheet=True)
    if character is None:
        return False

    await db.delete(character)
    await db.commit()
    return True
