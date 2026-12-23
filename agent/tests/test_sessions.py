from dataclasses import replace

from fastapi.testclient import TestClient

from app.db import AssistantRepository, Database
from app.main import create_app
from app.providers.cline import ClineReply


class EndingCline:
    """Mimics the MCP session_end path during an agent reply."""

    def __init__(self, repo):
        self.repo = repo
        self.closed = []

    def reply(self, text, session_id):
        self.repo.end(session_id, "spoken goodbye")
        return ClineReply(session_id=session_id, reply="Tot ziens.")

    def steer(self, text, session_id):
        return None

    def close(self, session_id):
        self.closed.append(session_id)


def test_session_create_list_read_end(client, headers):
    created = client.post(
        "/v1/assistant/sessions", headers=headers, json={"player_id": "p1"}
    )
    assert created.status_code == 200, created.text
    session_id = created.json()["id"]
    assert created.json()["status"] == "active"

    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "help", "session_id": session_id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["session_id"] == session_id

    ended = client.post(
        f"/v1/assistant/sessions/{session_id}/end",
        headers=headers,
        json={"reason": "test"},
    )
    assert ended.status_code == 200, ended.text
    assert ended.json()["status"] == "ended"
    assert ended.json()["ended_at"]

    listed = client.get("/v1/assistant/sessions", headers=headers)
    assert listed.status_code == 200
    assert any(
        item["id"] == session_id for item in listed.json()["sessions"]
    )

    read = client.get(
        f"/v1/assistant/sessions/{session_id}", headers=headers
    )
    assert read.status_code == 200
    body = read.json()
    assert body["session"]["status"] == "ended"
    assert body["session"]["title"]
    assert body["messages"][0]["role"] == "user"
    assert body["messages"][0]["created_at"]


def test_internal_session_api_and_agent_end_signal(settings):
    db = Database(settings.db_path)
    db.init()
    repo = AssistantRepository(db)
    cline = EndingCline(repo)
    app = create_app(
        replace(settings, assistant_backend="cline"),
        cline=cline,
    )
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token"}

    created = client.post(
        "/v1/assistant/sessions", headers=headers, json={}
    )
    session_id = created.json()["id"]
    internal = client.get("/internal/sessions")
    assert internal.status_code == 200
    assert any(
        item["id"] == session_id for item in internal.json()["sessions"]
    )

    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Tot ziens.", "session_id": session_id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["session_ended"] is True
    assert response.json()["reply"] == "Tot ziens."
    assert cline.closed == [session_id]

    read = client.get(
        f"/internal/sessions/{session_id}"
    )
    assert read.status_code == 200
    assert read.json()["session"]["status"] == "ended"
    assert read.json()["messages"][-1]["text"] == "Tot ziens."
