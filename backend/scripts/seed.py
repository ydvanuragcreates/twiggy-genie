"""Seed the catalogue from the challenge dataset.

Usage (from backend/):
    uv run alembic upgrade head
    uv run python -m scripts.seed            # uses DATASET_DIR (default ../data/raw)
    uv run python -m scripts.seed --dataset-dir /path/to/raw
"""

import argparse
import asyncio
from pathlib import Path

from app.core.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.seed.catalogue import seed_catalogue


async def main(dataset_dir: Path) -> int:
    async with get_sessionmaker()() as session, session.begin():
        counts = await seed_catalogue(session, dataset_dir)
    await get_engine().dispose()
    print(f"Seeded from {dataset_dir}: {counts['restaurants']} restaurants, {counts['dishes']} dishes")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--dataset-dir", type=Path, default=get_settings().dataset_dir)
    raise SystemExit(asyncio.run(main(parser.parse_args().dataset_dir.resolve())))
