"""Idempotent database seed script loading Twiggy Genie v1 JSON dataset.

Usage (from repo root):
    api\\.venv\\Scripts\\python.exe data/seed.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from sqlalchemy.orm import Session  # noqa: E402

from app.config import DATASET_DIR  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Dish, Restaurant  # noqa: E402


def seed_catalog(db: Session, dataset_dir: Path = DATASET_DIR) -> tuple[int, int]:
    """Upsert all restaurants and dishes preserving exact IDs and field names."""
    restaurants_raw = json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes_raw = json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))

    for r in restaurants_raw:
        db.merge(
            Restaurant(
                id=r["id"],
                name=r["name"],
                city=r["city"],
                cuisine=r["cuisine"],
                description=r["description"],
                lat=float(r["lat"]),
                lng=float(r["lng"]),
                rating=float(r["rating"]),
                open_hours=r["open_hours"],
                is_open=bool(r["is_open"]),
                price_band=int(r["price_band"]),
            )
        )
    db.flush()

    for d in dishes_raw:
        db.merge(
            Dish(
                id=d["id"],
                restaurant_id=d["restaurant_id"],
                name=d["name"],
                veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                spice_level=int(d["spice_level"]),
                allergens=list(d["allergens"]),
                price=int(d["price"]),
                prep_minutes=int(d["prep_minutes"]),
                rating=float(d["rating"]),
            )
        )

    db.commit()
    return len(restaurants_raw), len(dishes_raw)


def main() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        r_count, d_count = seed_catalog(db)
    print(f"Seeded {r_count} restaurants and {d_count} dishes from {DATASET_DIR}")


if __name__ == "__main__":
    main()
