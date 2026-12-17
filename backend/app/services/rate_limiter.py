"""Persistent atomic SQLite rate limiter with optional Redis backend and credential-stuffing defense."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import aiosqlite

from app.core.exceptions import AuraError
from app.db.database import Database
from app.services.security import hash_token, issue_security_challenge, verify_security_challenge


class PersistentAuthRateLimiter:
    """Atomic, persistent rate limiter and brute-force lockout engine (SQLite + optional Redis)."""

    def __init__(self, db: Database, *, redis_url: str = "") -> None:
        self.db = db
        self.redis_url = (redis_url or "").strip()
        self._lock = asyncio.Lock()
        self._conn: aiosqlite.Connection | None = None
        self._consumed_challenge_jtis: dict[str, float] = {}
        self._redis = None
        if self.redis_url:
            try:
                import redis.asyncio as aioredis  # type: ignore

                self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
            except Exception:
                self._redis = None

    def _now(self) -> float:
        return time.time()

    async def _get_conn(self) -> aiosqlite.Connection:
        db_path = str(getattr(self.db, "db_path", "") or "")
        if not db_path or db_path == ":memory:":
            return self.db.conn
        if self._conn is None:
            # Dedicated connection with isolation_level=None prevents "cannot start a transaction
            # within a transaction" when concurrent auth/repo queries run on db.conn.
            conn = await aiosqlite.connect(self.db.db_path, isolation_level=None, timeout=15.0)
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA journal_mode = WAL;")
            await conn.execute("PRAGMA busy_timeout = 10000;")
            self._conn = conn
        return self._conn

    @asynccontextmanager
    async def _transaction(self, *, lock_keys: list[str] | None = None) -> AsyncIterator[Any]:
        if getattr(self.db, "is_postgres", False):
            async with self.db.transaction() as conn:
                for key in sorted(set(lock_keys or [])):
                    await conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (key,))
                yield conn
            return

        async with self._lock:
            conn = await self._get_conn()
            await conn.execute("BEGIN IMMEDIATE;")
            try:
                yield conn
                await conn.execute("COMMIT;")
            except AuraError:
                await conn.execute("COMMIT;")
                raise
            except Exception:
                try:
                    await conn.execute("ROLLBACK;")
                except Exception:
                    pass
                raise

    async def close(self) -> None:
        if self._conn is not None:
            try:
                await self._conn.close()
            except Exception:
                pass
            self._conn = None

    async def consume_one_time_token(self, scope: str, jti: str, *, ttl_seconds: int = 60) -> bool:
        """Atomically redeem a short-lived single-use ticket jti across SQLite or PostgreSQL."""
        clean_jti = (jti or "").strip()
        if not clean_jti:
            return False
        prefix = f"{scope}:"
        bucket_key = f"{prefix}{hash_token(clean_jti)}"
        now = self._now()
        expires_at = now + max(10, int(ttl_seconds))

        # Use Redis SET NX EX if available for distributed single-use enforcement
        if self._redis is not None:
            try:
                res = await self._redis.set(bucket_key, "1", nx=True, ex=max(10, int(ttl_seconds)))
                return bool(res)
            except Exception:
                pass

        async with self._transaction(lock_keys=[bucket_key]) as conn:
            # Opportunistically purge expired rows for this scope
            await conn.execute(
                "DELETE FROM auth_rate_limits WHERE bucket_key LIKE ? AND blocked_until IS NOT NULL AND blocked_until < ?",
                (f"{prefix}%", now),
            )
            cursor = await conn.execute(
                """
                INSERT INTO auth_rate_limits (
                    bucket_key, window_started_at, attempt_count, in_flight_count,
                    blocked_until, violation_count, challenge_required, last_attempt_at
                ) VALUES (?, ?, 1, 0, ?, 0, 0, ?)
                ON CONFLICT (bucket_key) DO NOTHING
                """,
                (bucket_key, now, expires_at, now),
            )
            return int(cursor.rowcount or 0) == 1
            try:
                await self._conn.close()
            except Exception:
                pass
            self._conn = None

    def _prune_used_challenges(self, now: float) -> None:
        expired = [k for k, exp in self._consumed_challenge_jtis.items() if exp <= now]
        for k in expired:
            self._consumed_challenge_jtis.pop(k, None)

    async def _fetch_bucket(self, conn: Any, bucket_key: str) -> dict[str, Any] | None:
        async with conn.execute(
            "SELECT * FROM auth_rate_limits WHERE bucket_key = ? LIMIT 1",
            (bucket_key,),
        ) as cursor:
            row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def _reset_if_expired_window(
        self,
        conn: Any,
        row: dict[str, Any] | None,
        *,
        window_seconds: int,
        now: float,
    ) -> dict[str, Any] | None:
        if row is None:
            return None
        blocked_until = row.get("blocked_until")
        if blocked_until is not None and now >= float(blocked_until):
            await conn.execute(
                """
                UPDATE auth_rate_limits
                SET window_started_at = ?, attempt_count = 0, blocked_until = NULL
                WHERE bucket_key = ?
                """,
                (now, row["bucket_key"]),
            )
            row["window_started_at"] = now
            row["attempt_count"] = 0
            row["blocked_until"] = None
            return row

        if (blocked_until is None or now >= float(blocked_until)) and (
            now - float(row["window_started_at"])
        ) >= window_seconds:
            await conn.execute(
                """
                UPDATE auth_rate_limits
                SET window_started_at = ?, attempt_count = 0, blocked_until = NULL
                WHERE bucket_key = ?
                """,
                (now, row["bucket_key"]),
            )
            row["window_started_at"] = now
            row["attempt_count"] = 0
            row["blocked_until"] = None
        return row

    async def acquire_login_slot(
        self,
        *,
        account_bucket: str,
        ip_bucket: str,
        ip_address: str,
        max_account_attempts: int = 4,
        max_ip_attempts: int = 8,
        window_seconds: int = 60,
        lockout_seconds: int = 60,
        challenge_token: str | None = None,
        challenge_answer: str | None = None,
        secret_key: str = "",
    ) -> bool:
        """Atomically verify no active block, verify CAPTCHA challenge if flagged, and reserve an in-flight attempt."""
        now = self._now()
        async with self._transaction(lock_keys=[account_bucket, ip_bucket]) as conn:
            acct_row = await self._reset_if_expired_window(
                conn,
                await self._fetch_bucket(conn, account_bucket),
                window_seconds=window_seconds,
                now=now,
            )
            ip_row = await self._reset_if_expired_window(
                conn,
                await self._fetch_bucket(conn, ip_bucket),
                window_seconds=window_seconds,
                now=now,
            )

            # 1. Enforce active temporary block (account OR IP) before touching password verification
            for candidate_row, reason in ((acct_row, "account"), (ip_row, "ip")):
                if candidate_row and candidate_row.get("blocked_until") and float(candidate_row["blocked_until"]) > now:
                    retry_after = max(1, math.ceil(float(candidate_row["blocked_until"]) - now))
                    raise AuraError(
                        f"Too many failed login attempts. Please try again in {retry_after} second{'s' if retry_after != 1 else ''}.",
                        code="LOGIN_TEMPORARILY_BLOCKED",
                        status_code=429,
                        details={
                            "retry_after_seconds": retry_after,
                            "remaining_attempts": 0,
                            "scope": reason,
                        },
                        headers={"Retry-After": str(retry_after)},
                    )

            # 2. Enforce human verification challenge if repeated suspicious activity flagged
            need_challenge = bool(
                (acct_row and int(acct_row.get("challenge_required") or 0) == 1)
                or (ip_row and int(ip_row.get("challenge_required") or 0) == 1)
            )
            solved_challenge = False
            if need_challenge and secret_key:
                self._prune_used_challenges(now)
                jti = verify_security_challenge(
                    secret_key,
                    client_ip=ip_address,
                    token=challenge_token,
                    answer=challenge_answer,
                )
                if not jti or jti in self._consumed_challenge_jtis:
                    ch_token, ch_prompt = issue_security_challenge(secret_key, client_ip=ip_address)
                    raise AuraError(
                        "Security verification challenge required due to repeated suspicious attempts.",
                        code="CHALLENGE_REQUIRED",
                        status_code=403,
                        details={
                            "challenge_required": True,
                            "challenge_token": ch_token,
                            "challenge_prompt": ch_prompt,
                        },
                    )
                self._consumed_challenge_jtis[jti] = now + 300
                solved_challenge = True

            # 3. Concurrency slot guard: block simultaneous requests once active+completed >= limit
            acct_effective = (
                int(acct_row.get("attempt_count") or 0) + int(acct_row.get("in_flight_count") or 0)
                if acct_row
                else 0
            )
            ip_effective = (
                int(ip_row.get("attempt_count") or 0) + int(ip_row.get("in_flight_count") or 0)
                if ip_row
                else 0
            )
            if acct_effective >= max_account_attempts or ip_effective >= max_ip_attempts:
                raise AuraError(
                    f"Too many login attempts right now. Please wait {lockout_seconds} seconds before trying again.",
                    code="LOGIN_TEMPORARILY_BLOCKED",
                    status_code=429,
                    details={
                        "retry_after_seconds": lockout_seconds,
                        "remaining_attempts": 0,
                    },
                    headers={"Retry-After": str(lockout_seconds)},
                )

            # Reserve in-flight slot on both buckets atomically
            for bkey in (account_bucket, ip_bucket):
                await conn.execute(
                    """
                    INSERT INTO auth_rate_limits (
                        bucket_key, window_started_at, attempt_count, in_flight_count,
                        blocked_until, violation_count, challenge_required, last_attempt_at
                    )
                    VALUES (?, ?, 0, 1, NULL, 0, 0, ?)
                    ON CONFLICT(bucket_key) DO UPDATE SET
                        in_flight_count = auth_rate_limits.in_flight_count + 1,
                        last_attempt_at = excluded.last_attempt_at
                    """,
                    (bkey, now, now),
                )
            return solved_challenge

    async def release_login_slot(self, *, account_bucket: str, ip_bucket: str) -> None:
        """Release reserved in-flight attempt counters cleanly on non-failure exits."""
        async with self._transaction(lock_keys=[account_bucket, ip_bucket]) as conn:
            for bkey in (account_bucket, ip_bucket):
                await conn.execute(
                    "UPDATE auth_rate_limits SET in_flight_count = MAX(0, in_flight_count - 1) WHERE bucket_key = ?",
                    (bkey,),
                )

    async def record_login_failure(
        self,
        *,
        account_bucket: str,
        ip_bucket: str,
        ip_address: str,
        identifier: str,
        max_account_attempts: int = 4,
        max_ip_attempts: int = 8,
        window_seconds: int = 60,
        lockout_seconds: int = 60,
    ) -> dict[str, Any]:
        """Atomically record a failed login on both account and IP buckets, setting 60s block after 4 attempts."""
        now = self._now()
        id_hash = hash_token(identifier.strip().lower())
        async with self._transaction(lock_keys=[account_bucket, ip_bucket]) as conn:
            acct_row = await self._reset_if_expired_window(
                conn,
                await self._fetch_bucket(conn, account_bucket),
                window_seconds=window_seconds,
                now=now,
            )
            acct_attempts = (int(acct_row.get("attempt_count") or 0) if acct_row else 0) + 1
            acct_violations = int(acct_row.get("violation_count") or 0) if acct_row else 0
            acct_challenge = int(acct_row.get("challenge_required") or 0) if acct_row else 0
            acct_blocked_until = acct_row.get("blocked_until") if acct_row else None

            locked_now = False
            if acct_attempts >= max_account_attempts:
                acct_blocked_until = now + lockout_seconds
                acct_violations += 1
                locked_now = True
                if acct_violations >= 2:
                    acct_challenge = 1

            await conn.execute(
                """
                INSERT INTO auth_rate_limits (
                    bucket_key, window_started_at, attempt_count, in_flight_count,
                    blocked_until, violation_count, challenge_required, last_attempt_at
                )
                VALUES (?, ?, ?, 0, ?, ?, ?, ?)
                ON CONFLICT(bucket_key) DO UPDATE SET
                    in_flight_count = MAX(0, auth_rate_limits.in_flight_count - 1),
                    attempt_count = excluded.attempt_count,
                    blocked_until = excluded.blocked_until,
                    violation_count = excluded.violation_count,
                    challenge_required = excluded.challenge_required,
                    last_attempt_at = excluded.last_attempt_at
                """,
                (
                    account_bucket,
                    acct_row["window_started_at"] if acct_row else now,
                    acct_attempts,
                    acct_blocked_until,
                    acct_violations,
                    acct_challenge,
                    now,
                ),
            )

            # IP credential-stuffing distinct target tracking (5-minute horizon)
            await conn.execute(
                """
                INSERT INTO auth_ip_targets (ip_address, identifier_hash, first_seen_at, last_seen_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(ip_address, identifier_hash) DO UPDATE SET
                    last_seen_at = excluded.last_seen_at
                """,
                (ip_address, id_hash, now, now),
            )
            cutoff = now - 300
            await conn.execute(
                "DELETE FROM auth_ip_targets WHERE ip_address = ? AND last_seen_at < ?",
                (ip_address, cutoff),
            )
            async with conn.execute(
                "SELECT COUNT(*) FROM auth_ip_targets WHERE ip_address = ? AND last_seen_at >= ?",
                (ip_address, cutoff),
            ) as cur:
                distinct_targets = int((await cur.fetchone())[0] or 0)

            ip_row = await self._reset_if_expired_window(
                conn,
                await self._fetch_bucket(conn, ip_bucket),
                window_seconds=window_seconds,
                now=now,
            )
            ip_attempts = (int(ip_row.get("attempt_count") or 0) if ip_row else 0) + 1
            ip_violations = int(ip_row.get("violation_count") or 0) if ip_row else 0
            ip_challenge = int(ip_row.get("challenge_required") or 0) if ip_row else 0
            ip_blocked_until = ip_row.get("blocked_until") if ip_row else None

            if distinct_targets >= 3:
                ip_challenge = 1
            ip_locked_now = False
            if ip_attempts >= max_ip_attempts:
                ip_blocked_until = now + lockout_seconds
                ip_violations += 1
                ip_challenge = 1
                ip_locked_now = True

            await conn.execute(
                """
                INSERT INTO auth_rate_limits (
                    bucket_key, window_started_at, attempt_count, in_flight_count,
                    blocked_until, violation_count, challenge_required, last_attempt_at
                )
                VALUES (?, ?, ?, 0, ?, ?, ?, ?)
                ON CONFLICT(bucket_key) DO UPDATE SET
                    in_flight_count = MAX(0, auth_rate_limits.in_flight_count - 1),
                    attempt_count = excluded.attempt_count,
                    blocked_until = excluded.blocked_until,
                    violation_count = excluded.violation_count,
                    challenge_required = excluded.challenge_required,
                    last_attempt_at = excluded.last_attempt_at
                """,
                (
                    ip_bucket,
                    ip_row["window_started_at"] if ip_row else now,
                    ip_attempts,
                    ip_blocked_until,
                    ip_violations,
                    ip_challenge,
                    now,
                ),
            )
            return {
                "attempts": acct_attempts,
                "remaining_attempts": max(0, max_account_attempts - acct_attempts),
                "account_locked": locked_now,
                "ip_locked": ip_locked_now,
                "retry_after_seconds": lockout_seconds if (locked_now or ip_locked_now) else 0,
                "distinct_ip_targets": distinct_targets,
                "challenge_triggered": bool(acct_challenge or ip_challenge),
            }

    async def _reset_account_buckets_tx(self, conn: Any, bucket_keys: list[str], *, now: float) -> None:
        for bkey in bucket_keys:
            await conn.execute(
                """
                UPDATE auth_rate_limits
                SET attempt_count = 0, in_flight_count = 0, blocked_until = NULL,
                    violation_count = 0, challenge_required = 0, window_started_at = ?, last_attempt_at = ?
                WHERE bucket_key = ?
                """,
                (now, now, bkey),
            )

    async def clear_account_buckets(self, bucket_keys: list[str]) -> None:
        """Clear temporary account lockout counters after verified out-of-band recovery (keeps IP limits)."""
        if not bucket_keys:
            return
        now = self._now()
        async with self._transaction(lock_keys=bucket_keys) as conn:
            await self._reset_account_buckets_tx(conn, bucket_keys, now=now)

    async def record_login_success(self, *, account_bucket: str, ip_bucket: str) -> None:
        """Reset account failure counters & clear slot cleanly upon verified authentication."""
        now = self._now()
        async with self._transaction(lock_keys=[account_bucket, ip_bucket]) as conn:
            await self._reset_account_buckets_tx(conn, [account_bucket], now=now)
            await conn.execute(
                """
                UPDATE auth_rate_limits
                SET in_flight_count = MAX(0, in_flight_count - 1),
                    attempt_count = CASE WHEN violation_count = 0 THEN 0 ELSE attempt_count END,
                    last_attempt_at = ?
                WHERE bucket_key = ?
                """,
                (now, ip_bucket),
            )

    async def check_rate_limit(
        self,
        bucket: str,
        key: str,
        *,
        max_requests: int,
        window_seconds: int,
        detail_label: str | None = None,
    ) -> None:
        """Single-round-trip atomic sliding-reset rate limiter for OTP, password reset, guest, and Admin endpoints."""
        now = self._now()
        cutoff = now - max(1, int(window_seconds))
        bkey = f"rl:{bucket}:{key}"
        sql = """
            INSERT INTO auth_rate_limits (
                bucket_key, window_started_at, attempt_count, in_flight_count,
                blocked_until, violation_count, challenge_required, last_attempt_at
            )
            VALUES (?, ?, 1, 0, NULL, 0, 0, ?)
            ON CONFLICT(bucket_key) DO UPDATE SET
                window_started_at = CASE
                    WHEN auth_rate_limits.window_started_at <= ? THEN excluded.window_started_at
                    ELSE auth_rate_limits.window_started_at
                END,
                attempt_count = CASE
                    WHEN auth_rate_limits.window_started_at <= ? THEN 1
                    ELSE auth_rate_limits.attempt_count + 1
                END,
                last_attempt_at = excluded.last_attempt_at
            RETURNING attempt_count, window_started_at
        """
        params = (bkey, now, now, cutoff, cutoff)
        if getattr(self.db, "is_postgres", False):
            async with self.db.conn.execute(sql, params) as cursor:
                row = await cursor.fetchone()
        else:
            async with self._lock:
                conn = await self._get_conn()
                async with conn.execute(sql, params) as cursor:
                    row = await cursor.fetchone()
        count = int(row["attempt_count"] or 0) if row is not None else 1
        win_start = float(row["window_started_at"] or now) if row is not None else now
        if count > max_requests:
            retry_after = max(1, math.ceil(win_start + window_seconds - now))
            label = detail_label or bucket.replace("_", " ")
            raise AuraError(
                f"Too many requests for {label}. Please wait {retry_after} seconds and try again.",
                code="RATE_LIMIT_EXCEEDED",
                status_code=429,
                details={"retry_after_seconds": retry_after},
                headers={"Retry-After": str(retry_after)},
            )
