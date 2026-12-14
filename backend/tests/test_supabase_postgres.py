"""Verification tests for Supabase PostgreSQL DSN safety, pooling adapter, RLS schema, health check, and migration."""

from __future__ import annotations

import re
import sqlite3
import ssl
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, parse_postgres_dsn
from app.core.exceptions import sanitize_error_message
from app.db.database import (
    POSTGRES_MIGRATION_FILE,
    SCHEMA_SQL,
    Database,
    translate_sqlite_sql_to_postgres,
)
from app.db.migrator import MIGRATION_TABLES, inspect_sqlite_inventory, migrate_sqlite_to_postgres
from app.main import create_app


class _FakeAsyncPgRecord(dict):
    """Mapping + positional-index row shim mimicking asyncpg.Record."""

    def __init__(self, columns: list[str], values: tuple[Any, ...]) -> None:
        super().__init__(zip(columns, values))
        self._values = list(values)

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class _FakePgTx:
    def __init__(self, pg_conn: _FakePgConnection) -> None:
        self._conn = pg_conn

    async def __aenter__(self) -> _FakePgTx:
        self._conn._db.execute("BEGIN")
        return self

    async def __aexit__(self, exc_type, _exc, _tb) -> None:
        if exc_type is not None:
            self._conn._db.rollback()
        else:
            self._conn._db.commit()


class _FakePgConnection:
    """In-memory relational test double accepting PostgreSQL $N queries."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db
        self.executed_sql: list[str] = []

    def transaction(self) -> _FakePgTx:
        return _FakePgTx(self)

    @staticmethod
    def _pg_to_sqlite(sql: str, args: tuple[Any, ...]) -> tuple[str, list[Any]]:
        reordered_params: list[Any] = []
        out: list[str] = []
        buf: list[str] = []
        in_quote = False
        i = 0
        n = len(sql)

        def flush_unquoted(seg: str) -> str:
            seg = re.sub(r"\bILIKE\b", "LIKE", seg, flags=re.IGNORECASE)
            seg = re.sub(r"\bGREATEST\s*\(", "MAX(", seg, flags=re.IGNORECASE)
            return seg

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
            elif not in_quote and ch == "$" and i + 1 < n and sql[i + 1].isdigit():
                j = i + 1
                while j < n and sql[j].isdigit():
                    j += 1
                idx = int(sql[i + 1 : j]) - 1
                reordered_params.append(args[idx])
                buf.append("?")
                i = j
                continue
            else:
                if in_quote:
                    out.append(ch)
                else:
                    buf.append(ch)
            i += 1
        if buf:
            out.append(flush_unquoted("".join(buf)))
        return "".join(out), reordered_params

    async def fetch(self, sql: str, *args: Any) -> list[_FakeAsyncPgRecord]:
        self.executed_sql.append(sql)
        stripped = sql.strip()
        if "pg_advisory_xact_lock" in stripped or "set_config" in stripped:
            return [_FakeAsyncPgRecord(["ok"], (1,))]
        if "pg_database_size" in stripped:
            return [_FakeAsyncPgRecord(["sz"], (245760,))]
        if "pg_class" in stripped and "relrowsecurity" in stripped:
            return [_FakeAsyncPgRecord(["rls_cnt"], (20,))]
        if "information_schema.columns" in stripped:
            table_name = args[0]
            rows = self._db.execute(f"PRAGMA table_info({table_name})").fetchall()
            return [_FakeAsyncPgRecord(["column_name"], (r[1],)) for r in rows]

        lite_sql, params = self._pg_to_sqlite(sql, args)
        cur = self._db.execute(lite_sql, params)
        cols = [d[0] for d in cur.description] if cur.description else []
        return [_FakeAsyncPgRecord(cols, row) for row in cur.fetchall()]

    async def execute(self, sql: str, *args: Any) -> str:
        self.executed_sql.append(sql)
        if not args and "CREATE TABLE IF NOT EXISTS" in sql and "ENABLE ROW LEVEL SECURITY" in sql:
            # Verify canonical migration file contains both schema DDL & RLS blocks, then apply equivalent tables
            assert "aura_conversations_owner" in sql
            self._db.executescript(SCHEMA_SQL)
            return "CREATE POLICY"

        lite_sql, params = self._pg_to_sqlite(sql, args)
        cur = self._db.execute(lite_sql, params)
        if not self._db.in_transaction:
            self._db.commit()
        verb = lite_sql.strip().split(None, 1)[0].upper() if lite_sql.strip() else "OK"
        if verb == "INSERT":
            return f"INSERT 0 {max(0, cur.rowcount)}"
        if verb in ("UPDATE", "DELETE"):
            return f"{verb} {max(0, cur.rowcount)}"
        return verb


class _FakePoolAcquire:
    def __init__(self, pool: _FakeAsyncPgPool) -> None:
        self._pool = pool

    async def __aenter__(self) -> _FakePgConnection:
        return _FakePgConnection(self._pool.sqlite_mem)

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeAsyncPgPool:
    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self.sqlite_mem = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
        self.sqlite_mem.execute("PRAGMA foreign_keys = ON;")
        self.closed = False
        self.captured_create_kwargs: dict[str, Any] = {}

    def acquire(self) -> _FakePoolAcquire:
        return _FakePoolAcquire(self)

    def get_size(self) -> int:
        return int(self.captured_create_kwargs.get("min_size", 2))

    def get_idle_size(self) -> int:
        return int(self.captured_create_kwargs.get("min_size", 2))

    async def close(self) -> None:
        self.closed = True
        self.sqlite_mem.close()


def test_postgres_dsn_parsing_and_credential_redaction() -> None:
    raw = "postgresql://postgres.projref:S3cr@t:Pass!@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require"
    parsed = parse_postgres_dsn(raw)
    assert parsed["provider"] == "supabase"
    assert parsed["host"] == "aws-0-ap-south-1.pooler.supabase.com"
    assert parsed["port"] == 5432
    assert parsed["user"] == "postgres.projref"
    assert parsed["password"] == "S3cr@t:Pass!"
    assert parsed["database"] == "postgres"
    assert parsed["ssl_required"] is True
    assert "S3cr%40t%3APass%21" in parsed["dsn"]

    local = parse_postgres_dsn("postgres://aura:pw@127.0.0.1:5432/aura")
    assert local["provider"] == "postgresql"
    assert local["ssl_required"] is False

    scrubbed = sanitize_error_message(
        f"Connection failed for DATABASE_URL={raw} and {local['dsn']}"
    )
    assert "S3cr@t:Pass!" not in scrubbed
    assert "aura:pw" not in scrubbed
    assert "[REDACTED]" in scrubbed


def test_sql_translation_sqlite_to_postgres() -> None:
    src = (
        "UPDATE auth_rate_limits SET in_flight_count = MAX(0, in_flight_count - 1), "
        "note = 'MAX(0, literal)? LIKE lit' WHERE bucket_key = ? AND name LIKE ?"
    )
    pg = translate_sqlite_sql_to_postgres(src)
    assert "GREATEST(0, in_flight_count - 1)" in pg
    assert "note = 'MAX(0, literal)? LIKE lit'" in pg
    assert "WHERE bucket_key = $1 AND name ILIKE $2" in pg

    agg = "SELECT agent_id, MAX(created_at) AS last_run_at FROM agent_runs WHERE agent_id = ?"
    pg_agg = translate_sqlite_sql_to_postgres(agg)
    assert "MAX(created_at)" in pg_agg
    assert "GREATEST" not in pg_agg
    assert "$1" in pg_agg


def test_postgres_migration_sql_has_relationships_indexes_and_rls() -> None:
    sql = POSTGRES_MIGRATION_FILE.read_text(encoding="utf-8")
    for spec in MIGRATION_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS public.{spec.table}" in sql
        assert f"ALTER TABLE public.{spec.table} ENABLE ROW LEVEL SECURITY;" in sql

    assert "CREATE OR REPLACE FUNCTION public.aura_actor_user_id()" in sql
    assert "CREATE OR REPLACE FUNCTION public.aura_is_admin()" in sql
    for policy in (
        "aura_conversations_owner",
        "aura_messages_owner",
        "aura_agent_runs_owner",
        "aura_documents_owner",
        "aura_document_chunks_owner",
        "aura_productivity_owner",
        "aura_memories_owner",
        "aura_preferences_owner",
        "aura_research_owner",
        "aura_users_self_or_admin",
        "aura_sessions_owner",
        "aura_admin_audit_admin_only",
    ):
        assert f"CREATE POLICY {policy}" in sql

    # Foreign key topological order check: conversations created before ai_usage_logs
    assert sql.index("CREATE TABLE IF NOT EXISTS public.conversations") < sql.index(
        "CREATE TABLE IF NOT EXISTS public.ai_usage_logs"
    )


def test_pooled_postgres_lifecycle_health_and_end_to_end_isolation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    sim_pg_db = str(tmp_path / "sim_supabase_pg.db")
    pools: list[_FakeAsyncPgPool] = []

    async def fake_create_pool(**kwargs: Any) -> _FakeAsyncPgPool:
        p = _FakeAsyncPgPool(sim_pg_db)
        p.captured_create_kwargs = dict(kwargs)
        pools.append(p)
        return p

    monkeypatch.setattr(asyncpg, "create_pool", fake_create_pool)

    pg_url = "postgresql://postgres.proj:Sup@SecPass123@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    settings = Settings(
        DATABASE_URL=pg_url,
        DB_POOL_MIN_SIZE=3,
        DB_POOL_MAX_SIZE=12,
        UPLOAD_DIR=str(tmp_path / "uploads"),
        REQUIRE_EMAIL_VERIFICATION=False,
        GROQ_API_KEY="",
    )
    settings.groq_api_key = ""
    settings.sarvam_api_key = ""
    settings.jina_api_key = ""
    settings.tavily_api_key = ""
    assert settings.is_postgres_configured is True
    assert settings.database_backend == "postgresql"
    assert settings.database_provider == "supabase"

    app = create_app(settings=settings)

    with TestClient(app) as client:
        pool = pools[-1]
        # 1. Verify asyncpg pool configuration (SSL + statement_cache_size=0 for Supabase pooler)
        assert pool.captured_create_kwargs["min_size"] == 3
        assert pool.captured_create_kwargs["max_size"] == 12
        assert pool.captured_create_kwargs["statement_cache_size"] == 0
        assert isinstance(pool.captured_create_kwargs["ssl"], ssl.SSLContext)

        # 2. Health checks return connection + pool metrics without exposing credentials
        health_res = client.get("/api/health")
        assert health_res.status_code == 200
        h_body = health_res.json()
        assert h_body["status"] == "ok"
        assert h_body["database"] == "connected"
        assert h_body["database_backend"] == "postgresql"
        assert "Sup@SecPass123" not in health_res.text

        db_health = client.get("/api/health/db")
        assert db_health.status_code == 200
        dh = db_health.json()
        assert dh["status"] == "ok"
        assert dh["connected"] is True
        assert dh["backend"] == "postgresql"
        assert dh["provider"] == "supabase"
        assert dh["schema_ready"] is True
        assert dh["rls_enabled"] is True
        assert dh["pooling"]["enabled"] is True
        assert dh["pooling"]["max_size"] == 12
        assert "Sup@SecPass123" not in db_health.text
        assert "aws-0-ap-south-1" not in db_health.text

        # 3. Registration, email verification, email login, chat persistence & cross-user isolation
        from app.db.auth_repository import AuthRepository
        from app.services.security import hash_password

        sent_codes: list[tuple[str, str]] = []

        class _FakeEmailSvc:
            is_configured = True
            provider_name = "mock"

            async def send_verification_email(self, *, to_email: str, code: str, **_kw: Any) -> None:
                sent_codes.append((to_email, code))

        app.state.email_service = _FakeEmailSvc()

        reg_a = client.post(
            "/api/auth/register/email",
            json={
                "full_name": "Alice Postgres",
                "email": "alice.pg@example.com",
                "password": "AliceStrong99!",
                "confirm_password": "AliceStrong99!",
            },
        )
        assert reg_a.status_code == 201
        assert len(sent_codes) == 1
        verify_a = client.post(
            "/api/auth/verify-email",
            json={"email": "alice.pg@example.com", "code": sent_codes[0][1]},
        )
        assert verify_a.status_code == 200
        alice_id = verify_a.json()["user"]["id"]

        client.post("/api/auth/logout")
        login_a = client.post(
            "/api/auth/login/email",
            json={"email": "alice.pg@example.com", "password": "AliceStrong99!"},
        )
        assert login_a.status_code == 200
        csrf_a = login_a.json()["csrf_token"]
        assert login_a.json()["user"]["id"] == alice_id

        async def _seed_bob() -> str:
            repo = AuthRepository(app.state.db.conn)
            u2 = await repo.create_user(
                full_name="Bob Postgres",
                email="bob.pg@example.com",
                password_hash=hash_password("BobStrong99!"),
                email_verified=True,
            )
            return u2["id"]

        import anyio

        anyio.run(_seed_bob)

        # Non-admin blocked from admin endpoints
        assert client.get("/api/admin/overview").status_code == 403

        # Create conversation & persist messages
        conv_res = client.post(
            "/api/conversations",
            json={"title": "Supabase PG Chat", "default_agent": "conversational"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert conv_res.status_code == 201
        conv_id = conv_res.json()["id"]

        from tests.conftest import FakeGroqService

        fake_groq = FakeGroqService(configured=True)
        app.state.groq = fake_groq
        app.state.orchestrator.groq = fake_groq

        # Stream real chat turn -> saves user & assistant messages into Postgres
        chat_res = client.post(
            "/api/chat/stream",
            json={"conversation_id": conv_id, "message": "Hello Supabase Postgres!", "agent_id": "conversational"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert chat_res.status_code == 200
        assert "Hello from AURA AI." in chat_res.text

        from app.db.repository import AuraRepository

        async def _add_memory() -> None:
            r = AuraRepository(app.state.db.conn)
            await r.create_memory(
                user_id=alice_id,
                category="Projects",
                content="Migrated AURA AI to Supabase PostgreSQL.",
            )

        anyio.run(_add_memory)

        msgs_res = client.get(f"/api/conversations/{conv_id}/messages")
        assert msgs_res.status_code == 200
        msgs = msgs_res.json()
        assert len(msgs) == 2
        assert msgs[0]["content"] == "Hello Supabase Postgres!"
        assert msgs[1]["content"] == "Hello from AURA AI."

        # Refresh token rotation on PostgreSQL (verifies unique column aliases)
        ref_res = client.post("/api/auth/refresh")
        assert ref_res.status_code == 200
        assert ref_res.json()["user"]["id"] == alice_id

        # Founder SUPER_ADMIN verification & admin system/analytics endpoints on Postgres
        async def _login_founder() -> dict[str, Any]:
            from app.services.security import hash_password

            repo = AuthRepository(app.state.db.conn)
            founder = await repo.get_user_by_email(settings.founder_email)
            assert founder is not None
            await repo.set_user_password(founder["id"], hash_password("FounderPass99!"), mark_email_verified=True)
            return founder

        founder = anyio.run(_login_founder)
        assert founder["role"] == "SUPER_ADMIN"

    assert pools[-1].closed is True

    # Verify Founder SUPER_ADMIN & Bob isolation across restarted FastAPI lifespan + Postgres pool
    with TestClient(app) as admin_client:
        admin_login = admin_client.post(
            "/api/auth/login/email",
            json={"email": settings.founder_email, "password": "FounderPass99!"},
        )
        assert admin_login.status_code == 200
        sys_res = admin_client.get("/api/admin/system")
        assert sys_res.status_code == 200
        assert sys_res.json()["database_backend"] == "postgresql"
        assert sys_res.json()["database_size_bytes"] == 245760
        an_res = admin_client.get("/api/admin/analytics")
        assert an_res.status_code == 200

    with TestClient(app) as bob_client:
        login_b = bob_client.post(
            "/api/auth/login/email",
            json={"email": "bob.pg@example.com", "password": "BobStrong99!"},
        )
        assert login_b.status_code == 200
        assert bob_client.get("/api/conversations").json() == []
        assert bob_client.get(f"/api/conversations/{conv_id}").status_code == 404
        assert bob_client.get(f"/api/conversations/{conv_id}/messages").status_code == 404
        assert bob_client.get("/api/memories").json() == []

    assert all(p.closed for p in pools)


@pytest.mark.asyncio
async def test_sqlite_backup_and_idempotent_postgres_migration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # 1. Build a rich source SQLite DB matching live Stage 11/12 schema
    sqlite_path = tmp_path / "source_aura.db"
    src_db = Database(sqlite_path)
    settings = Settings(DATABASE_PATH=str(sqlite_path))
    await src_db.connect()
    await src_db.seed_stage11_defaults(settings)

    from app.db.auth_repository import AuthRepository
    from app.db.repository import AuraRepository
    from app.services.security import hash_password

    auth_repo = AuthRepository(src_db.conn)
    repo = AuraRepository(src_db.conn)
    user = await auth_repo.create_user(
        full_name="Migration Tester",
        email="mig@aura.local",
        password_hash=hash_password("MigPass123!"),
        email_verified=True,
    )
    conv = await repo.create_conversation(user_id=user["id"], title="Migrated Thread")
    msg = await repo.add_message(
        user_id=user["id"],
        conversation_id=conv["id"],
        role="user",
        content="Verify SQLite to Supabase transfer",
    )
    await repo.record_agent_run(message_id=msg["id"], agent_id="conversational", routing_mode="auto")
    await repo.create_memory(user_id=user["id"], category="Goals", content="Zero data loss migration")
    await repo.create_productivity_item(user_id=user["id"], title="Verify RLS", conversation_id=conv["id"])
    await repo.create_document(
        user_id=user["id"],
        conversation_id=conv["id"],
        filename="notes.txt",
        mime_type="text/plain",
        size_bytes=24,
        storage_path=str(tmp_path / "notes.txt"),
        extracted_text="Postgres migration test.",
        chunks=[{"chunk_index": 0, "page_label": "1", "content": "Postgres migration test.", "token_estimate": 4}],
    )
    await repo.create_research_report(
        user_id=user["id"],
        query="Supabase pooler",
        mode="web_search",
        title="Pooler Notes",
        summary="Use Supavisor",
        report_markdown="# Pooler Notes",
        conversation_id=conv["id"],
        is_saved=True,
    )
    await repo.get_preferences(user_id=user["id"])
    await src_db.disconnect()

    source_inventory = inspect_sqlite_inventory(sqlite_path)
    assert source_inventory["users"] == 2
    assert source_inventory["conversations"] == 1
    assert source_inventory["messages"] == 1
    assert source_inventory["memories"] == 1
    assert source_inventory["documents"] == 1
    assert source_inventory["document_chunks"] == 1
    assert source_inventory["productivity_items"] == 1
    assert source_inventory["research_reports"] == 1

    # 2. Target pooled PostgreSQL Database using FakeAsyncPgPool
    pool = _FakeAsyncPgPool()

    async def fake_create_pool(**_kwargs: Any) -> _FakeAsyncPgPool:
        return pool

    monkeypatch.setattr(asyncpg, "create_pool", fake_create_pool)

    pg_db = Database(
        sqlite_path,
        database_url="postgresql://postgres.test:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres",
    )
    await pg_db.connect()
    try:
        # First migration pass creates backup and copies all rows
        report1 = await migrate_sqlite_to_postgres(
            sqlite_path=sqlite_path,
            pg_db=pg_db,
            create_backup=True,
        )
        assert report1["verified"] is True
        assert report1["mismatches"] == {}
        assert report1["sqlite_preserved"] is True
        assert sqlite_path.is_file()
        assert report1["backup_path"] and Path(report1["backup_path"]).is_file()
        assert Path(report1["backup_path"]).stat().st_size > 0
        assert report1["postgres_counts"]["users"] == 2
        assert report1["postgres_counts"]["conversations"] == 1
        assert report1["postgres_counts"]["messages"] == 1
        assert report1["postgres_counts"]["memories"] == 1
        assert report1["postgres_counts"]["documents"] == 1
        assert report1["postgres_counts"]["document_chunks"] == 1

        # Second migration pass is completely idempotent: zero duplicates inserted
        report2 = await migrate_sqlite_to_postgres(
            sqlite_path=sqlite_path,
            pg_db=pg_db,
            create_backup=False,
        )
        assert report2["verified"] is True
        assert report2["postgres_counts"] == report1["postgres_counts"]
        assert all(v == 0 for v in report2["inserted_now"].values())
    finally:
        await pg_db.disconnect()
