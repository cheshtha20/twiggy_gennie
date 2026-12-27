"""Shared pytest fixtures: isolated SQLite DB seeded with real Twiggy Genie dataset."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
API_DIR = REPO_ROOT / "api"
DATA_DIR = REPO_ROOT / "data"
for p in (str(API_DIR), str(DATA_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import app.db as app_db  # noqa: E402
import app.rest.commerce as commerce_mod  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import Base  # noqa: E402
from app.main import create_app  # noqa: E402
from seed import seed_catalog  # noqa: E402


OPEN_DAYTIME_UTC = datetime(2026, 12, 22, 9, 30, 0, tzinfo=timezone.utc)


@pytest.fixture()
def test_db_session_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_twiggy.db"
    test_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", test_url)
    monkeypatch.setenv("RESTAURANT_HOURS_MODE", "is_open_only")
    get_settings.cache_clear()

    engine = create_engine(test_url, connect_args={"check_same_thread": False}, future=True)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    Base.metadata.create_all(bind=engine)
    with TestSession() as db:
        seed_catalog(db)

    monkeypatch.setattr(app_db, "engine", engine)
    monkeypatch.setattr(app_db, "SessionLocal", TestSession)
    monkeypatch.setattr(commerce_mod, "SessionLocal", TestSession)

    try:
        yield TestSession, db_file
    finally:
        engine.dispose()
        get_settings.cache_clear()


@pytest.fixture()
def db(test_db_session_factory):
    TestSession, _ = test_db_session_factory
    with TestSession() as session:
        yield session


@pytest.fixture()
def test_app(test_db_session_factory):
    TestSession, _ = test_db_session_factory
    application = create_app()

    def _override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    application.dependency_overrides[app_db.get_db] = _override_get_db
    return application


@pytest.fixture()
def client(test_app):
    with TestClient(test_app) as c:
        yield c


def make_eval_token(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int | None = 500,
) -> tuple[str, dict]:
    resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return data["token"], data["profile"]
