"""Cryptographic password hashing, OTP/token HMAC, PKCE OAuth state, and rate limiting."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt
from email_validator import EmailNotValidError, validate_email

from app.core.exceptions import AuraError

_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")
_DOMESTIC_10_RE = re.compile(r"^[6-9]\d{9}$")
_DUMMY_PASSWORD_HASH: str | None = None


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_utc().isoformat()


def future_iso(seconds: int) -> str:
    return (now_utc() + timedelta(seconds=seconds)).isoformat()


def hash_password(password: str) -> str:
    """Hash password with bcrypt (cost factor 12)."""
    encoded = password.encode("utf-8")[:72]
    return bcrypt.hashpw(encoded, bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Verify plaintext password against stored bcrypt hash safely."""
    if not stored_hash or not password:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:72], stored_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def verify_dummy_password(password: str) -> None:
    """Perform a constant-cost dummy bcrypt verification to prevent email timing enumeration."""
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = hash_password("AuraDummyConstantTimeGuard!987654")
    verify_password(password or "dummy", _DUMMY_PASSWORD_HASH)


def validate_password_strength(password: str) -> str:
    """Enforce baseline password strength policy without silent truncation surprises."""
    if not isinstance(password, str) or len(password) < 8:
        raise AuraError("Password must be at least 8 characters long.", code="WEAK_PASSWORD", status_code=400)
    if len(password.encode("utf-8")) > 72:
        raise AuraError("Password cannot exceed 72 UTF-8 bytes.", code="PASSWORD_TOO_LONG", status_code=400)
    has_letter = any(ch.isalpha() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    if not (has_letter and has_digit):
        raise AuraError(
            "Password must include both letters and at least one number.",
            code="WEAK_PASSWORD",
            status_code=400,
        )
    return password


def normalize_and_validate_email(raw_email: str) -> str:
    """Validate syntax and return normalized lowercase email address."""
    candidate = (raw_email or "").strip()
    if not candidate:
        raise AuraError("Email address is required.", code="INVALID_EMAIL", status_code=400)
    try:
        info = validate_email(candidate, check_deliverability=False)
        return info.normalized.lower()
    except EmailNotValidError as exc:
        raise AuraError(f"Invalid email address: {exc}", code="INVALID_EMAIL", status_code=400) from exc


def normalize_and_validate_phone(raw_phone: str) -> str:
    """Validate and normalize international E.164 (or 10-digit Indian mobile) numbers."""
    cleaned = re.sub(r"[\s\-()]", "", (raw_phone or "").strip())
    if _DOMESTIC_10_RE.match(cleaned):
        cleaned = f"+91{cleaned}"
    if not _E164_RE.match(cleaned):
        raise AuraError(
            "Enter a valid 10-digit mobile number or international E.164 number (e.g. +919741025568).",
            code="INVALID_PHONE",
            status_code=400,
        )
    return cleaned


def progressive_failure_delay_seconds(attempts: int) -> int:
    """Compute progressive exponential cooldown after repeated failed password attempts."""
    if attempts < 3:
        return 0
    return min(30, 2 ** (attempts - 2))


def _is_trusted_proxy_ip(candidate: str, trusted_proxies: list[str] | tuple[str, ...]) -> bool:
    clean = (candidate or "").strip()
    if not clean or not trusted_proxies:
        return False
    if clean in trusted_proxies:
        return True
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False
    for entry in trusted_proxies:
        try:
            net = ipaddress.ip_network(entry, strict=False)
            if addr in net:
                return True
        except ValueError:
            continue
    return False


def resolve_client_ip(
    remote_host: str | None,
    x_forwarded_for: str | None = None,
    *,
    trust_proxy_headers: bool = False,
    trusted_proxies: list[str] | tuple[str, ...] = (),
) -> str:
    """Extract client IP while ignoring spoofed proxy headers unless request arrives from a trusted proxy."""
    direct_ip = (remote_host or "").strip() or "unknown"
    if not trust_proxy_headers or not x_forwarded_for:
        return direct_ip
    if not _is_trusted_proxy_ip(direct_ip, trusted_proxies):
        return direct_ip

    hops = [h.strip() for h in x_forwarded_for.split(",") if h.strip()]
    for hop in reversed(hops):
        if not _is_trusted_proxy_ip(hop, trusted_proxies):
            return hop
    return hops[0] if hops else direct_ip


def issue_security_challenge(secret_key: str, *, client_ip: str) -> tuple[str, str]:
    """Generate a server-signed human verification challenge bound to client IP."""
    a = secrets.randbelow(16) + 2
    b = secrets.randbelow(16) + 2
    prompt = f"Security verification: What is {a} + {b}?"
    ans_hash = hash_verification_code(secret_key, target=client_ip, purpose="human_challenge", code=str(a + b))
    now = int(time.time())
    token = jwt.encode(
        {
            "typ": "aura_human_challenge",
            "ip_h": hash_token(client_ip),
            "ans_h": ans_hash,
            "jti": secrets.token_hex(12),
            "iat": now,
            "exp": now + 300,
        },
        secret_key,
        algorithm="HS256",
    )
    return token, prompt


def verify_security_challenge(
    secret_key: str,
    *,
    client_ip: str,
    token: str | None,
    answer: str | None,
) -> str | None:
    """Validate challenge JWT, client IP binding, and answer. Returns unique jti if valid else None."""
    if not token or not answer:
        return None
    try:
        decoded = jwt.decode(token.strip(), secret_key, algorithms=["HS256"], leeway=15)
    except jwt.PyJWTError:
        return None
    if decoded.get("typ") != "aura_human_challenge":
        return None
    if not hmac.compare_digest(str(decoded.get("ip_h") or ""), hash_token(client_ip)):
        return None
    expected_ans_h = str(decoded.get("ans_h") or "")
    actual_ans_h = hash_verification_code(
        secret_key,
        target=client_ip,
        purpose="human_challenge",
        code=(answer or "").strip(),
    )
    if not hmac.compare_digest(actual_ans_h, expected_ans_h):
        return None
    return str(decoded.get("jti") or "")


def generate_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_numeric_otp(length: int = 6) -> str:
    upper = 10**length
    return f"{secrets.randbelow(upper):0{length}d}"


def hash_verification_code(secret_key: str, *, target: str, purpose: str, code: str) -> str:
    msg = f"{purpose}:{target.strip().lower()}:{code.strip()}".encode("utf-8")
    return hmac.new(secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_verification_code(
    secret_key: str,
    *,
    target: str,
    purpose: str,
    submitted_code: str,
    expected_hash: str,
) -> bool:
    computed = hash_verification_code(secret_key, target=target, purpose=purpose, code=submitted_code)
    return hmac.compare_digest(computed, expected_hash)


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 PKCE verifier and S256 challenge."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def sign_oauth_state(
    secret_key: str,
    *,
    flow: str,
    code_verifier: str,
    nonce: str,
    redirect_to: str = "/dashboard",
) -> str:
    now = int(time.time())
    payload = {
        "typ": "aura_oauth_state",
        "flow": flow,
        "cv": code_verifier,
        "nonce": nonce,
        "next": redirect_to,
        "jti": secrets.token_hex(12),
        "iat": now,
        "exp": now + 600,
    }
    return jwt.encode(payload, secret_key, algorithm="HS256")


def verify_oauth_state(secret_key: str, token: str) -> dict[str, Any]:
    try:
        decoded = jwt.decode(token, secret_key, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as exc:
        raise AuraError("Google authentication session expired. Please try again.", code="OAUTH_STATE_EXPIRED", status_code=400) from exc
    except jwt.InvalidTokenError as exc:
        raise AuraError("Invalid Google OAuth state token.", code="INVALID_OAUTH_STATE", status_code=400) from exc
    if decoded.get("typ") != "aura_oauth_state":
        raise AuraError("Malformed Google OAuth state.", code="INVALID_OAUTH_STATE", status_code=400)
    return decoded


def sign_voice_ws_ticket(
    secret_key: str,
    *,
    user_id: str,
    purpose: str = "stt",
    ttl_seconds: int = 30,
) -> tuple[str, int]:
    """Mint a short-lived single-use HS256 ticket for authenticated voice WebSockets."""
    clean_purpose = (purpose or "stt").strip().lower()
    if clean_purpose not in ("stt", "tts"):
        raise AuraError("Invalid voice WebSocket ticket purpose.", code="INVALID_WS_TICKET_PURPOSE", status_code=400)
    effective_ttl = max(5, min(60, int(ttl_seconds)))
    now = int(time.time())
    payload = {
        "typ": "aura_voice_ws_ticket",
        "sub": str(user_id),
        "purpose": clean_purpose,
        "jti": secrets.token_urlsafe(18),
        "iat": now,
        "exp": now + effective_ttl,
    }
    return jwt.encode(payload, secret_key, algorithm="HS256"), effective_ttl


def verify_voice_ws_ticket(
    secret_key: str,
    token: str,
    *,
    expected_purpose: str | None = None,
) -> dict[str, Any] | None:
    """Validate signature, expiry, type, and purpose of a voice WS ticket. Returns claims or None."""
    if not secret_key or not token or not token.strip():
        return None
    try:
        decoded = jwt.decode(token.strip(), secret_key, algorithms=["HS256"], leeway=0)
    except jwt.PyJWTError:
        return None
    if decoded.get("typ") != "aura_voice_ws_ticket":
        return None
    user_id = str(decoded.get("sub") or "").strip()
    jti = str(decoded.get("jti") or "").strip()
    purpose = str(decoded.get("purpose") or "").strip().lower()
    if not user_id or not jti or purpose not in ("stt", "tts"):
        return None
    if expected_purpose and purpose != expected_purpose.strip().lower():
        return None
    return decoded


class AuthRateLimiter:
    """Sliding-window rate limiter protecting auth, OTP, and password reset endpoints."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, bucket: str, key: str, *, max_requests: int, window_seconds: int) -> None:
        now = time.monotonic()
        composite = f"{bucket}:{key}"
        q = self._hits[composite]
        cutoff = now - window_seconds
        while q and q[0] < cutoff:
            q.popleft()
        if len(q) >= max_requests:
            raise AuraError(
                f"Too many requests for {bucket.replace('_', ' ')}. Please wait a moment and try again.",
                code="RATE_LIMIT_EXCEEDED",
                status_code=429,
            )
        q.append(now)
