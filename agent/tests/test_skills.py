from pathlib import Path

import pytest

from app.skills import SkillError, SkillStore


def test_skill_lifecycle(tmp_path):
    store = SkillStore(str(tmp_path / "skills"))
    record = store.create_draft(
        title="Ochtendbriefing",
        description="Korte briefing.",
        instructions="Noem tijd, datum en één nieuwtje.",
        triggers=["ochtend", "briefing"],
    )
    assert record.slug == "ochtendbriefing"
    assert record.status == "draft"
    assert store.list("draft")
    active = store.activate(record.slug)
    assert active.status == "active"
    assert not store.list("draft")
    assert "Ochtendbriefing" in store.active_prompt()
    assert store.match("Doe de ochtendbriefing") is not None
    assert store.match("iets anders") is None
    assert (tmp_path / "skills" / "audit.jsonl").is_file()


def test_skill_update_preserves_slug_and_audits(tmp_path):
    store = SkillStore(str(tmp_path / "skills"))
    record = store.create_draft(
        title="Woordbruggen",
        description="Oud.",
        instructions="Oude regel.",
        triggers=["woordbruggen"],
    )
    updated = store.update(
        record.slug,
        status="draft",
        description="Nieuw.",
        instructions="Nieuwe regel.",
        triggers=["woordbruggen", "brug"],
    )
    assert updated.slug == record.slug
    assert updated.status == "draft"
    assert updated.description == "Nieuw."
    assert updated.instructions == "Nieuwe regel."
    assert updated.triggers == ["woordbruggen", "brug"]
    assert "Nieuwe regel." in (
        tmp_path / "skills" / "drafts" / record.slug / "SKILL.md"
    ).read_text()
    assert '"action": "update"' in (
        tmp_path / "skills" / "audit.jsonl"
    ).read_text()


def test_skill_store_rejects_paths_and_empty_content(tmp_path):
    store = SkillStore(str(tmp_path / "skills"))
    with pytest.raises(SkillError):
        store.activate("../../etc/passwd")
    with pytest.raises(SkillError):
        store.create_draft(title="", description="", instructions="")


def test_skill_files_stay_inside_workspace(tmp_path):
    store = SkillStore(str(tmp_path / "skills"))
    record = store.create_draft(
        title="Notities",
        description="Bewaar korte notities.",
        instructions="Vraag om de notitie.",
    )
    directory = tmp_path / "skills" / "drafts" / record.slug
    assert directory.is_dir()
    assert (directory / "skill.json").is_file()
    assert (directory / "SKILL.md").is_file()
    assert Path(directory).resolve().is_relative_to(
        (tmp_path / "skills").resolve()
    )
