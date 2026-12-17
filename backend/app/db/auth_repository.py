"""Repository methods for authentication, sessions, OTP verification, audit logs, and admin analytics."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
import weakref
from datetime import datetime, timedelta, timezone
from typing import Any

# Safe per-connection short-TTL cache (auto-evicted when a DB connection is GC'd).
_CONFIG_CACHE_TTL_SECONDS = 30.0
_RESERVATION_PRUNE_INTERVAL_SECONDS = 300.0
_SESSION_LAST_SEEN_UPDATE_INTERVAL_SECONDS = 300.0
_CONN_CACHES: weakref.WeakKeyDictionary[Any, dict[str, Any]] = weakref.WeakKeyDictionary()


def _get_conn_cache(conn: Any) -> dict[str, Any] | None:
    try:
        cache = _CONN_CACHES.get(conn)
        if cache is None:
            cache = {}
            _CONN_CACHES[conn] = cache
        return cache
    except TypeError:
        return None

from app.core.exceptions import AuraError, ForbiddenError, ResourceNotFoundError
from app.services.security import (
    future_iso,
    generate_numeric_otp,
    generate_opaque_token,
    hash_token,
    hash_verification_code,
    now_iso,
    verify_verification_code,
)

SAFE_USER_FIELDS = (
    "id",
    "full_name",
    "email",
    "phone_number",
    "role",
    "status",
    "email_verified",
    "phone_verified",
    "avatar_url",
    "is_founder",
    "failed_login_attempts",
    "locked_until",
    "last_login_at",
    "created_at",
    "updated_at",
)


def _new_id() -> str:
    return str(uuid.uuid4())


def _safe_user_dict(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = {k: row[k] for k in SAFE_USER_FIELDS if k in row.keys()}
    d["email_verified"] = bool(d.get("email_verified", 0))
    d["phone_verified"] = bool(d.get("phone_verified", 0))
    d["is_founder"] = bool(d.get("is_founder", 0))
    d["failed_login_attempts"] = int(d.get("failed_login_attempts", 0))
    d["has_password"] = bool(row["password_hash"]) if "password_hash" in row.keys() else True
    return d


class AuthRepository:
    """Parameterized SQL queries for users, sessions, verification codes, and admin governance."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    # ------------------------------------------------------------------
    # Users & Auth Identities
    # ------------------------------------------------------------------

    async def get_user_by_id(self, user_id: str, *, include_secret_meta: bool = False) -> dict[str, Any] | None:
        cols = "*" if include_secret_meta else ", ".join(SAFE_USER_FIELDS) + ", (password_hash IS NOT NULL) AS has_pw_flag"
        async with self.conn.execute(f"SELECT {cols} FROM users WHERE id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        if include_secret_meta:
            return dict(row)
        d = _safe_user_dict(row)
        if d is not None:
            d["has_password"] = bool(row["has_pw_flag"])
        return d

    async def get_user_by_email(self, email: str, *, include_password_hash: bool = False) -> dict[str, Any] | None:
        norm = email.strip().lower()
        cols = "*" if include_password_hash else ", ".join(SAFE_USER_FIELDS) + ", (password_hash IS NOT NULL) AS has_pw_flag"
        async with self.conn.execute(f"SELECT {cols} FROM users WHERE LOWER(email) = ?", (norm,)) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        if include_password_hash:
            return dict(row)
        d = _safe_user_dict(row)
        if d is not None:
            d["has_password"] = bool(row["has_pw_flag"])
        return d

    async def get_user_by_phone(self, phone_e164: str) -> dict[str, Any] | None:
        async with self.conn.execute(
            f"SELECT {', '.join(SAFE_USER_FIELDS)}, (password_hash IS NOT NULL) AS has_pw_flag FROM users WHERE phone_number = ?",
            (phone_e164,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        d = _safe_user_dict(row)
        if d is not None:
            d["has_password"] = bool(row["has_pw_flag"])
        return d

    async def create_user(
        self,
        *,
        full_name: str,
        email: str | None = None,
        phone_number: str | None = None,
        password_hash: str | None = None,
        email_verified: bool = False,
        phone_verified: bool = False,
        avatar_url: str = "",
    ) -> dict[str, Any]:
        # Strictly hardcode role='USER' on user self-registration paths (never caller-supplied role).
        user_id = _new_id()
        now = now_iso()
        norm_email = email.strip().lower() if email else None
        norm_phone = phone_number.strip() if phone_number else None
        await self.conn.execute(
            """
            INSERT INTO users (
                id, full_name, email, phone_number, password_hash, role, status,
                email_verified, phone_verified, avatar_url, is_founder, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'USER', 'active', ?, ?, ?, 0, ?, ?)
            """,
            (
                user_id,
                full_name.strip(),
                norm_email,
                norm_phone,
                password_hash,
                1 if email_verified else 0,
                1 if phone_verified else 0,
                avatar_url.strip(),
                now,
                now,
            ),
        )
        if norm_email:
            await self.upsert_auth_identity(
                user_id=user_id,
                provider="email",
                provider_subject=norm_email,
                verified=email_verified,
            )
        if norm_phone:
            await self.upsert_auth_identity(
                user_id=user_id,
                provider="phone",
                provider_subject=norm_phone,
                verified=phone_verified,
            )
        await self.conn.commit()
        created = await self.get_user_by_id(user_id)
        assert created is not None
        return created

    async def upsert_auth_identity(
        self,
        *,
        user_id: str,
        provider: str,
        provider_subject: str,
        verified: bool,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = now_iso()
        async with self.conn.execute(
            "SELECT id, user_id FROM auth_identities WHERE provider = ? AND provider_subject = ?",
            (provider, provider_subject),
        ) as cursor:
            existing = await cursor.fetchone()
        if existing is None:
            await self.conn.execute(
                """
                INSERT INTO auth_identities (
                    id, user_id, provider, provider_subject, verified, metadata_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (_new_id(), user_id, provider, provider_subject, 1 if verified else 0, json.dumps(metadata or {}), now, now),
            )
        else:
            if existing["user_id"] != user_id:
                raise ForbiddenError("Identity already linked to a different account.", code="IDENTITY_MISMATCH")
            await self.conn.execute(
                """
                UPDATE auth_identities
                SET verified = ?, metadata_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (1 if verified else 0, json.dumps(metadata or {}), now, existing["id"]),
            )
        await self.conn.commit()

    async def get_user_by_auth_identity(self, provider: str, provider_subject: str) -> dict[str, Any] | None:
        async with self.conn.execute(
            "SELECT user_id FROM auth_identities WHERE provider = ? AND provider_subject = ?",
            (provider, provider_subject),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return await self.get_user_by_id(row["user_id"])

    async def list_user_identities(self, user_id: str) -> list[dict[str, Any]]:
        async with self.conn.execute(
            "SELECT provider, provider_subject, verified, created_at FROM auth_identities WHERE user_id = ? ORDER BY created_at ASC",
            (user_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "provider": r["provider"],
                "subject": r["provider_subject"],
                "verified": bool(r["verified"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    async def update_user_profile(
        self,
        user_id: str,
        *,
        full_name: str | None = None,
        avatar_url: str | None = None,
    ) -> dict[str, Any]:
        existing = await self.get_user_by_id(user_id)
        if existing is None:
            raise ResourceNotFoundError("User", user_id)
        now = now_iso()
        await self.conn.execute(
            "UPDATE users SET full_name = ?, avatar_url = ?, updated_at = ? WHERE id = ?",
            (
                full_name.strip() if full_name and full_name.strip() else existing["full_name"],
                avatar_url.strip() if avatar_url is not None else existing.get("avatar_url", ""),
                now,
                user_id,
            ),
        )
        await self.conn.commit()
        updated = await self.get_user_by_id(user_id)
        assert updated is not None
        return updated

    async def set_user_password(
        self,
        user_id: str,
        password_hash: str,
        *,
        mark_email_verified: bool = False,
    ) -> None:
        now = now_iso()
        if mark_email_verified:
            await self.conn.execute(
                "UPDATE users SET password_hash = ?, email_verified = 1, failed_login_attempts = 0, locked_until = NULL, updated_at = ? WHERE id = ?",
                (password_hash, now, user_id),
            )
            await self.conn.execute(
                "UPDATE auth_identities SET verified = 1, updated_at = ? WHERE user_id = ? AND provider = 'email'",
                (now, user_id),
            )
        else:
            await self.conn.execute(
                "UPDATE users SET password_hash = ?, failed_login_attempts = 0, locked_until = NULL, updated_at = ? WHERE id = ?",
                (password_hash, now, user_id),
            )
        await self.conn.commit()

    async def mark_email_verified(self, user_id: str, email: str) -> None:
        now = now_iso()
        await self.conn.execute(
            "UPDATE users SET email_verified = 1, updated_at = ? WHERE id = ?",
            (now, user_id),
        )
        await self.upsert_auth_identity(
            user_id=user_id,
            provider="email",
            provider_subject=email.strip().lower(),
            verified=True,
        )

    async def mark_phone_verified(self, user_id: str, phone_e164: str) -> None:
        now = now_iso()
        await self.conn.execute(
            "UPDATE users SET phone_verified = 1, updated_at = ? WHERE id = ?",
            (now, user_id),
        )
        await self.upsert_auth_identity(
            user_id=user_id,
            provider="phone",
            provider_subject=phone_e164.strip(),
            verified=True,
        )

    async def record_failed_login(self, user_id: str, *, max_attempts: int = 5, lock_seconds: int = 900) -> int:
        async with self.conn.execute(
            "SELECT failed_login_attempts FROM users WHERE id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return 0
        attempts = int(row["failed_login_attempts"] or 0) + 1
        locked_until = future_iso(lock_seconds) if attempts >= max_attempts else None
        await self.conn.execute(
            "UPDATE users SET failed_login_attempts = ?, locked_until = ?, updated_at = ? WHERE id = ?",
            (attempts, locked_until, now_iso(), user_id),
        )
        await self.conn.commit()
        return attempts

    async def record_successful_login(self, user_id: str) -> None:
        now = now_iso()
        await self.conn.execute(
            "UPDATE users SET failed_login_attempts = 0, locked_until = NULL, last_login_at = ?, updated_at = ? WHERE id = ?",
            (now, now, user_id),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Verification Codes & OTPs (Cooldown + Attempt Limits + Expiry)
    # ------------------------------------------------------------------

    async def prepare_verification_code(
        self,
        *,
        secret_key: str,
        user_id: str | None,
        target: str,
        channel: str,
        purpose: str,
        ttl_seconds: int = 600,
        cooldown_seconds: int = 60,
        hourly_cap: int = 5,
        max_attempts: int = 5,
    ) -> str:
        norm_target = target.strip().lower()
        now = datetime.now(timezone.utc)
        now_str = now.isoformat()
        hour_ago = (now - timedelta(hours=1)).isoformat()

        async with self.conn.execute(
            """
            SELECT created_at FROM verification_codes
            WHERE target = ? AND channel = ? AND purpose = ? AND created_at >= ?
            ORDER BY created_at DESC
            """,
            (norm_target, channel, purpose, hour_ago),
        ) as cursor:
            recent = await cursor.fetchall()

        if recent:
            latest_dt = datetime.fromisoformat(recent[0]["created_at"])
            elapsed = (now - latest_dt).total_seconds()
            if elapsed < cooldown_seconds:
                wait_sec = max(1, int(cooldown_seconds - elapsed))
                raise AuraError(
                    f"Please wait {wait_sec} seconds before requesting another verification code.",
                    code="RESEND_COOLDOWN_ACTIVE",
                    status_code=429,
                )
            if len(recent) >= hourly_cap:
                raise AuraError(
                    "Hourly verification code limit reached. Please try again later.",
                    code="OTP_HOURLY_LIMIT_EXCEEDED",
                    status_code=429,
                )

        # Invalidate prior unused codes for the same target/purpose
        await self.conn.execute(
            """
            UPDATE verification_codes SET consumed_at = ?
            WHERE target = ? AND channel = ? AND purpose = ? AND consumed_at IS NULL
            """,
            (now_str, norm_target, channel, purpose),
        )

        raw_code = generate_numeric_otp(6)
        code_hash = hash_verification_code(secret_key, target=norm_target, purpose=purpose, code=raw_code)
        expires_str = (now + timedelta(seconds=ttl_seconds)).isoformat()
        await self.conn.execute(
            """
            INSERT INTO verification_codes (
                id, user_id, target, channel, purpose, code_hash, attempts, max_attempts, expires_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (_new_id(), user_id, norm_target, channel, purpose, code_hash, max_attempts, expires_str, now_str),
        )
        await self.conn.commit()
        return raw_code

    async def rollback_latest_verification_code(self, *, target: str, channel: str, purpose: str) -> None:
        """Delete unconsumed latest code when external SMS/Email dispatch fails so user isn't penalized by cooldown."""
        norm_target = target.strip().lower()
        async with self.conn.execute(
            """
            SELECT id FROM verification_codes
            WHERE target = ? AND channel = ? AND purpose = ? AND consumed_at IS NULL
            ORDER BY created_at DESC LIMIT 1
            """,
            (norm_target, channel, purpose),
        ) as cursor:
            row = await cursor.fetchone()
        if row is not None:
            await self.conn.execute("DELETE FROM verification_codes WHERE id = ?", (row["id"],))
            await self.conn.commit()

    async def verify_and_consume_code(
        self,
        *,
        secret_key: str,
        target: str,
        channel: str,
        purpose: str,
        submitted_code: str,
    ) -> dict[str, Any]:
        norm_target = target.strip().lower()
        now_str = now_iso()
        async with self.conn.execute(
            """
            SELECT * FROM verification_codes
            WHERE target = ? AND channel = ? AND purpose = ? AND consumed_at IS NULL
            ORDER BY created_at DESC LIMIT 1
            """,
            (norm_target, channel, purpose),
        ) as cursor:
            row = await cursor.fetchone()

        if row is None:
            raise AuraError(
                "No active verification code found. Please request a new code.",
                code="VERIFICATION_CODE_MISSING",
                status_code=400,
            )

        if row["expires_at"] <= now_str:
            await self.conn.execute("UPDATE verification_codes SET consumed_at = ? WHERE id = ?", (now_str, row["id"]))
            await self.conn.commit()
            raise AuraError("Verification code has expired. Please request a new one.", code="VERIFICATION_CODE_EXPIRED", status_code=400)

        attempts = int(row["attempts"] or 0)
        max_attempts = int(row["max_attempts"] or 5)
        if attempts >= max_attempts:
            await self.conn.execute("UPDATE verification_codes SET consumed_at = ? WHERE id = ?", (now_str, row["id"]))
            await self.conn.commit()
            raise AuraError(
                "Maximum verification attempts exceeded. Please request a new code.",
                code="VERIFICATION_ATTEMPTS_EXCEEDED",
                status_code=429,
            )

        new_attempts = attempts + 1
        await self.conn.execute(
            "UPDATE verification_codes SET attempts = ? WHERE id = ?",
            (new_attempts, row["id"]),
        )
        await self.conn.commit()

        matched = verify_verification_code(
            secret_key,
            target=norm_target,
            purpose=purpose,
            submitted_code=(submitted_code or "").strip(),
            expected_hash=row["code_hash"],
        )
        if not matched:
            remaining = max(0, max_attempts - new_attempts)
            if remaining == 0:
                await self.conn.execute("UPDATE verification_codes SET consumed_at = ? WHERE id = ?", (now_str, row["id"]))
                await self.conn.commit()
            raise AuraError(
                f"Invalid verification code ({remaining} attempt{'s' if remaining != 1 else ''} remaining).",
                code="INVALID_VERIFICATION_CODE",
                status_code=400,
            )

        await self.conn.execute("UPDATE verification_codes SET consumed_at = ? WHERE id = ?", (now_str, row["id"]))
        await self.conn.commit()
        return dict(row)

    async def prepare_password_reset_token(
        self,
        *,
        user_id: str,
        email: str,
        ttl_seconds: int = 900,
        cooldown_seconds: int = 60,
        hourly_cap: int = 5,
    ) -> str:
        norm_email = email.strip().lower()
        now = datetime.now(timezone.utc)
        now_str = now.isoformat()
        hour_ago = (now - timedelta(hours=1)).isoformat()

        async with self.conn.execute(
            """
            SELECT created_at FROM verification_codes
            WHERE target = ? AND channel = 'email' AND purpose = 'password_reset' AND created_at >= ?
            ORDER BY created_at DESC
            """,
            (norm_email, hour_ago),
        ) as cursor:
            recent = await cursor.fetchall()

        if recent:
            latest_dt = datetime.fromisoformat(recent[0]["created_at"])
            elapsed = (now - latest_dt).total_seconds()
            if elapsed < cooldown_seconds:
                wait_sec = max(1, int(cooldown_seconds - elapsed))
                raise AuraError(
                    f"Please wait {wait_sec} seconds before requesting another password reset email.",
                    code="RESEND_COOLDOWN_ACTIVE",
                    status_code=429,
                )
            if len(recent) >= hourly_cap:
                raise AuraError(
                    "Hourly password reset limit reached. Please try again later.",
                    code="OTP_HOURLY_LIMIT_EXCEEDED",
                    status_code=429,
                )

        await self.conn.execute(
            """
            UPDATE verification_codes SET consumed_at = ?
            WHERE target = ? AND channel = 'email' AND purpose = 'password_reset' AND consumed_at IS NULL
            """,
            (now_str, norm_email),
        )

        raw_token = generate_opaque_token(32)
        token_hash = hash_token(raw_token)
        expires_str = (now + timedelta(seconds=ttl_seconds)).isoformat()
        await self.conn.execute(
            """
            INSERT INTO verification_codes (
                id, user_id, target, channel, purpose, code_hash, attempts, max_attempts, expires_at, created_at
            )
            VALUES (?, ?, ?, 'email', 'password_reset', ?, 0, 5, ?, ?)
            """,
            (_new_id(), user_id, norm_email, token_hash, expires_str, now_str),
        )
        await self.conn.commit()
        return raw_token

    async def verify_and_consume_password_reset_token(self, raw_token: str) -> dict[str, Any]:
        token_hash = hash_token((raw_token or "").strip())
        now_str = now_iso()
        async with self.conn.execute(
            """
            SELECT * FROM verification_codes
            WHERE code_hash = ? AND channel = 'email' AND purpose = 'password_reset' AND consumed_at IS NULL
            ORDER BY created_at DESC LIMIT 1
            """,
            (token_hash,),
        ) as cursor:
            row = await cursor.fetchone()

        if row is None:
            raise AuraError(
                "Invalid or already used password reset link.",
                code="INVALID_RESET_TOKEN",
                status_code=400,
            )
        if row["expires_at"] <= now_str:
            await self.conn.execute("UPDATE verification_codes SET consumed_at = ? WHERE id = ?", (now_str, row["id"]))
            await self.conn.commit()
            raise AuraError(
                "Password reset link has expired. Please request a new reset email.",
                code="RESET_TOKEN_EXPIRED",
                status_code=400,
            )

        await self.conn.execute("UPDATE verification_codes SET consumed_at = ? WHERE id = ?", (now_str, row["id"]))
        await self.conn.commit()
        return dict(row)

    # ------------------------------------------------------------------
    # Sessions (HTTP-only Opaque Cookie + Refresh-Token Rotation + Double-Submit CSRF)
    # ------------------------------------------------------------------

    async def create_session(
        self,
        *,
        user_id: str,
        is_admin_session: bool = False,
        ttl_hours: int | None = None,
        access_ttl_minutes: int = 60,
        refresh_ttl_days: int = 30,
        ip_address: str = "",
        user_agent: str = "",
    ) -> tuple[str, str, str, dict[str, Any]]:
        raw_session_token = generate_opaque_token(32)
        raw_refresh_token = generate_opaque_token(32)
        raw_csrf_token = generate_opaque_token(24)
        token_hash = hash_token(raw_session_token)
        refresh_hash = hash_token(raw_refresh_token)
        csrf_hash = hash_token(raw_csrf_token)
        session_id = _new_id()
        now = now_iso()
        access_seconds = max(60, (ttl_hours * 3600) if ttl_hours is not None else access_ttl_minutes * 60)
        refresh_seconds = max(access_seconds, refresh_ttl_days * 86400)
        expires_at = future_iso(access_seconds)
        refresh_expires_at = future_iso(refresh_seconds)

        await self.conn.execute(
            """
            INSERT INTO sessions (
                id, user_id, token_hash, refresh_token_hash, prev_refresh_token_hash, csrf_token_hash, is_admin_session,
                ip_address, user_agent, expires_at, refresh_expires_at, rotated_at, last_seen_at, created_at
            )
            VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                session_id,
                user_id,
                token_hash,
                refresh_hash,
                csrf_hash,
                1 if is_admin_session else 0,
                ip_address[:120],
                user_agent[:260],
                expires_at,
                refresh_expires_at,
                now,
                now,
            ),
        )
        await self.conn.commit()
        return (
            raw_session_token,
            raw_refresh_token,
            raw_csrf_token,
            {
                "id": session_id,
                "expires_at": expires_at,
                "refresh_expires_at": refresh_expires_at,
                "is_admin_session": is_admin_session,
            },
        )

    async def get_session_and_user(self, raw_session_token: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        if not raw_session_token:
            return None
        token_hash = hash_token(raw_session_token)
        now = now_iso()
        async with self.conn.execute(
            """
            SELECT s.id AS s_id, s.user_id AS s_user_id, s.csrf_token_hash AS s_csrf_hash,
                   s.is_admin_session AS s_admin, s.expires_at AS s_expires_at,
                   s.revoked_at AS s_revoked_at, s.last_seen_at AS s_last_seen_at,
                   u.*, (u.password_hash IS NOT NULL) AS has_pw_flag
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            LIMIT 1
            """,
            (token_hash,),
        ) as cursor:
            row = await cursor.fetchone()

        if row is None:
            return None
        if row["s_revoked_at"] is not None or row["s_expires_at"] <= now:
            return None

        user_dict = _safe_user_dict(row)
        assert user_dict is not None
        user_dict["has_password"] = bool(row["has_pw_flag"])
        session_dict = {
            "id": row["s_id"],
            "user_id": row["s_user_id"],
            "csrf_token_hash": row["s_csrf_hash"],
            "is_admin_session": bool(row["s_admin"]),
            "expires_at": row["s_expires_at"],
        }

        should_touch_last_seen = True
        prev_seen_raw = row["s_last_seen_at"]
        if prev_seen_raw:
            try:
                prev_dt = datetime.fromisoformat(str(prev_seen_raw).replace("Z", "+00:00"))
                if prev_dt.tzinfo is None:
                    prev_dt = prev_dt.replace(tzinfo=timezone.utc)
                if (datetime.now(timezone.utc) - prev_dt).total_seconds() < _SESSION_LAST_SEEN_UPDATE_INTERVAL_SECONDS:
                    should_touch_last_seen = False
            except ValueError:
                should_touch_last_seen = True

        if should_touch_last_seen:
            await self.conn.execute("UPDATE sessions SET last_seen_at = ? WHERE id = ?", (now, row["s_id"]))
            await self.conn.commit()
        return session_dict, user_dict

    async def rotate_refresh_session(
        self,
        raw_refresh_token: str,
        *,
        ip_address: str = "",
        user_agent: str = "",
        access_ttl_minutes: int = 60,
        refresh_ttl_days: int = 30,
    ) -> tuple[str, str, str, dict[str, Any], dict[str, Any]] | None:
        if not raw_refresh_token:
            return None
        incoming_hash = hash_token(raw_refresh_token)
        now = now_iso()

        # Replay / reuse check against previously rotated refresh tokens
        async with self.conn.execute(
            "SELECT id, user_id FROM sessions WHERE prev_refresh_token_hash = ? LIMIT 1",
            (incoming_hash,),
        ) as replay_cur:
            replay_row = await replay_cur.fetchone()
        if replay_row is not None:
            await self.conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (now, replay_row["id"]),
            )
            await self.log_system_event(
                level="SECURITY",
                category="auth",
                message="Refresh token replay attempt detected; session family revoked.",
                user_id=replay_row["user_id"],
                status_code=401,
                path="/api/auth/refresh",
            )
            return None

        async with self.conn.execute(
            """
            SELECT s.id AS s_id, s.revoked_at AS s_revoked_at, s.refresh_expires_at AS s_refresh_expires_at,
                   s.ip_address AS s_ip_address, s.user_agent AS s_user_agent,
                   u.*, (u.password_hash IS NOT NULL) AS has_pw_flag
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.refresh_token_hash = ?
            LIMIT 1
            """,
            (incoming_hash,),
        ) as cursor:
            row = await cursor.fetchone()

        if row is None or row["s_revoked_at"] is not None:
            return None
        if not row["s_refresh_expires_at"] or row["s_refresh_expires_at"] <= now:
            return None

        user_dict = _safe_user_dict(row)
        assert user_dict is not None
        if user_dict.get("status") != "active":
            return None
        user_dict["has_password"] = bool(row["has_pw_flag"])

        new_session = generate_opaque_token(32)
        new_refresh = generate_opaque_token(32)
        new_csrf = generate_opaque_token(24)
        new_expires = future_iso(max(60, access_ttl_minutes * 60))
        new_refresh_expires = future_iso(max(3600, refresh_ttl_days * 86400))
        is_admin = user_dict.get("role") in ("ADMIN", "SUPER_ADMIN")

        await self.conn.execute(
            """
            UPDATE sessions
            SET token_hash = ?,
                refresh_token_hash = ?,
                prev_refresh_token_hash = ?,
                csrf_token_hash = ?,
                is_admin_session = ?,
                expires_at = ?,
                refresh_expires_at = ?,
                rotated_at = ?,
                last_seen_at = ?,
                ip_address = ?,
                user_agent = ?
            WHERE id = ?
            """,
            (
                hash_token(new_session),
                hash_token(new_refresh),
                incoming_hash,
                hash_token(new_csrf),
                1 if is_admin else 0,
                new_expires,
                new_refresh_expires,
                now,
                now,
                ip_address[:120] or row["s_ip_address"],
                user_agent[:260] or row["s_user_agent"],
                row["s_id"],
            ),
        )
        await self.conn.commit()

        sess_meta = {
            "id": row["s_id"],
            "user_id": user_dict["id"],
            "csrf_token_hash": hash_token(new_csrf),
            "is_admin_session": is_admin,
            "expires_at": new_expires,
            "refresh_expires_at": new_refresh_expires,
        }
        return new_session, new_refresh, new_csrf, sess_meta, user_dict

    async def list_user_sessions(
        self,
        user_id: str,
        *,
        current_session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        now = now_iso()
        async with self.conn.execute(
            """
            SELECT id, ip_address, user_agent, is_admin_session, expires_at, refresh_expires_at, last_seen_at, created_at
            FROM sessions
            WHERE user_id = ? AND revoked_at IS NULL AND COALESCE(refresh_expires_at, expires_at) > ?
            ORDER BY last_seen_at DESC
            LIMIT 25
            """,
            (user_id, now),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "id": r["id"],
                "ip_address": r["ip_address"] or "unknown",
                "user_agent": r["user_agent"] or "Browser session",
                "is_admin_session": bool(r["is_admin_session"]),
                "expires_at": r["refresh_expires_at"] or r["expires_at"],
                "last_seen_at": r["last_seen_at"],
                "created_at": r["created_at"],
                "is_current": bool(current_session_id and r["id"] == current_session_id),
            }
            for r in rows
        ]

    async def revoke_user_session_by_id(self, user_id: str, session_id: str) -> bool:
        cursor = await self.conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            (now_iso(), session_id, user_id),
        )
        await self.conn.commit()
        return (cursor.rowcount or 0) > 0

    async def revoke_session(self, raw_session_token: str, raw_refresh_token: str = "") -> None:
        now = now_iso()
        if raw_session_token:
            await self.conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (now, hash_token(raw_session_token)),
            )
        if raw_refresh_token:
            await self.conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE refresh_token_hash = ? AND revoked_at IS NULL",
                (now, hash_token(raw_refresh_token)),
            )
        await self.conn.commit()

    async def revoke_all_user_sessions(self, user_id: str) -> None:
        await self.conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (now_iso(), user_id),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # History, Usage & Audit Logs
    # ------------------------------------------------------------------

    async def log_login_attempt(
        self,
        *,
        user_id: str | None,
        identifier: str,
        auth_method: str,
        success: bool,
        failure_reason: str = "",
        ip_address: str = "",
        user_agent: str = "",
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO login_history (
                id, user_id, identifier, auth_method, success, failure_reason, ip_address, user_agent, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _new_id(),
                user_id,
                identifier[:160],
                auth_method,
                1 if success else 0,
                failure_reason[:240],
                ip_address[:120],
                user_agent[:260],
                now_iso(),
            ),
        )
        await self.conn.commit()

    async def list_user_login_history(self, user_id: str, *, limit: int = 15) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT id, identifier, auth_method, success, failure_reason, ip_address, user_agent, created_at
            FROM login_history
            WHERE user_id = ?
            ORDER BY created_at DESC LIMIT ?
            """,
            (user_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [{**dict(r), "success": bool(r["success"])} for r in rows]

    async def log_admin_action(
        self,
        *,
        actor_user_id: str | None,
        actor_email: str,
        action: str,
        target_type: str = "",
        target_id: str = "",
        details: dict[str, Any] | None = None,
        ip_address: str = "",
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO admin_audit_logs (
                id, actor_user_id, actor_email, action, target_type, target_id, details_json, ip_address, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _new_id(),
                actor_user_id,
                actor_email[:160],
                action[:80],
                target_type[:60],
                target_id[:120],
                json.dumps(details or {}, ensure_ascii=False),
                ip_address[:120],
                now_iso(),
            ),
        )
        await self.conn.commit()

    async def list_admin_audit_logs(self, *, search: str | None = None, limit: int = 80) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if search and search.strip():
            pat = f"%{search.strip()}%"
            clauses.append("(action LIKE ? OR actor_email LIKE ? OR target_type LIKE ? OR target_id LIKE ?)")
            params.extend([pat, pat, pat, pat])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        async with self.conn.execute(
            f"SELECT * FROM admin_audit_logs {where} ORDER BY created_at DESC LIMIT ?",
            tuple(params),
        ) as cursor:
            rows = await cursor.fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d.pop("details_json", "{}") or "{}")
            except json.JSONDecodeError:
                d["details"] = {}
            out.append(d)
        return out

    async def log_ai_usage(
        self,
        *,
        user_id: str | None,
        conversation_id: str | None = None,
        agent_id: str = "conversational",
        provider: str = "groq",
        model: str = "",
        feature: str = "chat",
        success: bool = True,
        error_code: str = "",
        latency_ms: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO ai_usage_logs (
                id, user_id, conversation_id, agent_id, provider, model, feature,
                success, error_code, latency_ms, prompt_tokens, completion_tokens, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _new_id(),
                user_id,
                conversation_id,
                agent_id,
                provider,
                model,
                feature,
                1 if success else 0,
                error_code[:80],
                max(0, int(latency_ms)),
                max(0, int(prompt_tokens)),
                max(0, int(completion_tokens)),
                now_iso(),
            ),
        )
        await self.conn.commit()

    async def log_system_event(
        self,
        *,
        level: str = "INFO",
        category: str = "system",
        message: str,
        user_id: str | None = None,
        status_code: int = 200,
        path: str = "",
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO system_events (id, level, category, message, user_id, status_code, path, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (_new_id(), level, category, message[:500], user_id, status_code, path[:180], now_iso()),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Admin Analytics, User Management & Privacy-Safe Data Inspection
    # ------------------------------------------------------------------

    async def get_user_workspace_counts(self, user_id: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for key, sql in (
            ("conversations", "SELECT COUNT(*) FROM conversations WHERE user_id = ?"),
            ("documents", "SELECT COUNT(*) FROM documents WHERE user_id = ?"),
            ("memories", "SELECT COUNT(*) FROM memories WHERE user_id = ?"),
            ("tasks", "SELECT COUNT(*) FROM productivity_items WHERE user_id = ?"),
            ("research_reports", "SELECT COUNT(*) FROM research_reports WHERE user_id = ?"),
        ):
            async with self.conn.execute(sql, (user_id,)) as c:
                row = await c.fetchone()
            counts[key] = int(row[0]) if row else 0
        return counts

    async def get_admin_overview_stats(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        d7 = (now - timedelta(days=7)).isoformat()
        d30 = (now - timedelta(days=30)).isoformat()
        d1 = (now - timedelta(days=1)).isoformat()

        async with self.conn.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE status != 'deleted') AS total_users,
                COUNT(*) FILTER (WHERE status = 'active') AS active_users,
                COUNT(*) FILTER (WHERE status = 'suspended') AS suspended_users,
                COUNT(*) FILTER (WHERE email_verified = 1 OR phone_verified = 1) AS verified_accounts,
                COUNT(*) FILTER (WHERE created_at >= ? AND status != 'deleted') AS new_7d,
                COUNT(*) FILTER (WHERE created_at >= ? AND status != 'deleted') AS new_30d,
                COUNT(*) FILTER (WHERE last_login_at >= ? AND status = 'active') AS active_24h
            FROM users
            """,
            (d7, d30, d1),
        ) as c:
            u = await c.fetchone()

        async with self.conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM conversations) AS total_conversations,
                (SELECT COUNT(*) FROM messages) AS total_messages,
                (SELECT COUNT(*) FROM documents) AS total_documents,
                (SELECT COALESCE(SUM(size_bytes), 0) FROM documents) AS total_doc_bytes,
                (SELECT COUNT(*) FROM research_reports) AS total_research_reports,
                (SELECT COUNT(*) FROM ai_usage_logs WHERE feature LIKE 'voice%') AS total_voice_requests,
                (SELECT COUNT(*) FROM ai_usage_logs WHERE created_at >= ?) AS usage_24h,
                (SELECT COUNT(*) FROM ai_usage_logs WHERE created_at >= ?) AS usage_30d
            """,
            (d1, d30),
        ) as c:
            plat = await c.fetchone()

        # 14-day daily activity chart series
        daily_series: list[dict[str, Any]] = []
        for offset in range(13, -1, -1):
            day_dt = (now - timedelta(days=offset)).date()
            day_prefix = day_dt.isoformat()
            async with self.conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM users WHERE substr(created_at, 1, 10) = ? AND status != 'deleted') AS regs,
                    (SELECT COUNT(*) FROM ai_usage_logs WHERE substr(created_at, 1, 10) = ?) +
                    (SELECT COUNT(*) FROM messages WHERE role = 'assistant' AND substr(created_at, 1, 10) = ?) AS reqs
                """,
                (day_prefix, day_prefix, day_prefix),
            ) as c:
                row = await c.fetchone()
            daily_series.append(
                {
                    "label": day_dt.strftime("%b %d"),
                    "date": day_prefix,
                    "registrations": int(row["regs"] or 0),
                    "requests": int(row["reqs"] or 0),
                }
            )

        # 6-month monthly chart series
        monthly_series: list[dict[str, Any]] = []
        cur_year, cur_month = now.year, now.month
        months: list[tuple[int, int]] = []
        for m_back in range(5, -1, -1):
            m = cur_month - m_back
            y = cur_year
            while m <= 0:
                m += 12
                y -= 1
            months.append((y, m))
        for y, m in months:
            ym = f"{y:04d}-{m:02d}"
            async with self.conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM users WHERE substr(created_at, 1, 7) = ? AND status != 'deleted') AS regs,
                    (SELECT COUNT(*) FROM ai_usage_logs WHERE substr(created_at, 1, 7) = ?) +
                    (SELECT COUNT(*) FROM messages WHERE role = 'assistant' AND substr(created_at, 1, 7) = ?) AS reqs
                """,
                (ym, ym, ym),
            ) as c:
                row = await c.fetchone()
            monthly_series.append(
                {
                    "label": datetime(y, m, 1, tzinfo=timezone.utc).strftime("%b %Y"),
                    "month": ym,
                    "registrations": int(row["regs"] or 0),
                    "requests": int(row["reqs"] or 0),
                }
            )

        return {
            "total_users": int(u["total_users"] or 0),
            "active_users": int(u["active_users"] or 0),
            "suspended_users": int(u["suspended_users"] or 0),
            "verified_accounts": int(u["verified_accounts"] or 0),
            "new_registrations_7d": int(u["new_7d"] or 0),
            "new_registrations_30d": int(u["new_30d"] or 0),
            "active_users_24h": int(u["active_24h"] or 0),
            "daily_requests": int(plat["usage_24h"] or 0),
            "monthly_requests": int(plat["usage_30d"] or 0),
            "total_conversations": int(plat["total_conversations"] or 0),
            "total_messages": int(plat["total_messages"] or 0),
            "total_documents": int(plat["total_documents"] or 0),
            "total_doc_bytes": int(plat["total_doc_bytes"] or 0),
            "total_research_reports": int(plat["total_research_reports"] or 0),
            "total_voice_requests": int(plat["total_voice_requests"] or 0),
            "daily_series": daily_series,
            "monthly_series": monthly_series,
        }

    async def list_admin_users(
        self,
        *,
        search: str | None = None,
        role: str | None = None,
        status: str | None = None,
        verified: bool | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["status != 'deleted'"]
        params: list[Any] = []
        if search and search.strip():
            pat = f"%{search.strip()}%"
            clauses.append("(full_name LIKE ? OR email LIKE ? OR phone_number LIKE ?)")
            params.extend([pat, pat, pat])
        if role:
            clauses.append("role = ?")
            params.append(role)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if verified is True:
            clauses.append("(email_verified = 1 OR phone_verified = 1)")
        elif verified is False:
            clauses.append("email_verified = 0 AND phone_verified = 0")

        where = f"WHERE {' AND '.join(clauses)}"
        params.append(limit)
        async with self.conn.execute(
            f"""
            SELECT {', '.join(SAFE_USER_FIELDS)},
                   (SELECT COUNT(*) FROM conversations c WHERE c.user_id = users.id) AS conv_count,
                   (SELECT COUNT(*) FROM documents d WHERE d.user_id = users.id) AS doc_count
            FROM users
            {where}
            ORDER BY is_founder DESC, created_at DESC
            LIMIT ?
            """,
            tuple(params),
        ) as cursor:
            rows = await cursor.fetchall()

        out: list[dict[str, Any]] = []
        for r in rows:
            d = _safe_user_dict(r)
            assert d is not None
            d["conversation_count"] = int(r["conv_count"] or 0)
            d["document_count"] = int(r["doc_count"] or 0)
            out.append(d)
        return out

    async def get_admin_user_detail(self, user_id: str) -> dict[str, Any]:
        user = await self.get_user_by_id(user_id)
        if user is None or user["status"] == "deleted":
            raise ResourceNotFoundError("User", user_id)
        counts = await self.get_user_workspace_counts(user_id)
        identities = await self.list_user_identities(user_id)
        logins = await self.list_user_login_history(user_id, limit=10)
        return {
            "user": user,
            "workspace_counts": counts,
            "identities": identities,
            "recent_logins": logins,
        }

    async def admin_update_user_status(self, user_id: str, new_status: str) -> dict[str, Any]:
        target = await self.get_user_by_id(user_id)
        if target is None or target["status"] == "deleted":
            raise ResourceNotFoundError("User", user_id)
        if target["is_founder"]:
            raise ForbiddenError("The designated Founder SUPER_ADMIN account cannot be suspended or deactivated.")
        await self.conn.execute(
            "UPDATE users SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now_iso(), user_id),
        )
        if new_status != "active":
            await self.revoke_all_user_sessions(user_id)
        await self.conn.commit()
        updated = await self.get_user_by_id(user_id)
        assert updated is not None
        return updated

    async def admin_update_user_role(self, user_id: str, new_role: str) -> dict[str, Any]:
        target = await self.get_user_by_id(user_id)
        if target is None or target["status"] == "deleted":
            raise ResourceNotFoundError("User", user_id)
        if target["is_founder"] and new_role != "SUPER_ADMIN":
            raise ForbiddenError("The designated Founder SUPER_ADMIN role cannot be modified.")
        if new_role not in ("USER", "ADMIN", "SUPER_ADMIN"):
            raise AuraError("Invalid role specified.", code="INVALID_ROLE", status_code=400)
        await self.conn.execute(
            "UPDATE users SET role = ?, updated_at = ? WHERE id = ?",
            (new_role, now_iso(), user_id),
        )
        await self.conn.commit()
        updated = await self.get_user_by_id(user_id)
        assert updated is not None
        return updated

    async def admin_delete_user(self, user_id: str) -> dict[str, Any]:
        target = await self.get_user_by_id(user_id)
        if target is None or target["status"] == "deleted":
            raise ResourceNotFoundError("User", user_id)
        if target["is_founder"]:
            raise ForbiddenError("The designated Founder SUPER_ADMIN account cannot be deleted.")
        await self.revoke_all_user_sessions(user_id)
        await self.conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        await self.conn.commit()
        return target

    async def get_admin_ai_analytics(self) -> dict[str, Any]:
        async with self.conn.execute(
            """
            SELECT provider,
                   COUNT(*) AS requests,
                   COUNT(*) FILTER (WHERE success = 0) AS failures,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
                   COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens
            FROM ai_usage_logs
            GROUP BY provider
            ORDER BY requests DESC
            """
        ) as c:
            provider_rows = [
                {
                    "provider": r["provider"],
                    "requests": int(r["requests"] or 0),
                    "failures": int(r["failures"] or 0),
                    "avg_latency_ms": float(r["avg_latency_ms"] or 0.0),
                    "total_tokens": int(r["total_tokens"] or 0),
                }
                for r in await c.fetchall()
            ]

        async with self.conn.execute(
            """
            SELECT provider, model, feature,
                   COUNT(*) AS requests,
                   COUNT(*) FILTER (WHERE success = 0) AS failures,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
                   COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens
            FROM ai_usage_logs
            GROUP BY provider, model, feature
            ORDER BY requests DESC LIMIT 30
            """
        ) as c:
            model_rows = [
                {
                    "provider": r["provider"],
                    "model": r["model"],
                    "feature": r["feature"],
                    "requests": int(r["requests"] or 0),
                    "failures": int(r["failures"] or 0),
                    "avg_latency_ms": float(r["avg_latency_ms"] or 0.0),
                    "total_tokens": int(r["total_tokens"] or 0),
                }
                for r in await c.fetchall()
            ]

        async with self.conn.execute(
            """
            SELECT feature, COUNT(*) AS requests,
                   COUNT(*) FILTER (WHERE success = 0) AS failures,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency_ms
            FROM ai_usage_logs
            WHERE feature LIKE 'voice%' OR feature = 'research'
            GROUP BY feature
            ORDER BY requests DESC
            """
        ) as c:
            feature_rows = [
                {
                    "feature": r["feature"],
                    "requests": int(r["requests"] or 0),
                    "failures": int(r["failures"] or 0),
                    "avg_latency_ms": float(r["avg_latency_ms"] or 0.0),
                }
                for r in await c.fetchall()
            ]

        async with self.conn.execute(
            """
            SELECT COUNT(*) AS doc_count, COALESCE(SUM(size_bytes), 0) AS doc_bytes,
                   COALESCE(SUM(chunk_count), 0) AS doc_chunks
            FROM documents
            """
        ) as c:
            raw_doc_stats = await c.fetchone()
            doc_stats = {
                "doc_count": int(raw_doc_stats["doc_count"] or 0) if raw_doc_stats else 0,
                "doc_bytes": int(raw_doc_stats["doc_bytes"] or 0) if raw_doc_stats else 0,
                "doc_chunks": int(raw_doc_stats["doc_chunks"] or 0) if raw_doc_stats else 0,
            }

        async with self.conn.execute(
            """
            SELECT mode, COUNT(*) AS count, COUNT(*) FILTER (WHERE is_saved = 1) AS saved_count
            FROM research_reports
            GROUP BY mode
            """
        ) as c:
            research_modes = [
                {
                    "mode": r["mode"],
                    "count": int(r["count"] or 0),
                    "saved_count": int(r["saved_count"] or 0),
                }
                for r in await c.fetchall()
            ]

        return {
            "provider_breakdown": provider_rows,
            "model_breakdown": model_rows,
            "voice_and_research_usage": feature_rows,
            "document_storage": doc_stats,
            "research_by_mode": research_modes,
        }

    async def get_admin_agent_stats(self) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT agent_id,
                   COUNT(*) AS total_runs,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   MAX(created_at) AS last_run_at
            FROM agent_runs
            GROUP BY agent_id
            """
        ) as c:
            rows = await c.fetchall()
        return [
            {
                "agent_id": r["agent_id"],
                "total_runs": int(r["total_runs"] or 0),
                "avg_latency_ms": float(r["avg_latency_ms"] or 0.0),
                "prompt_tokens": int(r["prompt_tokens"] or 0),
                "completion_tokens": int(r["completion_tokens"] or 0),
                "last_run_at": r["last_run_at"],
            }
            for r in rows
        ]

    async def get_admin_system_monitoring(self) -> dict[str, Any]:
        async with self.conn.execute(
            """
            SELECT level, category, message, status_code, path, created_at
            FROM system_events
            ORDER BY created_at DESC LIMIT 40
            """
        ) as c:
            events = [dict(r) for r in await c.fetchall()]

        async with self.conn.execute(
            """
            SELECT identifier, auth_method, failure_reason, ip_address, created_at
            FROM login_history
            WHERE success = 0
            ORDER BY created_at DESC LIMIT 25
            """
        ) as c:
            auth_failures = [dict(r) for r in await c.fetchall()]

        async with self.conn.execute(
            """
            SELECT provider, model, feature, error_code, latency_ms, created_at
            FROM ai_usage_logs
            WHERE success = 0
            ORDER BY created_at DESC LIMIT 25
            """
        ) as c:
            api_errors = [dict(r) for r in await c.fetchall()]

        return {
            "recent_events": events,
            "auth_failures": auth_failures,
            "api_errors": api_errors,
        }

    async def admin_support_inspect_conversation(self, conversation_id: str) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT id, user_id, title, default_agent, model, created_at, updated_at FROM conversations WHERE id = ?",
            (conversation_id,),
        ) as c:
            conv = await c.fetchone()
        if conv is None:
            raise ResourceNotFoundError("Conversation", conversation_id)
        async with self.conn.execute(
            "SELECT id, role, content, agent_id, model, created_at FROM messages WHERE conversation_id = ? ORDER BY created_at ASC LIMIT 200",
            (conversation_id,),
        ) as c:
            msgs = [dict(r) for r in await c.fetchall()]
        return {"conversation": dict(conv), "messages": msgs}

    # ------------------------------------------------------------------
    # Guest Mode Configuration, Atomic Quota Tracking & Analytics
    # ------------------------------------------------------------------

    GUEST_SETTINGS_KEY = "guest_mode"
    DEFAULT_GUEST_ENABLED = True
    DEFAULT_GUEST_REQUEST_LIMIT = 5

    @staticmethod
    def _serialize_guest_session(row: Any, *, effective_limit: int | None = None) -> dict[str, Any]:
        used = max(0, int(row["requests_used"] or 0))
        stored_limit = max(1, int(row["request_limit"] or 5))
        limit_val = max(1, int(effective_limit)) if effective_limit is not None else stored_limit
        remaining = max(0, limit_val - used)
        raw_status = str(row["status"] or "active")
        is_closed = raw_status in ("converted", "revoked")
        exhausted = (not is_closed) and (used >= limit_val or remaining == 0)
        return {
            "id": row["id"],
            "requests_used": used,
            "request_limit": limit_val,
            "remaining": 0 if is_closed else remaining,
            "exhausted": exhausted,
            "status": "exhausted" if exhausted else raw_status,
            "total_tokens": max(0, int(row["total_tokens"] or 0)),
            "last_provider": row["last_provider"],
            "last_model": row["last_model"],
            "converted_user_id": row["converted_user_id"],
            "converted_at": row["converted_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_active_at": row["last_active_at"],
        }

    async def get_guest_config(self) -> dict[str, Any]:
        cache = _get_conn_cache(self.conn)
        now_mono = time.monotonic()
        if cache is not None:
            cached = cache.get("guest_cfg")
            if cached is not None and (now_mono - cached[0]) < _CONFIG_CACHE_TTL_SECONDS:
                return dict(cached[1])
        async with self.conn.execute(
            "SELECT value_json, updated_at FROM app_settings WHERE key = ?",
            (self.GUEST_SETTINGS_KEY,),
        ) as c:
            row = await c.fetchone()
        if row is None:
            result = {
                "enabled": self.DEFAULT_GUEST_ENABLED,
                "request_limit": self.DEFAULT_GUEST_REQUEST_LIMIT,
                "updated_at": None,
            }
        else:
            try:
                parsed = json.loads(row["value_json"] or "{}")
            except json.JSONDecodeError:
                parsed = {}
            enabled = bool(parsed.get("enabled", self.DEFAULT_GUEST_ENABLED))
            try:
                limit_val = int(parsed.get("request_limit", self.DEFAULT_GUEST_REQUEST_LIMIT))
            except (TypeError, ValueError):
                limit_val = self.DEFAULT_GUEST_REQUEST_LIMIT
            limit_val = max(1, min(100, limit_val))
            result = {
                "enabled": enabled,
                "request_limit": limit_val,
                "updated_at": row["updated_at"],
            }
        if cache is not None:
            cache["guest_cfg"] = (now_mono, dict(result))
        return result

    async def update_guest_config(self, *, enabled: bool, request_limit: int) -> dict[str, Any]:
        now = now_iso()
        safe_limit = max(1, min(100, int(request_limit)))
        payload = json.dumps({"enabled": bool(enabled), "request_limit": safe_limit})
        await self.conn.execute(
            """
            INSERT INTO app_settings (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT (key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (self.GUEST_SETTINGS_KEY, payload, now),
        )
        await self.conn.commit()
        result = {"enabled": bool(enabled), "request_limit": safe_limit, "updated_at": now}
        cache = _get_conn_cache(self.conn)
        if cache is not None:
            cache["guest_cfg"] = (time.monotonic(), dict(result))
        return result

    async def create_guest_session(
        self,
        *,
        raw_token: str,
        request_limit: int,
        ip_hash: str = "",
        user_agent: str = "",
    ) -> dict[str, Any]:
        guest_id = _new_id()
        now = now_iso()
        safe_limit = max(1, min(100, int(request_limit)))
        async with self.conn.execute(
            """
            INSERT INTO guest_sessions (
                id, token_hash, requests_used, request_limit, status, ip_hash, user_agent,
                total_tokens, last_provider, last_model, converted_user_id, converted_at,
                created_at, updated_at, last_active_at
            )
            VALUES (?, ?, 0, ?, 'active', ?, ?, 0, NULL, NULL, NULL, NULL, ?, ?, ?)
            RETURNING *
            """,
            (guest_id, hash_token(raw_token), safe_limit, ip_hash[:128], user_agent[:300], now, now, now),
        ) as c:
            row = await c.fetchone()
        await self.conn.commit()
        assert row is not None
        return self._serialize_guest_session(row, effective_limit=safe_limit)

    async def get_guest_session_by_token(
        self,
        raw_token: str,
        *,
        effective_limit: int | None = None,
    ) -> dict[str, Any] | None:
        cleaned = (raw_token or "").strip()
        if not cleaned:
            return None
        async with self.conn.execute(
            "SELECT * FROM guest_sessions WHERE token_hash = ? LIMIT 1",
            (hash_token(cleaned),),
        ) as c:
            row = await c.fetchone()
        if row is None:
            return None
        return self._serialize_guest_session(row, effective_limit=effective_limit)

    async def count_recent_guest_sessions_by_ip(self, ip_hash: str, *, since_iso: str) -> int:
        if not ip_hash:
            return 0
        async with self.conn.execute(
            "SELECT COUNT(*) FROM guest_sessions WHERE ip_hash = ? AND created_at >= ?",
            (ip_hash[:128], since_iso),
        ) as c:
            row = await c.fetchone()
        return int(row[0] or 0) if row else 0

    async def consume_guest_request_atomic(
        self,
        guest_id: str,
        *,
        effective_limit: int,
        current_guest: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Atomically reserve 1 guest AI request across all providers; returns None if limit reached."""
        now = now_iso()
        safe_limit = max(1, min(100, int(effective_limit)))
        async with self.conn.execute(
            """
            UPDATE guest_sessions
            SET requests_used = requests_used + 1,
                request_limit = ?,
                status = CASE WHEN requests_used + 1 >= ? THEN 'exhausted' ELSE 'active' END,
                updated_at = ?,
                last_active_at = ?
            WHERE id = ?
              AND status IN ('active', 'exhausted')
              AND requests_used < ?
            RETURNING *
            """,
            (safe_limit, safe_limit, now, now, guest_id, safe_limit),
        ) as cursor:
            row = await cursor.fetchone()
        await self.conn.commit()
        if row is None:
            return None
        return self._serialize_guest_session(row, effective_limit=safe_limit)

    async def refund_guest_request(self, guest_id: str, *, effective_limit: int) -> None:
        """Refund a reserved request if upstream AI failed before delivering any tokens."""
        now = now_iso()
        safe_limit = max(1, min(100, int(effective_limit)))
        await self.conn.execute(
            """
            UPDATE guest_sessions
            SET requests_used = MAX(0, requests_used - 1),
                status = CASE WHEN MAX(0, requests_used - 1) >= ? THEN 'exhausted' ELSE 'active' END,
                updated_at = ?
            WHERE id = ? AND status IN ('active', 'exhausted')
            """,
            (safe_limit, now, guest_id),
        )
        await self.conn.commit()

    async def record_guest_usage(
        self,
        *,
        guest_id: str,
        provider: str,
        model: str,
        total_tokens: int,
    ) -> None:
        now = now_iso()
        await self.conn.execute(
            """
            UPDATE guest_sessions
            SET total_tokens = total_tokens + ?,
                last_provider = ?,
                last_model = ?,
                updated_at = ?,
                last_active_at = ?
            WHERE id = ?
            """,
            (max(0, int(total_tokens)), (provider or "")[:40], (model or "")[:120], now, now, guest_id),
        )
        await self.conn.commit()

    async def convert_guest_session_to_user(self, raw_token: str, user_id: str) -> bool:
        """Mark a guest session converted upon successful registration, email login, or Google OAuth."""
        cleaned = (raw_token or "").strip()
        if not cleaned or not user_id:
            return False
        now = now_iso()
        async with self.conn.execute(
            """
            UPDATE guest_sessions
            SET status = 'converted',
                converted_user_id = ?,
                converted_at = ?,
                updated_at = ?,
                last_active_at = ?
            WHERE token_hash = ? AND status IN ('active', 'exhausted')
            """,
            (user_id, now, now, now, hash_token(cleaned)),
        ) as cursor:
            changed = int(cursor.rowcount or 0)
        await self.conn.commit()
        return changed > 0

    async def get_admin_guest_stats(self) -> dict[str, Any]:
        config = await self.get_guest_config()
        async with self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_sessions,
                COUNT(*) FILTER (WHERE status = 'active') AS active_sessions,
                COUNT(*) FILTER (WHERE status = 'exhausted') AS exhausted_sessions,
                COUNT(*) FILTER (WHERE status = 'converted') AS converted_sessions,
                COUNT(*) FILTER (WHERE status = 'revoked') AS revoked_sessions,
                COALESCE(SUM(requests_used), 0) AS total_requests,
                COALESCE(SUM(total_tokens), 0) AS total_tokens
            FROM guest_sessions
            """
        ) as c:
            summary = await c.fetchone()

        async with self.conn.execute(
            """
            SELECT provider, model, COUNT(*) AS requests,
                   COUNT(*) FILTER (WHERE success = 0) AS failures,
                   COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency_ms
            FROM ai_usage_logs
            WHERE feature = 'guest_chat'
            GROUP BY provider, model
            ORDER BY requests DESC
            LIMIT 20
            """
        ) as c:
            by_provider = [
                {
                    "provider": r["provider"],
                    "model": r["model"],
                    "requests": int(r["requests"] or 0),
                    "failures": int(r["failures"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "avg_latency_ms": float(r["avg_latency_ms"] or 0.0),
                }
                for r in await c.fetchall()
            ]

        async with self.conn.execute(
            """
            SELECT id, requests_used, request_limit, status, total_tokens,
                   last_provider, last_model, converted_user_id, created_at, last_active_at
            FROM guest_sessions
            ORDER BY last_active_at DESC
            LIMIT 20
            """
        ) as c:
            recent_sessions = [dict(r) for r in await c.fetchall()]

        total_sessions = int(summary["total_sessions"] or 0) if summary else 0
        converted_sessions = int(summary["converted_sessions"] or 0) if summary else 0
        conversion_rate = round((converted_sessions / total_sessions) * 100, 1) if total_sessions else 0.0
        return {
            "enabled": config["enabled"],
            "request_limit": config["request_limit"],
            "updated_at": config["updated_at"],
            "total_sessions": total_sessions,
            "active_sessions": int(summary["active_sessions"] or 0) if summary else 0,
            "exhausted_sessions": int(summary["exhausted_sessions"] or 0) if summary else 0,
            "converted_sessions": converted_sessions,
            "revoked_sessions": int(summary["revoked_sessions"] or 0) if summary else 0,
            "total_requests": int(summary["total_requests"] or 0) if summary else 0,
            "total_tokens": int(summary["total_tokens"] or 0) if summary else 0,
            "conversion_rate": conversion_rate,
            "by_provider": by_provider,
            "recent_sessions": recent_sessions,
        }

    # ------------------------------------------------------------------
    # Group E: Authenticated User Token Usage, Quotas & Reservations
    # ------------------------------------------------------------------

    QUOTA_SETTINGS_KEY = "usage_quotas"
    DEFAULT_QUOTA_CONFIG: dict[str, Any] = {
        "enabled": True,
        "user_daily_tokens": 50000,
        "user_monthly_tokens": 500000,
        "admin_exempt": True,
        "admin_daily_tokens": 1000000,
        "admin_monthly_tokens": 10000000,
        "image_token_cost": 4000,
        "research_token_reserve": 2500,
    }

    async def get_quota_config(self) -> dict[str, Any]:
        cache = _get_conn_cache(self.conn)
        now_mono = time.monotonic()
        if cache is not None:
            cached = cache.get("quota_cfg")
            if cached is not None and (now_mono - cached[0]) < _CONFIG_CACHE_TTL_SECONDS:
                return dict(cached[1])
        async with self.conn.execute(
            "SELECT value_json, updated_at FROM app_settings WHERE key = ?",
            (self.QUOTA_SETTINGS_KEY,),
        ) as c:
            row = await c.fetchone()
        parsed: dict[str, Any] = {}
        updated_at: str | None = None
        if row is not None:
            updated_at = row["updated_at"]
            try:
                loaded = json.loads(row["value_json"] or "{}")
                if isinstance(loaded, dict):
                    parsed = loaded
            except json.JSONDecodeError:
                parsed = {}

        def _int_val(key: str, min_v: int, max_v: int) -> int:
            try:
                v = int(parsed.get(key, self.DEFAULT_QUOTA_CONFIG[key]))
            except (TypeError, ValueError):
                v = int(self.DEFAULT_QUOTA_CONFIG[key])
            return max(min_v, min(max_v, v))

        result = {
            "enabled": bool(parsed.get("enabled", self.DEFAULT_QUOTA_CONFIG["enabled"])),
            "user_daily_tokens": _int_val("user_daily_tokens", 100, 50_000_000),
            "user_monthly_tokens": _int_val("user_monthly_tokens", 100, 500_000_000),
            "admin_exempt": bool(parsed.get("admin_exempt", self.DEFAULT_QUOTA_CONFIG["admin_exempt"])),
            "admin_daily_tokens": _int_val("admin_daily_tokens", 1000, 100_000_000),
            "admin_monthly_tokens": _int_val("admin_monthly_tokens", 1000, 1_000_000_000),
            "image_token_cost": _int_val("image_token_cost", 100, 100_000),
            "research_token_reserve": _int_val("research_token_reserve", 100, 100_000),
            "updated_at": updated_at,
        }
        if cache is not None:
            cache["quota_cfg"] = (now_mono, dict(result))
        return result

    async def update_quota_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        current = await self.get_quota_config()
        merged = {
            "enabled": bool(patch.get("enabled", current["enabled"])),
            "user_daily_tokens": max(100, min(50_000_000, int(patch.get("user_daily_tokens", current["user_daily_tokens"])))),
            "user_monthly_tokens": max(100, min(500_000_000, int(patch.get("user_monthly_tokens", current["user_monthly_tokens"])))),
            "admin_exempt": bool(patch.get("admin_exempt", current["admin_exempt"])),
            "admin_daily_tokens": max(1000, min(100_000_000, int(patch.get("admin_daily_tokens", current["admin_daily_tokens"])))),
            "admin_monthly_tokens": max(1000, min(1_000_000_000, int(patch.get("admin_monthly_tokens", current["admin_monthly_tokens"])))),
            "image_token_cost": max(100, min(100_000, int(patch.get("image_token_cost", current["image_token_cost"])))),
            "research_token_reserve": max(100, min(100_000, int(patch.get("research_token_reserve", current["research_token_reserve"])))),
        }
        now = now_iso()
        await self.conn.execute(
            """
            INSERT INTO app_settings (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT (key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (self.QUOTA_SETTINGS_KEY, json.dumps(merged), now),
        )
        await self.conn.commit()
        result = {**merged, "updated_at": now}
        cache = _get_conn_cache(self.conn)
        if cache is not None:
            cache["quota_cfg"] = (time.monotonic(), dict(result))
        return result

    async def get_user_quota_override(self, user_id: str) -> dict[str, Any] | None:
        async with self.conn.execute(
            "SELECT user_id, daily_token_limit, monthly_token_limit, exempt, updated_at FROM user_quota_overrides WHERE user_id = ?",
            (user_id,),
        ) as c:
            row = await c.fetchone()
        if row is None:
            return None
        return {
            "user_id": row["user_id"],
            "daily_token_limit": int(row["daily_token_limit"]) if row["daily_token_limit"] is not None else None,
            "monthly_token_limit": int(row["monthly_token_limit"]) if row["monthly_token_limit"] is not None else None,
            "exempt": bool(row["exempt"]),
            "updated_at": row["updated_at"],
        }

    async def set_user_quota_override(
        self,
        user_id: str,
        *,
        daily_token_limit: int | None = None,
        monthly_token_limit: int | None = None,
        exempt: bool = False,
    ) -> dict[str, Any]:
        existing = await self.get_user_by_id(user_id)
        if existing is None:
            raise ResourceNotFoundError("User", user_id)
        now = now_iso()
        await self.conn.execute(
            """
            INSERT INTO user_quota_overrides (user_id, daily_token_limit, monthly_token_limit, exempt, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (user_id) DO UPDATE SET
                daily_token_limit = excluded.daily_token_limit,
                monthly_token_limit = excluded.monthly_token_limit,
                exempt = excluded.exempt,
                updated_at = excluded.updated_at
            """,
            (
                user_id,
                max(0, int(daily_token_limit)) if daily_token_limit is not None else None,
                max(0, int(monthly_token_limit)) if monthly_token_limit is not None else None,
                1 if exempt else 0,
                now,
            ),
        )
        await self.conn.commit()
        return {
            "user_id": user_id,
            "daily_token_limit": int(daily_token_limit) if daily_token_limit is not None else None,
            "monthly_token_limit": int(monthly_token_limit) if monthly_token_limit is not None else None,
            "exempt": bool(exempt),
            "updated_at": now,
        }

    async def _prune_stale_reservations(self, *, force: bool = False) -> None:
        cache = _get_conn_cache(self.conn)
        now_mono = time.monotonic()
        if not force and cache is not None:
            last_prune = float(cache.get("last_res_prune") or 0.0)
            if last_prune > 0.0 and (now_mono - last_prune) < _RESERVATION_PRUNE_INTERVAL_SECONDS:
                return
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
        await self.conn.execute("DELETE FROM quota_reservations WHERE created_at < ?", (cutoff,))
        await self.conn.commit()
        if cache is not None:
            cache["last_res_prune"] = now_mono

    async def get_user_usage_summary(
        self,
        user_id: str,
        role: str = "USER",
        *,
        include_by_provider: bool = True,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()

        async def _fetch_agg() -> Any:
            async with self.conn.execute(
                """
                SELECT
                    COALESCE(SUM(prompt_tokens), 0) AS total_prompt,
                    COALESCE(SUM(completion_tokens), 0) AS total_completion,
                    COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens,
                    COALESCE(SUM(prompt_tokens + completion_tokens) FILTER (WHERE created_at >= ?), 0) AS daily_tokens,
                    COALESCE(SUM(prompt_tokens + completion_tokens) FILTER (WHERE created_at >= ?), 0) AS monthly_tokens,
                    COUNT(*) AS total_requests,
                    COUNT(*) FILTER (WHERE created_at >= ?) AS daily_requests,
                    COUNT(*) FILTER (WHERE created_at >= ?) AS monthly_requests
                FROM ai_usage_logs
                WHERE user_id = ?
                """,
                (day_start, month_start, day_start, month_start, user_id),
            ) as c:
                return await c.fetchone()

        async def _fetch_reserved() -> Any:
            async with self.conn.execute(
                """
                SELECT
                    COALESCE(SUM(reserved_tokens) FILTER (WHERE created_at >= ?), 0) AS daily_reserved,
                    COALESCE(SUM(reserved_tokens) FILTER (WHERE created_at >= ?), 0) AS monthly_reserved
                FROM quota_reservations
                WHERE user_id = ?
                """,
                (day_start, month_start, user_id),
            ) as c:
                return await c.fetchone()

        async def _fetch_by_provider() -> list[dict[str, Any]]:
            if not include_by_provider:
                return []
            async with self.conn.execute(
                """
                SELECT provider,
                       COUNT(*) AS requests,
                       COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                       COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                       COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens
                FROM ai_usage_logs
                WHERE user_id = ? AND created_at >= ?
                GROUP BY provider
                ORDER BY total_tokens DESC
                """,
                (user_id, month_start),
            ) as c:
                return [
                    {
                        "provider": r["provider"],
                        "requests": int(r["requests"] or 0),
                        "prompt_tokens": int(r["prompt_tokens"] or 0),
                        "completion_tokens": int(r["completion_tokens"] or 0),
                        "total_tokens": int(r["total_tokens"] or 0),
                    }
                    for r in await c.fetchall()
                ]

        await self._prune_stale_reservations()
        cfg, override, agg, res_row, by_provider = await asyncio.gather(
            self.get_quota_config(),
            self.get_user_quota_override(user_id),
            _fetch_agg(),
            _fetch_reserved(),
            _fetch_by_provider(),
        )
        is_admin_role = role in ("ADMIN", "SUPER_ADMIN")

        exempt = False
        if override is not None and override["exempt"]:
            exempt = True
        elif is_admin_role and cfg["admin_exempt"]:
            exempt = True

        daily_limit = (
            override["daily_token_limit"]
            if (override is not None and override["daily_token_limit"] is not None)
            else (cfg["admin_daily_tokens"] if is_admin_role else cfg["user_daily_tokens"])
        )
        monthly_limit = (
            override["monthly_token_limit"]
            if (override is not None and override["monthly_token_limit"] is not None)
            else (cfg["admin_monthly_tokens"] if is_admin_role else cfg["user_monthly_tokens"])
        )

        daily_used = int(agg["daily_tokens"] or 0) if agg else 0
        monthly_used = int(agg["monthly_tokens"] or 0) if agg else 0
        total_prompt = int(agg["total_prompt"] or 0) if agg else 0
        total_completion = int(agg["total_completion"] or 0) if agg else 0
        total_used = int(agg["total_tokens"] or 0) if agg else 0
        daily_reserved = int(res_row["daily_reserved"] or 0) if res_row else 0
        monthly_reserved = int(res_row["monthly_reserved"] or 0) if res_row else 0

        remaining_daily = max(0, daily_limit - daily_used) if daily_limit > 0 else 0
        remaining_monthly = max(0, monthly_limit - monthly_used) if monthly_limit > 0 else 0
        remaining_tokens = None if exempt else min(remaining_daily, remaining_monthly)
        pct_daily = round(min(100.0, (daily_used / max(1, daily_limit)) * 100.0), 1)
        pct_monthly = round(min(100.0, (monthly_used / max(1, monthly_limit)) * 100.0), 1)

        return {
            "enabled": bool(cfg["enabled"]),
            "exempt": exempt,
            "role": role,
            "total_allowance": None if exempt else monthly_limit,
            "daily_limit": None if exempt else daily_limit,
            "monthly_limit": None if exempt else monthly_limit,
            "configured_daily_limit": daily_limit,
            "configured_monthly_limit": monthly_limit,
            "used_tokens": monthly_used,
            "total_tokens": total_used,
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "daily_usage": daily_used,
            "monthly_usage": monthly_used,
            "daily_reserved": daily_reserved,
            "monthly_reserved": monthly_reserved,
            "remaining_daily": None if exempt else remaining_daily,
            "remaining_monthly": None if exempt else remaining_monthly,
            "remaining_tokens": remaining_tokens,
            "usage_percentage": 0.0 if exempt else max(pct_daily, pct_monthly),
            "daily_percentage": 0.0 if exempt else pct_daily,
            "monthly_percentage": 0.0 if exempt else pct_monthly,
            "total_requests": int(agg["total_requests"] or 0) if agg else 0,
            "daily_requests": int(agg["daily_requests"] or 0) if agg else 0,
            "monthly_requests": int(agg["monthly_requests"] or 0) if agg else 0,
            "by_provider": by_provider,
            "image_token_cost": int(cfg["image_token_cost"]),
            "research_token_reserve": int(cfg["research_token_reserve"]),
        }

    async def reserve_user_tokens(
        self,
        user_id: str,
        role: str,
        *,
        estimated_tokens: int,
        feature: str = "chat",
    ) -> str | None:
        """Atomically check quota across all providers and insert a temporary reservation row."""
        summary = await self.get_user_usage_summary(user_id, role, include_by_provider=False)
        if not summary["enabled"] or summary["exempt"]:
            return ""
        reserve_amt = max(1, int(estimated_tokens))
        d_lim = int(summary["configured_daily_limit"])
        m_lim = int(summary["configured_monthly_limit"])
        d_proj = int(summary["daily_usage"]) + int(summary["daily_reserved"])
        m_proj = int(summary["monthly_usage"]) + int(summary["monthly_reserved"])
        # Allow if under both caps (even a single small request when remaining > 0)
        if d_proj >= d_lim or m_proj >= m_lim:
            return None

        rid = _new_id()
        now = now_iso()
        await self.conn.execute(
            """
            INSERT INTO quota_reservations (id, user_id, reserved_tokens, feature, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (rid, user_id, reserve_amt, feature[:40], now),
        )
        await self.conn.commit()
        return rid

    async def release_token_reservation(self, reservation_id: str | None) -> None:
        """Release reservation once actual tokens are logged in ai_usage_logs or upon pre-output failure."""
        if not reservation_id:
            return
        await self.conn.execute("DELETE FROM quota_reservations WHERE id = ?", (reservation_id,))
        await self.conn.commit()

    async def get_admin_quota_overview(self) -> dict[str, Any]:
        cfg = await self.get_quota_config()
        now = datetime.now(timezone.utc)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()

        async with self.conn.execute(
            """
            SELECT u.id, u.full_name, u.email, u.role, u.status,
                   COALESCE(SUM(a.prompt_tokens + a.completion_tokens) FILTER (WHERE a.created_at >= ?), 0) AS daily_tokens,
                   COALESCE(SUM(a.prompt_tokens + a.completion_tokens) FILTER (WHERE a.created_at >= ?), 0) AS monthly_tokens,
                   COALESCE(SUM(a.prompt_tokens + a.completion_tokens), 0) AS total_tokens,
                   COUNT(a.id) AS total_requests,
                   o.daily_token_limit, o.monthly_token_limit, o.exempt
            FROM users u
            LEFT JOIN ai_usage_logs a ON a.user_id = u.id
            LEFT JOIN user_quota_overrides o ON o.user_id = u.id
            WHERE u.status != 'deleted'
            GROUP BY u.id, u.full_name, u.email, u.role, u.status, o.daily_token_limit, o.monthly_token_limit, o.exempt
            ORDER BY monthly_tokens DESC, u.created_at DESC
            LIMIT 50
            """,
            (day_start, month_start),
        ) as c:
            users_usage = [
                {
                    "user_id": r["id"],
                    "full_name": r["full_name"],
                    "email": r["email"],
                    "role": r["role"],
                    "status": r["status"],
                    "daily_tokens": int(r["daily_tokens"] or 0),
                    "monthly_tokens": int(r["monthly_tokens"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "total_requests": int(r["total_requests"] or 0),
                    "daily_token_limit": int(r["daily_token_limit"]) if r["daily_token_limit"] is not None else None,
                    "monthly_token_limit": int(r["monthly_token_limit"]) if r["monthly_token_limit"] is not None else None,
                    "exempt": bool(r["exempt"]),
                }
                for r in await c.fetchall()
            ]

        async with self.conn.execute(
            """
            SELECT provider,
                   COUNT(*) AS requests,
                   COALESCE(SUM(prompt_tokens + completion_tokens) FILTER (WHERE created_at >= ?), 0) AS daily_tokens,
                   COALESCE(SUM(prompt_tokens + completion_tokens) FILTER (WHERE created_at >= ?), 0) AS monthly_tokens
            FROM ai_usage_logs
            GROUP BY provider
            ORDER BY monthly_tokens DESC
            """,
            (day_start, month_start),
        ) as c:
            by_provider = [
                {
                    "provider": r["provider"],
                    "requests": int(r["requests"] or 0),
                    "daily_tokens": int(r["daily_tokens"] or 0),
                    "monthly_tokens": int(r["monthly_tokens"] or 0),
                }
                for r in await c.fetchall()
            ]

        guest_stats = await self.get_admin_guest_stats()
        return {
            "settings": cfg,
            "users_usage": users_usage,
            "by_provider": by_provider,
            "guest_summary": {
                "enabled": guest_stats["enabled"],
                "request_limit": guest_stats["request_limit"],
                "total_sessions": guest_stats["total_sessions"],
                "total_requests": guest_stats["total_requests"],
                "total_tokens": guest_stats["total_tokens"],
            },
        }
