"""Reproducible import of the challenge catalogue (restaurants.json, dishes.json).

- JSON is the source of truth (the CSV copies were verified identical; see docs/DATASET.md).
- Every row is validated against the exact dataset fields before anything is written;
  unknown or missing fields abort the import instead of being guessed.
- Idempotent: INSERT ... ON CONFLICT (id) DO UPDATE, all in one transaction.
- Descriptions are stored verbatim. Some contain prompt injections on purpose; they
  are data, and are neutralised where they are shown to an LLM, not here.
"""

import json
from dataclasses import dataclass
from datetime import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Dish, Restaurant
from app.domain.vocab import Allergen, VegType


class RestaurantRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^R\d{3}$")
    name: str = Field(min_length=1)
    city: str = Field(min_length=1)
    cuisine: str = Field(min_length=1)
    description: str
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    rating: float = Field(ge=0, le=5)
    open_hours: str = Field(pattern=r"^\d{2}:\d{2}-\d{2}:\d{2}$")
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class DishRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^D\d{4}$")
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    name: str = Field(min_length=1)
    veg_type: VegType
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[Allergen]
    price: int = Field(gt=0)
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0, le=5)

    @field_validator("allergens")
    @classmethod
    def _dedupe(cls, v: list[Allergen]) -> list[Allergen]:
        return sorted(set(v), key=lambda a: a.value)


def parse_open_hours(value: str) -> tuple[time, time]:
    """'18:00-02:00' -> (18:00, 02:00). Closing earlier than opening means overnight."""
    start, end = value.split("-")
    return time.fromisoformat(start), time.fromisoformat(end)


@dataclass(frozen=True)
class Catalogue:
    restaurants: list[RestaurantRow]
    dishes: list[DishRow]


def load_catalogue(dataset_dir: Path) -> Catalogue:
    restaurants = [
        RestaurantRow.model_validate(r)
        for r in json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    ]
    dishes = [
        DishRow.model_validate(d)
        for d in json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))
    ]

    r_ids = [r.id for r in restaurants]
    d_ids = [d.id for d in dishes]
    if len(set(r_ids)) != len(r_ids):
        raise ValueError("Duplicate restaurant ids in dataset")
    if len(set(d_ids)) != len(d_ids):
        raise ValueError("Duplicate dish ids in dataset")
    orphans = {d.restaurant_id for d in dishes} - set(r_ids)
    if orphans:
        raise ValueError(f"Dishes reference unknown restaurants: {sorted(orphans)}")
    bad_jain = [d.id for d in dishes if d.jain_friendly and d.veg_type != VegType.VEG]
    if bad_jain:
        raise ValueError(f"Jain-friendly dishes that are not veg: {bad_jain[:5]}")
    return Catalogue(restaurants, dishes)


async def seed_catalogue(session: AsyncSession, dataset_dir: Path) -> dict[str, int]:
    """Upsert the catalogue. Caller owns the transaction (commit/rollback)."""
    cat = load_catalogue(dataset_dir)

    r_values = []
    for r in cat.restaurants:
        opens_at, closes_at = parse_open_hours(r.open_hours)
        r_values.append({**r.model_dump(), "opens_at": opens_at, "closes_at": closes_at})
    stmt = insert(Restaurant).values(r_values)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[Restaurant.id],
            set_={c: stmt.excluded[c] for c in r_values[0] if c != "id"},
        )
    )

    d_values = [
        {**d.model_dump(), "veg_type": d.veg_type.value, "allergens": [a.value for a in d.allergens]}
        for d in cat.dishes
    ]
    # asyncpg caps bind parameters at 32767 per statement; 10 columns x 1000 rows is safe.
    for i in range(0, len(d_values), 1000):
        chunk = d_values[i : i + 1000]
        stmt = insert(Dish).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[Dish.id],
                set_={c: stmt.excluded[c] for c in chunk[0] if c != "id"},
            )
        )

    n_r = await session.scalar(select(func.count()).select_from(Restaurant))
    n_d = await session.scalar(select(func.count()).select_from(Dish))
    return {"restaurants": int(n_r or 0), "dishes": int(n_d or 0)}
