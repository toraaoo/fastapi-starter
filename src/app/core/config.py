import re
from enum import Enum
from functools import lru_cache
from typing import Annotated, List
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BeforeValidator, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def parse_comma_separated(v):
    """Parse comma-separated string into list."""
    if isinstance(v, str):
        if v == "*":
            return ["*"]
        return [item.strip() for item in v.split(",") if item.strip()]
    return v


CommaSeparatedList = Annotated[List[str], BeforeValidator(parse_comma_separated)]


class Environment(Enum):
    DEVELOPMENT = "development"
    PRODUCTION = "production"
    TESTING = "testing"


class DatabaseSettings(BaseSettings):
    url: str = Field(..., description="Database connection URL")
    pool_size: int = Field(default=10, description="Database connection pool size")
    max_overflow: int = Field(
        default=20, description="Maximum overflow size for the database connection pool"
    )
    pool_timeout: int = Field(
        default=30,
        description="Timeout for acquiring a database connection from the pool in seconds",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="DATABASE_",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )


class CORSSettings(BaseSettings):
    allow_origins: CommaSeparatedList = Field(
        default=["http://localhost:3000"],
        description="List of allowed origins for CORS",
    )
    allow_credentials: bool = Field(
        default=True, description="Allow credentials in CORS requests"
    )
    allow_methods: CommaSeparatedList = Field(
        default=["*"], description="Allowed HTTP methods for CORS"
    )
    allow_headers: CommaSeparatedList = Field(
        default=["*"], description="Allowed headers for CORS"
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="CORS_",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )


class AppSettings(BaseSettings):
    name: str = Field(
        default="FastAPI Starter", description="The name of the application"
    )
    version: str = Field(default="1.0.0", description="The version of the application")
    description: str = Field(
        default="Project-agnostic FastAPI starter",
        description="The description of the application",
    )
    default_api_version: str = Field(
        default="latest", description="The default API version for the application"
    )
    slug: str = Field(
        default="app",
        description=(
            "Short identifier used for the vendor media type (vnd.<slug>), "
            "forwarded audit headers (x-<slug>-*) and the Postgres audit "
            "settings (<slug>.audit_ctx, <slug>.audit_off)"
        ),
    )
    timezone: str = Field(
        default="UTC",
        description="IANA timezone that defines the business day (e.g. Asia/Manila)",
    )

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, v: str) -> str:
        # Interpolated into SQL and HTTP header names, so keep it an identifier.
        if not re.fullmatch(r"[a-z][a-z0-9_]*", v):
            raise ValueError(
                "must start with a lowercase letter and contain only a-z, 0-9 and _"
            )
        return v

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {v}") from exc
        return v

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="APP_",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )


class WebPushSettings(BaseSettings):
    """Web Push (VAPID) keys for browser notifications (#13).

    Generate once per environment (``python -m cli push generate-keys``) and
    keep the private key secret. Push is off while either key is empty.
    """

    vapid_public_key: str = Field(default="")
    vapid_private_key: str = Field(default="")
    contact: str = Field(
        default="",
        description="Contact the push services can reach about abuse (mailto: or https:)",
    )

    @property
    def enabled(self) -> bool:
        return bool(self.vapid_public_key and self.vapid_private_key)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="WEB_PUSH_",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )


class AuditSettings(BaseSettings):
    """Map a request's ``Origin`` host to an audit source (core/audit/request.py).

    Each entry is a regex matched against the full lowercase hostname. Hosts
    matching neither list are recorded as ``api``.
    """

    portal_origin_patterns: CommaSeparatedList = Field(
        default=[],
        description="Host regexes whose requests are audited as source 'portal'",
    )
    app_origin_patterns: CommaSeparatedList = Field(
        default=[],
        description="Host regexes whose requests are audited as source 'app'",
    )

    @field_validator("portal_origin_patterns", "app_origin_patterns")
    @classmethod
    def _validate_patterns(cls, v: List[str]) -> List[str]:
        for pattern in v:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"invalid regex {pattern!r}: {exc}") from exc
        return v

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="AUDIT_",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )


class RateLimitSettings(BaseSettings):
    enabled: bool = Field(default=True, description="Enable or disable rate limiting")
    # Applied per route per client IP. The portal calls the API from its own
    # server, so every portal user shares one IP's budget; 100/minute was low
    # enough for normal multi-user traffic plus paged CSV exports to hit 429.
    requests_limit: CommaSeparatedList = Field(
        default=["1000/minute"],
        description="List of rate limit strings (e.g., '60/minute')",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="RATE_LIMIT_",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )


class MailSettings(BaseSettings):
    """Outgoing email (core/mail).

    Mail goes over SMTP when ``smtp_host`` is set; otherwise it is only
    logged (development). ``smtp_ssl`` uses implicit TLS (usually port 465)
    and takes precedence over ``smtp_starttls`` (usually port 587).
    """

    smtp_host: str = Field(
        default="", description="SMTP server host; empty logs mail instead"
    )
    smtp_port: int = Field(default=587, gt=0, lt=65536, description="SMTP port")
    smtp_username: str = Field(
        default="", description="SMTP login user; empty skips login"
    )
    smtp_password: SecretStr = Field(
        default=SecretStr(""), description="SMTP login password"
    )
    smtp_starttls: bool = Field(
        default=True, description="Upgrade the connection with STARTTLS"
    )
    smtp_ssl: bool = Field(
        default=False, description="Connect with implicit TLS (SMTPS)"
    )
    sender: str = Field(
        default="no-reply@localhost",
        description="From address, e.g. 'App <no-reply@example.com>'",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="MAIL_",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )


class Settings(BaseSettings):
    database: DatabaseSettings = DatabaseSettings()  # type: ignore
    app: AppSettings = AppSettings()  # type: ignore
    cors: CORSSettings = CORSSettings()  # type: ignore
    rate_limit: RateLimitSettings = RateLimitSettings()  # type: ignore
    web_push: WebPushSettings = WebPushSettings()  # type: ignore
    audit: AuditSettings = AuditSettings()  # type: ignore
    # NoDecode + _ignore_env_mail: Unix shells export MAIL (the mail spool
    # path), which would otherwise be parsed as JSON for this field.
    mail: Annotated[MailSettings, NoDecode] = MailSettings()  # type: ignore

    environment: Environment = Field(
        default=Environment.DEVELOPMENT, description="The application environment"
    )
    debug: bool = Field(default=False, description="Enable or disable debug mode")

    enable_api_docs: bool = Field(
        default=True, description="Enable or disable API documentation endpoints"
    )
    redoc_url: str = Field(
        default="/redoc", description="URL path for ReDoc documentation"
    )
    docs_url: str = Field(
        default="/docs", description="URL path for Swagger UI documentation"
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("mail", mode="before")
    @classmethod
    def _ignore_env_mail(cls, v):
        # Configure mail with MAIL_* variables; a raw MAIL string is the
        # shell's spool path, not settings.
        return MailSettings() if isinstance(v, str) else v

    @property
    def is_production(self) -> bool:
        return self.environment == Environment.PRODUCTION

    @property
    def is_development(self) -> bool:
        return self.environment == Environment.DEVELOPMENT


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
