"""Bounded, declarative skill storage.

Skills are text, metadata and optional non-executed assets under a dedicated
workspace. They are never loaded as Python code in this version. The voice agent
can create drafts and activate them; the store enforces a strict path jail,
bounded fields and an audit log.

Future MCP/sandboxed executable skills should sit behind the same records and
activation rules rather than bypassing this store.
"""
from __future__ import annotations

import json
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_TITLE = 100
MAX_DESCRIPTION = 600
MAX_INSTRUCTIONS = 8000
MAX_TRIGGERS = 12
MAX_SKILL_BYTES = 20_000


class SkillError(Exception):
    pass


@dataclass
class SkillRecord:
    slug: str
    title: str
    description: str
    instructions: str
    triggers: list[str]
    status: str
    created_at: str


SKILL_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "create_skill_draft",
            "description": (
                "Maak een concept-vaardigheid op basis van een expliciet verzoek "
                "van de gebruiker. Schrijf alleen tekst/regels, geen code."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "instructions": {"type": "string"},
                    "triggers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": MAX_TRIGGERS,
                    },
                },
                "required": ["title", "description", "instructions"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_skill",
            "description": (
                "Werk een bestaande vaardigheid bij na een expliciet verzoek "
                "van de gebruiker. Behoud de slug; wijzig alleen de opgegeven "
                "velden. Schrijf tekst/regels, geen code."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "slug": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["draft", "active"],
                    },
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "instructions": {"type": "string"},
                    "triggers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": MAX_TRIGGERS,
                    },
                },
                "required": ["slug"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "activate_skill",
            "description": (
                "Activeer een bestaande concept-vaardigheid. Alleen na een "
                "expliciet verzoek van de gebruiker."
            ),
            "parameters": {
                "type": "object",
                "properties": {"slug": {"type": "string"}},
                "required": ["slug"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": "Toon de actieve vaardigheden en concepten.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return (value or "skill")[:64]


class SkillStore:
    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.drafts = self.root / "drafts"
        self.active = self.root / "active"
        self.audit_path = self.root / "audit.jsonl"
        self.drafts.mkdir(parents=True, exist_ok=True)
        self.active.mkdir(parents=True, exist_ok=True)

    def _inside(self, path: Path) -> Path:
        resolved = path.resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise SkillError("pad valt buiten de skills-workspace")
        return resolved

    def _record_path(self, status: str, slug: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", slug or ""):
            raise SkillError("ongeldige skillnaam")
        base = self.drafts if status == "draft" else self.active
        return self._inside(base / slug / "skill.json")

    def _read(self, status: str, slug: str) -> SkillRecord:
        path = self._record_path(status, slug)
        if not path.is_file():
            raise SkillError(f"skill niet gevonden: {slug}")
        if path.stat().st_size > MAX_SKILL_BYTES:
            raise SkillError("skillmetadata is te groot")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SkillError("skillmetadata is ongeldig") from exc
        return SkillRecord(
            slug=str(data.get("slug", slug)),
            title=str(data.get("title", "")),
            description=str(data.get("description", "")),
            instructions=str(data.get("instructions", "")),
            triggers=[str(x) for x in data.get("triggers", [])],
            status=status,
            created_at=str(data.get("created_at", "")),
        )

    def _audit(
        self, action: str, slug: str, extra: dict[str, Any] | None = None
    ) -> None:
        entry = {"at": _utcnow(), "action": action, "slug": slug, **(extra or {})}
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def list(self, status: str | None = None) -> list[SkillRecord]:
        records: list[SkillRecord] = []
        statuses = [status] if status in {"draft", "active"} else ["draft", "active"]
        for state in statuses:
            base = self.drafts if state == "draft" else self.active
            if not base.is_dir():
                continue
            for child in sorted(base.iterdir()):
                if not child.is_dir():
                    continue
                try:
                    records.append(self._read(state, child.name))
                except SkillError:
                    continue
        return records

    def create_draft(
        self,
        *,
        title: str,
        description: str,
        instructions: str,
        triggers: list[str] | None = None,
    ) -> SkillRecord:
        title = re.sub(r"\s+", " ", title or "").strip()[:MAX_TITLE]
        description = re.sub(r"\s+", " ", description or "").strip()[:MAX_DESCRIPTION]
        instructions = (instructions or "").strip()[:MAX_INSTRUCTIONS]
        triggers = [
            re.sub(r"\s+", " ", str(item)).strip()[:80]
            for item in (triggers or [])
            if str(item).strip()
        ][:MAX_TRIGGERS]
        if not title or not instructions:
            raise SkillError("titel en instructies zijn verplicht")
        base_slug = _slug(title)
        slug = base_slug
        counter = 2
        while (
            self._record_path("draft", slug).parent.exists()
            or self._record_path("active", slug).parent.exists()
        ):
            slug = f"{base_slug}-{counter}"[:64]
            counter += 1
        directory = self._inside(self.drafts / slug)
        directory.mkdir(parents=True, exist_ok=False)
        record = {
            "slug": slug,
            "title": title,
            "description": description,
            "instructions": instructions,
            "triggers": triggers,
            "created_at": _utcnow(),
        }
        (directory / "skill.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (directory / "SKILL.md").write_text(
            f"# {title}\n\n{description}\n\n## Instructies\n\n{instructions}\n",
            encoding="utf-8",
        )
        self._audit("create_draft", slug, {"title": title})
        return self._read("draft", slug)

    def activate(self, slug: str) -> SkillRecord:
        record = self._read("draft", slug)
        source = self._inside(self.drafts / record.slug)
        target = self._inside(self.active / record.slug)
        if target.exists():
            raise SkillError("er bestaat al een actieve skill met deze naam")
        shutil.move(str(source), str(target))
        self._audit("activate", record.slug)
        return self._read("active", record.slug)

    def update(
        self,
        slug: str,
        *,
        status: str = "active",
        title: str | None = None,
        description: str | None = None,
        instructions: str | None = None,
        triggers: list[str] | None = None,
    ) -> SkillRecord:
        """Update an existing draft or active record in place."""
        if status not in {"draft", "active"}:
            raise SkillError("ongeldige skillstatus")
        record = self._read(status, slug)
        new_title = (
            re.sub(r"\s+", " ", title or "").strip()[:MAX_TITLE]
            if title is not None
            else record.title
        )
        new_description = (
            re.sub(r"\s+", " ", description or "").strip()[:MAX_DESCRIPTION]
            if description is not None
            else record.description
        )
        new_instructions = (
            (instructions or "").strip()[:MAX_INSTRUCTIONS]
            if instructions is not None
            else record.instructions
        )
        if triggers is None:
            new_triggers = record.triggers
        else:
            new_triggers = [
                re.sub(r"\s+", " ", str(item)).strip()[:80]
                for item in triggers
                if str(item).strip()
            ][:MAX_TRIGGERS]
        if not new_title or not new_instructions:
            raise SkillError("titel en instructies zijn verplicht")
        directory = self._inside(
            (self.drafts if status == "draft" else self.active) / record.slug
        )
        data = {
            "slug": record.slug,
            "title": new_title,
            "description": new_description,
            "instructions": new_instructions,
            "triggers": new_triggers,
            "created_at": record.created_at,
        }
        (directory / "skill.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (directory / "SKILL.md").write_text(
            f"# {new_title}\n\n{new_description}\n\n"
            f"## Instructies\n\n{new_instructions}\n",
            encoding="utf-8",
        )
        self._audit(
            "update",
            record.slug,
            {"status": status, "title": new_title},
        )
        return self._read(status, record.slug)

    def active_prompt(self, max_chars: int = 3000) -> str:
        chunks: list[str] = []
        for record in self.list("active"):
            chunks.append(
                f"## {record.title}\n{record.description}\n{record.instructions}"
            )
        return "\n\n".join(chunks)[:max_chars]

    def match(self, text: str) -> SkillRecord | None:
        """Return the active skill whose trigger appears longest in text."""
        lower = (text or "").lower()
        matches: list[tuple[int, SkillRecord]] = []
        for record in self.list("active"):
            for trigger in record.triggers:
                token = trigger.lower().strip()
                if token and token in lower:
                    matches.append((len(token), record))
        if not matches:
            return None
        return max(matches, key=lambda item: item[0])[1]

