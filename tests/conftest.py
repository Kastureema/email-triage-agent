import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.graph.workflow import TriageGraph
from app.llm.chat_adapter import LLMClientChatModel
from app.llm.mock_client import MockLLM
from app.auth import get_reviewer_keys
from app.main import app, get_orchestrator


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    # Settings also reads real environment variables, so a developer's exported
    # LLM_MODEL (etc.) must not leak into tests.
    for k in ("REVIEWER_KEYS", "LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DATABASE_PATH"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def settings() -> Settings:
    # Explicit values: tests must never depend on a developer's local .env
    return Settings(_env_file=None, llm_provider="mock", max_agent_steps=4)


@pytest.fixture
def make_orch(settings):
    def make(llm):  # llm: any of our simple LLMClients (MockLLM, ScriptedLLM, ...)
        return TriageGraph(LLMClientChatModel(client=llm), settings)

    return make


@pytest.fixture
def orch(make_orch):
    return make_orch(MockLLM())


@pytest.fixture
def client(orch):
    app.dependency_overrides[get_orchestrator] = lambda: orch
    app.dependency_overrides[get_reviewer_keys] = lambda: {"test-key": "alice"}
    yield TestClient(app, headers={"X-API-Key": "test-key"})
    app.dependency_overrides.clear()
