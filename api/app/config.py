"""Application configuration and shared domain constants."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = REPO_ROOT / "data" / "1797832421911-twiggy_genie_v1" / "twiggy_genie_v1"

CITIES: tuple[str, ...] = (
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
)

CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

DIETS: tuple[str, ...] = ("veg", "jain", "eggetarian", "nonveg")
VEG_TYPES: tuple[str, ...] = ("veg", "egg", "nonveg")

CANONICAL_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
)

CANCELLABLE_STATUSES: tuple[str, ...] = ("PLACED", "ACCEPTED")
LIFECYCLE_ACCEPTED_AFTER_SEC: float = 30.0
LIFECYCLE_PREPARING_AFTER_SEC: float = 120.0
LIFECYCLE_OUT_FOR_DELIVERY_RATIO: float = 0.8


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), str(REPO_ROOT / "api" / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{(REPO_ROOT / 'twiggy_dev.db').as_posix()}"
    app_env: str = "development"
    cors_origins: str = "http://localhost:3000"

    confirmation_ttl_minutes: int = 10
    delivery_speed_kmh: float = 20.0
    delivery_fee_inr: int = 0
    high_value_threshold_inr: int = 2000

    restaurant_hours_mode: str = "enforce"
    token_ttl_hours: int = 168

    llm_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    openai_api_key: str = ""
    openai_base_url: str = "https://api.groq.com/openai/v1"
    openai_model: str = "llama-3.3-70b-versatile"

    mcp_server_url: str = "http://127.0.0.1:8000/mcp"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def normalized_database_url(self) -> str:
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+psycopg://", 1)
        elif url.startswith("postgresql://") and "+psycopg" not in url and "+asyncpg" not in url:
            url = url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
