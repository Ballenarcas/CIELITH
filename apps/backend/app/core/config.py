import re
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PostgresDsn, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.client_ip import Network, parse_trusted_proxies

# Support both documented workflows: one root `.env` for the whole repo and an
# optional `apps/backend/.env` override when running the backend outside Docker.
# Real environment variables (how Docker/Compose injects config) still win.
_BACKEND_DIR = Path(__file__).resolve().parents[2]
# `backend -> apps -> repo root`. Using `.parent` twice also works in the
# container, where /srv's parent and grandparent are both /.
_REPO_ROOT = _BACKEND_DIR.parent.parent


class Settings(BaseSettings):
    """Application settings, loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env", ".env"),
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: str = "CIELITH"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = False
    # Simulated model and synthetic data only; real provider keys are ignored.
    demo_mode: bool = False

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "cielith"
    postgres_user: str = "cielith"
    postgres_password: str = Field(default="", repr=False)
    # Of the role that only reads and writes rows (app/database/access.py). Only the command
    # that creates it reads this: the other processes get it as POSTGRES_PASSWORD.
    postgres_app_password: str = Field(default="", repr=False)

    # --- Authentication / sessions ---
    # Absolute lifetime and idle timeout of a session, in minutes.
    session_ttl_minutes: int = Field(default=7 * 24 * 60, gt=0)
    session_idle_timeout_minutes: int = Field(default=24 * 60, gt=0)
    # None -> secure cookie in production only. Production always requires Secure.
    session_cookie_secure: bool | None = None
    session_cookie_samesite: Literal["lax", "strict"] = "lax"
    # Comma-separated browser origins allowed to make state-changing requests.
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Failed logins allowed per window (per client IP and per email) before HTTP 429.
    login_max_attempts: int = Field(default=5, gt=0)
    login_window_seconds: int = Field(default=15 * 60, gt=0)
    # IPs/CIDRs of reverse proxies whose X-Forwarded-For is trusted. Empty = trust none.
    trusted_proxy_ips: str = ""
    # Secret that lets someone create an account. Empty = registration is closed.
    registration_code: str = Field(default="", repr=False)

    # --- Calendar tool ---
    # Private iCal links, separated by spaces: credentials, so never logged or returned.
    # Empty = tool off.
    calendar_ics_url: str = Field(default="", repr=False)
    # The one account (by email) that may use the calendar tool; required with the link.
    calendar_ics_user_email: str = ""

    # --- Email (ADR 0012) ---
    # An app password: it opens the whole mailbox, so it is never stored, returned or logged.
    # All empty = off.
    mail_imap_host: str = ""
    mail_imap_port: int = Field(default=993, ge=1, le=65_535)
    mail_username: str = ""
    mail_password: str = Field(default="", repr=False)
    # The one account (by email) that the mailbox belongs to.
    mail_user_email: str = ""
    # Sends the replies the owner approves, with the same user name and password. Empty = off.
    mail_smtp_host: str = ""
    # 465 starts encrypted; any other port must offer STARTTLS.
    mail_smtp_port: int = Field(default=465, ge=1, le=65_535)

    # --- Notifications with the app closed (ADR 0013) ---
    # Signs them. Made once with `python -m app.cli create-push-key`. Empty = off.
    push_private_key: str = Field(default="", repr=False)

    # --- AI providers ---
    # API keys stay on the server: never stored in the database, returned by the API or logged.
    anthropic_api_key: str = Field(default="", repr=False)
    openai_api_key: str = Field(default="", repr=False)
    # Defaults for a user who has not chosen yet; the choice itself is stored per user.
    # Must name a provider with a verified default model, or the app refuses to start.
    ai_default_provider: Literal["anthropic", "openai", "mock"] = "openai"
    # Model ids must exist in the pricing catalog (app/ai/pricing.json or AI_PRICING_FILE).
    # The default provider's model must also be verified there; the other provider's model
    # is tolerated while unverified (that provider then has no selectable default).
    ai_anthropic_model: str = "claude-opus-5-6"
    ai_openai_model: str = "gpt-6-luna"
    ai_max_output_tokens: int = Field(default=4096, ge=256, le=32_000)
    ai_request_timeout_seconds: int = Field(default=120, ge=5, le=600)
    # Sent only to models whose catalog entry has supports_temperature=true.
    ai_temperature: float | None = Field(default=None, ge=0, le=2)
    # Characters of conversation history sent with each request (about 3-4 per token).
    ai_context_max_chars: int = Field(default=24_000, ge=1_000, le=400_000)
    ai_requests_per_minute: int = Field(default=20, gt=0)
    ai_monthly_budget_eur: float = Field(default=10.0, ge=1, le=500)
    # Percentages of the monthly budget at which the interface warns.
    ai_warning_thresholds: str = "50,80,100"
    # The voice that reads answers aloud (ADR 0019). The Docker image brings it.
    speech_model_dir: str = "/opt/speech"
    # Optional path to a replacement pricing catalog.
    ai_pricing_file: str | None = None
    # Manual USD->EUR rate and the date of its reference; override the catalog's `currency`.
    # Ranges and precedence are enforced in app/ai/fx.py, the single source of those rules.
    ai_usd_to_eur: Decimal | None = None
    ai_usd_to_eur_as_of: date | None = None
    # Overrides the catalog's `conservative_margin` (0.05 = 5 %).
    ai_fx_margin: Decimal | None = None
    # A dated rate older than this is treated as an estimate.
    ai_fx_max_age_days: int = 30

    @field_validator("ai_usd_to_eur", "ai_usd_to_eur_as_of", "ai_fx_margin", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # Compose passes unset variables as "". Only a blank string means unset, so an
        # explicit invalid value still reaches validation instead of being dropped.
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("postgres_user")
    @classmethod
    def _owner_by_default(cls, value: str) -> str:
        return value or "cielith"  # Compose passes "" while there is no other role

    @field_validator("postgres_app_password")
    @classmethod
    def _check_app_password(cls, value: str) -> str:
        if value and len(value) < 16:
            raise ValueError("POSTGRES_APP_PASSWORD must be at least 16 characters, or empty.")
        return value

    @field_validator("registration_code")
    @classmethod
    def _check_registration_code(cls, value: str) -> str:
        value = value.strip()
        if value and len(value) < 16:
            # The message never includes the value.
            raise ValueError("REGISTRATION_CODE must be at least 16 characters, or empty.")
        return value

    @field_validator("push_private_key")
    @classmethod
    def _check_push_private_key(cls, value: str) -> str:
        value = value.strip()
        if value and not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
            # The message never includes the value.
            raise ValueError(
                "PUSH_PRIVATE_KEY must be what `app.cli create-push-key` prints, or empty."
            )
        return value

    @field_validator("calendar_ics_url")
    @classmethod
    def _check_calendar_ics_url(cls, value: str) -> str:
        links = []
        for link in value.split():
            scheme, separator, rest = link.partition("://")
            if not separator or scheme.lower() not in ("https", "webcal", "webcals"):
                # The message never includes the value.
                raise ValueError("CALENDAR_ICS_URL must be an https, webcal or webcals link.")
            links.append(f"https://{rest}")
        return " ".join(links)

    @field_validator(
        "calendar_ics_user_email",
        "mail_imap_host",
        "mail_smtp_host",
        "mail_username",
        "mail_user_email",
    )
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _check_combinations(self) -> "Settings":
        if self.environment == "production" and self.session_cookie_secure is False:
            raise ValueError("SESSION_COOKIE_SECURE cannot be false in production.")
        if self.demo_mode and self.environment == "production":
            raise ValueError("DEMO_MODE cannot be used in production: its password is public.")
        if self.demo_mode != (self.ai_default_provider == "mock"):
            raise ValueError("DEMO_MODE=true and AI_DEFAULT_PROVIDER=mock must be used together.")
        if self.calendar_ics_url and not self.calendar_ics_user_email:
            raise ValueError("CALENDAR_ICS_USER_EMAIL is required when CALENDAR_ICS_URL is set.")
        mail = (self.mail_imap_host, self.mail_username, self.mail_password, self.mail_user_email)
        if any(mail) and not all(mail):
            raise ValueError(
                "MAIL_IMAP_HOST, MAIL_USERNAME, MAIL_PASSWORD and MAIL_USER_EMAIL are required "
                "together."
            )
        if self.mail_smtp_host and "@" not in self.mail_username:
            raise ValueError(
                "MAIL_SMTP_HOST needs the other MAIL_ variables, with your whole email address "
                "as MAIL_USERNAME."
            )
        parse_trusted_proxies(self.trusted_proxy_ips)  # fail fast on bad config
        _ = self.ai_warning_threshold_list
        return self

    @property
    def mail_enabled(self) -> bool:
        return bool(self.mail_imap_host)

    @property
    def trusted_proxies(self) -> list[Network]:
        return parse_trusted_proxies(self.trusted_proxy_ips)

    @property
    def ai_warning_threshold_list(self) -> list[int]:
        try:
            values = sorted({int(v) for v in self.ai_warning_thresholds.split(",") if v.strip()})
        except ValueError:
            raise ValueError("AI_WARNING_THRESHOLDS must be comma-separated integers.") from None
        if any(not 1 <= v <= 100 for v in values):
            raise ValueError("AI_WARNING_THRESHOLDS values must be between 1 and 100.")
        return values

    @property
    def cookie_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.environment == "production"

    @property
    def session_cookie_name(self) -> str:
        # The __Host- prefix makes browsers enforce Secure, Path=/ and no Domain.
        return "__Host-cielith_session" if self.cookie_secure else "cielith_session"

    @property
    def allowed_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def database_url(self) -> str:
        return str(
            PostgresDsn.build(
                scheme="postgresql+psycopg",
                username=self.postgres_user,
                password=self.postgres_password,
                host=self.postgres_host,
                port=self.postgres_port,
                path=self.postgres_db,
            )
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
