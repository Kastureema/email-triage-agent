"""Resolve settings -> a concrete model. The ONLY place provider differences live.

Ollama, DeepSeek and OpenAI all speak the OpenAI chat-completions protocol, so one client
class + a different base_url covers all three. Nothing else in the codebase knows which
provider is in use.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import Settings
from .base import LLMClient

_DEFAULTS = {
    "openai": {"base_url": None, "model": "gpt-4o-mini", "key_env": "OPENAI_API_KEY"},
    "deepseek": {"base_url": "https://api.deepseek.com", "model": "deepseek-chat", "key_env": "DEEPSEEK_API_KEY"},
    # Ollama ignores the key but the SDK requires a non-empty one.
    "ollama": {"base_url": "http://localhost:11434/v1", "model": "llama3.1", "key_env": None},
}


@dataclass(frozen=True)
class ProviderConfig:
    provider: str
    base_url: str | None
    api_key: str
    model: str


def resolve_provider(s: Settings) -> ProviderConfig:
    p = s.llm_provider.lower()
    if p not in _DEFAULTS:
        raise ValueError(f"Unknown LLM_PROVIDER {s.llm_provider!r}. Use: mock, {', '.join(_DEFAULTS)}")
    d = _DEFAULTS[p]
    key = s.llm_api_key or {"openai": s.openai_api_key, "deepseek": s.deepseek_api_key, "ollama": "ollama"}[p]
    if not key:
        raise ValueError(f"LLM_PROVIDER={p} needs an API key: set {d['key_env']} (or LLM_API_KEY)")
    return ProviderConfig(p, s.llm_base_url or d["base_url"], key, s.llm_model or d["model"])


def build_chat_model(s: Settings):
    """LangChain chat model used by all three agents."""
    if s.llm_provider.lower() == "mock":
        from .chat_adapter import LLMClientChatModel
        from .mock_client import MockLLM

        return LLMClientChatModel(client=MockLLM())
    from langchain_openai import ChatOpenAI

    cfg = resolve_provider(s)
    return ChatOpenAI(model=cfg.model, base_url=cfg.base_url, api_key=cfg.api_key, timeout=120)
