"""FastAPI entry point for the Kartonnen Madam agent (M0–M3)."""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    UploadFile,
)
from fastapi.responses import JSONResponse, Response

from app.assistant import AssistantService
from app.config import Settings
from app.db import (
    AssistantRepository,
    Database,
    GameRepository,
    TTSCacheRepository,
    VoiceProfileRepository,
)

from app.models import (
    ActionResultResponse,
    ActionRequest,
    AgentRequest,
    AgentResponse,
    AssistantRequest,
    AssistantResponse,
    AssistantSteerRequest,
    AssistantSteerResponse,
    AssistantSessionCreateRequest,
    AssistantSessionEndRequest,
    AssistantSessionInfo,
    AssistantSessionListResponse,
    AssistantSessionReadResponse,
    CreateGameRequest,
    GameResponse,
    HealthResponse,
    SpeakerDeleteResponse,
    SpeakerEnrollResponse,
    SpeakerIdentifyResponse,
    SpeakerListResponse,
    SpeakerProfile,
)
from app.providers.google_stt import GoogleSTT
from app.providers.llm import GroqLLM, LLMClient, LLMError
from app.providers.cline import ClineAgentClient
from app.providers.cline import ClineError
from app.providers.speaker import (
    SherpaSpeakerEmbedder,
    SpeakerError,
)
from app.providers.stt import GroqSTT, STTClient, STTError
from app.providers.tts import GoogleTTS, TTSClient, TTSError
from app.service import (
    AudioValidationError,
    GameNotFound,
    GameService,
    TurnUnavailable,
)
from app.skills import SkillStore
from app.speakers import (
    ConsentRequired,
    SpeakerService,
    SpeakerUnavailable,
)
from app.tts_cache import TTSCache
from app.web import WebClient, WebError

VERSION = "0.4.0"


def _read_audio(file: UploadFile, max_bytes: int) -> bytes:
    data = file.file.read(max_bytes + 1)
    if not data:
        raise HTTPException(status_code=400, detail="empty audio upload")
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail="audio file too large")
    return data


def create_app(
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    stt: STTClient | None = None,
    tts: TTSClient | None = None,
    speaker: SpeakerService | None = None,
    assistant: AssistantService | None = None,
    web: WebClient | None = None,
    skills: SkillStore | None = None,
    cline: ClineAgentClient | None = None,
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
    if stt is None and settings.stt_enabled:
        try:
            if settings.stt_provider == "google":
                stt = GoogleSTT(settings)
            else:
                stt = GroqSTT(settings)
        except STTError as exc:
            logging.getLogger(__name__).warning(
                "STT disabled: %s", exc
            )
    if tts is None and settings.tts_enabled:
        try:
            tts = GoogleTTS(settings)
        except TTSError as exc:
            logging.getLogger(__name__).warning(
                "TTS disabled: %s", exc
            )
    tts_cache = None
    if tts is not None:
        tts_cache = TTSCache(
            TTSCacheRepository(db),
            settings.tts_cache_path,
            f"{settings.tts_language}:{settings.tts_voice}",
        )
    if speaker is None and settings.speaker_enabled:
        try:
            speaker = SpeakerService(
                VoiceProfileRepository(db),
                settings,
                SherpaSpeakerEmbedder(settings),
            )
        except SpeakerError as exc:
            logging.getLogger(__name__).warning(
                "speaker ID disabled: %s", exc
            )
    if web is None and settings.web_enabled:
        web = WebClient(settings)
    if (
        cline is None
        and settings.assistant_backend == "cline"
        and settings.cline_base_url
    ):
        cline = ClineAgentClient(settings)
    if skills is None and settings.skills_enabled:
        try:
            skills = SkillStore(settings.skill_dir)
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning(
                "skills disabled: %s", exc
            )
    service = GameService(
        GameRepository(db),
        settings,
        llm=llm,
        stt=stt,
        tts=tts,
        tts_cache=tts_cache,
    )
    assistant = assistant or AssistantService(
        AssistantRepository(db),
        settings,
        llm=llm,
        stt=stt,
        tts=tts,
        tts_cache=tts_cache,
        web=web,
        skills=skills,
        cline=cline,
    )

    app = FastAPI(title="Kartonnen Madam agent", version=VERSION)
    app.state.settings = settings
    app.state.service = service
    app.state.assistant = assistant
    app.state.web = web
    app.state.skills = skills
    app.state.db = db
    app.state.llm = llm
    app.state.stt = stt
    app.state.tts = tts
    app.state.tts_cache = tts_cache
    app.state.speaker = speaker

    def require_auth(authorization: str | None = Header(default=None)) -> None:
        if not settings.auth_enabled:
            return
        expected = f"Bearer {settings.device_token}"
        if authorization != expected:
            raise HTTPException(status_code=401, detail="unauthorized")

    def require_internal(
        x_madam_internal: str | None = Header(default=None),
    ) -> None:
        if settings.internal_token and x_madam_internal != settings.internal_token:
            raise HTTPException(status_code=401, detail="unauthorized internal")

    auth = [Depends(require_auth)]
    internal_auth = [Depends(require_internal)]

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
            stt_model=settings.stt_model,
            stt_provider=settings.stt_provider,
            stt_enabled=stt is not None,
            tts_provider=settings.tts_provider,
            tts_voice=settings.tts_voice,
            tts_enabled=tts is not None,
            speaker_model=(
                speaker.model_name if speaker is not None
                else settings.speaker_model_name
            ),
            speaker_threshold=settings.speaker_threshold,
            speaker_enabled=speaker is not None,
            auth_enabled=settings.auth_enabled,
        )

    @app.post("/internal/tools/web_search", dependencies=internal_auth)
    def internal_web_search(payload: dict[str, Any]) -> dict[str, Any]:
        if web is None:
            raise HTTPException(status_code=503, detail="web tools disabled")
        query = str(payload.get("query", "")).strip()
        if not query:
            raise HTTPException(status_code=400, detail="query required")
        limit = int(payload.get("max_results", settings.search_results))
        try:
            results = web.search(query, limit)
        except WebError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {
            "results": [
                {
                    "title": result.title,
                    "url": result.url,
                    "snippet": result.snippet,
                }
                for result in results
            ]
        }

    @app.post("/internal/tools/fetch_page", dependencies=internal_auth)
    def internal_fetch_page(payload: dict[str, Any]) -> dict[str, Any]:
        if web is None:
            raise HTTPException(status_code=503, detail="web tools disabled")
        url = str(payload.get("url", "")).strip()
        if not url:
            raise HTTPException(status_code=400, detail="url required")
        try:
            page = web.fetch(url, settings.fetch_max_chars)
        except WebError as exc:
            host = urlsplit(url).hostname or ""
            if host:
                for path in ("/rss.xml", "/feed", "/rss"):
                    try:
                        page = web.fetch(
                            f"https://{host}{path}",
                            settings.fetch_max_chars,
                        )
                        break
                    except WebError:
                        continue
                else:
                    raise HTTPException(status_code=502, detail=str(exc)) from exc
            else:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"title": page.title, "url": page.url, "text": page.text}


    def _session_info(data: dict[str, Any]) -> AssistantSessionInfo:
        return AssistantSessionInfo(
            id=str(data["id"]),
            created_at=str(data["created_at"]),
            updated_at=str(data["updated_at"]),
            ended_at=data.get("ended_at"),
            status=str(data["status"]),
            title=data.get("title"),
            summary=data.get("summary"),
            message_count=int(data.get("message_count", 0)),
        )

    @app.post(
        "/v1/assistant/sessions",
        response_model=AssistantSessionInfo,
        dependencies=auth,
    )
    def create_assistant_session(
        request: AssistantSessionCreateRequest | None = None,
    ) -> AssistantSessionInfo:
        return _session_info(
            assistant.create_session(
                request.player_id if request is not None else None
            )
        )

    @app.get(
        "/v1/assistant/sessions",
        response_model=AssistantSessionListResponse,
        dependencies=auth,
    )
    def list_assistant_sessions(
        limit: int = 20,
        status: str | None = None,
        q: str | None = None,
    ) -> AssistantSessionListResponse:
        rows = assistant.list_sessions(
            limit=limit, status=status, query=q
        )
        return AssistantSessionListResponse(
            sessions=[_session_info(row) for row in rows]
        )

    @app.get(
        "/v1/assistant/sessions/{session_id}",
        response_model=AssistantSessionReadResponse,
        dependencies=auth,
    )
    def read_assistant_session(
        session_id: str,
        limit: int = 200,
    ) -> AssistantSessionReadResponse:
        info = assistant.session_info(session_id)
        if info is None:
            raise HTTPException(status_code=404, detail="session not found")
        messages = assistant.session_messages(session_id, limit=limit)
        return AssistantSessionReadResponse(
            session=_session_info(info),
            messages=messages,
        )

    @app.post(
        "/v1/assistant/sessions/{session_id}/end",
        response_model=AssistantSessionInfo,
        dependencies=auth,
    )
    def end_assistant_session(
        session_id: str,
        request: AssistantSessionEndRequest | None = None,
    ) -> AssistantSessionInfo:
        info = assistant.end_session(
            session_id,
            reason=request.reason if request is not None else None,
        )
        if info is None:
            raise HTTPException(status_code=404, detail="session not found")
        return _session_info(info)

    @app.get(
        "/internal/sessions",
        response_model=AssistantSessionListResponse,
        dependencies=internal_auth,
    )
    def internal_list_sessions(
        limit: int = 20,
        status: str | None = None,
        q: str | None = None,
    ) -> AssistantSessionListResponse:
        rows = assistant.list_sessions(limit=limit, status=status, query=q)
        return AssistantSessionListResponse(
            sessions=[_session_info(row) for row in rows]
        )

    @app.get(
        "/internal/sessions/{session_id}",
        response_model=AssistantSessionReadResponse,
        dependencies=internal_auth,
    )
    def internal_read_session(
        session_id: str,
        limit: int = 200,
    ) -> AssistantSessionReadResponse:
        info = assistant.session_info(session_id)
        if info is None:
            raise HTTPException(status_code=404, detail="session not found")
        return AssistantSessionReadResponse(
            session=_session_info(info),
            messages=assistant.session_messages(session_id, limit=limit),
        )

    @app.post(
        "/internal/sessions/{session_id}/end",
        response_model=AssistantSessionInfo,
        dependencies=internal_auth,
    )
    def internal_end_session(
        session_id: str,
        request: AssistantSessionEndRequest | None = None,
    ) -> AssistantSessionInfo:
        # The MCP tool marks the session; the in-flight Cline reply is closed
        # by AssistantService after the final response has been produced.
        info = assistant.end_session(
            session_id,
            reason=request.reason if request is not None else None,
            close_runtime=False,
        )
        if info is None:
            raise HTTPException(status_code=404, detail="session not found")
        return _session_info(info)


    @app.get("/")
    def root() -> dict[str, Any]:
        return {
            "service": "kartonnen-madam-agent",
            "version": VERSION,
            "health": "/v1/health",
            "docs": "/docs",
            "turn": "/v1/turn",
            "assistant": "/v1/assistant",
            "speakers": "/v1/speakers",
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

    @app.post("/v1/turn", dependencies=auth)
    def turn(
        file: UploadFile = File(...),
        game_id: str | None = Form(default=None),
        player_id: str | None = Form(default=None),
        language: str | None = Form(default=None),
    ) -> Response:
        audio = file.file.read(settings.stt_max_upload_bytes + 1)
        if not audio:
            raise HTTPException(status_code=400, detail="empty audio upload")
        if len(audio) > settings.stt_max_upload_bytes:
            raise HTTPException(status_code=413, detail="audio file too large")
        try:
            result = service.turn(audio, game_id, player_id, language)
        except TurnUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except AudioValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except STTError as exc:
            status = 422 if "no speech" in str(exc).lower() else 502
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        except TTSError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        headers = {
            "X-Madam-Transcript": quote(result.transcript, safe=""),
            "X-Madam-Reply": quote(result.reply, safe=""),
            "X-Madam-Game-Id": result.game_id or "",
            "X-Madam-TTS-Cache": "hit" if result.tts_cached else "miss",
            "X-Madam-STT-Ms": f"{result.stt_ms:.0f}",
            "X-Madam-Agent-Ms": f"{result.agent_ms:.0f}",
            "X-Madam-TTS-Ms": f"{result.tts_ms:.0f}",
            "Content-Disposition": 'inline; filename="reply.wav"',
        }
        return Response(
            content=result.audio, media_type="audio/wav", headers=headers
        )

    @app.post(
        "/v1/assistant",
        response_model=AssistantResponse,
        dependencies=auth,
    )
    def assistant_text(request: AssistantRequest) -> AssistantResponse:
        return assistant.handle_text(
            request.text,
            session_id=request.session_id,
            player_id=request.player_id,
        )

    @app.post("/v1/assistant/steer", response_model=AssistantSteerResponse, dependencies=auth)
    def assistant_steer(request: AssistantSteerRequest) -> AssistantSteerResponse:
        try:
            heard = assistant.steer_text(request.text, request.session_id)
        except ClineError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return AssistantSteerResponse(
            session_id=request.session_id,
            transcript=heard,
            session_ended=assistant.is_session_ended(request.session_id),
        )

    @app.post("/v1/assistant/steer/turn", dependencies=auth)
    def assistant_steer_turn(
        file: UploadFile = File(...),
        session_id: str | None = Form(default=None),
        language: str | None = Form(default=None),
    ) -> AssistantSteerResponse:
        if not session_id:
            raise HTTPException(status_code=400, detail="session_id required")
        audio = _read_audio(file, settings.stt_max_upload_bytes)
        try:
            heard = assistant.steer_turn(
                audio,
                session_id=session_id,
                language=language,
            )
        except TurnUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except AudioValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except STTError as exc:
            status = 422 if "no speech" in str(exc).lower() else 502
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        except ClineError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return AssistantSteerResponse(
            session_id=session_id,
            transcript=heard,
            session_ended=assistant.is_session_ended(session_id),
        )

    @app.post("/v1/assistant/turn", dependencies=auth)
    def assistant_turn(
        file: UploadFile = File(...),
        session_id: str | None = Form(default=None),
        player_id: str | None = Form(default=None),
        language: str | None = Form(default=None),
    ) -> Response:
        audio = _read_audio(file, settings.stt_max_upload_bytes)
        try:
            result = assistant.turn(
                audio,
                session_id=session_id,
                player_id=player_id,
                language=language,
            )
        except TurnUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except AudioValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except STTError as exc:
            status = 422 if "no speech" in str(exc).lower() else 502
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        except TTSError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        headers = {
            "X-Madam-Session-Id": result.session_id,
            "X-Madam-Session-Ended": "true" if result.session_ended else "false",
            "X-Madam-Transcript": quote(result.transcript, safe=""),
            "X-Madam-Reply": quote(result.reply, safe=""),
            "X-Madam-TTS-Cache": "hit" if result.tts_cached else "miss",
            "X-Madam-STT-Ms": f"{result.stt_ms:.0f}",
            "X-Madam-Agent-Ms": f"{result.agent_ms:.0f}",
            "X-Madam-TTS-Ms": f"{result.tts_ms:.0f}",
            "Content-Disposition": 'inline; filename="reply.wav"',
        }
        return Response(
            content=result.audio, media_type="audio/wav", headers=headers
        )

    @app.post(
        "/v1/speakers/enroll",
        response_model=SpeakerEnrollResponse,
        dependencies=auth,
    )
    def enroll_speaker(
        file: UploadFile = File(...),
        player_id: str = Form(...),
        name: str | None = Form(default=None),
        consent: bool = Form(default=False),
    ) -> SpeakerEnrollResponse:
        if speaker is None:
            raise HTTPException(
                status_code=503, detail="speaker model is not configured"
            )
        audio = _read_audio(file, settings.stt_max_upload_bytes)
        try:
            result = speaker.enroll(
                audio, player_id, name=name, consent=consent
            )
        except ConsentRequired as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except AudioValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except SpeakerError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return SpeakerEnrollResponse(
            profile_id=result.profile_id,
            player_id=result.player_id,
            name=result.name,
            model=result.model,
            threshold=result.threshold,
            dimension=result.dimension,
            consent=result.consent,
        )

    @app.post(
        "/v1/speakers/identify",
        response_model=SpeakerIdentifyResponse,
        dependencies=auth,
    )
    def identify_speaker(
        file: UploadFile = File(...),
    ) -> SpeakerIdentifyResponse:
        if speaker is None:
            raise HTTPException(
                status_code=503, detail="speaker model is not configured"
            )
        audio = _read_audio(file, settings.stt_max_upload_bytes)
        try:
            result = speaker.identify(audio)
        except AudioValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except SpeakerError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return SpeakerIdentifyResponse(
            matched=result.matched,
            player_id=result.player_id,
            name=result.name,
            score=result.score,
            threshold=result.threshold,
            model=result.model,
        )

    @app.get(
        "/v1/speakers",
        response_model=SpeakerListResponse,
        dependencies=auth,
    )
    def list_speakers() -> SpeakerListResponse:
        if speaker is None:
            raise HTTPException(
                status_code=503, detail="speaker model is not configured"
            )
        profiles = [SpeakerProfile(**p) for p in speaker.list_profiles()]
        return SpeakerListResponse(profiles=profiles, count=len(profiles))

    @app.delete(
        "/v1/speakers/{player_id}",
        response_model=SpeakerDeleteResponse,
        dependencies=auth,
    )
    def delete_speaker(player_id: str) -> SpeakerDeleteResponse:
        if speaker is None:
            raise HTTPException(
                status_code=503, detail="speaker model is not configured"
            )
        deleted = speaker.delete(player_id)
        return SpeakerDeleteResponse(
            player_id=player_id, deleted=deleted
        )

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
