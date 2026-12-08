from __future__ import annotations

from typing import Literal

CatalogCategory = Literal["weapon", "armor", "gear", "spell"]

CATALOG_CATEGORIES: tuple[CatalogCategory, ...] = (
    "weapon",
    "armor",
    "gear",
    "spell",
)
CATEGORY_ORDER = {
    category: index for index, category in enumerate(CATALOG_CATEGORIES)
}


class CatalogReferenceError(ValueError):
    pass
