from app.config import Settings
from app.providers.llm import GroqLLM, parse_text_tool_call


def _settings(**overrides):
    values = dict(
        db_path="data/test.db",
        device_token="",
        host="127.0.0.1",
        port=8787,
        log_level="WARNING",
        llm_base_url="https://api.groq.com/openai/v1",
        llm_model="test-model",
        llm_model_quality="test-model",
        stt_model="test-stt",
        tts_provider="google",
        llm_api_key="fake-key",
        skill_dir="",
    )
    values.update(overrides)
    return Settings(**values)


def test_llm_key_can_be_read_from_secret_file(tmp_path, monkeypatch):
    secret = tmp_path / "openrouter.key"
    secret.write_text("file-key\n", encoding="utf-8")
    monkeypatch.setenv("LLM_API_KEY_FILE", str(secret))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    settings = Settings.from_env()

    assert settings.llm_api_key == "file-key"
    assert settings.llm_enabled is True


def test_openrouter_reasoning_uses_nested_payload():
    settings = _settings(
        llm_base_url="https://openrouter.ai/api/v1",
        llm_reasoning_effort="low",
    )
    payload = {}
    GroqLLM(settings)._add_reasoning(payload)

    assert payload == {"reasoning": {"effort": "low"}}


def test_groq_reasoning_uses_top_level_payload():
    settings = _settings(llm_reasoning_effort="low")
    payload = {}
    GroqLLM(settings)._add_reasoning(payload)

    assert payload == {"reasoning_effort": "low"}


def test_text_tool_call_with_name_then_json():
    call = parse_text_tool_call(
        '<tool_call>web_search\n'
        '{"query": "DeepSeek Wikipedia"}</tool_call>'
    )

    assert call is not None
    assert call.name == "web_search"
    assert call.arguments == {"query": "DeepSeek Wikipedia"}


def test_text_tool_call_with_json_envelope():
    call = parse_text_tool_call(
        '<tool_call>{"name": "fetch_page", "arguments": '
        '{"url": "https://nl.wikipedia.org/wiki/DeepSeek"}}</tool_call>'
    )

    assert call is not None
    assert call.name == "fetch_page"
    assert call.arguments["url"].endswith("/DeepSeek")
