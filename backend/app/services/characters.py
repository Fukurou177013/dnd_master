import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload, selectinload

from app.models import (
    Character,
    CharacterAttack,
    CharacterItem,
    CharacterSpell,
)
from app.rules.character_options import build_character_values
from app.schemas.character import (
    CharacterAttackIn,
    CharacterCreate,
    CharacterItemIn,
    CharacterSheetUpdate,
    CharacterSpellIn,
    CharacterUpdate,
)
from app.services.catalog import validate_catalog_ids


def _sheet_options() -> tuple:
    return (
        selectinload(Character.items).selectinload(CharacterItem.catalog_item),
        selectinload(Character.spells),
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
    return await db.scalar(
        select(Character)
        .options(*options)
        .where(
            Character.id == character_id,
            Character.user_id == user_id,
        )
    )


async def create_character(
    db: AsyncSession,
    user_id: uuid.UUID,
    payload: CharacterCreate,
) -> Character:
    values = build_character_values(payload.model_dump(exclude_none=True))
    character = Character(user_id=user_id, **values)
    db.add(character)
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
    character = await get_character(db, user_id, character_id)
    if character is None:
        return None

    values = build_character_values(
        payload.model_dump(exclude_unset=True),
        existing=character,
    )
    for field, value in values.items():
        setattr(character, field, value)

    await db.commit()
    return await get_character(db, user_id, character_id, with_sheet=True)


def _replace_items(character: Character, inventory: list[CharacterItemIn]) -> None:
    character.items = [
        CharacterItem(
            position=index,
            name=item.name,
            quantity=item.quantity,
            notes=item.notes,
            catalog_item_id=item.catalog_item_id,
        )
        for index, item in enumerate(inventory)
    ]


def _replace_spells(character: Character, spells: list[CharacterSpellIn]) -> None:
    character.spells = [
        CharacterSpell(
            position=index,
            name=spell.name,
            level=spell.level,
            notes=spell.notes,
        )
        for index, spell in enumerate(spells)
    ]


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
    character = await get_character(db, user_id, character_id, with_sheet=True)
    if character is None:
        return None

    if payload.inspiration is not None:
        character.inspiration = payload.inspiration
    if payload.inventory is not None:
        await validate_catalog_ids(
            db,
            {
                item.catalog_item_id
                for item in payload.inventory
                if item.catalog_item_id is not None
            },
        )
        _replace_items(character, payload.inventory)
    if payload.spells is not None:
        _replace_spells(character, payload.spells)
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
