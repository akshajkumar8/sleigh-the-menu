from pathlib import Path

from pydantic import AliasChoices, Field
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
    cors_origins: str = "http://localhost:4173,http://127.0.0.1:4173,http://localhost:8000,http://127.0.0.1:8000"
    max_tool_rounds: int = 12
    max_model_calls_per_dinner: int = 40
    grocery_price_timeout_seconds: float = 50
    max_guests: int = Field(default=25, validation_alias=AliasChoices("max_guests_per_dinner", "max_guests"))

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
    public_deployment: bool = False
    trust_proxy: bool = False
    cookie_secure: bool = False
    retention_days: int = Field(default=30, validation_alias=AliasChoices("dinner_retention_days", "retention_days"))
    daily_live_dinners: int = Field(
        default=15,
        validation_alias=AliasChoices("max_live_dinners_per_host_per_day", "daily_live_dinners"),
    )
    daily_email_sends: int = Field(
        default=200,
        validation_alias=AliasChoices("max_global_emails_per_day", "daily_email_sends"),
    )
    max_clarifications: int = Field(
        default=1,
        validation_alias=AliasChoices("max_clarifications_per_guest", "max_clarifications"),
    )
    max_messages_per_dinner: int = 50
    max_global_model_calls_per_day: int = 1000
    max_live_dinners_per_ip_per_day: int = 50
    max_verification_attempts_per_hour: int = 8
    max_verification_emails_per_hour: int = 4
    max_recipient_invites_per_day: int = 3

    require_host_verification: bool = True
    turnstile_site_key: str | None = None
    turnstile_secret_key: str | None = None
    verification_code_ttl_seconds: int = 600
    host_verify_remember_days: int = 30


settings = Settings()
