from __future__ import annotations

import uuid

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CatalogItem
from app.rules.catalog import CatalogCategory, CatalogReferenceError


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def list_catalog_items(
    db: AsyncSession,
    *,
    category: CatalogCategory | None,
    query: str | None,
    limit: int,
) -> list[CatalogItem]:
    statement = select(CatalogItem)
    if category is not None:
        statement = statement.where(CatalogItem.category == category)
    if query and query.strip():
        pattern = f"%{_escape_like(query.strip())}%"
        statement = statement.where(
            or_(
                CatalogItem.name.ilike(pattern, escape="\\"),
                CatalogItem.name_ru.ilike(pattern, escape="\\"),
            )
        )
    statement = statement.order_by(
        CatalogItem.name,
        CatalogItem.category,
        CatalogItem.level,
    ).limit(limit)
    result = await db.scalars(statement)
    return list(result)


async def get_catalog_item(
    db: AsyncSession,
    item_id: uuid.UUID,
) -> CatalogItem | None:
    return await db.get(CatalogItem, item_id)


async def validate_catalog_ids(
    db: AsyncSession,
    catalog_ids: set[uuid.UUID],
    *,
    category: CatalogCategory | None = None,
    categories: tuple[CatalogCategory, ...] | None = None,
) -> dict[uuid.UUID, CatalogItem]:
    if not catalog_ids:
        return {}
    statement = select(CatalogItem).where(CatalogItem.id.in_(catalog_ids))
    if category is not None:
        statement = statement.where(CatalogItem.category == category)
    if categories is not None:
        statement = statement.where(CatalogItem.category.in_(categories))
    items = list(await db.scalars(statement))
    found = {item.id: item for item in items}
    if catalog_ids - found.keys():
        message = (
            "Неизвестное заклинание каталога"
            if category == "spell"
            else "Неизвестный предмет каталога"
        )
        raise CatalogReferenceError(message)
    return found
