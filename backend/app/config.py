"""All settings come from environment variables. Nothing secret lives in the code."""
import os
from dataclasses import dataclass, field
from pathlib import Path

# On a laptop the values come from backend/.env, which git ignores. Real variables win.
_env_file = Path(__file__).parent.parent / ".env"
if _env_file.exists():
    for _line in _env_file.read_text(encoding="utf-8-sig").splitlines():
        _name, _equals, _value = _line.partition("=")
        if _equals and not _name.strip().startswith("#") and _value.strip():
            os.environ.setdefault(_name.strip(), _value.strip().strip("\"'"))


def _list(name: str) -> list[str]:
    return [v.strip().lower() for v in os.getenv(name, "").split(",") if v.strip()]


def _int(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


@dataclass(frozen=True)
class Settings:
    env: str = os.getenv("APP_ENV", "production")
    database_url: str = os.getenv("DATABASE_URL", "")
    allowed_origins: list[str] = field(
        default_factory=lambda: [o.rstrip("/") for o in _list("ALLOWED_ORIGINS")]
    )

    # Login (Supabase). The URL and publishable key are public by design.
    supabase_url: str = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_publishable_key: str = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
    supabase_jwt_secret: str = os.getenv("SUPABASE_JWT_SECRET", "")  # only for old projects
    admin_emails: list[str] = field(default_factory=lambda: _list("ADMIN_EMAILS"))
    judge_emails: list[str] = field(default_factory=lambda: _list("JUDGE_EMAILS"))

    # Human check (Cloudflare Turnstile). Skipped when no secret is set.
    turnstile_site_key: str = os.getenv("TURNSTILE_SITE_KEY", "")
    turnstile_secret: str = os.getenv("TURNSTILE_SECRET_KEY", "")

    # AI model
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    gemini_backup_model: str = os.getenv("GEMINI_BACKUP_MODEL", "")
    ai_paid_tier: bool = os.getenv("AI_PAID_TIER", "false").lower() == "true"
    price_in: float = float(os.getenv("PRICE_INPUT_PER_M", "0.30"))  # USD per million tokens
    price_out: float = float(os.getenv("PRICE_OUTPUT_PER_M", "2.50"))

    # Free-quota protection. Set these to the numbers shown in Google AI Studio.
    ai_calls_per_minute: int = _int("AI_CALLS_PER_MINUTE", 13)
    ai_calls_per_day: int = _int("AI_CALLS_PER_DAY", 450)
    ai_calls_per_user: int = _int("AI_CALLS_PER_USER", 90)
    ai_max_parallel: int = _int("AI_MAX_PARALLEL", 3)
    judge_reserve_percent: int = _int("JUDGE_RESERVE_PERCENT", 20)

    # Traffic shield
    messages_per_minute: int = _int("MESSAGES_PER_MINUTE", 8)
    messages_per_day: int = _int("MESSAGES_PER_DAY", 60)
    max_message_chars: int = _int("MAX_MESSAGE_CHARS", 1500)
    max_resume_mb: int = _int("MAX_RESUME_MB", 5)
    resumes_per_day: int = _int("RESUMES_PER_DAY", 8)

    # Jobs portal. The link is personal, so it is never logged or returned.
    mcp_url: str = os.getenv("ALUMNX_MCP_URL", "")

    support_contact: str = os.getenv("SUPPORT_CONTACT", "")
    insight_quiet_minutes: int = _int("INSIGHT_QUIET_MINUTES", 10)

    @property
    def is_local(self) -> bool:
        return self.env == "local"


settings = Settings()
