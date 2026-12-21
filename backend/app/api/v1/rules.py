import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.session import get_db
from app.models import User
from app.rules.catalog import CatalogCategory
from app.rules.character_options import character_options
from app.rules.rules_catalog import CHARACTER_RUNTIME_CATEGORIES
from app.schemas.catalog import (
    CatalogItemPublic,
    CatalogItemSummary,
    CatalogList,
)
from app.schemas.character import AbilityScoreRoll
from app.schemas.monster import (
    MonsterList,
    MonsterPublic,
    monster_summary,
)
from app.services.catalog import get_catalog_item, list_catalog_items
from app.services.dice import (
    RollGenerator,
    get_roll_generator,
    roll_ability_scores,
)
from app.services.monsters import (
    get_monster_statblock,
    list_monster_statblocks,
)
from app.services.rules_catalog import get_rules_index

router = APIRouter(prefix="/rules", tags=["rules"])

CurrentUser = Annotated[User, Depends(get_current_user)]
Rolls = Annotated[RollGenerator, Depends(get_roll_generator)]
DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("/character-options")
async def get_character_options(
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, Any]:
    del current_user
    rules = await get_rules_index(
        db, categories=CHARACTER_RUNTIME_CATEGORIES
    )
    options = character_options(rules)
    options["limits"] = {"max_message_length": settings.max_message_length}
    return options


@router.get("/catalog", response_model=CatalogList)
async def get_catalog(
    current_user: CurrentUser,
    db: DbSession,
    category: CatalogCategory | None = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CatalogList:
    del current_user
    items = await list_catalog_items(
        db,
        category=category,
        query=q,
        limit=limit,
    )
    return CatalogList(
        items=[CatalogItemSummary.model_validate(item) for item in items]
    )


@router.get("/catalog/{item_id}", response_model=CatalogItemPublic)
async def get_catalog_item_by_id(
    item_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> CatalogItemPublic:
    del current_user
    item = await get_catalog_item(db, item_id)
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Запись каталога не найдена",
        )
    return CatalogItemPublic.model_validate(item)


@router.get("/monsters", response_model=MonsterList)
async def get_monsters(
    current_user: CurrentUser,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> MonsterList:
    del current_user
    records = await list_monster_statblocks(
        db,
        query=q,
        limit=limit,
    )
    return MonsterList(items=[monster_summary(record) for record in records])


@router.get("/monsters/{key}", response_model=MonsterPublic)
async def get_monster(
    key: str,
    current_user: CurrentUser,
    db: DbSession,
) -> MonsterPublic:
    del current_user
    record = await get_monster_statblock(db, key)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Статблок монстра не найден",
        )
    properties = dict(record.properties)
    properties.pop("attribution", None)
    return MonsterPublic(
        key=record.key,
        name=record.name,
        name_ru=record.name_ru,
        properties=properties,
        license=record.license,
    )


@router.post("/ability-scores/roll", response_model=AbilityScoreRoll)
async def roll_character_ability_scores(
    current_user: CurrentUser,
    generator: Rolls,
) -> dict[str, Any]:
    del current_user
    return {"method": "roll_4d6", "scores": roll_ability_scores(generator)}
