from __future__ import annotations

from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from haas.config import Settings
from haas.core.jobs import JobRegistry
from haas.gateway.openai_routes import create_openai_router
from haas.gateway.serializer import OpenAIAdapter
from haas.panel.ws import PanelHub, create_panel_router

WEB_DIR = Path(__file__).parent / "web"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    registry = JobRegistry()
    hub = PanelHub()
    adapter = OpenAIAdapter(settings.usage_mode)

    application = FastAPI(title="HaaS", version="0.1.0")
    application.state.settings = settings
    application.state.registry = registry
    application.state.panel_hub = hub
    application.state.adapter = adapter
    application.include_router(create_openai_router(settings, registry, hub, adapter))
    application.include_router(create_panel_router(registry, hub, adapter))
    application.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @application.get("/", include_in_schema=False)
    async def panel_index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    return application


app = create_app()


def run() -> None:
    settings = app.state.settings
    uvicorn.run(app, host=settings.host, port=settings.port)
