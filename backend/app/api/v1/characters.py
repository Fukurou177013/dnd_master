import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models import Character, User
from app.rules.attacks import derive_attacks
from app.rules.catalog import CatalogReferenceError
from app.rules.character_options import CharacterRulesError
from app.schemas.catalog import CatalogItemPublic
from app.schemas.character import (
    CharacterCreate,
    CharacterPublic,
    CharacterSheetUpdate,
    CharacterSummary,
    CharacterUpdate,
    DerivedAttack,
)
from app.services.characters import (
    create_character,
    delete_character,
    get_character,
    list_characters,
    update_character,
    update_character_sheet,
)

router = APIRouter(prefix="/characters", tags=["characters"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db)]


def _character_public(
    character: Character,
    *,
    include_spell_details: bool = False,
) -> CharacterPublic:
    response = CharacterPublic.model_validate(character)
    if include_spell_details:
        for public_spell, spell in zip(
            response.spells, character.spells, strict=True
        ):
            if spell.catalog_item is not None:
                public_spell.catalog = CatalogItemPublic.model_validate(
                    spell.catalog_item
                )
    response.derived_attacks = [
        DerivedAttack.model_validate(attack)
        for attack in derive_attacks(character)
    ]
    return response


@router.get("", response_model=list[CharacterSummary])
async def list_my_characters(
    current_user: CurrentUser,
    db: DbSession,
) -> list[Character]:
    return await list_characters(db, current_user.id)


@router.post(
    "",
    response_model=CharacterPublic,
    status_code=status.HTTP_201_CREATED,
)
async def create_my_character(
    payload: CharacterCreate,
    current_user: CurrentUser,
    db: DbSession,
) -> CharacterPublic:
    try:
        character = await create_character(db, current_user.id, payload)
    except CharacterRulesError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return _character_public(character)


@router.get("/{character_id}", response_model=CharacterPublic)
async def get_my_character(
    character_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    include_spell_details: bool = False,
) -> CharacterPublic:
    character = await get_character(
        db,
        current_user.id,
        character_id,
        with_sheet=True,
    )
    if character is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Персонаж не найден",
        )
    return _character_public(
        character,
        include_spell_details=include_spell_details,
    )


@router.patch("/{character_id}", response_model=CharacterPublic)
async def update_my_character(
    character_id: uuid.UUID,
    payload: CharacterUpdate,
    current_user: CurrentUser,
    db: DbSession,
) -> CharacterPublic:
    try:
        character = await update_character(
            db,
            current_user.id,
            character_id,
            payload,
        )
    except CharacterRulesError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    if character is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Персонаж не найден",
        )
    return _character_public(character)


@router.patch("/{character_id}/sheet", response_model=CharacterPublic)
async def update_my_character_sheet(
    character_id: uuid.UUID,
    payload: CharacterSheetUpdate,
    current_user: CurrentUser,
    db: DbSession,
) -> CharacterPublic:
    try:
        character = await update_character_sheet(
            db,
            current_user.id,
            character_id,
            payload,
        )
    except CatalogReferenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    if character is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Персонаж не найден",
        )
    return _character_public(character, include_spell_details=True)


@router.delete("/{character_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_character(
    character_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    deleted = await delete_character(db, current_user.id, character_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Персонаж не найден",
        )
