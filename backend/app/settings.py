from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND = Path(__file__).resolve().parents[1]
_ROOT = _BACKEND.parent


class Settings(BaseSettings):
    # Load a local, gitignored .env. Process environment wins over the file.
    model_config = SettingsConfigDict(
        env_file=(_BACKEND / ".env", _ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    xai_api_key: str | None = None
    xai_base_url: str = "https://api.x.ai/v1"
    xai_model: str = "grok-4.7"
    db_path: str = "sessions.db"
    cors_origins: str = "http://localhost:4173,http://127.0.0.1:4173,http://localhost:5173,http://localhost:3000,http://localhost:8000,http://127.0.0.1:8000"
    max_tool_rounds: int = 12
    max_model_calls_per_dinner: int = 40
    max_guests: int = 8

    mock_llm: bool = False
    mock_delay: float = 0.6

    agentmail_api_key: str | None = None
    agentmail_inbox_id: str | None = None
    agentmail_username: str = "chefsanta"
    agentmail_display_name: str = "Chef Santa"
    agentmail_webhook_secret: str | None = None
    agentmail_mock: bool = False

    email_sending_enabled: bool = True
    live_mode_enabled: bool = True
    demo_only: bool = False
    mail_poll: bool = True
    mail_poll_seconds: float = 20
    session_secret: str | None = None
    public_base_url: str | None = None
    retention_days: int = 30
    daily_live_dinners: int = 40
    daily_email_sends: int = 80
    max_clarifications: int = 2


settings = Settings()
