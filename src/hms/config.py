from functools import lru_cache
from typing import Literal, Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_POSTGRES_URL = "postgresql+psycopg://hms:hms_local_dev@127.0.0.1:5433/hms"


class Settings(BaseSettings):
    """Application settings, read from `HMS_*` environment variables or `.env`."""

    model_config = SettingsConfigDict(env_prefix="HMS_", env_file=".env", extra="ignore")

    # Default matches compose.yaml. Run `docker compose up -d` and `alembic upgrade head` first.
    database_url: str = LOCAL_POSTGRES_URL

    # Create tables straight from the models, skipping migrations. Throwaway test DBs only.
    auto_create_schema: bool = False

    # Capacity per worker process. Defaults are SQLAlchemy's and AnyIO's own; see ADR-0011
    # for how these pools and the audit lock interact under load.
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout_seconds: float = 30.0
    threadpool_size: int = 40  # threads that run synchronous endpoints
    audit_lock_timeout_ms: int = 5000  # give up waiting for the audit chain: 503, not a hang

    # How the audit entry is written. "sync": in the request's own transaction, under the
    # chain lock (M-sync). "async": the event goes to the outbox in that transaction and a
    # relay, RabbitMQ and `python -m hms.worker audit` chain it later (M-async).
    audit_mode: Literal["sync", "async"] = "sync"

    # Message broker and the outbox relay that publishes to it (Phase 2).
    rabbitmq_url: str = "amqp://hms:hms_local_dev@127.0.0.1:5672/"
    outbox_poll_interval_ms: int = 50

    # Where a service asks another whether a record exists, and how long one request may
    # spend on such calls in all. Unused by the monolith.
    patients_url: str = "http://patients:8000"
    scheduling_url: str = "http://scheduling:8000"
    admissions_url: str = "http://admissions:8000"
    internal_timeout_seconds: float = 2.0

    # Billing. Synthetic prices; bed days are counted at midnight in the hospital's timezone.
    billing_currency: str = "GBP"
    hospital_timezone: str = "Europe/London"

    # OpenID Connect (Keycloak). Defaults match compose.yaml and the bundled "hms" realm.
    oidc_issuer: str = "http://127.0.0.1:8080/realms/hms"
    oidc_audience: str = "hms-api"
    # Public client used by the Swagger UI "Authorize" button.
    oidc_ui_client_id: str = "hms-web"
    # Where to fetch signing keys. Defaults to the issuer's own address; set it when the
    # issuer is a public address the process cannot reach (e.g. inside a container).
    oidc_jwks_url: str = ""

    @model_validator(mode="after")
    def _derive_jwks_url(self) -> Self:
        if not self.oidc_jwks_url:
            self.oidc_jwks_url = f"{self.oidc_issuer}/protocol/openid-connect/certs"
        return self

    @property
    def oidc_authorization_url(self) -> str:
        return f"{self.oidc_issuer}/protocol/openid-connect/auth"

    @property
    def oidc_token_url(self) -> str:
        return f"{self.oidc_issuer}/protocol/openid-connect/token"


@lru_cache
def get_settings() -> Settings:
    return Settings()
