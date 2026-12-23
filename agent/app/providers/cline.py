"""Client for the Cline SDK sidecar."""
from __future__ import annotations

import json
from dataclasses import dataclass

import httpx

from app.config import Settings


class ClineError(Exception):
    pass


@dataclass
class ClineReply:
    session_id: str
    reply: str
    status: str = "ok"
    question: str | None = None
    request_id: str | None = None
    sources: list[dict[str, str]] | None = None


class ClineAgentClient:
    def __init__(self, settings: Settings):
        self.base_url = settings.cline_base_url.rstrip("/")
        self.timeout = settings.cline_timeout
        self.internal_token = settings.internal_token

    def steer(self, text: str, session_id: str) -> None:
        payload = {"text": text, "session_id": session_id}
        headers = {"content-type": "application/json"}
        if self.internal_token:
            headers["X-Madam-Internal"] = self.internal_token
        try:
            with httpx.Client(timeout=15) as client:
                response = client.post(
                    f"{self.base_url}/v1/steer",
                    headers=headers,
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise ClineError(f"Cline sidecar unavailable: {exc}") from exc
        if response.status_code >= 400:
            raise ClineError(
                f"Cline sidecar HTTP {response.status_code}: "
                f"{response.text[:300]}"
            )

    def close(self, session_id: str) -> None:
        payload = {"session_id": session_id}
        headers = {"content-type": "application/json"}
        if self.internal_token:
            headers["X-Madam-Internal"] = self.internal_token
        try:
            with httpx.Client(timeout=15) as client:
                response = client.post(
                    f"{self.base_url}/v1/session/close",
                    headers=headers,
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise ClineError(f"Cline sidecar unavailable: {exc}") from exc
        if response.status_code >= 400:
            raise ClineError(
                f"Cline sidecar HTTP {response.status_code}: "
                f"{response.text[:300]}"
            )

    def reply(self, text: str, session_id: str) -> ClineReply:
        payload = {"text": text, "session_id": session_id}
        headers = {"content-type": "application/json"}
        if self.internal_token:
            headers["X-Madam-Internal"] = self.internal_token
        final_reply = ""
        question: str | None = None
        request_id: str | None = None
        sources: list[dict[str, str]] = []
        status = "ok"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                with client.stream(
                    "POST",
                    f"{self.base_url}/v1/stream",
                    headers=headers,
                    json=payload,
                ) as response:
                    if response.status_code >= 400:
                        response.read()
                        raise ClineError(
                            f"Cline sidecar HTTP {response.status_code}: "
                            f"{response.text[:300]}"
                        )
                    for line in response.iter_lines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        if event.get("type") == "final":
                            final_reply = str(event.get("reply", "")).strip()
                        elif event.get("type") == "question":
                            status = "needs_input"
                            question = str(event.get("question", "")).strip()
                            request_id = str(
                                event.get("request_id", "")
                            ).strip() or None
                        elif event.get("type") == "sources":
                            raw_sources = event.get("sources", [])
                            if isinstance(raw_sources, list):
                                sources = [
                                    {
                                        "title": str(item.get("title", "")),
                                        "url": str(item.get("url", "")),
                                    }
                                    for item in raw_sources
                                    if isinstance(item, dict)
                                ]
        except httpx.HTTPError as exc:
            raise ClineError(f"Cline sidecar unavailable: {exc}") from exc
        if status == "needs_input" and question:
            return ClineReply(
                session_id=session_id,
                reply=question,
                status=status,
                question=question,
                request_id=request_id,
                sources=sources,
            )
        if not final_reply:
            raise ClineError("Cline sidecar returned no final reply")
        return ClineReply(
            session_id=session_id,
            reply=final_reply,
            status=status,
            sources=sources,
        )
