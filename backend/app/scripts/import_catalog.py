from __future__ import annotations

import argparse
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal
from app.models import CatalogItem
from app.scripts._upsert import upsert_rows
from app.scripts.parse_catalog import (
    DEFAULT_OUTPUT,
    CatalogRow,
    load_catalog_files,
)


def _build_catalog_item(row: CatalogRow) -> CatalogItem:
    return CatalogItem(
        category=row.category,
        name=row.name,
        name_ru=row.name_ru,
        level=row.level,
        school=row.school,
        properties=row.properties,
        chunk_key=row.chunk_key,
        license=row.license,
    )


def _assign_catalog_item(item: CatalogItem, row: CatalogRow) -> None:
    item.category = row.category
    item.name = row.name
    item.name_ru = row.name_ru
    item.level = row.level
    item.school = row.school
    item.properties = row.properties
    item.license = row.license


async def load_catalog(
    db: AsyncSession,
    rows: Iterable[CatalogRow],
    *,
    prune: bool = False,
) -> tuple[int, int, int]:
    return await upsert_rows(
        db,
        rows,
        model=CatalogItem,
        build=_build_catalog_item,
        assign=_assign_catalog_item,
        prune=prune,
        empty_prune_message="Нельзя очищать каталог пустым набором",
        duplicate_message="Повторяющиеся chunk_key в наборе каталога",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Идемпотентно импортирует закоммиченный JSONL-каталог SRD "
            "в таблицу catalog_items."
        )
    )
    parser.add_argument(
        "--path",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Каталог с equipment.jsonl и spells.jsonl",
    )
    parser.add_argument(
        "--keep-stale",
        action="store_true",
        help=(
            "Не удалять записи, которых нет в JSONL. По умолчанию устаревшие "
            "chunk_key удаляются, чтобы каталог совпадал с файлами"
        ),
    )
    return parser


async def _main() -> None:
    args = _build_parser().parse_args()
    rows = load_catalog_files(args.path)
    if not rows:
        raise SystemExit(f"Каталог пуст: {args.path}")
    async with SessionLocal() as db:
        created, updated, deleted = await load_catalog(
            db,
            rows,
            prune=not args.keep_stale,
        )
    print(
        f"Готово. Создано: {created}, обновлено: {updated}, "
        f"удалено устаревших: {deleted}"
    )


if __name__ == "__main__":
    import asyncio
    import sys

    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(_main(), loop_factory=loop_factory)
