from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_POSTGRES_URL = "postgresql+psycopg://hms:hms_local_dev@127.0.0.1:5433/hms"


class Settings(BaseSettings):
    """Application settings, read from `HMS_*` environment variables or `.env`."""

    model_config = SettingsConfigDict(env_prefix="HMS_", env_file=".env", extra="ignore")

    # Default matches compose.yaml. Run `docker compose up -d` and `alembic upgrade head` first.
    database_url: str = LOCAL_POSTGRES_URL

    # Create tables straight from the models, skipping migrations. Throwaway test DBs only.
    auto_create_schema: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
