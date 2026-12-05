from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://kg:kg@localhost:5432/konekogate"
    redis_url: str = "redis://localhost:6379/0"
    ollama_url: str = "http://localhost:11434"
    jwt_secret: SecretStr  # no default: the app refuses to start without one
    jwt_ttl_seconds: int = 900
    log_json: bool = False

    @field_validator("database_url")
    @classmethod
    def _plain_dsn(cls, v: str) -> str:
        # Alembic uses postgresql+asyncpg://; asyncpg itself wants postgresql://
        return v.replace("postgresql+asyncpg://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue]  # jwt_secret comes from env/.env
