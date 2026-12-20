"""Application factory. Run with: uvicorn hms.main:create_app --factory --reload"""

from fastapi import FastAPI

from hms.config import Settings, get_settings
from hms.modules.admissions.api import router as admissions_router
from hms.modules.audit import service as audit
from hms.modules.audit.api import router as audit_router
from hms.modules.patients.api import router as patients_router
from hms.modules.scheduling.api import router as scheduling_router
from hms.shared.db import Database
from hms.shared.errors import register_error_handlers
from hms.shared.events import EventBus


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    database = Database(settings.database_url)
    if settings.auto_create_schema:
        # In-memory test databases only. Real databases are managed by Alembic migrations.
        database.create_schema()

    bus = EventBus()
    audit.register(bus)

    app = FastAPI(
        title="Hospital Management System",
        version="0.1.0",
        description="Modular monolith for an architecture study. Synthetic data only.",
    )
    app.state.settings = settings
    app.state.db = database
    app.state.bus = bus

    register_error_handlers(app)
    app.include_router(patients_router)
    app.include_router(scheduling_router)
    app.include_router(admissions_router)
    app.include_router(audit_router)

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
