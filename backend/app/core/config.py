"""Application configuration and secure environment loading for AURA AI."""

from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote

from dotenv import dotenv_values
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Directories: backend/app/core/config.py -> parents[2] is backend/, parents[3] is workspace root.
BACKEND_DIR = Path(__file__).resolve().parents[2]
WORKSPACE_DIR = Path(__file__).resolve().parents[3]

_PLACEHOLDER_KEYS = {
    "",
    "your_groq_api_key_here",
    "your_sarvam_api_key_here",
    "your_jina_api_key_here",
    "your_tavily_api_key_here",
    "your_pollinations_api_key_here",
    "your_google_client_id_here",
    "your_google_client_secret_here",
    "your_google_redirect_uri_here",
    "your_database_url_here",
    "changeme",
    "sk-placeholder",
}


def _strip_wrapping_quotes(raw: str | None) -> str:
    cleaned = (raw or "").strip()
    if len(cleaned) >= 2 and (
        (cleaned.startswith('"') and cleaned.endswith('"'))
        or (cleaned.startswith("'") and cleaned.endswith("'"))
    ):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def parse_postgres_dsn(raw_url: str, *, default_ssl_mode: str = "require") -> dict[str, Any]:
    """Parse PostgreSQL / Supabase DSN cleanly, preserving literal '@' or ':' in passwords."""
    cleaned = (raw_url or "").strip()
    if "://" not in cleaned:
        raise ValueError("Invalid DATABASE_URL: missing scheme (expected postgresql://...).")

    scheme_part, rest = cleaned.split("://", 1)
    scheme_base = scheme_part.split("+", 1)[0].lower()
    if scheme_base not in ("postgres", "postgresql"):
        raise ValueError("Invalid DATABASE_URL scheme: expected postgresql:// or postgres://.")

    if "?" in rest:
        before_query, query_str = rest.split("?", 1)
    else:
        before_query, query_str = rest, ""

    if "/" in before_query:
        authority, db_part = before_query.split("/", 1)
    else:
        authority, db_part = before_query, "postgres"

    if "@" not in authority:
        raise ValueError("Invalid DATABASE_URL: missing user credentials and host authority.")

    # Use rsplit('@', 1) so unescaped '@' inside a database password parses safely.
    user_info, host_port = authority.rsplit("@", 1)
    if ":" in user_info:
        raw_user, raw_password = user_info.split(":", 1)
    else:
        raw_user, raw_password = user_info, ""

    user = unquote(raw_user)
    password = unquote(raw_password)
    database = unquote(db_part.strip()) or "postgres"

    # Handle IPv6 literal [::1]:5432 or host:port
    if host_port.startswith("["):
        if "]" not in host_port:
            raise ValueError("Invalid DATABASE_URL host syntax.")
        host_inner, remainder = host_port[1:].split("]", 1)
        host = host_inner
        port = int(remainder.lstrip(":")) if remainder.startswith(":") and remainder[1:] else 5432
    elif ":" in host_port:
        host, raw_port = host_port.rsplit(":", 1)
        port = int(raw_port) if raw_port else 5432
    else:
        host, port = host_port, 5432

    query = parse_qs(query_str)
    sslmode_vals = query.get("sslmode") or query.get("ssl")
    sslmode = (sslmode_vals[0] if sslmode_vals else default_ssl_mode).strip().lower()
    is_local_host = host.lower() in ("localhost", "127.0.0.1", "::1")
    ssl_required = sslmode not in ("disable", "false", "0", "allow")
    if is_local_host and not sslmode_vals:
        ssl_required = False

    safe_user = quote(user, safe="")
    safe_pw = quote(password, safe="")
    host_fmt = f"[{host}]" if ":" in host and not host.startswith("[") else host
    normalized_dsn = f"postgresql://{safe_user}:{safe_pw}@{host_fmt}:{port}/{quote(database, safe='')}"

    provider = "supabase" if ".supabase." in host.lower() else "postgresql"
    return {
        "dsn": normalized_dsn,
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "database": database,
        "sslmode": sslmode,
        "ssl_required": ssl_required,
        "provider": provider,
    }


def _normalize_api_key(raw: str | None) -> str:
    """Strip whitespace, quotes, and accidental 'Bearer ' prefix from API keys."""
    cleaned = (raw or "").strip()
    if len(cleaned) >= 2 and (
        (cleaned.startswith('"') and cleaned.endswith('"'))
        or (cleaned.startswith("'") and cleaned.endswith("'"))
    ):
        cleaned = cleaned[1:-1].strip()
    if cleaned.lower().startswith("bearer "):
        cleaned = cleaned[7:].strip()
    if cleaned.lower() in _PLACEHOLDER_KEYS:
        return ""
    return cleaned


def _read_key_from_candidates(env_name: str, *, normalize_bearer: bool = True) -> str:
    """Resolve an API key from environment or standard .env files without logging secrets."""
    normalizer = _normalize_api_key if normalize_bearer else (lambda v: (v or "").strip())
    env_val = normalizer(os.environ.get(env_name, ""))
    if env_val:
        return env_val

    candidates = [
        BACKEND_DIR / ".env",
        WORKSPACE_DIR / ".env",
        WORKSPACE_DIR.parent / ".env",
        WORKSPACE_DIR.parent / ".env.txt",
    ]
    for path in candidates:
        try:
            if not path.is_file():
                continue
            values = dotenv_values(path)
        except OSError:
            continue
        candidate = normalizer(values.get(env_name))
        if candidate:
            return candidate
    return ""


def _resolve_workspace_path(raw_path: str) -> Path:
    """Resolve relative paths against the workspace root for consistent working directory behavior."""
    p = Path(raw_path)
    if p.is_absolute():
        return p
    return (WORKSPACE_DIR / p).resolve()


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and .env files."""

    model_config = SettingsConfigDict(
        # Ordered lowest -> highest file priority so backend/.env always takes precedence.
        env_file=(
            str(WORKSPACE_DIR.parent / ".env"),
            str(WORKSPACE_DIR / ".env"),
            str(BACKEND_DIR / ".env"),
        ),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="AURA AI", alias="APP_NAME")
    app_env: str = Field(default="development", alias="APP_ENV")
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    sarvam_api_key: str = Field(default="", alias="SARVAM_API_KEY")
    pollinations_api_key: str = Field(default="", alias="POLLINATIONS_API_KEY")
    jina_api_key: str = Field(default="", alias="JINA_API_KEY")
    tavily_api_key: str = Field(default="", alias="TAVILY_API_KEY")
    cors_origins_raw: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        alias="CORS_ORIGINS",
    )
    default_groq_model: str = Field(
        default="openai/gpt-oss-120b",
        validation_alias=AliasChoices("GROQ_MODEL", "DEFAULT_GROQ_MODEL"),
    )
    router_groq_model: str = Field(
        default="openai/gpt-oss-20b",
        alias="ROUTER_GROQ_MODEL",
    )
    default_sarvam_model: str = Field(
        default="sarvam-105b",
        validation_alias=AliasChoices("SARVAM_MODEL", "DEFAULT_SARVAM_MODEL"),
    )
    default_pollinations_model: str = Field(
        default="black-forest-labs/flux.1-schnell",
        validation_alias=AliasChoices("POLLINATIONS_IMAGE_MODEL", "DEFAULT_POLLINATIONS_MODEL"),
    )
    pollinations_edit_model: str = Field(
        default="black-forest-labs/flux.2-klein-4b",
        alias="POLLINATIONS_EDIT_MODEL",
    )
    pollinations_vision_model: str = Field(
        default="openai/gpt-5.4-nano",
        alias="POLLINATIONS_VISION_MODEL",
    )
    pollinations_timeout_seconds: float = Field(default=60.0, alias="POLLINATIONS_TIMEOUT_SECONDS")
    generated_images_dir_raw: str = Field(
        default="backend/data/generated_images",
        alias="GENERATED_IMAGES_DIR",
    )
    sarvam_timeout_seconds: float = Field(default=35.0, alias="SARVAM_TIMEOUT_SECONDS")
    sarvam_stt_model: str = Field(default="saaras:v4", alias="SARVAM_STT_MODEL")
    sarvam_tts_model: str = Field(default="bulbul:v4-flash", alias="SARVAM_TTS_MODEL")
    sarvam_v3_tts_model: str = Field(default="bulbul:v3", alias="SARVAM_V3_TTS_MODEL")
    sarvam_default_speaker: str = Field(default="simran_en_conversation", alias="SARVAM_TTS_SPEAKER")
    database_path_raw: str = Field(
        default="backend/data/aura.db",
        alias="DATABASE_PATH",
    )
    database_url: str = Field(
        default="",
        validation_alias=AliasChoices("DATABASE_URL", "SUPABASE_DATABASE_URL", "POSTGRES_URL"),
    )
    db_pool_min_size: int = Field(default=2, alias="DB_POOL_MIN_SIZE")
    db_pool_max_size: int = Field(default=10, alias="DB_POOL_MAX_SIZE")
    db_connect_timeout: float = Field(default=10.0, alias="DB_CONNECT_TIMEOUT")
    db_ssl_mode: str = Field(default="require", alias="DB_SSL_MODE")
    upload_dir_raw: str = Field(
        default="backend/data/uploads",
        alias="UPLOAD_DIR",
    )
    max_upload_size_mb: int = Field(default=10, alias="MAX_UPLOAD_SIZE_MB")
    supabase_url: str = Field(default="", alias="SUPABASE_URL")
    supabase_service_role_key: str = Field(default="", alias="SUPABASE_SERVICE_ROLE_KEY")
    supabase_storage_bucket: str = Field(default="aura-assets", alias="SUPABASE_STORAGE_BUCKET")
    groq_tpm_limit: int = Field(default=8000, alias="GROQ_TPM_LIMIT")
    safe_request_token_budget: int = Field(default=6000, alias="SAFE_REQUEST_TOKEN_BUDGET")
    default_max_completion_tokens: int = Field(default=1200, alias="MAX_COMPLETION_TOKENS")
    tavily_timeout_seconds: float = Field(default=12.0, alias="TAVILY_TIMEOUT_SECONDS")
    jina_timeout_seconds: float = Field(default=25.0, alias="JINA_TIMEOUT_SECONDS")
    web_fetch_timeout_seconds: float = Field(default=20.0, alias="WEB_FETCH_TIMEOUT_SECONDS")
    max_search_results: int = Field(default=5, alias="MAX_SEARCH_RESULTS")
    research_rate_limit_rpm: int = Field(default=20, alias="RESEARCH_RATE_LIMIT_RPM")

    # Stage 11: Authentication, Founder Admin & Integration Credentials
    auth_secret_key: str = Field(default="", alias="AUTH_SECRET_KEY")
    founder_name: str = Field(default="S Purushotham", alias="FOUNDER_NAME")
    founder_email: str = Field(default="purush361@gmail.com", alias="FOUNDER_ADMIN_EMAIL")
    founder_phone: str = Field(default="+919741025568", alias="FOUNDER_ADMIN_PHONE")
    founder_admin_password: str = Field(default="", alias="FOUNDER_ADMIN_PASSWORD")
    admin_bootstrap_token: str = Field(default="", alias="ADMIN_BOOTSTRAP_TOKEN")
    frontend_origin: str = Field(
        default="http://localhost:5173",
        validation_alias=AliasChoices("FRONTEND_ORIGIN", "FRONTEND_URL"),
    )
    cookie_samesite: str = Field(default="lax", alias="COOKIE_SAMESITE")
    cookie_secure_raw: str = Field(default="", alias="COOKIE_SECURE")
    session_ttl_hours: int = Field(default=168, alias="SESSION_TTL_HOURS")
    access_session_ttl_minutes: int = Field(default=60, alias="ACCESS_SESSION_TTL_MINUTES")
    refresh_session_ttl_days: int = Field(default=30, alias="REFRESH_SESSION_TTL_DAYS")
    admin_session_ttl_hours: int = Field(default=12, alias="ADMIN_SESSION_TTL_HOURS")
    require_email_verification: bool = Field(default=True, alias="REQUIRE_EMAIL_VERIFICATION")

    # Persistent Brute-Force & IP Rate Limiting Configuration
    login_max_attempts: int = Field(default=4, alias="LOGIN_MAX_ATTEMPTS")
    login_window_seconds: int = Field(default=60, alias="LOGIN_WINDOW_SECONDS")
    login_lockout_seconds: int = Field(default=60, alias="LOGIN_LOCKOUT_SECONDS")
    ip_login_max_attempts: int = Field(default=8, alias="IP_LOGIN_MAX_ATTEMPTS")
    trust_proxy_headers: bool = Field(default=False, alias="TRUST_PROXY_HEADERS")
    trusted_proxies_raw: str = Field(default="", alias="TRUSTED_PROXIES")
    redis_url: str = Field(default="", alias="REDIS_URL")

    google_client_id: str = Field(default="", alias="GOOGLE_CLIENT_ID")
    google_client_secret: str = Field(default="", alias="GOOGLE_CLIENT_SECRET")
    google_redirect_uri: str = Field(
        default="http://localhost:5173/auth/callback",
        alias="GOOGLE_REDIRECT_URI",
    )

    smtp_host: str = Field(default="", alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_user: str = Field(default="", alias="SMTP_USER")
    smtp_password: str = Field(default="", alias="SMTP_PASSWORD")
    smtp_from_email: str = Field(default="", alias="SMTP_FROM_EMAIL")
    smtp_use_tls: bool = Field(default=True, alias="SMTP_USE_TLS")
    resend_api_key: str = Field(default="", alias="RESEND_API_KEY")
    email_from: str = Field(default="AURA AI <noreply@aura-ai.local>", alias="EMAIL_FROM")

    twilio_account_sid: str = Field(default="", alias="TWILIO_ACCOUNT_SID")
    twilio_auth_token: str = Field(default="", alias="TWILIO_AUTH_TOKEN")
    twilio_phone_number: str = Field(default="", alias="TWILIO_PHONE_NUMBER")

    def model_post_init(self, __context: object) -> None:
        cleaned_groq = _normalize_api_key(self.groq_api_key)
        if not cleaned_groq:
            cleaned_groq = _read_key_from_candidates("GROQ_API_KEY")
        self.groq_api_key = cleaned_groq

        cleaned_sarvam = _normalize_api_key(self.sarvam_api_key)
        if not cleaned_sarvam:
            cleaned_sarvam = _read_key_from_candidates("SARVAM_API_KEY")
        self.sarvam_api_key = cleaned_sarvam

        cleaned_pollinations = _normalize_api_key(self.pollinations_api_key)
        if not cleaned_pollinations:
            cleaned_pollinations = _read_key_from_candidates("POLLINATIONS_API_KEY")
        self.pollinations_api_key = cleaned_pollinations

        cleaned_jina = _normalize_api_key(self.jina_api_key)
        if not cleaned_jina:
            cleaned_jina = _read_key_from_candidates("JINA_API_KEY")
        self.jina_api_key = cleaned_jina

        cleaned_tavily = _normalize_api_key(self.tavily_api_key)
        if not cleaned_tavily:
            cleaned_tavily = _read_key_from_candidates("TAVILY_API_KEY")
        self.tavily_api_key = cleaned_tavily

        for attr, env_name in (
            ("auth_secret_key", "AUTH_SECRET_KEY"),
            ("founder_admin_password", "FOUNDER_ADMIN_PASSWORD"),
            ("admin_bootstrap_token", "ADMIN_BOOTSTRAP_TOKEN"),
            ("google_client_id", "GOOGLE_CLIENT_ID"),
            ("google_client_secret", "GOOGLE_CLIENT_SECRET"),
            ("smtp_host", "SMTP_HOST"),
            ("smtp_user", "SMTP_USER"),
            ("smtp_password", "SMTP_PASSWORD"),
            ("resend_api_key", "RESEND_API_KEY"),
            ("twilio_account_sid", "TWILIO_ACCOUNT_SID"),
            ("twilio_auth_token", "TWILIO_AUTH_TOKEN"),
            ("twilio_phone_number", "TWILIO_PHONE_NUMBER"),
            ("supabase_url", "SUPABASE_URL"),
            ("supabase_service_role_key", "SUPABASE_SERVICE_ROLE_KEY"),
            ("supabase_storage_bucket", "SUPABASE_STORAGE_BUCKET"),
        ):
            cur = _strip_wrapping_quotes(getattr(self, attr, ""))
            if cur.lower() in _PLACEHOLDER_KEYS:
                cur = ""
            if not cur:
                cur = _strip_wrapping_quotes(
                    _read_key_from_candidates(env_name, normalize_bearer=False)
                )
                if cur.lower() in _PLACEHOLDER_KEYS:
                    cur = ""
            setattr(self, attr, cur)

        # Normalize FRONTEND_ORIGIN / FRONTEND_URL and GOOGLE_REDIRECT_URI cleanly for Render/Vercel production.
        cleaned_front = _strip_wrapping_quotes(self.frontend_origin).rstrip("/")
        if cleaned_front.lower() in _PLACEHOLDER_KEYS:
            cleaned_front = ""
        if not cleaned_front:
            for fe_env in ("FRONTEND_ORIGIN", "FRONTEND_URL"):
                cleaned_front = _strip_wrapping_quotes(
                    _read_key_from_candidates(fe_env, normalize_bearer=False)
                ).rstrip("/")
                if cleaned_front.lower() in _PLACEHOLDER_KEYS:
                    cleaned_front = ""
                if cleaned_front:
                    break
        self.frontend_origin = cleaned_front or "http://localhost:5173"

        explicit_redirect = (
            "google_redirect_uri" in self.model_fields_set
            or bool(os.environ.get("GOOGLE_REDIRECT_URI", "").strip())
        )
        cleaned_redirect = _strip_wrapping_quotes(self.google_redirect_uri).rstrip("/")
        if cleaned_redirect.lower() in _PLACEHOLDER_KEYS:
            cleaned_redirect = ""
            explicit_redirect = False
        if not cleaned_redirect:
            cleaned_redirect = _strip_wrapping_quotes(
                _read_key_from_candidates("GOOGLE_REDIRECT_URI", normalize_bearer=False)
            ).rstrip("/")
            if cleaned_redirect.lower() in _PLACEHOLDER_KEYS:
                cleaned_redirect = ""
            elif cleaned_redirect:
                explicit_redirect = True

        front_lower = self.frontend_origin.lower()
        front_is_remote = front_lower.startswith(("https://", "http://")) and not any(
            h in front_lower for h in ("//localhost", "//127.0.0.1")
        )
        if not cleaned_redirect and front_is_remote:
            cleaned_redirect = f"{self.frontend_origin}/auth/callback"
        elif (
            self.app_env.lower() == "production"
            and front_is_remote
            and not explicit_redirect
            and cleaned_redirect == "http://localhost:5173/auth/callback"
        ):
            cleaned_redirect = f"{self.frontend_origin}/auth/callback"
        self.google_redirect_uri = cleaned_redirect

        # Preserve isolated SQLite test fixtures when Settings(DATABASE_PATH=...) is passed without DATABASE_URL.
        explicit_sqlite_override = (
            "database_path_raw" in self.model_fields_set
            and "database_url" not in self.model_fields_set
        )
        if explicit_sqlite_override:
            self.database_url = ""
        else:
            cleaned_db_url = self.database_url.strip()
            if cleaned_db_url in _PLACEHOLDER_KEYS:
                for db_env_name in ("DATABASE_URL", "SUPABASE_DATABASE_URL", "POSTGRES_URL"):
                    cleaned_db_url = _read_key_from_candidates(db_env_name, normalize_bearer=False)
                    if cleaned_db_url:
                        break
            self.database_url = cleaned_db_url

        if not self.auth_secret_key:
            secret_file = self.database_path.parent / ".auth_secret"
            try:
                secret_file.parent.mkdir(parents=True, exist_ok=True)
                if secret_file.is_file():
                    self.auth_secret_key = secret_file.read_text(encoding="utf-8").strip()
                if not self.auth_secret_key:
                    self.auth_secret_key = secrets.token_urlsafe(48)
                    secret_file.write_text(self.auth_secret_key, encoding="utf-8")
            except OSError:
                self.auth_secret_key = secrets.token_urlsafe(48)

    @property
    def missing_google_oauth_vars(self) -> list[str]:
        missing: list[str] = []
        if not self.google_client_id:
            missing.append("GOOGLE_CLIENT_ID")
        if not self.google_client_secret:
            missing.append("GOOGLE_CLIENT_SECRET")
        redirect_ok = bool(
            self.google_redirect_uri
            and self.google_redirect_uri.lower().startswith(("https://", "http://"))
        )
        if not redirect_ok:
            missing.append("GOOGLE_REDIRECT_URI")
        return missing

    @property
    def is_google_oauth_configured(self) -> bool:
        return len(self.missing_google_oauth_vars) == 0

    @property
    def is_email_configured(self) -> bool:
        has_smtp = bool(self.smtp_host and self.smtp_user and self.smtp_password)
        has_resend = bool(self.resend_api_key)
        return has_smtp or has_resend

    @property
    def is_sms_configured(self) -> bool:
        return bool(
            self.twilio_account_sid
            and self.twilio_auth_token
            and self.twilio_phone_number
        )

    @property
    def is_groq_configured(self) -> bool:
        return bool(self.groq_api_key and self.groq_api_key not in _PLACEHOLDER_KEYS)

    @property
    def is_sarvam_configured(self) -> bool:
        return bool(self.sarvam_api_key and self.sarvam_api_key not in _PLACEHOLDER_KEYS)

    @property
    def is_pollinations_configured(self) -> bool:
        return bool(self.pollinations_api_key and self.pollinations_api_key not in _PLACEHOLDER_KEYS)

    @property
    def generated_images_dir(self) -> Path:
        return _resolve_workspace_path(self.generated_images_dir_raw)

    @property
    def is_jina_configured(self) -> bool:
        return bool(self.jina_api_key and self.jina_api_key not in _PLACEHOLDER_KEYS)

    @property
    def is_tavily_configured(self) -> bool:
        return bool(self.tavily_api_key and self.tavily_api_key not in _PLACEHOLDER_KEYS)

    @property
    def cors_origins(self) -> list[str]:
        origins = [o.strip().rstrip("/") for o in self.cors_origins_raw.split(",") if o.strip() and o.strip() != "*"]
        front = (self.frontend_origin or "").strip().rstrip("/")
        if front and front != "*" and front not in origins:
            origins.append(front)
        # Ensure known deployed Vercel production origins remain allowed alongside FRONTEND_ORIGIN
        # without ever using a wildcard origin alongside allow_credentials=True.
        if self.app_env.lower() == "production" or any(".vercel.app" in o.lower() for o in origins):
            for vercel_origin in (
                "https://aura-ai-assistant-ten.vercel.app",
                "https://aura-ai-assistant-fgzjnsiti-atom-b7ee.vercel.app",
            ):
                if vercel_origin not in origins:
                    origins.append(vercel_origin)
        return origins

    @property
    def resolved_cookie_samesite(self) -> str:
        val = (self.cookie_samesite or "lax").strip().lower()
        return val if val in {"lax", "none", "strict"} else "lax"

    @property
    def cookie_secure(self) -> bool:
        raw = (self.cookie_secure_raw or "").strip().lower()
        if raw in {"1", "true", "yes", "on"}:
            return True
        if raw in {"0", "false", "no", "off"}:
            return False
        return self.app_env.lower() == "production" or self.resolved_cookie_samesite == "none"

    @property
    def trusted_proxies(self) -> list[str]:
        return [p.strip() for p in self.trusted_proxies_raw.split(",") if p.strip()]

    @property
    def is_postgres_configured(self) -> bool:
        raw = (self.database_url or "").strip().lower()
        return raw.startswith("postgres://") or raw.startswith("postgresql://") or raw.startswith("postgresql+")

    @property
    def database_backend(self) -> str:
        return "postgresql" if self.is_postgres_configured else "sqlite"

    @property
    def database_provider(self) -> str:
        if not self.is_postgres_configured:
            return "sqlite"
        try:
            return parse_postgres_dsn(self.database_url, default_ssl_mode=self.db_ssl_mode)["provider"]
        except ValueError:
            return "postgresql"

    @property
    def database_path(self) -> Path:
        return _resolve_workspace_path(self.database_path_raw)

    @property
    def upload_dir(self) -> Path:
        return _resolve_workspace_path(self.upload_dir_raw)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def is_supabase_storage_configured(self) -> bool:
        url = (self.supabase_url or "").strip().lower()
        key = (self.supabase_service_role_key or "").strip()
        return url.startswith("https://") and bool(key) and key.lower() not in _PLACEHOLDER_KEYS


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
