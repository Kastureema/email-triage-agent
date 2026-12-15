from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables / a local .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- which model ---------------------------------------------------------
    # mock     : offline, scripted tool calls (tests/demos, no key)
    # ollama   : local model via Ollama's OpenAI-compatible endpoint (free)
    # deepseek : DeepSeek hosted API
    # openai   : OpenAI
    llm_provider: str = "mock"
    llm_model: str | None = None  # overrides the provider default
    llm_base_url: str | None = None  # overrides the provider default
    llm_api_key: str | None = None  # generic override
    openai_api_key: str | None = None
    deepseek_api_key: str | None = None

    # --- which orchestration implementation -----------------------------------

    # --- behaviour ----------------------------------------------------------
    max_agent_steps: int = 6  # hard cap on model calls per agent run
    review_confidence_threshold: float = 0.75
    database_path: str = "data/triage.db"
    human_reviewer: str = "you@company.com"
    reviewer_keys: str = ""  # "identity:key,identity:key"; empty = every protected endpoint answers 503
    cors_origins: str = "http://localhost:5173"  # comma-separated


@lru_cache
def get_settings() -> Settings:
    return Settings()
