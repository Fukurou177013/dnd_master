from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Protocol

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

BATCH_SIZE = 500


class RowWithKey(Protocol):
    chunk_key: str


async def upsert_rows[ModelT](
    db: AsyncSession,
    rows: Iterable[RowWithKey],
    *,
    model: Any,
    build: Callable[[Any], ModelT],
    assign: Callable[[ModelT, Any], None],
    prune: bool,
    empty_prune_message: str,
    duplicate_message: str,
) -> tuple[int, int, int]:
    items = list(rows)
    if prune and not items:
        raise ValueError(empty_prune_message)
    keys = [row.chunk_key for row in items]
    if len(keys) != len(set(keys)):
        raise ValueError(duplicate_message)

    existing: dict[str, ModelT] = {}
    for start in range(0, len(keys), BATCH_SIZE):
        result = await db.scalars(
            select(model).where(
                model.chunk_key.in_(keys[start : start + BATCH_SIZE])
            )
        )
        existing.update({row.chunk_key: row for row in result})

    created = 0
    updated = 0
    for row in items:
        record = existing.get(row.chunk_key)
        if record is None:
            db.add(build(row))
            created += 1
            continue
        assign(record, row)
        updated += 1

    deleted = 0
    if prune:
        result = await db.execute(
            delete(model).where(model.chunk_key.notin_(keys))
        )
        deleted = int(result.rowcount or 0)

    await db.commit()
    return created, updated, deleted
