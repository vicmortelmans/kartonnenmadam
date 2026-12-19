import io
import wave
from dataclasses import replace
from urllib.parse import unquote

from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.llm import ToolCall
from app.skills import SkillStore
from app.web import PageContent, SearchResult, WebError


class FakeChatLLM:
    def __init__(self):
        self.chat_calls = 0
        self.histories = []
        self.prompts = []

    def chat(self, system, user, history=None):
        self.chat_calls += 1
        self.histories.append(list(history or []))
        self.prompts.append(user)
        return f"Antwoord op: {user}"

    def decide(self, system, user, tools):
        return None

    def narrate(self, system, user):
        return "Narratie."


class FakeSTT:
    def transcribe(self, audio, language):
        return "Hoe laat is het?"


class FakeTTS:
    def synthesize(self, text):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(24000)
            handle.writeframes(b"\x00\x00" * 2400)
        return buffer.getvalue()


class FakeWeb:
    def __init__(self):
        self.searches = []
        self.fetches = []

    def search(self, query, max_results=3):
        self.searches.append((query, max_results))
        return [
            SearchResult(
                title="Bron een",
                url="https://example.org/een",
                snippet="Een nuttig fragment.",
            )
        ]

    def fetch(self, url, max_chars=6000):
        self.fetches.append((url, max_chars))
        return PageContent(
            url=url,
            title="Bronpagina",
            text="Dit is de tekst van de pagina.",
        )


class FakeWebLLM(FakeChatLLM):
    def __init__(self):
        super().__init__()
        self.decision = ToolCall("web_search", {"query": "actueel onderwerp"})

    def decide(self, system, user, tools):
        return self.decision


class FailingFetchWeb(FakeWeb):
    def fetch(self, url, max_chars=6000):
        self.fetches.append((url, max_chars))
        raise WebError("pagina HTTP 403")


class FakeSkillLLM(FakeChatLLM):
    def __init__(self):
        super().__init__()
        self.decision = ToolCall(
            "create_skill_draft",
            {
                "title": "Ochtendbriefing",
                "description": "Korte briefing.",
                "instructions": "Noem tijd en datum.",
                "triggers": ["ochtend"],
            },
        )

    def decide(self, system, user, tools):
        return self.decision


class FakeCline:
    def __init__(self, reply="Cline antwoord."):
        self.text = reply
        self.calls = []
        self.steered = []

    def reply(self, text, session_id):
        self.calls.append((text, session_id))
        from app.providers.cline import ClineReply

        return ClineReply(session_id=session_id, reply=self.text)

    def steer(self, text, session_id):
        self.steered.append((text, session_id))


def wav_bytes():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 3200)
    return buffer.getvalue()


def make_client(settings, llm, stt=None, tts=None, web=None, skills=None, cline=None):
    app = create_app(
        replace(settings, llm_api_key="fake-key", llm_narrate=False),
        llm=llm,
        stt=stt,
        tts=tts,
        web=web,
        skills=skills,
        cline=cline,
    )
    return TestClient(app), {"Authorization": "Bearer test-token"}


def test_assistant_help_and_time_are_deterministic(settings):
    fake = FakeChatLLM()
    client, headers = make_client(settings, fake)
    help_response = client.post(
        "/v1/assistant", headers=headers, json={"text": "help"}
    )
    assert help_response.status_code == 200, help_response.text
    assert help_response.json()["tool"] == "tool:help"
    assert "tijd" in help_response.json()["reply"]

    time_response = client.post(
        "/v1/assistant", headers=headers, json={"text": "Hoe laat is het?"}
    )
    assert time_response.status_code == 200
    assert time_response.json()["tool"] == "tool:time"
    assert "Het is" in time_response.json()["reply"]
    assert fake.chat_calls == 0


def test_assistant_general_question_uses_llm_and_keeps_session(settings):
    fake = FakeChatLLM()
    client, headers = make_client(settings, fake)
    first = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Wat is een capibara?"},
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["reply"] == "Antwoord op: Wat is een capibara?"
    assert body["session_id"]
    second = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "En waar woont die?", "session_id": body["session_id"]},
    )
    assert second.status_code == 200
    assert second.json()["session_id"] == body["session_id"]
    assert fake.chat_calls == 2
    assert fake.histories[1]
    assert fake.histories[1][-1]["role"] == "assistant"


def test_cline_backend_routes_freeform_but_not_direct_time(settings):
    fake = FakeChatLLM()
    cline = FakeCline("Cline antwoord.")
    client, headers = make_client(
        replace(settings, assistant_backend="cline"),
        fake,
        cline=cline,
    )
    timed = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Hoe laat is het?"},
    )
    assert timed.status_code == 200
    assert timed.json()["tool"] == "tool:time"
    assert not cline.calls

    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Wat is OpenRouter?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool"] == "cline"
    assert body["reply"] == "Cline antwoord."
    assert cline.calls and cline.calls[0][0] == "Wat is OpenRouter?"


def test_cline_steer_endpoint(settings):
    fake = FakeChatLLM()
    cline = FakeCline()
    client, headers = make_client(
        replace(settings, assistant_backend="cline"),
        fake,
        cline=cline,
    )
    response = client.post(
        "/v1/assistant/steer",
        headers=headers,
        json={"text": "Richt je op de eerste bron.", "session_id": "s1"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["transcript"] == "Richt je op de eerste bron."
    assert cline.steered == [("Richt je op de eerste bron.", "s1")]


def test_assistant_audio_turn_uses_stt_tts(settings):
    fake = FakeChatLLM()
    client, headers = make_client(
        settings, fake, stt=FakeSTT(), tts=FakeTTS()
    )
    response = client.post(
        "/v1/assistant/turn",
        headers=headers,
        files={"file": ("turn.wav", wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("audio/wav")
    assert response.headers["x-madam-session-id"]
    assert response.headers["x-madam-transcript"] == "Hoe%20laat%20is%20het%3F"
    assert "Het is" in unquote(response.headers["x-madam-reply"])
    assert fake.chat_calls == 0


def test_assistant_web_search_returns_sources(settings):
    fake = FakeWebLLM()
    web = FakeWeb()
    client, headers = make_client(settings, fake, web=web)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Wat is er nieuw over arduino?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool"] == "tool:web_search"
    assert body["sources"] == [
        {"title": "Bron een", "url": "https://example.org/een"}
    ]
    assert web.searches
    assert fake.chat_calls == 1
    assert "Bron een" in fake.prompts[0]


def test_assistant_web_capability_question_does_not_claim_no_access(settings):
    fake = FakeChatLLM()
    client, headers = make_client(settings, fake)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Kun je iets opzoeken op internet?"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["tool"] == "tool:web"
    assert "Ja" in response.json()["reply"]
    assert fake.chat_calls == 0


def test_assistant_web_denial_is_replaced_with_sources(settings):
    fake = FakeWebLLM()
    fake.chat = lambda system, user, history=None: (
        "Nee, ik kan geen live opzoekingen doen."
    )
    web = FakeWeb()
    client, headers = make_client(settings, fake, web=web)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Wat is er nieuw over arduino?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "webtoegang" in body["reply"]
    assert body["sources"]


def test_assistant_web_denial_without_topic_is_corrected(settings):
    fake = FakeChatLLM()
    fake.chat = lambda system, user, history=None: (
        "Ik kan geen Wikipedia raadplegen."
    )
    web = FakeWeb()
    client, headers = make_client(settings, fake, web=web)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={
            "text": (
                "We gaan een quiz spelen. Jij bent de quizmaster. Jij zoekt "
                "een Wikipedia-artikel en stelt drie vragen op."
            )
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool"] == "tool:web"
    assert "webtoegang" in body["reply"]
    assert not web.searches


def test_assistant_updates_skill(settings, tmp_path):
    store = SkillStore(str(tmp_path / "skills"))
    record = store.create_draft(
        title="Woordbruggen",
        description="Oud.",
        instructions="Oude regel.",
        triggers=["woordbruggen"],
    )
    store.activate(record.slug)
    fake = FakeSkillLLM()
    fake.decision = ToolCall(
        "update_skill",
        {
            "slug": record.slug,
            "status": "active",
            "instructions": "Nieuwe, nauwkeurige regel.",
            "triggers": ["woordbruggen"],
        },
    )
    client, headers = make_client(settings, fake, skills=store)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={
            "text": (
                "Werk de vaardigheid woordbruggen bij met deze nauwkeurige "
                "regel."
            )
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool"] == "tool:update_skill"
    active = store.list("active")[0]
    assert active.instructions == "Nieuwe, nauwkeurige regel."


def test_active_skill_alias_matches_spoken_title(settings, tmp_path):
    store = SkillStore(str(tmp_path / "skills"))
    draft = store.create_draft(
        title="Woordbruggen: staart plus kop",
        description="Woordspel.",
        instructions="Gebruik de staart van het eerste woord en de kop van het tweede.",
        triggers=["woordbruggen"],
    )
    store.activate(draft.slug)
    fake = FakeChatLLM()
    client, headers = make_client(settings, fake, skills=store)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Wat zijn de spelregels van Woord Brugge volgens jou?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool"] == f"skill:{draft.slug}"
    assert fake.chat_calls == 1


def test_skill_tools_are_ignored_for_non_skill_question(settings, tmp_path):
    store = SkillStore(str(tmp_path / "skills"))
    fake = FakeSkillLLM()
    fake.decision = ToolCall("list_skills", {})
    client, headers = make_client(settings, fake, skills=store)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Wat is de hoofdstad van Frankrijk?"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["tool"] != "tool:list_skills"


def test_skill_list_is_allowed_for_explicit_skill_question(settings, tmp_path):
    store = SkillStore(str(tmp_path / "skills"))
    store.create_draft(
        title="Ochtendbriefing",
        description="Korte briefing.",
        instructions="Noem tijd en datum.",
    )
    fake = FakeSkillLLM()
    fake.decision = ToolCall("list_skills", {})
    client, headers = make_client(settings, fake, skills=store)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Welke vaardigheden heb je?"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["tool"] == "tool:list_skills"


def test_assistant_never_speaks_textual_tool_call(settings):
    fake = FakeChatLLM()
    fake.chat = lambda system, user, history=None: (
        '<tool_call>web_search\n{"query": "Frankrijk"}</tool_call>'
    )
    web = FakeWeb()
    client, headers = make_client(settings, fake, web=web)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Wat is de hoofdstad van Frankrijk?"},
    )
    assert response.status_code == 200
    body = response.json()
    assert "<tool_call>" not in body["reply"]
    assert body["tool"] == "tool:web"


def test_assistant_explicit_wikipedia_request_searches_without_tool_decision(
    settings,
):
    fake = FakeChatLLM()
    web = FakeWeb()
    client, headers = make_client(settings, fake, web=web)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Zoek op Wikipedia naar salmonella."},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool"] == "tool:web_search"
    assert body["sources"]
    assert web.searches == [("salmonella", 3)]
    assert "Bron een" in fake.prompts[0]


def test_assistant_fetch_403_falls_back_to_search(settings):
    fake = FakeWebLLM()
    fake.decision = ToolCall(
        "fetch_page", {"url": "https://www.standaard.be/"}
    )
    web = FailingFetchWeb()
    client, headers = make_client(settings, fake, web=web)
    response = client.post(
        "/v1/assistant",
        headers=headers,
        json={
            "text": "Ga naar de website van De Standaard en noem de "
            "hoofdartikel-titel."
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool"] == "tool:web_search_fallback"
    assert "niet rechtstreeks" in body["reply"]
    assert body["sources"]
    assert web.searches


def test_assistant_creates_and_activates_skills(settings, tmp_path):
    fake = FakeSkillLLM()
    store = SkillStore(str(tmp_path / "skills"))
    client, headers = make_client(settings, fake, skills=store)
    created = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Leer een nieuwe vaardigheid: ochtendbriefing."},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["tool"] == "tool:create_skill_draft"
    drafts = store.list("draft")
    assert len(drafts) == 1
    slug = drafts[0].slug
    assert slug in body["reply"]

    fake.decision = ToolCall("activate_skill", {"slug": slug})
    activated = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": f"Activeer skill {slug}."},
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["tool"] == "tool:activate_skill"
    assert store.list("active")
