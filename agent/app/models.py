"""Pydantic request/response models for the HTTP API."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateGameRequest(StrictModel):
    game_type: str = "word_game"
    subject: str = Field(default="dieren", min_length=1, max_length=60)
    players: list[str] = Field(min_length=1, max_length=12)
    language: str = Field(default="nl", min_length=2, max_length=10)
    max_turns: int | None = Field(default=100, ge=1, le=1000)


class ActionRequest(StrictModel):
    player_id: str = Field(min_length=1, max_length=60)
    action: dict[str, Any]


class AgentRequest(StrictModel):
    text: str = Field(min_length=1, max_length=500)
    game_id: str | None = None
    player_id: str | None = None


class GameResponse(BaseModel):
    game_id: str
    narration: str
    state: dict[str, Any]


class ActionResultResponse(BaseModel):
    game_id: str
    accepted: bool
    reason: str | None
    score_delta: int
    narration: str
    state: dict[str, Any]


class AssistantRequest(StrictModel):
    text: str = Field(min_length=1, max_length=1000)
    session_id: str | None = Field(default=None, max_length=64)
    player_id: str | None = Field(default=None, max_length=60)


class AssistantResponse(BaseModel):
    session_id: str
    reply: str
    tool: str | None = None
    sources: list[dict[str, str]] = Field(default_factory=list)
    status: str = "ok"
    question: str | None = None
    request_id: str | None = None
    session_ended: bool = False


class AssistantSteerRequest(StrictModel):
    text: str = Field(min_length=1, max_length=1000)
    session_id: str = Field(min_length=1, max_length=64)


class AssistantSteerResponse(BaseModel):
    session_id: str
    transcript: str
    accepted: bool = True
    session_ended: bool = False


class AssistantSessionCreateRequest(StrictModel):
    player_id: str | None = Field(default=None, max_length=60)


class AssistantSessionInfo(BaseModel):
    id: str
    created_at: str
    updated_at: str
    ended_at: str | None = None
    status: str
    title: str | None = None
    summary: str | None = None
    message_count: int = 0


class AssistantSessionListResponse(BaseModel):
    sessions: list[AssistantSessionInfo] = Field(default_factory=list)


class AssistantSessionMessage(BaseModel):
    role: str
    text: str
    created_at: str


class AssistantSessionReadResponse(BaseModel):
    session: AssistantSessionInfo
    messages: list[AssistantSessionMessage] = Field(default_factory=list)


class AssistantSessionEndRequest(StrictModel):
    reason: str | None = Field(default=None, max_length=300)


class AgentResponse(BaseModel):
    game_id: str | None
    reply: str
    state: dict[str, Any] | None = None


class SpeakerEnrollResponse(BaseModel):
    profile_id: int
    player_id: str
    name: str
    model: str
    threshold: float
    dimension: int
    consent: bool


class SpeakerIdentifyResponse(BaseModel):
    matched: bool
    player_id: str | None = None
    name: str | None = None
    score: float | None = None
    threshold: float
    model: str


class SpeakerProfile(BaseModel):
    profile_id: int
    player_id: str
    name: str
    model: str
    threshold: float
    consent: bool
    created_at: str


class SpeakerListResponse(BaseModel):
    profiles: list[SpeakerProfile]
    count: int


class SpeakerDeleteResponse(BaseModel):
    player_id: str
    deleted: int


class HealthResponse(BaseModel):
    status: str
    version: str
    database: str
    llm_model: str
    llm_model_quality: str
    llm_enabled: bool
    llm_narrate: bool
    llm_quality: bool
    stt_model: str
    stt_provider: str
    stt_enabled: bool
    tts_provider: str
    tts_voice: str
    tts_enabled: bool
    speaker_model: str
    speaker_threshold: float
    speaker_enabled: bool
    auth_enabled: bool
