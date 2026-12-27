"""Phase 1 & 2 tests: migrations, seed parity, auth, profile, and POST /api/eval/token."""
from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

from app.models import Dish, Restaurant
from app.security import verify_password
from tests.conftest import make_eval_token


def test_seed_counts_and_dataset_quirks(db):
    r_count = db.scalar(select(func.count()).select_from(Restaurant))
    d_count = db.scalar(select(func.count()).select_from(Dish))
    assert r_count == 120
    assert d_count == 3000

    r001 = db.get(Restaurant, "R001")
    d0001 = db.get(Dish, "D0001")
    assert r001 is not None and r001.name == "Chaat Hub 1" and r001.city == "Bengaluru"
    assert d0001 is not None and d0001.restaurant_id == "R001" and d0001.name == "Mysore Masala Dosa"

    # spice_level=0 exists in dataset (e.g. D0013)
    d0013 = db.get(Dish, "D0013")
    assert d0013 is not None and d0013.spice_level == 0

    # Duplicate dish names within the same restaurant are preserved (D0003 & D0004 are both Rava Upma at R001)
    d0003 = db.get(Dish, "D0003")
    d0004 = db.get(Dish, "D0004")
    assert d0003.name == d0004.name == "Rava Upma"
    assert d0003.id != d0004.id

    # Closed restaurants seeded with is_open=False
    closed = db.scalars(select(Restaurant.id).where(Restaurant.is_open.is_(False))).all()
    assert len(closed) == 9
    assert "R013" in closed and "R026" in closed


def test_alembic_upgrade_and_downgrade(tmp_path: Path, monkeypatch):
    api_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "alembic_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")

    from app.config import get_settings
    get_settings.cache_clear()

    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    get_settings.cache_clear()


def test_signup_login_profile_and_logout(client):
    signup_resp = client.post(
        "/api/auth/signup",
        json={
            "email": "alice@example.com",
            "password": "secret-password",
            "full_name": "Alice",
            "city": "Bengaluru",
            "delivery_address": "12 MG Road, Indiranagar, Bengaluru",
            "diet": "veg",
            "allergens": ["peanuts"],
            "budget": 450,
        },
    )
    assert signup_resp.status_code == 200, signup_resp.text
    token = signup_resp.json()["token"]
    user = signup_resp.json()["user"]
    assert user["allergens"] == ["peanut"]  # normalized canonical allergen
    assert "password_hash" not in user

    # Duplicate email blocked
    dup = client.post(
        "/api/auth/signup",
        json={
            "email": "alice@example.com",
            "password": "another-password",
            "city": "Bengaluru",
            "delivery_address": "Somewhere",
        },
    )
    assert dup.status_code == 409

    # Wrong password rejected
    bad_login = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "wrong"})
    assert bad_login.status_code == 401

    # Valid login works
    good_login = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "secret-password"})
    assert good_login.status_code == 200
    assert good_login.json()["token"] != token

    # Profile read & update
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/profile", headers=headers)
    assert me.status_code == 200 and me.json()["user"]["email"] == "alice@example.com"

    upd = client.put("/api/profile", headers=headers, json={"diet": "jain", "budget": 600})
    assert upd.status_code == 200
    assert upd.json()["user"]["diet"] == "jain"
    assert upd.json()["user"]["budget"] == 600

    # Logout revokes token
    out = client.post("/api/auth/logout", headers=headers)
    assert out.status_code == 200
    assert client.get("/api/profile", headers=headers).status_code == 401


def test_eval_token_contract_all_diets(client):
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        tok, prof = make_eval_token(client, diet=diet, allergens=["peanut", "dairy"], city="Mumbai", budget=500)
        assert tok.startswith("twg_")
        assert prof["diet"] == diet
        assert prof["allergens"] == ["dairy", "peanut"]
        assert prof["city"] == "Mumbai"
        assert prof["budget"] == 500
        assert prof["is_eval_user"] is True

    # Invalid diet rejected
    bad = client.post("/api/eval/token", json={"diet": "keto", "allergens": [], "city": "Mumbai"})
    assert bad.status_code == 400


def test_password_hash_not_plaintext(db, client):
    from app.models import User
    client.post(
        "/api/auth/signup",
        json={
            "email": "bob@example.com",
            "password": "my-secret-password",
            "city": "Delhi",
            "delivery_address": "Connaught Place, Delhi",
        },
    )
    from sqlalchemy import select
    user = db.scalar(select(User).where(User.email == "bob@example.com"))
    assert user is not None
    assert "my-secret-password" not in user.password_hash
    assert verify_password("my-secret-password", user.password_hash) is True
    assert verify_password("wrong", user.password_hash) is False


def test_unified_web_ui_served_at_root(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Twiggy Genie" in resp.text
