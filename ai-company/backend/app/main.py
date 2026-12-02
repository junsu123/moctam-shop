"""Điểm vào của máy chủ AI Marketing Company (FastAPI)."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app import __version__
from app.api.v1 import agents, auth, control, health, learning, memory, office, publishing, tasks, telegram
from app.core import errors, telemetry
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.knowledge import brand  # noqa: F401 — duyệt giọng văn thương hiệu
from app.learning import service as learning_service  # noqa: F401 — duyệt kiến thức mới
from app.tasks import hooks  # noqa: F401 — duyệt/từ chối đánh thức task đang chờ


def create_app() -> FastAPI:
    settings = get_settings()
    setup_logging(settings.log_level)
    app = FastAPI(
        title="AI Marketing Company",
        version=__version__,
        docs_url="/api/docs" if settings.env != "prod" else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.env != "prod" else None,
    )
    errors.install(app)
    v1 = APIRouter(prefix="/api/v1")
    v1.include_router(health.router)
    v1.include_router(auth.router)
    v1.include_router(control.router)
    v1.include_router(telegram.router)
    v1.include_router(agents.router)
    v1.include_router(memory.router)
    v1.include_router(tasks.router)
    v1.include_router(publishing.router)
    v1.include_router(learning.router)
    v1.include_router(office.router)
    app.include_router(v1)
    telemetry.instrument(app)
    return app


app = create_app()
