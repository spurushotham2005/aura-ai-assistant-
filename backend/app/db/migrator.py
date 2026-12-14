"""Safe backup, idempotent SQLite-to-PostgreSQL migration, and post-migration record verification."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.exceptions import sanitize_error_message
from app.db.database import FOUNDER_USER_ID, Database


@dataclass(frozen=True)
class TableMigrationSpec:
    table: str
    conflict_clause: str
    fk_user_col: str | None = None
    requires_nonnull_user: bool = False


MIGRATION_TABLES: tuple[TableMigrationSpec, ...] = (
    TableMigrationSpec("roles", "ON CONFLICT (name) DO NOTHING"),
    TableMigrationSpec("users", "ON CONFLICT (id) DO NOTHING"),
    TableMigrationSpec("auth_identities", "ON CONFLICT DO NOTHING", fk_user_col="user_id"),
    TableMigrationSpec("verification_codes", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id"),
    TableMigrationSpec("sessions", "ON CONFLICT DO NOTHING", fk_user_col="user_id"),
    TableMigrationSpec("login_history", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id"),
    TableMigrationSpec("admin_audit_logs", "ON CONFLICT (id) DO NOTHING", fk_user_col="actor_user_id"),
    TableMigrationSpec("system_events", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id"),
    TableMigrationSpec("auth_rate_limits", "ON CONFLICT (bucket_key) DO NOTHING"),
    TableMigrationSpec("auth_ip_targets", "ON CONFLICT (ip_address, identifier_hash) DO NOTHING"),
    TableMigrationSpec("conversations", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id", requires_nonnull_user=True),
    TableMigrationSpec("messages", "ON CONFLICT (id) DO NOTHING"),
    TableMigrationSpec("agent_runs", "ON CONFLICT (id) DO NOTHING"),
    TableMigrationSpec("documents", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id", requires_nonnull_user=True),
    TableMigrationSpec("document_chunks", "ON CONFLICT (id) DO NOTHING"),
    TableMigrationSpec("productivity_items", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id", requires_nonnull_user=True),
    TableMigrationSpec("memories", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id", requires_nonnull_user=True),
    TableMigrationSpec("user_preferences", "ON CONFLICT DO NOTHING", fk_user_col="user_id", requires_nonnull_user=True),
    TableMigrationSpec("research_reports", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id", requires_nonnull_user=True),
    TableMigrationSpec("ai_usage_logs", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id"),
    TableMigrationSpec("generated_images", "ON CONFLICT (id) DO NOTHING", fk_user_col="user_id", requires_nonnull_user=True),
)


def create_sqlite_backup(sqlite_path: Path) -> Path:
    """Create a consistent timestamped SQLite backup before running migration."""
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")
    backup_dir = sqlite_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"{sqlite_path.stem}_pre_postgres_{stamp}.db"
    src = sqlite3.connect(sqlite_path)
    dst = sqlite3.connect(backup_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    if not backup_path.is_file() or backup_path.stat().st_size == 0:
        raise RuntimeError(f"Failed to verify SQLite backup file: {backup_path}")
    return backup_path


def inspect_sqlite_inventory(sqlite_path: Path) -> dict[str, int]:
    """Read exact table row counts from SQLite source database without mutating it."""
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {sqlite_path}")
    conn = sqlite3.connect(sqlite_path)
    try:
        existing = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        counts: dict[str, int] = {}
        for spec in MIGRATION_TABLES:
            if spec.table in existing:
                counts[spec.table] = int(conn.execute(f'SELECT COUNT(*) FROM "{spec.table}"').fetchone()[0])
            else:
                counts[spec.table] = 0
        return counts
    finally:
        conn.close()


async def migrate_sqlite_to_postgres(
    *,
    sqlite_path: Path,
    pg_db: Database,
    create_backup: bool = True,
) -> dict[str, Any]:
    """Backup SQLite, copy all records idempotently into PostgreSQL, and verify final row counts."""
    if not pg_db.is_postgres:
        raise ValueError("Target database is not configured for PostgreSQL.")
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")

    backup_path = str(create_sqlite_backup(sqlite_path)) if create_backup else None
    sqlite_counts = inspect_sqlite_inventory(sqlite_path)

    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    inserted_counts: dict[str, int] = {}

    try:
        await pg_db.apply_postgres_schema_and_rls()

        async with pg_db.transaction() as tx:
            existing_src_tables = {
                r[0]
                for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }

            user_id_remap: dict[str, str] = {}
            default_owner_id: str | None = None

            # Inspect existing PostgreSQL users to prevent duplicate accounts by email or phone
            async with tx.execute("SELECT id, LOWER(email) AS em, phone_number, is_founder FROM users") as cur:
                pg_users = await cur.fetchall()
            pg_email_to_id = {r["em"]: r["id"] for r in pg_users if r["em"]}
            pg_phone_to_id = {r["phone_number"]: r["id"] for r in pg_users if r["phone_number"]}
            for r in pg_users:
                if r["is_founder"]:
                    default_owner_id = r["id"]
                    break

            for spec in MIGRATION_TABLES:
                if spec.table not in existing_src_tables:
                    inserted_counts[spec.table] = 0
                    continue

                rows = src.execute(f'SELECT * FROM "{spec.table}"').fetchall()
                if not rows:
                    inserted_counts[spec.table] = 0
                    continue

                # Discover target PostgreSQL columns for forward-safe column intersection
                async with tx.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = ?
                    ORDER BY ordinal_position
                    """,
                    (spec.table,),
                ) as col_cur:
                    pg_cols = {r["column_name"] for r in await col_cur.fetchall()}

                sqlite_cols = list(rows[0].keys())
                cols = [c for c in sqlite_cols if c in pg_cols]
                if not cols:
                    inserted_counts[spec.table] = 0
                    continue

                placeholders = ", ".join("?" for _ in cols)
                col_list = ", ".join(cols)
                insert_sql = f"INSERT INTO {spec.table} ({col_list}) VALUES ({placeholders}) {spec.conflict_clause}"

                applied = 0
                for row in rows:
                    row_dict = {c: row[c] for c in cols}

                    if spec.table == "users":
                        src_uid = str(row_dict["id"])
                        email_key = (row_dict.get("email") or "").strip().lower() or None
                        phone_key = (row_dict.get("phone_number") or "").strip() or None
                        matched_pg_id = None
                        if email_key and email_key in pg_email_to_id:
                            matched_pg_id = pg_email_to_id[email_key]
                        elif phone_key and phone_key in pg_phone_to_id:
                            matched_pg_id = pg_phone_to_id[phone_key]

                        if matched_pg_id and matched_pg_id != src_uid:
                            user_id_remap[src_uid] = matched_pg_id
                            if int(row_dict.get("is_founder") or 0) == 1:
                                default_owner_id = matched_pg_id
                            continue

                        if int(row_dict.get("is_founder") or 0) == 1:
                            default_owner_id = src_uid
                        if email_key:
                            pg_email_to_id[email_key] = src_uid
                        if phone_key:
                            pg_phone_to_id[phone_key] = src_uid

                    if spec.fk_user_col and spec.fk_user_col in row_dict:
                        uid_val = row_dict[spec.fk_user_col]
                        if uid_val and uid_val in user_id_remap:
                            row_dict[spec.fk_user_col] = user_id_remap[uid_val]
                        elif not uid_val and spec.requires_nonnull_user:
                            row_dict[spec.fk_user_col] = default_owner_id or FOUNDER_USER_ID

                    values = tuple(row_dict[c] for c in cols)
                    cur = await tx.execute(insert_sql, values)
                    applied += int(cur.rowcount or 0)

                inserted_counts[spec.table] = applied

        # Post-migration count verification inside PostgreSQL
        pg_counts: dict[str, int] = {}
        async with pg_db.transaction() as verify_tx:
            for spec in MIGRATION_TABLES:
                async with verify_tx.execute(f"SELECT COUNT(*) AS cnt FROM {spec.table}") as cur:
                    r = await cur.fetchone()
                pg_counts[spec.table] = int(r["cnt"]) if r else 0

        mismatches = {
            t: {"sqlite": sqlite_counts[t], "postgres": pg_counts[t]}
            for t in sqlite_counts
            if pg_counts.get(t, 0) < sqlite_counts[t]
        }

        return {
            "status": "verified" if not mismatches else "mismatch",
            "backup_path": backup_path,
            "sqlite_preserved": sqlite_path.is_file(),
            "sqlite_counts": sqlite_counts,
            "postgres_counts": pg_counts,
            "inserted_now": inserted_counts,
            "mismatches": mismatches,
            "verified": len(mismatches) == 0,
        }
    except Exception as exc:
        raise RuntimeError(sanitize_error_message(f"Migration aborted cleanly: {type(exc).__name__}: {exc}")) from exc
    finally:
        src.close()
