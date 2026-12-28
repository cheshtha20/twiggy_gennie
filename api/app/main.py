"""FastAPI application entrypoint mounting REST (/api/*) and MCP (/mcp)."""
#from __future__ import annotations
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from app.config import get_settings
from app.db import Base, engine
import app.models  # noqa: F401
from app.mcp.server import MCPBearerAuthMiddleware, create_mcp_server
from app.rest import auth, chat, commerce
from app.services.errors import DomainError


def create_app() -> FastAPI:
    settings = get_settings()
    mcp_server = create_mcp_server()
    mcp_asgi_app = MCPBearerAuthMiddleware(mcp_server.streamable_http_app())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Ensure tables exist for zero-friction local SQLite boot (use Alembic in production)
        if get_settings().normalized_database_url.startswith("sqlite"):
            Base.metadata.create_all(bind=engine)
        async with mcp_server.session_manager.run():
            yield

    application = FastAPI(
        
        title="Twiggy Genie API & MCP Server",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.state.mcp_server = mcp_server

    cors_origins = list(
        dict.fromkeys(
            [
                *settings.cors_origin_list,
                "https://twiggy-gennie-5up2-misq6jula-cheshtha.vercel.app",
            ]
        )
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"error": exc.to_dict()})

    @application.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "twiggy-genie-api"}

    static_index = Path(__file__).resolve().parent / "static" / "index.html"

    @application.get("/", response_class=HTMLResponse, include_in_schema=False)
    def web_ui() -> HTMLResponse:
        return HTMLResponse(static_index.read_text(encoding="utf-8"))

    application.include_router(auth.router)
    application.include_router(commerce.router)
    application.include_router(chat.router)

    # Mount authenticated remote Streamable HTTP MCP server at /mcp
    application.mount("/mcp", mcp_asgi_app)
    return application


app = create_app()
