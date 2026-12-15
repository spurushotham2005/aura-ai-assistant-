"""Async database lifecycle (SQLite & Supabase PostgreSQL pool), schema/RLS migrations, and seeding."""

from __future__ import annotations

import json
import re
import sqlite3
import ssl
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiosqlite
import bcrypt

from app.core.config import parse_postgres_dsn
from app.core.exceptions import sanitize_error_message

if TYPE_CHECKING:
    from app.core.config import Settings

FOUNDER_USER_ID = "00000000-0000-4000-8000-000000000001"
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
POSTGRES_MIGRATION_FILE = MIGRATIONS_DIR / "001_supabase_postgres_schema_and_rls.sql"

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS roles (
    name TEXT PRIMARY KEY CHECK(name IN ('USER', 'ADMIN', 'SUPER_ADMIN')),
    description TEXT NOT NULL,
    permissions_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    email TEXT UNIQUE,
    phone_number TEXT UNIQUE,
    password_hash TEXT,
    role TEXT NOT NULL DEFAULT 'USER' CHECK(role IN ('USER', 'ADMIN', 'SUPER_ADMIN')),
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'suspended', 'deleted')),
    email_verified INTEGER NOT NULL DEFAULT 0,
    phone_verified INTEGER NOT NULL DEFAULT 0,
    avatar_url TEXT NOT NULL DEFAULT '',
    is_founder INTEGER NOT NULL DEFAULT 0,
    failed_login_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    last_login_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_phone ON users(phone_number);
CREATE INDEX IF NOT EXISTS idx_users_role_status ON users(role, status);

CREATE TABLE IF NOT EXISTS auth_identities (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL CHECK(provider IN ('email', 'phone', 'google')),
    provider_subject TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(provider, provider_subject)
);

CREATE INDEX IF NOT EXISTS idx_auth_identities_user ON auth_identities(user_id);

CREATE TABLE IF NOT EXISTS verification_codes (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    target TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('email', 'phone')),
    purpose TEXT NOT NULL CHECK(purpose IN ('email_verify', 'password_reset', 'phone_register', 'phone_login', 'founder_setup')),
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_verification_codes_lookup
    ON verification_codes(target, channel, purpose, created_at);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    refresh_token_hash TEXT,
    prev_refresh_token_hash TEXT,
    csrf_token_hash TEXT NOT NULL,
    is_admin_session INTEGER NOT NULL DEFAULT 0,
    ip_address TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL,
    refresh_expires_at TEXT,
    rotated_at TEXT,
    revoked_at TEXT,
    last_seen_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id, revoked_at);
CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token_hash);

CREATE TABLE IF NOT EXISTS login_history (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    identifier TEXT NOT NULL,
    auth_method TEXT NOT NULL,
    success INTEGER NOT NULL,
    failure_reason TEXT NOT NULL DEFAULT '',
    ip_address TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_login_history_user_time ON login_history(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_login_history_created ON login_history(created_at);

CREATE TABLE IF NOT EXISTS admin_audit_logs (
    id TEXT PRIMARY KEY,
    actor_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    actor_email TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_admin_audit_created ON admin_audit_logs(created_at);

CREATE TABLE IF NOT EXISTS ai_usage_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    agent_id TEXT NOT NULL DEFAULT 'conversational',
    provider TEXT NOT NULL DEFAULT 'groq',
    model TEXT NOT NULL DEFAULT '',
    feature TEXT NOT NULL DEFAULT 'chat',
    success INTEGER NOT NULL DEFAULT 1,
    error_code TEXT NOT NULL DEFAULT '',
    latency_ms INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ai_usage_created ON ai_usage_logs(created_at, provider, agent_id);
CREATE INDEX IF NOT EXISTS idx_ai_usage_user ON ai_usage_logs(user_id, created_at);

CREATE TABLE IF NOT EXISTS system_events (
    id TEXT PRIMARY KEY,
    level TEXT NOT NULL DEFAULT 'INFO' CHECK(level IN ('INFO', 'WARN', 'ERROR', 'SECURITY')),
    category TEXT NOT NULL DEFAULT 'system',
    message TEXT NOT NULL,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    status_code INTEGER NOT NULL DEFAULT 200,
    path TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_system_events_created ON system_events(created_at, level);

CREATE TABLE IF NOT EXISTS auth_rate_limits (
    bucket_key TEXT PRIMARY KEY,
    window_started_at REAL NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    in_flight_count INTEGER NOT NULL DEFAULT 0,
    blocked_until REAL,
    violation_count INTEGER NOT NULL DEFAULT 0,
    challenge_required INTEGER NOT NULL DEFAULT 0,
    last_attempt_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_ip_targets (
    ip_address TEXT NOT NULL,
    identifier_hash TEXT NOT NULL,
    first_seen_at REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    PRIMARY KEY (ip_address, identifier_hash)
);

CREATE INDEX IF NOT EXISTS idx_auth_ip_targets_recent
    ON auth_ip_targets(ip_address, last_seen_at);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    default_agent TEXT NOT NULL DEFAULT 'auto',
    model TEXT NOT NULL,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    summarized_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    agent_id TEXT,
    model TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation_created
    ON messages(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    storage_path TEXT NOT NULL,
    storage_provider TEXT NOT NULL DEFAULT 'local',
    extracted_text TEXT NOT NULL,
    char_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_conversation
    ON documents(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS document_chunks (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    page_label TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    token_estimate INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_document_chunks_doc_idx
    ON document_chunks(document_id, chunk_index);

CREATE TABLE IF NOT EXISTS productivity_items (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'task' CHECK(kind IN ('task', 'note', 'reminder')),
    title TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'in_progress', 'done')),
    priority TEXT NOT NULL DEFAULT 'medium' CHECK(priority IN ('low', 'medium', 'high')),
    due_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_productivity_status_created
    ON productivity_items(status, created_at);

CREATE TABLE IF NOT EXISTS agent_runs (
    id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL,
    routing_mode TEXT NOT NULL,
    routing_reason TEXT NOT NULL DEFAULT '',
    latency_ms INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    category TEXT NOT NULL CHECK(category IN ('Preferences', 'Projects', 'Goals', 'General Context')),
    content TEXT NOT NULL,
    source_conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    importance INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_category_active
    ON memories(category, is_active, updated_at);

CREATE TABLE IF NOT EXISTS user_preferences (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    memory_enabled INTEGER NOT NULL DEFAULT 1,
    response_style TEXT NOT NULL DEFAULT 'balanced',
    preferred_language TEXT NOT NULL DEFAULT 'English',
    programming_languages TEXT NOT NULL DEFAULT 'Python, JavaScript, React',
    ongoing_projects TEXT NOT NULL DEFAULT '',
    explanation_level TEXT NOT NULL DEFAULT 'intermediate',
    custom_instructions TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_reports (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
    query TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'web_search',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    report_markdown TEXT NOT NULL DEFAULT '',
    sub_questions_json TEXT NOT NULL DEFAULT '[]',
    sources_json TEXT NOT NULL DEFAULT '[]',
    is_saved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_research_reports_saved_updated
    ON research_reports(is_saved, updated_at);

CREATE TABLE IF NOT EXISTS generated_images (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    prompt TEXT NOT NULL,
    model TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    width INTEGER NOT NULL DEFAULT 1024,
    height INTEGER NOT NULL DEFAULT 1024,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    storage_path TEXT NOT NULL,
    storage_provider TEXT NOT NULL DEFAULT 'local',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_generated_images_user_created
    ON generated_images(user_id, created_at);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS guest_sessions (
    id TEXT PRIMARY KEY,
    token_hash TEXT UNIQUE NOT NULL,
    requests_used INTEGER NOT NULL DEFAULT 0,
    request_limit INTEGER NOT NULL DEFAULT 5,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'exhausted', 'converted', 'revoked')),
    ip_hash TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    total_tokens INTEGER NOT NULL DEFAULT 0,
    last_provider TEXT,
    last_model TEXT,
    converted_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    converted_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_active_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_guest_sessions_status_created
    ON guest_sessions(status, created_at);
CREATE INDEX IF NOT EXISTS idx_guest_sessions_ip_created
    ON guest_sessions(ip_hash, created_at);

CREATE TABLE IF NOT EXISTS user_quota_overrides (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    daily_token_limit INTEGER,
    monthly_token_limit INTEGER,
    exempt INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quota_reservations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    feature TEXT NOT NULL DEFAULT 'chat',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_quota_reservations_user_created
    ON quota_reservations(user_id, created_at);
"""

_LIKE_RE = re.compile(r"\bLIKE\b", re.IGNORECASE)
_SCALAR_MAX_ZERO_RE = re.compile(r"\bMAX\s*\(\s*0\s*,", re.IGNORECASE)
_INSERT_IGNORE_RE = re.compile(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", re.IGNORECASE)
_READ_PREFIX_RE = re.compile(r"^\s*(?:SELECT|SHOW|EXPLAIN|VALUES)\b", re.IGNORECASE)
_RETURNING_RE = re.compile(r"\bRETURNING\b", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def translate_sqlite_sql_to_postgres(sql: str) -> str:
    """Translate '?' placeholders and safe SQLite idioms into PostgreSQL syntax outside literals."""
    out: list[str] = []
    buf: list[str] = []
    param_idx = 0
    in_quote = False
    i = 0
    n = len(sql)

    def flush_unquoted(segment: str) -> str:
        text = _INSERT_IGNORE_RE.sub("INSERT INTO", segment)
        text = _LIKE_RE.sub("ILIKE", text)
        text = _SCALAR_MAX_ZERO_RE.sub("GREATEST(0,", text)
        return text

    while i < n:
        ch = sql[i]
        if ch == "'":
            if not in_quote:
                if buf:
                    out.append(flush_unquoted("".join(buf)))
                    buf.clear()
                in_quote = True
                out.append("'")
            else:
                if i + 1 < n and sql[i + 1] == "'":
                    out.append("''")
                    i += 2
                    continue
                in_quote = False
                out.append("'")
        elif not in_quote and ch == "?":
            param_idx += 1
            buf.append(f"${param_idx}")
        else:
            if in_quote:
                out.append(ch)
            else:
                buf.append(ch)
        i += 1

    if buf:
        out.append(flush_unquoted("".join(buf)))
    return "".join(out)


def _is_read_sql(sql: str) -> bool:
    stripped = sql.lstrip()
    if _READ_PREFIX_RE.match(stripped):
        return True
    if stripped[:4].upper() == "WITH" and not re.search(
        r"\b(?:INSERT|UPDATE|DELETE)\b", stripped, re.IGNORECASE
    ):
        return True
    if _RETURNING_RE.search(stripped):
        return True
    return False


def _parse_asyncpg_rowcount(status: str) -> int:
    if not status:
        return 0
    parts = status.strip().split()
    if parts and parts[-1].isdigit():
        return int(parts[-1])
    return 0


class AsyncPgCursor:
    """Cursor-compatible wrapper around asyncpg fetch/execute results."""

    def __init__(self, rows: list[Any], rowcount: int = 0) -> None:
        self._rows = list(rows)
        self._idx = 0
        self.rowcount = rowcount

    async def fetchone(self) -> Any | None:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    async def fetchall(self) -> list[Any]:
        if self._idx == 0:
            self._idx = len(self._rows)
            return self._rows
        rest = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rest


class _AsyncPgExecuteOp:
    """Supports both `await conn.execute(...)` and `async with conn.execute(...) as cur:`."""

    def __init__(
        self,
        adapter: PostgresConnectionAdapter,
        sql: str,
        params: tuple[Any, ...] | list[Any],
    ) -> None:
        self._adapter = adapter
        self._sql = sql
        self._params = tuple(params) if params else ()
        self._cursor: AsyncPgCursor | None = None

    async def _run(self) -> AsyncPgCursor:
        if self._cursor is None:
            self._cursor = await self._adapter._execute_query(self._sql, self._params)
        return self._cursor

    def __await__(self):
        return self._run().__await__()

    async def __aenter__(self) -> AsyncPgCursor:
        return await self._run()

    async def __aexit__(self, *_exc: object) -> None:
        return None


class PostgresConnectionAdapter:
    """Pooled asyncpg connection adapter compatible with repository `.execute()` + `.commit()` calls."""

    def __init__(self, pool: Any, *, pinned_conn: Any | None = None) -> None:
        self._pool = pool
        self._pinned_conn = pinned_conn

    async def _execute_query(self, sql: str, params: tuple[Any, ...]) -> AsyncPgCursor:
        pg_sql = translate_sqlite_sql_to_postgres(sql)
        is_read = _is_read_sql(pg_sql)

        async def _run_on(pg_conn: Any) -> AsyncPgCursor:
            if is_read:
                rows = await pg_conn.fetch(pg_sql, *params)
                return AsyncPgCursor(rows=rows, rowcount=len(rows))
            status = await pg_conn.execute(pg_sql, *params)
            return AsyncPgCursor(rows=[], rowcount=_parse_asyncpg_rowcount(str(status or "")))

        if self._pinned_conn is not None:
            return await _run_on(self._pinned_conn)
        async with self._pool.acquire() as pg_conn:
            return await _run_on(pg_conn)

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _AsyncPgExecuteOp:
        return _AsyncPgExecuteOp(self, sql, params)

    async def executescript(self, script: str) -> None:
        if self._pinned_conn is not None:
            await self._pinned_conn.execute(script)
            return
        async with self._pool.acquire() as pg_conn:
            await pg_conn.execute(script)

    async def commit(self) -> None:
        # Standalone pooled queries auto-commit; pinned transaction commits on context exit.
        return None

    async def close(self) -> None:
        return None


class Database:
    """Manages async SQLite or pooled Supabase PostgreSQL lifecycle, schema/RLS, and seeding."""

    def __init__(
        self,
        db_path: Path,
        *,
        database_url: str = "",
        pool_min_size: int = 2,
        pool_max_size: int = 10,
        connect_timeout: float = 10.0,
        ssl_mode: str = "require",
    ) -> None:
        self.db_path = db_path
        self._database_url = (database_url or "").strip()
        self._pool_min_size = max(1, int(pool_min_size))
        self._pool_max_size = max(self._pool_min_size, int(pool_max_size))
        self._connect_timeout = max(2.0, float(connect_timeout))
        self._ssl_mode = (ssl_mode or "require").strip().lower()
        self._sqlite_conn: aiosqlite.Connection | None = None
        self._pg_pool: Any | None = None
        self._pg_adapter: PostgresConnectionAdapter | None = None
        self.last_backup_path: str | None = None

    @classmethod
    def from_settings(cls, settings: Settings) -> Database:
        return cls(
            settings.database_path,
            database_url=getattr(settings, "database_url", "") or "",
            pool_min_size=getattr(settings, "db_pool_min_size", 2),
            pool_max_size=getattr(settings, "db_pool_max_size", 10),
            connect_timeout=getattr(settings, "db_connect_timeout", 10.0),
            ssl_mode=getattr(settings, "db_ssl_mode", "require"),
        )

    @property
    def is_postgres(self) -> bool:
        raw = self._database_url.lower()
        return raw.startswith("postgres://") or raw.startswith("postgresql://") or raw.startswith("postgresql+")

    @property
    def backend(self) -> str:
        return "postgresql" if self.is_postgres else "sqlite"

    @property
    def provider(self) -> str:
        if not self.is_postgres:
            return "sqlite"
        try:
            return parse_postgres_dsn(self._database_url, default_ssl_mode=self._ssl_mode)["provider"]
        except ValueError:
            return "postgresql"

    def _create_pre_migration_backup_if_needed(self) -> str | None:
        """Create a consistent SQLite backup before migrating pre-Stage-11 databases."""
        if not self.db_path.is_file() or self.db_path.stat().st_size == 0:
            return None
        try:
            probe = sqlite3.connect(self.db_path)
            existing_tables = {
                row[0]
                for row in probe.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "users" in existing_tables and "conversations" in existing_tables:
                cols = {row[1] for row in probe.execute("PRAGMA table_info(conversations)").fetchall()}
                if "user_id" in cols:
                    probe.close()
                    return None
            if "conversations" not in existing_tables:
                probe.close()
                return None

            backup_dir = self.db_path.parent / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_file = backup_dir / f"{self.db_path.stem}_pre_stage11_{stamp}.db"
            dst = sqlite3.connect(backup_file)
            probe.backup(dst)
            dst.close()
            probe.close()
            return str(backup_file)
        except OSError:
            return None

    async def _connect_postgres(self) -> None:
        import asyncpg

        target = parse_postgres_dsn(self._database_url, default_ssl_mode=self._ssl_mode)
        ssl_arg: ssl.SSLContext | bool = False
        if target["ssl_required"]:
            ctx = ssl.create_default_context()
            if target["sslmode"] in ("verify-ca", "verify-full"):
                if target["sslmode"] == "verify-ca":
                    ctx.check_hostname = False
            else:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            ssl_arg = ctx

        try:
            self._pg_pool = await asyncpg.create_pool(
                dsn=target["dsn"],
                min_size=self._pool_min_size,
                max_size=self._pool_max_size,
                timeout=self._connect_timeout,
                command_timeout=30.0,
                ssl=ssl_arg,
                # Required for Supabase Supavisor transaction/session pooling compatibility
                statement_cache_size=0,
            )
        except Exception as exc:
            raise RuntimeError(
                sanitize_error_message(
                    f"Failed to connect to PostgreSQL database pool: {type(exc).__name__}: {exc}"
                )
            ) from exc

        self._pg_adapter = PostgresConnectionAdapter(self._pg_pool)
        await self.apply_postgres_schema_and_rls()
        await self.conn.execute("UPDATE auth_rate_limits SET in_flight_count = 0 WHERE in_flight_count != 0;")

    async def apply_postgres_schema_and_rls(self) -> None:
        """Apply idempotent PostgreSQL tables, indexes, foreign keys, and Row Level Security policies."""
        if self._pg_pool is None:
            return
        migration_sql = POSTGRES_MIGRATION_FILE.read_text(encoding="utf-8")
        async with self._pg_pool.acquire() as pg_conn:
            await pg_conn.execute(migration_sql)

    async def connect(self) -> None:
        """Open active database pool/connection and ensure schema + migrations are applied."""
        if self.is_postgres:
            await self._connect_postgres()
            return

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.last_backup_path = self._create_pre_migration_backup_if_needed()

        self._sqlite_conn = await aiosqlite.connect(self.db_path)
        self._sqlite_conn.row_factory = aiosqlite.Row
        await self._sqlite_conn.execute("PRAGMA journal_mode = WAL;")
        await self._sqlite_conn.execute("PRAGMA foreign_keys = ON;")
        await self._sqlite_conn.executescript(SCHEMA_SQL)

        await self._ensure_column("conversations", "summary", "TEXT NOT NULL DEFAULT ''")
        await self._ensure_column("conversations", "summarized_count", "INTEGER NOT NULL DEFAULT 0")
        await self._ensure_column("documents", "chunk_count", "INTEGER NOT NULL DEFAULT 0")
        await self._ensure_column("documents", "summary", "TEXT NOT NULL DEFAULT ''")
        await self._ensure_column("documents", "storage_provider", "TEXT NOT NULL DEFAULT 'local'")
        await self._ensure_column("generated_images", "storage_provider", "TEXT NOT NULL DEFAULT 'local'")
        await self._ensure_column("sessions", "refresh_token_hash", "TEXT")
        await self._ensure_column("sessions", "prev_refresh_token_hash", "TEXT")
        await self._ensure_column("sessions", "refresh_expires_at", "TEXT")
        await self._ensure_column("sessions", "rotated_at", "TEXT")
        await self.conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_refresh ON sessions(refresh_token_hash);")
        await self.conn.execute("UPDATE auth_rate_limits SET in_flight_count = 0 WHERE in_flight_count != 0;")

        for owned_table in (
            "conversations",
            "documents",
            "productivity_items",
            "memories",
            "user_preferences",
            "research_reports",
        ):
            await self._ensure_column(owned_table, "user_id", "TEXT")
            await self.conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{owned_table}_user_id ON {owned_table}(user_id);"
            )

        await self._sqlite_conn.commit()

    @asynccontextmanager
    async def transaction(
        self,
        *,
        user_id: str | None = None,
        user_role: str | None = None,
    ) -> AsyncIterator[Any]:
        """Yield a transaction-scoped connection, setting optional PostgreSQL RLS claims."""
        if self.is_postgres:
            if self._pg_pool is None:
                raise RuntimeError("PostgreSQL pool is not connected.")
            async with self._pg_pool.acquire() as pg_conn:
                async with pg_conn.transaction():
                    if user_id is not None:
                        await pg_conn.execute(
                            "SELECT set_config('app.current_user_id', $1, true)",
                            user_id,
                        )
                    if user_role is not None:
                        await pg_conn.execute(
                            "SELECT set_config('app.current_user_role', $1, true)",
                            user_role,
                        )
                    yield PostgresConnectionAdapter(self._pg_pool, pinned_conn=pg_conn)
            return

        yield self.conn
        await self.conn.commit()

    async def seed_stage11_defaults(self, settings: Settings) -> None:
        """Seed roles, reserve founder SUPER_ADMIN, and assign orphaned legacy records safely."""
        now = _now_iso()
        role_defs = [
            ("USER", "Standard authenticated AURA user workspace access", ["workspace:read", "workspace:write"]),
            ("ADMIN", "Platform administrator with read/moderation capabilities", ["workspace:*", "admin:read", "admin:moderate"]),
            ("SUPER_ADMIN", "Founder super administrator with complete governance", ["workspace:*", "admin:*", "roles:assign", "support:inspect"]),
        ]
        for rname, rdesc, rperms in role_defs:
            await self.conn.execute(
                """
                INSERT INTO roles (name, description, permissions_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (name) DO NOTHING
                """,
                (rname, rdesc, json.dumps(rperms), now),
            )

        founder_email = (settings.founder_email or "purush361@gmail.com").strip().lower()
        founder_name = (settings.founder_name or "S Purushotham").strip() or "S Purushotham"
        founder_phone = (getattr(settings, "founder_phone", "+919741025568") or "+919741025568").strip()

        async with self.conn.execute(
            "SELECT * FROM users WHERE LOWER(email) = ? OR is_founder = 1 LIMIT 1",
            (founder_email,),
        ) as cursor:
            existing_founder = await cursor.fetchone()

        password_hash = None
        email_verified = 0
        raw_env_pw = (getattr(settings, "founder_admin_password", "") or "").strip()
        if raw_env_pw and len(raw_env_pw) >= 8:
            password_hash = bcrypt.hashpw(raw_env_pw.encode("utf-8")[:72], bcrypt.gensalt(12)).decode("utf-8")
            email_verified = 1

        if existing_founder is None:
            founder_id = FOUNDER_USER_ID
            await self.conn.execute(
                """
                INSERT INTO users (
                    id, full_name, email, phone_number, password_hash, role, status,
                    email_verified, phone_verified, is_founder, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 'SUPER_ADMIN', 'active', ?, 1, 1, ?, ?)
                """,
                (founder_id, founder_name, founder_email, founder_phone, password_hash, email_verified, now, now),
            )
            await self.conn.execute(
                """
                INSERT INTO auth_identities (
                    id, user_id, provider, provider_subject, verified, metadata_json, created_at, updated_at
                )
                VALUES (?, ?, 'email', ?, ?, '{"seeded_founder": true}', ?, ?)
                ON CONFLICT (provider, provider_subject) DO NOTHING
                """,
                (f"founder-email-{founder_id}", founder_id, founder_email, email_verified, now, now),
            )
            if founder_phone:
                await self.conn.execute(
                    """
                    INSERT INTO auth_identities (
                        id, user_id, provider, provider_subject, verified, metadata_json, created_at, updated_at
                    )
                    VALUES (?, ?, 'phone', ?, 1, '{"seeded_founder": true}', ?, ?)
                    ON CONFLICT (provider, provider_subject) DO NOTHING
                    """,
                    (f"founder-phone-{founder_id}", founder_id, founder_phone, now, now),
                )
        else:
            founder_id = existing_founder["id"]
            updates = ["role = 'SUPER_ADMIN'", "is_founder = 1", "full_name = ?", "updated_at = ?"]
            params: list[object] = [founder_name, now]
            if not existing_founder["phone_number"] and founder_phone:
                updates.extend(["phone_number = ?", "phone_verified = 1"])
                params.append(founder_phone)
            if not existing_founder["password_hash"] and password_hash:
                updates.extend(["password_hash = ?", "email_verified = 1"])
                params.extend([password_hash])
            params.append(founder_id)
            await self.conn.execute(
                f"UPDATE users SET {', '.join(updates)} WHERE id = ?",
                tuple(params),
            )
            if founder_phone:
                await self.conn.execute(
                    """
                    INSERT INTO auth_identities (
                        id, user_id, provider, provider_subject, verified, metadata_json, created_at, updated_at
                    )
                    VALUES (?, ?, 'phone', ?, 1, '{"seeded_founder": true}', ?, ?)
                    ON CONFLICT (provider, provider_subject) DO NOTHING
                    """,
                    (f"founder-phone-{founder_id}", founder_id, founder_phone, now, now),
                )

        # Preserve pre-Stage-11 single-user records under the founder's private ownership
        for table in (
            "conversations",
            "documents",
            "productivity_items",
            "memories",
            "user_preferences",
            "research_reports",
        ):
            await self.conn.execute(
                f"UPDATE {table} SET user_id = ? WHERE user_id IS NULL",
                (founder_id,),
            )

        if self.last_backup_path:
            await self.conn.execute(
                """
                INSERT INTO system_events (id, level, category, message, user_id, status_code, path, created_at)
                VALUES (?, 'INFO', 'migration', ?, ?, 200, 'db:migrate', ?)
                """,
                (
                    f"mig-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
                    f"Created pre-Stage-11 SQLite backup: {self.last_backup_path}",
                    founder_id,
                    now,
                ),
            )

        await self.conn.commit()

    async def _ensure_column(self, table: str, column: str, definition: str) -> None:
        if self.is_postgres:
            return
        async with self.conn.execute(f"PRAGMA table_info({table});") as cursor:
            rows = await cursor.fetchall()
        existing = {row["name"] for row in rows}
        if column not in existing:
            await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition};")

    async def disconnect(self) -> None:
        """Close the active connection or connection pool cleanly."""
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None
            self._pg_adapter = None
        if self._sqlite_conn is not None:
            await self._sqlite_conn.close()
            self._sqlite_conn = None

    @property
    def conn(self) -> Any:
        if self.is_postgres:
            if self._pg_adapter is None:
                raise RuntimeError("PostgreSQL pool is not connected.")
            return self._pg_adapter
        if self._sqlite_conn is None:
            raise RuntimeError("Database is not connected.")
        return self._sqlite_conn

    async def ping(self) -> bool:
        """Verify database responsiveness safely without leaking connection errors."""
        try:
            async with self.conn.execute("SELECT 1 AS ok") as cursor:
                row = await cursor.fetchone()
                return row is not None
        except Exception:
            return False

    async def database_size_bytes(self) -> int:
        """Return active storage size in bytes for SQLite file or PostgreSQL database."""
        if self.is_postgres:
            try:
                async with self.conn.execute("SELECT pg_database_size(current_database()) AS sz") as cur:
                    row = await cur.fetchone()
                return int(row["sz"]) if row and row["sz"] is not None else 0
            except Exception:
                return 0
        return self.db_path.stat().st_size if self.db_path.exists() else 0

    async def health_details(self) -> dict[str, Any]:
        """Return safe, credential-free database health, latency, pooling, and schema readiness."""
        t0 = time.perf_counter()
        connected = False
        schema_ready = False
        rls_enabled = False if not self.is_postgres else None

        try:
            async with self.conn.execute("SELECT 1 AS ok") as cursor:
                row = await cursor.fetchone()
            connected = row is not None
            if connected:
                async with self.conn.execute("SELECT COUNT(*) AS cnt FROM roles") as cursor:
                    role_row = await cursor.fetchone()
                schema_ready = bool(role_row and int(role_row["cnt"] or 0) >= 3)
                if self.is_postgres:
                    async with self.conn.execute(
                        """
                        SELECT COUNT(*) AS rls_cnt
                        FROM pg_class c
                        JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public'
                          AND c.relkind = 'r'
                          AND c.relrowsecurity = true
                        """
                    ) as cursor:
                        rls_row = await cursor.fetchone()
                    rls_enabled = bool(rls_row and int(rls_row["rls_cnt"] or 0) >= 10)
        except Exception:
            connected = False

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        pooling: dict[str, Any]
        if self.is_postgres and self._pg_pool is not None:
            get_size = getattr(self._pg_pool, "get_size", None)
            get_idle = getattr(self._pg_pool, "get_idle_size", None)
            pooling = {
                "enabled": True,
                "min_size": self._pool_min_size,
                "max_size": self._pool_max_size,
                "size": int(get_size()) if callable(get_size) else self._pool_min_size,
                "free_size": int(get_idle()) if callable(get_idle) else 0,
            }
        else:
            pooling = {
                "enabled": False,
                "min_size": 1 if connected else 0,
                "max_size": 1,
                "size": 1 if connected else 0,
                "free_size": 1 if connected else 0,
            }

        return {
            "status": "ok" if connected else "degraded",
            "connected": connected,
            "backend": self.backend,
            "provider": self.provider,
            "latency_ms": latency_ms,
            "schema_ready": schema_ready,
            "rls_enabled": rls_enabled,
            "pooling": pooling,
        }
