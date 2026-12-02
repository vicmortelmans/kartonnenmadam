"""FastAPI entry point for the Kartonnen Madam agent (M0/M1)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from app.config import Settings
from app.db import Database, GameRepository
from app.models import (
    ActionResultResponse,
    ActionRequest,
    AgentRequest,
    AgentResponse,
    CreateGameRequest,
    GameResponse,
    HealthResponse,
)
from app.providers.llm import GroqLLM, LLMClient, LLMError
from app.service import GameNotFound, GameService

VERSION = "0.1.0"


def create_app(
    settings: Settings | None = None,
    llm: LLMClient | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    db = Database(settings.db_path)
    db.init()
    if llm is None and settings.llm_enabled:
        try:
            llm = GroqLLM(settings)
        except LLMError as exc:
            logging.getLogger(__name__).warning(
                "LLM disabled: %s", exc
            )
    service = GameService(GameRepository(db), settings, llm=llm)

    app = FastAPI(title="Kartonnen Madam agent", version=VERSION)
    app.state.settings = settings
    app.state.service = service
    app.state.db = db
    app.state.llm = llm

    def require_auth(authorization: str | None = Header(default=None)) -> None:
        if not settings.auth_enabled:
            return
        expected = f"Bearer {settings.device_token}"
        if authorization != expected:
            raise HTTPException(status_code=401, detail="unauthorized")

    auth = [Depends(require_auth)]

    @app.get("/v1/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            version=VERSION,
            database=settings.db_path,
            llm_model=settings.llm_model,
            llm_model_quality=settings.llm_model_quality,
            llm_enabled=settings.llm_enabled,
            llm_narrate=settings.llm_narrate,
            llm_quality=settings.llm_quality,
            auth_enabled=settings.auth_enabled,
        )

    @app.get("/")
    def root() -> dict[str, Any]:
        return {
            "service": "kartonnen-madam-agent",
            "version": VERSION,
            "health": "/v1/health",
            "docs": "/docs",
        }

    @app.post("/v1/games", response_model=GameResponse, dependencies=auth)
    def create_game(request: CreateGameRequest) -> GameResponse:
        try:
            return service.create_game(request)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get(
        "/v1/games/{game_id}", response_model=GameResponse, dependencies=auth
    )
    def get_game(game_id: str) -> GameResponse:
        return service.get_game(game_id)

    @app.post(
        "/v1/games/{game_id}/actions",
        response_model=ActionResultResponse,
        dependencies=auth,
    )
    def apply_action(
        game_id: str, request: ActionRequest
    ) -> ActionResultResponse:
        return service.apply_action(
            game_id, request.player_id, request.action
        )

    @app.post("/v1/agent", response_model=AgentResponse, dependencies=auth)
    def agent(request: AgentRequest) -> AgentResponse:
        return service.agent_text(request)

    @app.exception_handler(GameNotFound)
    def game_not_found(_request, exc: GameNotFound) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": f"game not found: {exc}"},
        )

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    cfg = Settings.from_env()
    uvicorn.run("app.main:app", host=cfg.host, port=cfg.port, reload=False)
