"""Speaker enrollment and identification on top of local embeddings.

Only embeddings are persisted (in ``voice_profiles.embedding``); the uploaded
WAV is processed in memory and is never written to disk.  Enrollment requires
explicit consent and identification only considers consented profiles.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from app.config import Settings
from app.db import VoiceProfileRepository
from app.providers.speaker import SpeakerEmbedder, SpeakerError
from app.service import validate_wav


class SpeakerUnavailable(Exception):
    pass


class ConsentRequired(Exception):
    pass


@dataclass
class EnrollmentResult:
    profile_id: int
    player_id: str
    name: str
    model: str
    threshold: float
    dimension: int
    consent: bool


@dataclass
class IdentificationResult:
    matched: bool
    player_id: str | None
    name: str | None
    score: float | None
    threshold: float
    model: str


class SpeakerService:
    def __init__(
        self,
        repo: VoiceProfileRepository,
        settings: Settings,
        embedder: SpeakerEmbedder | None = None,
    ):
        self.repo = repo
        self.settings = settings
        self.embedder = embedder

    @property
    def model_name(self) -> str:
        if self.embedder is not None:
            return self.embedder.model_name
        return self.settings.speaker_model_name

    def enroll(
        self,
        audio: bytes,
        player_id: str,
        name: str | None = None,
        consent: bool = False,
    ) -> EnrollmentResult:
        if not consent:
            raise ConsentRequired("explicit consent is required")
        if self.embedder is None:
            raise SpeakerUnavailable("speaker model is not configured")
        player_id = player_id.strip()
        if not player_id:
            raise ValueError("player_id is required")
        name = (name or player_id).strip() or player_id
        validate_wav(audio, self.settings.stt_max_upload_bytes)
        embedding = self.embedder.embed(audio)
        if embedding.size == 0:
            raise SpeakerError("empty embedding")
        norm = float(np.linalg.norm(embedding))
        if norm == 0:
            raise SpeakerError("zero embedding norm")
        embedding = (embedding / norm).astype(np.float32)
        self.repo.ensure_player(player_id, name)
        profile_id = self.repo.replace_profile(
            player_id=player_id,
            embedding=embedding.tobytes(),
            model=self.model_name,
            threshold=float(self.settings.speaker_threshold),
            consent=1,
        )
        return EnrollmentResult(
            profile_id=profile_id,
            player_id=player_id,
            name=name,
            model=self.model_name,
            threshold=float(self.settings.speaker_threshold),
            dimension=int(embedding.size),
            consent=True,
        )

    def identify(self, audio: bytes) -> IdentificationResult:
        if self.embedder is None:
            raise SpeakerUnavailable("speaker model is not configured")
        validate_wav(audio, self.settings.stt_max_upload_bytes)
        embedding = self.embedder.embed(audio)
        norm = float(np.linalg.norm(embedding))
        if norm == 0:
            raise SpeakerError("zero embedding norm")
        embedding = (embedding / norm).astype(np.float32)
        profiles = self.repo.list_profiles(
            consented_only=True, with_embeddings=True
        )
        best_score = None
        best: dict[str, Any] | None = None
        for profile in profiles:
            stored = np.frombuffer(
                profile["embedding"], dtype=np.float32
            )
            if stored.size != embedding.size:
                continue
            stored_norm = float(np.linalg.norm(stored))
            if stored_norm == 0:
                continue
            score = float(np.dot(embedding, stored / stored_norm))
            if best_score is None or score > best_score:
                best_score = score
                best = profile
        threshold = float(self.settings.speaker_threshold)
        if best is not None and best_score is not None and best_score >= threshold:
            return IdentificationResult(
                matched=True,
                player_id=str(best["player_id"]),
                name=str(best["name"]),
                score=best_score,
                threshold=threshold,
                model=self.model_name,
            )
        return IdentificationResult(
            matched=False,
            player_id=None,
            name=None,
            score=best_score,
            threshold=threshold,
            model=self.model_name,
        )

    def list_profiles(self) -> list[dict[str, Any]]:
        profiles = self.repo.list_profiles()
        return [
            {
                "profile_id": int(profile["id"]),
                "player_id": profile["player_id"],
                "name": profile["name"],
                "model": profile["model"],
                "threshold": float(profile["threshold"]),
                "consent": bool(profile["consent"]),
                "created_at": profile["created_at"],
            }
            for profile in profiles
        ]

    def delete(self, player_id: str) -> int:
        return self.repo.delete_for_player(player_id)
