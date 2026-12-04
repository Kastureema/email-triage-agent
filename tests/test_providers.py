import pytest

from app.config import Settings
from app.llm.factory import build_chat_model, resolve_provider


def S(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def test_ollama_defaults_need_no_key():
    c = resolve_provider(S(llm_provider="ollama"))
    assert c.base_url == "http://localhost:11434/v1" and c.api_key == "ollama"


def test_deepseek_uses_its_endpoint_and_key():
    c = resolve_provider(S(llm_provider="deepseek", deepseek_api_key="k"))
    assert c.base_url == "https://api.deepseek.com" and c.api_key == "k" and c.model == "deepseek-chat"


def test_missing_key_gives_actionable_error():
    with pytest.raises(ValueError, match="DEEPSEEK_API_KEY"):
        resolve_provider(S(llm_provider="deepseek"))


def test_unknown_provider_rejected():
    with pytest.raises(ValueError, match="Unknown LLM_PROVIDER"):
        resolve_provider(S(llm_provider="skynet"))


def test_model_and_url_overrides():
    c = resolve_provider(S(llm_provider="ollama", llm_model="qwen2.5:7b", llm_base_url="http://box:1234/v1"))
    assert c.model == "qwen2.5:7b" and c.base_url == "http://box:1234/v1"


def test_chat_model_points_at_the_configured_endpoint():
    m = build_chat_model(S(llm_provider="ollama", llm_model="qwen2.5:7b"))
    assert m.openai_api_base == "http://localhost:11434/v1" and m.model_name == "qwen2.5:7b"


def test_mock_provider_builds_offline_objects():
    assert build_chat_model(S(llm_provider="mock")) is not None
