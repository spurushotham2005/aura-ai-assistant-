"""Administrative CLI utilities for AURA AI (founder provisioning, DB health, PostgreSQL migration)."""

from __future__ import annotations

import asyncio
import getpass
import json
import sys

from app.core.config import get_settings
from app.db.auth_repository import AuthRepository
from app.db.database import Database
from app.db.migrator import migrate_sqlite_to_postgres
from app.services.security import hash_password, validate_password_strength


async def _provision_founder_async() -> int:
    settings = get_settings()
    db = Database.from_settings(settings)
    await db.connect()
    await db.seed_stage11_defaults(settings)
    try:
        auth_repo = AuthRepository(db.conn)
        founder = await auth_repo.get_user_by_email(settings.founder_email, include_password_hash=True)
        if founder is None:
            print(f"Founder account {settings.founder_email} not found.")
            return 1

        pw = getpass.getpass(f"Enter new SUPER_ADMIN password for {settings.founder_email}: ")
        confirm = getpass.getpass("Confirm password: ")
        if pw != confirm:
            print("Error: Passwords do not match.")
            return 1
        validate_password_strength(pw)
        await auth_repo.set_user_password(founder["id"], hash_password(pw), mark_email_verified=True)
        await auth_repo.log_admin_action(
            actor_user_id=founder["id"],
            actor_email=settings.founder_email.lower(),
            action="FOUNDER_CLI_PROVISIONED",
            target_type="user",
            target_id=founder["id"],
        )
        print(f"Provisioned SUPER_ADMIN credentials for {settings.founder_name} ({settings.founder_email}).")
        return 0
    finally:
        await db.disconnect()


async def _db_health_async() -> int:
    settings = get_settings()
    db = Database.from_settings(settings)
    await db.connect()
    try:
        details = await db.health_details()
        print(json.dumps(details, indent=2))
        return 0 if details.get("connected") else 1
    finally:
        await db.disconnect()


async def _migrate_to_postgres_async() -> int:
    settings = get_settings()
    if not settings.is_postgres_configured:
        print(
            "Error: DATABASE_URL is not configured for PostgreSQL. "
            "Set DATABASE_URL=postgresql://... in backend/.env first."
        )
        return 1
    db = Database.from_settings(settings)
    await db.connect()
    try:
        report = await migrate_sqlite_to_postgres(
            sqlite_path=settings.database_path,
            pg_db=db,
            create_backup=True,
        )
        await db.seed_stage11_defaults(settings)
        print(json.dumps(report, indent=2))
        return 0 if report.get("verified") else 1
    finally:
        await db.disconnect()


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "provision-founder":
        return asyncio.run(_provision_founder_async())
    if cmd == "db-health":
        return asyncio.run(_db_health_async())
    if cmd == "migrate-to-postgres":
        return asyncio.run(_migrate_to_postgres_async())
    print("Usage: python -m app.cli <provision-founder|db-health|migrate-to-postgres>")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
