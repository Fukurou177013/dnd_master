from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MonsterStatblock


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def list_monster_statblocks(
    db: AsyncSession,
    *,
    query: str | None,
    limit: int,
) -> list[MonsterStatblock]:
    statement = select(MonsterStatblock)
    if query and query.strip():
        pattern = f"%{_escape_like(query.strip())}%"
        name_aliases = MonsterStatblock.properties["aliases_ru"].astext
        statement = statement.where(
            or_(
                MonsterStatblock.name.ilike(pattern, escape="\\"),
                MonsterStatblock.key.ilike(pattern, escape="\\"),
                name_aliases.ilike(pattern, escape="\\"),
            )
        )
    statement = statement.order_by(MonsterStatblock.key).limit(limit)
    result = await db.scalars(statement)
    return list(result)


async def get_monster_statblock(
    db: AsyncSession,
    key: str,
) -> MonsterStatblock | None:
    lowered = key.strip().casefold()
    statement = select(MonsterStatblock).where(
        func.lower(MonsterStatblock.key) == lowered
    )
    result = await db.scalars(statement)
    return result.first()
