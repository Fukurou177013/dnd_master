from __future__ import annotations

import argparse
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal
from app.models import MonsterStatblock
from app.scripts._upsert import upsert_rows
from app.scripts.parse_monsters import (
    MONSTERS_DIR,
    MonsterRow,
    load_monsters_file,
)


def _build_statblock(row: MonsterRow) -> MonsterStatblock:
    return MonsterStatblock(
        key=row.key,
        name=row.name,
        name_ru=row.name_ru,
        properties=row.properties,
        chunk_key=row.chunk_key,
        license=row.license,
    )


def _assign_statblock(record: MonsterStatblock, row: MonsterRow) -> None:
    record.key = row.key
    record.name = row.name
    record.name_ru = row.name_ru
    record.properties = row.properties
    record.license = row.license


async def load_monsters(
    db: AsyncSession,
    rows: Iterable[MonsterRow],
    *,
    prune: bool = False,
) -> tuple[int, int, int]:
    return await upsert_rows(
        db,
        rows,
        model=MonsterStatblock,
        build=_build_statblock,
        assign=_assign_statblock,
        prune=prune,
        empty_prune_message="Нельзя очищать монстров пустым набором",
        duplicate_message="Повторяющиеся chunk_key в наборе монстров",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Идемпотентно импортирует закоммиченный JSONL-каталог монстров "
            "в таблицу monster_statblocks."
        )
    )
    parser.add_argument(
        "--path",
        type=Path,
        default=MONSTERS_DIR,
        help="Файл monsters.jsonl или каталог с ним",
    )
    parser.add_argument(
        "--keep-stale",
        action="store_true",
        help="Не удалять монстров, которых нет в JSONL",
    )
    return parser


async def _main() -> None:
    args = _build_parser().parse_args()
    rows = load_monsters_file(args.path)
    if not rows:
        raise SystemExit(f"Каталог монстров пуст: {args.path}")
    async with SessionLocal() as db:
        created, updated, deleted = await load_monsters(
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
