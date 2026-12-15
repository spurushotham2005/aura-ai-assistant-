"""Unified Authentication, Registration, OAuth, Mobile OTP, Refresh Rotation, and Profile routes."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import RedirectResponse

from app.core.config import Settings
from app.core.exceptions import AuraError, ConflictError, ForbiddenError, UnauthorizedError
from app.db.auth_repository import AuthRepository
from app.routers.deps import (
    CSRF_COOKIE_NAME,
    GUEST_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    clear_auth_cookies,
    clear_guest_cookie,
    extract_client_meta,
    get_app_settings,
    get_auth_rate_limiter,
    get_auth_repo,
    get_current_user,
    get_email_service,
    get_google_oauth_service,
    get_optional_session_context,
    get_sms_service,
    set_auth_cookies,
)
from app.schemas.auth import (
    AuthProvidersStatusOut,
    ChangePasswordRequest,
    EmailLoginRequest,
    EmailRegisterRequest,
    EmailTargetRequest,
    EmailVerifyRequest,
    GoogleCallbackRequest,
    PasswordResetConfirmRequest,
    PhoneOtpRequest,
    PhoneOtpVerifyRequest,
    ProfileDetailResponse,
    ProfileUpdateRequest,
    SessionStatusOut,
    UserSafeOut,
)
from app.services.delivery_providers import (
    EmailDeliveryService,
    GoogleOAuthService,
    SmsDeliveryService,
)
from app.services.rate_limiter import PersistentAuthRateLimiter
from app.services.security import (
    generate_pkce_pair,
    hash_password,
    hash_token,
    normalize_and_validate_email,
    normalize_and_validate_phone,
    now_iso,
    sign_oauth_state,
    validate_password_strength,
    verify_dummy_password,
    verify_oauth_state,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["authentication"])
google_redirect_router = APIRouter(prefix="/auth", tags=["authentication"])


def _check_account_not_locked(user: dict[str, Any]) -> None:
    if user.get("status") == "suspended":
        raise ForbiddenError("This account has been suspended by an administrator.", code="ACCOUNT_SUSPENDED")
    if user.get("status") != "active":
        raise UnauthorizedError("Account is inactive.")
    locked_until = user.get("locked_until")
    if locked_until and str(locked_until) > now_iso():
        raise AuraError(
            "Too many failed login attempts. Account temporarily locked for security — please try again later or reset your password.",
            code="ACCOUNT_LOCKED",
            status_code=423,
        )


async def _issue_session_response(
    *,
    response: Response,
    request: Request,
    settings: Settings,
    auth_repo: AuthRepository,
    user: dict[str, Any],
    auth_method: str = "",
) -> dict[str, Any]:
    ip_addr, ua = extract_client_meta(request)
    is_admin_user = user.get("role") in ("ADMIN", "SUPER_ADMIN")
    raw_sess, raw_refresh, raw_csrf, sess_meta = await auth_repo.create_session(
        user_id=user["id"],
        is_admin_session=is_admin_user,
        access_ttl_minutes=settings.access_session_ttl_minutes,
        refresh_ttl_days=settings.refresh_session_ttl_days,
        ip_address=ip_addr,
        user_agent=ua,
    )
    await auth_repo.record_successful_login(user["id"])
    if is_admin_user:
        await auth_repo.log_admin_action(
            actor_user_id=user["id"],
            actor_email=user.get("email") or user.get("phone_number") or user["id"],
            action="ADMIN_SESSION_STARTED",
            target_type="session",
            target_id=sess_meta["id"],
            details={"auth_method": auth_method or "unified_login", "role": user.get("role")},
            ip_address=ip_addr,
        )
    set_auth_cookies(
        response,
        settings=settings,
        raw_session_token=raw_sess,
        raw_refresh_token=raw_refresh,
        raw_csrf_token=raw_csrf,
    )
    raw_guest = (request.cookies.get(GUEST_COOKIE_NAME) or "").strip()
    if raw_guest:
        await auth_repo.convert_guest_session_to_user(raw_guest, user["id"])
        clear_guest_cookie(response, settings=settings)
    fresh_user = await auth_repo.get_user_by_id(user["id"])
    return {
        "authenticated": True,
        "user": fresh_user,
        "csrf_token": raw_csrf,
        "is_admin_session": is_admin_user,
    }


@router.get("/providers-status", response_model=AuthProvidersStatusOut)
async def get_auth_providers_status(
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    email_svc: EmailDeliveryService = Depends(get_email_service),
    google_svc: GoogleOAuthService = Depends(get_google_oauth_service),
) -> AuthProvidersStatusOut:
    """Expose strictly non-sensitive provider configuration flags; never expose admin identities."""
    missing: dict[str, list[str]] = {}
    if not google_svc.is_configured:
        missing["google_oauth"] = settings.missing_google_oauth_vars or [
            "GOOGLE_CLIENT_ID",
            "GOOGLE_CLIENT_SECRET",
            "GOOGLE_REDIRECT_URI",
        ]
    if not email_svc.is_configured:
        missing["email_delivery"] = ["SMTP_HOST / SMTP_USER / SMTP_PASSWORD (or RESEND_API_KEY)"]
    guest_cfg = await auth_repo.get_guest_config()

    return AuthProvidersStatusOut(
        product_name=settings.app_name,
        google_oauth_configured=google_svc.is_configured,
        email_configured=email_svc.is_configured,
        email_provider=email_svc.provider_name,
        sms_configured=False,
        guest_mode_enabled=guest_cfg["enabled"],
        guest_request_limit=guest_cfg["request_limit"],
        missing_setup=missing,
    )


@router.get("/session", response_model=SessionStatusOut)
async def get_session_status(
    request: Request,
    context: tuple[dict[str, Any], dict[str, Any]] | None = Depends(get_optional_session_context),
) -> SessionStatusOut:
    if context is None:
        return SessionStatusOut(authenticated=False, user=None, csrf_token=None, is_admin_session=False)
    _session, user = context
    refreshed_csrf = getattr(request.state, "refreshed_csrf_token", None)
    csrf_cookie = refreshed_csrf or (request.cookies.get(CSRF_COOKIE_NAME) or "").strip() or None
    is_admin_user = user.get("role") in ("ADMIN", "SUPER_ADMIN")
    return SessionStatusOut(
        authenticated=True,
        user=UserSafeOut(**user),
        csrf_token=csrf_cookie,
        is_admin_session=is_admin_user,
    )


@router.post("/refresh", response_model=SessionStatusOut)
async def refresh_session_tokens(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> SessionStatusOut:
    """Rotate refresh and session tokens cleanly via HTTP-only refresh cookie."""
    raw_refresh = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
    if not raw_refresh:
        raise UnauthorizedError("Refresh token missing. Please sign in again.", code="REFRESH_MISSING")

    ip_addr, ua = extract_client_meta(request)
    rotated = await auth_repo.rotate_refresh_session(
        raw_refresh,
        ip_address=ip_addr,
        user_agent=ua,
        access_ttl_minutes=settings.access_session_ttl_minutes,
        refresh_ttl_days=settings.refresh_session_ttl_days,
    )
    if rotated is None:
        clear_auth_cookies(response, settings=settings)
        raise UnauthorizedError("Your session has expired or was revoked. Please sign in again.", code="SESSION_EXPIRED")

    new_sess, new_refresh, new_csrf, _sess_meta, user = rotated
    set_auth_cookies(
        response,
        settings=settings,
        raw_session_token=new_sess,
        raw_refresh_token=new_refresh,
        raw_csrf_token=new_csrf,
    )
    return SessionStatusOut(
        authenticated=True,
        user=UserSafeOut(**user),
        csrf_token=new_csrf,
        is_admin_session=user.get("role") in ("ADMIN", "SUPER_ADMIN"),
    )


@router.get("/usage")
async def get_my_token_usage(
    current_user: dict[str, Any] = Depends(get_current_user),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    """Return strictly the authenticated user's own token usage and remaining quota."""
    return await auth_repo.get_user_usage_summary(
        current_user["id"],
        str(current_user.get("role") or "USER"),
    )


@router.get("/me", response_model=ProfileDetailResponse)
async def get_current_profile(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> ProfileDetailResponse:
    session = getattr(request.state, "session", {})
    identities = await auth_repo.list_user_identities(current_user["id"])
    counts = await auth_repo.get_user_workspace_counts(current_user["id"])
    history = await auth_repo.list_user_login_history(current_user["id"], limit=10)
    sessions = await auth_repo.list_user_sessions(
        current_user["id"],
        current_session_id=session.get("id"),
    )
    return ProfileDetailResponse(
        user=UserSafeOut(**current_user),
        identities=identities,
        workspace_counts=counts,
        login_history=history,
        active_sessions=sessions,
    )


# ------------------------------------------------------------------
# Email Registration, Verification & Login
# ------------------------------------------------------------------


@router.post("/register/email", status_code=status.HTTP_201_CREATED)
async def register_with_email(
    payload: EmailRegisterRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    email_svc: EmailDeliveryService = Depends(get_email_service),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    ip_addr, ua = extract_client_meta(request)
    await limiter.check_rate_limit("register_email", ip_addr or "local", max_requests=10, window_seconds=300)

    email = normalize_and_validate_email(payload.email)
    if email == settings.founder_email.strip().lower():
        raise ConflictError(
            "An account with this email address already exists.",
            code="RESERVED_FOUNDER_EMAIL",
        )

    phone_e164: str | None = None
    if payload.phone_number and payload.phone_number.strip():
        phone_e164 = normalize_and_validate_phone(payload.phone_number)
        if phone_e164 == (settings.founder_phone or "").strip():
            raise ConflictError(
                "An account with this mobile number already exists.",
                code="PHONE_ALREADY_EXISTS",
            )
        if await auth_repo.get_user_by_phone(phone_e164) is not None:
            raise ConflictError("An account with this mobile number already exists.", code="PHONE_ALREADY_EXISTS")

    if payload.password != payload.confirm_password:
        raise AuraError("Password and confirmation password do not match.", code="PASSWORD_MISMATCH", status_code=400)
    validate_password_strength(payload.password)

    existing = await auth_repo.get_user_by_email(email, include_password_hash=True)
    if existing is not None:
        if existing.get("is_founder"):
            raise ConflictError("An account with this email address already exists.", code="RESERVED_FOUNDER_EMAIL")
        raise ConflictError("An account with this email address already exists.", code="EMAIL_ALREADY_EXISTS")

    if not email_svc.is_configured and settings.app_env == "production":
        raise AuraError(
            email_svc.missing_config_message(),
            code="EMAIL_PROVIDER_NOT_CONFIGURED",
            status_code=503,
        )

    pw_hash = hash_password(payload.password)
    user = await auth_repo.create_user(
        full_name=payload.full_name,
        email=email,
        phone_number=phone_e164,
        password_hash=pw_hash,
        email_verified=False,
        phone_verified=False,
    )

    if not email_svc.is_configured:
        await auth_repo.log_login_attempt(
            user_id=user["id"],
            identifier=email,
            auth_method="email_register_direct",
            success=True,
            ip_address=ip_addr,
            user_agent=ua,
        )
        session_payload = await _issue_session_response(
            response=response,
            request=request,
            settings=settings,
            auth_repo=auth_repo,
            user=user,
            auth_method="email_register",
        )
        return {
            **session_payload,
            "registered": True,
            "email": email,
            "verification_required": False,
            "message": "Account created successfully.",
        }

    try:
        code = await auth_repo.prepare_verification_code(
            secret_key=settings.auth_secret_key,
            user_id=user["id"],
            target=email,
            channel="email",
            purpose="email_verify",
            ttl_seconds=600,
        )
        await email_svc.send_verification_email(
            to_email=email,
            recipient_name=user["full_name"],
            code=code,
            purpose_label="Email Verification",
            expires_minutes=10,
        )
    except Exception:
        await auth_repo.rollback_latest_verification_code(target=email, channel="email", purpose="email_verify")
        raise

    return {
        "registered": True,
        "email": email,
        "verification_required": True,
        "message": "Account created. Enter the 6-digit verification code sent to your email.",
    }


@router.post("/verify-email/resend")
async def resend_email_verification(
    payload: EmailTargetRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    email_svc: EmailDeliveryService = Depends(get_email_service),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    ip_addr, _ua = extract_client_meta(request)
    await limiter.check_rate_limit("resend_email", ip_addr or "local", max_requests=8, window_seconds=300)

    email = normalize_and_validate_email(payload.email)
    if not email_svc.is_configured:
        raise AuraError(email_svc.missing_config_message(), code="EMAIL_PROVIDER_NOT_CONFIGURED", status_code=503)

    user = await auth_repo.get_user_by_email(email)
    if user is None:
        return {"sent": True, "message": "If an unverified account exists for that email, a code was sent."}
    if user["email_verified"]:
        return {"sent": False, "already_verified": True, "message": "This email is already verified. You can sign in."}

    code = await auth_repo.prepare_verification_code(
        secret_key=settings.auth_secret_key,
        user_id=user["id"],
        target=email,
        channel="email",
        purpose="email_verify",
        ttl_seconds=600,
    )
    try:
        await email_svc.send_verification_email(
            to_email=email,
            recipient_name=user["full_name"],
            code=code,
            purpose_label="Email Verification",
            expires_minutes=10,
        )
    except Exception:
        await auth_repo.rollback_latest_verification_code(target=email, channel="email", purpose="email_verify")
        raise
    return {"sent": True, "message": "Verification code sent cleanly."}


@router.post("/verify-email")
async def verify_email_code(
    payload: EmailVerifyRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    ip_addr, ua = extract_client_meta(request)
    email = normalize_and_validate_email(payload.email)
    await limiter.check_rate_limit("verify_email", f"{ip_addr or 'local'}:{hash_token(email)}", max_requests=10, window_seconds=300)

    user = await auth_repo.get_user_by_email(email)
    if user is None:
        raise AuraError("Invalid verification code or email address.", code="VERIFICATION_CODE_MISSING", status_code=400)

    await auth_repo.verify_and_consume_code(
        secret_key=settings.auth_secret_key,
        target=email,
        channel="email",
        purpose="email_verify",
        submitted_code=payload.code,
    )
    await auth_repo.mark_email_verified(user["id"], email)
    await auth_repo.log_login_attempt(
        user_id=user["id"],
        identifier=email,
        auth_method="email_verification",
        success=True,
        ip_address=ip_addr,
        user_agent=ua,
    )
    return await _issue_session_response(
        response=response,
        request=request,
        settings=settings,
        auth_repo=auth_repo,
        user=user,
        auth_method="email_verification",
    )


@router.post("/login/email")
async def login_with_email(
    payload: EmailLoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    email_svc: EmailDeliveryService = Depends(get_email_service),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    ip_addr, ua = extract_client_meta(request)
    email = normalize_and_validate_email(payload.email)
    account_bucket = f"email_login:{hash_token(email)}"
    ip_bucket = f"ip_login:{ip_addr or 'local'}"

    try:
        await limiter.acquire_login_slot(
            account_bucket=account_bucket,
            ip_bucket=ip_bucket,
            ip_address=ip_addr or "local",
            max_account_attempts=settings.login_max_attempts,
            max_ip_attempts=settings.ip_login_max_attempts,
            window_seconds=settings.login_window_seconds,
            lockout_seconds=settings.login_lockout_seconds,
            challenge_token=payload.challenge_token,
            challenge_answer=payload.challenge_answer,
            secret_key=settings.auth_secret_key,
        )
    except AuraError as exc:
        await auth_repo.log_system_event(
            level="SECURITY",
            category="auth",
            message=f"Login gate ({exc.code}) triggered for {email} from IP {ip_addr}",
            user_id=None,
            status_code=exc.status_code,
            path="/api/auth/login/email",
        )
        raise

    slot_held = True
    try:
        user = await auth_repo.get_user_by_email(email, include_password_hash=True)
        password_ok = False
        if user is None:
            verify_dummy_password(payload.password)
        else:
            password_ok = bool(user.get("password_hash") and verify_password(payload.password, user.get("password_hash")))

        if user is None or not password_ok:
            fail_info = await limiter.record_login_failure(
                account_bucket=account_bucket,
                ip_bucket=ip_bucket,
                ip_address=ip_addr or "local",
                identifier=email,
                max_account_attempts=settings.login_max_attempts,
                max_ip_attempts=settings.ip_login_max_attempts,
                window_seconds=settings.login_window_seconds,
                lockout_seconds=settings.login_lockout_seconds,
            )
            slot_held = False
            attempts = fail_info["attempts"]
            remaining = fail_info["remaining_attempts"]

            if user is not None:
                await auth_repo.record_failed_login(
                    user["id"],
                    max_attempts=999999,
                    lock_seconds=settings.login_lockout_seconds,
                )

            await auth_repo.log_login_attempt(
                user_id=user["id"] if user else None,
                identifier=email,
                auth_method="email_password",
                success=False,
                failure_reason=f"Invalid credentials (attempt {attempts}/{settings.login_max_attempts})",
                ip_address=ip_addr,
                user_agent=ua,
            )
            is_priv = bool(user and user.get("role") in ("ADMIN", "SUPER_ADMIN"))
            await auth_repo.log_system_event(
                level="SECURITY" if (fail_info["account_locked"] or fail_info["ip_locked"] or is_priv) else "WARN",
                category="auth",
                message=(
                    f"Failed password attempt #{attempts} for {email} from IP {ip_addr}"
                    + (" [60s block activated]" if fail_info["account_locked"] else "")
                ),
                user_id=user["id"] if user else None,
                status_code=401,
                path="/api/auth/login/email",
            )

            retry_after = int(fail_info.get("retry_after_seconds") or 0)
            if fail_info["account_locked"] or fail_info["ip_locked"]:
                raise AuraError(
                    f"Invalid email or password. Too many failed attempts — login is temporarily blocked for {retry_after} seconds.",
                    code="INVALID_CREDENTIALS",
                    status_code=401,
                    details={
                        "remaining_attempts": 0,
                        "retry_after_seconds": retry_after,
                        "challenge_triggered": fail_info["challenge_triggered"],
                    },
                    headers={"Retry-After": str(retry_after)},
                )
            raise AuraError(
                f"Invalid email or password. {remaining} attempt{'s' if remaining != 1 else ''} remaining before temporary 60-second block.",
                code="INVALID_CREDENTIALS",
                status_code=401,
                details={
                    "remaining_attempts": remaining,
                    "challenge_triggered": fail_info["challenge_triggered"],
                },
            )

        # Password verified -> now safely check account status cleanly
        if user.get("status") == "suspended":
            await limiter.release_login_slot(account_bucket=account_bucket, ip_bucket=ip_bucket)
            slot_held = False
            raise ForbiddenError("This account has been suspended by an administrator.", code="ACCOUNT_SUSPENDED")
        if user.get("status") != "active":
            await limiter.release_login_slot(account_bucket=account_bucket, ip_bucket=ip_bucket)
            slot_held = False
            raise UnauthorizedError("Account is inactive.")
        if settings.require_email_verification and email_svc.is_configured and not user.get("email_verified"):
            await limiter.release_login_slot(account_bucket=account_bucket, ip_bucket=ip_bucket)
            slot_held = False
            raise ForbiddenError(
                "Please verify your email address before signing in.",
                code="EMAIL_NOT_VERIFIED",
            )

        await limiter.record_login_success(account_bucket=account_bucket, ip_bucket=ip_bucket)
        slot_held = False
        await auth_repo.log_login_attempt(
            user_id=user["id"],
            identifier=email,
            auth_method="email_password",
            success=True,
            ip_address=ip_addr,
            user_agent=ua,
        )
        return await _issue_session_response(
            response=response,
            request=request,
            settings=settings,
            auth_repo=auth_repo,
            user=user,
            auth_method="email_password",
        )
    finally:
        if slot_held:
            await limiter.release_login_slot(account_bucket=account_bucket, ip_bucket=ip_bucket)


# ------------------------------------------------------------------
# Mobile Number OTP Verification Disabled (Email/Password & Google OAuth active)
# ------------------------------------------------------------------


def _raise_mobile_otp_removed() -> None:
    raise AuraError(
        "Mobile OTP authentication has been disabled. Please register or sign in with your email and password or Google.",
        code="MOBILE_OTP_REMOVED",
        status_code=410,
    )


@router.post("/register/phone/request-otp")
async def request_phone_registration_otp() -> dict[str, Any]:
    _raise_mobile_otp_removed()


@router.post("/register/phone/verify", status_code=status.HTTP_410_GONE)
async def verify_phone_registration_otp() -> dict[str, Any]:
    _raise_mobile_otp_removed()


@router.post("/login/phone/request-otp")
async def request_phone_login_otp() -> dict[str, Any]:
    _raise_mobile_otp_removed()


@router.post("/login/phone/verify")
async def verify_phone_login_otp() -> dict[str, Any]:
    _raise_mobile_otp_removed()


# ------------------------------------------------------------------
# Password Recovery (Time-Limited Secure Reset Link + Session Revocation)
# ------------------------------------------------------------------


@router.post("/forgot-password")
async def forgot_password(
    payload: EmailTargetRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    email_svc: EmailDeliveryService = Depends(get_email_service),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    ip_addr, _ua = extract_client_meta(request)
    await limiter.check_rate_limit("forgot_password_ip", ip_addr or "local", max_requests=5, window_seconds=300)

    email = normalize_and_validate_email(payload.email)
    await limiter.check_rate_limit("forgot_password_email", hash_token(email), max_requests=5, window_seconds=300)
    if not email_svc.is_configured:
        raise AuraError(email_svc.missing_config_message(), code="EMAIL_PROVIDER_NOT_CONFIGURED", status_code=503)

    user = await auth_repo.get_user_by_email(email)
    if user is not None and user.get("status") == "active":
        raw_token = await auth_repo.prepare_password_reset_token(
            user_id=user["id"],
            email=email,
            ttl_seconds=900,
        )
        base_origin = settings.frontend_origin.rstrip("/")
        reset_url = f"{base_origin}/reset-password?token={quote(raw_token)}&email={quote(email)}"
        try:
            await email_svc.send_password_reset_link_email(
                to_email=email,
                recipient_name=user["full_name"],
                reset_url=reset_url,
                expires_minutes=15,
            )
        except Exception:
            await auth_repo.rollback_latest_verification_code(target=email, channel="email", purpose="password_reset")
            raise
    return {
        "sent": True,
        "message": "If an active account matches that email, a time-limited password reset link has been sent.",
    }


@router.post("/reset-password")
async def reset_password(
    payload: PasswordResetConfirmRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    ip_addr, ua = extract_client_meta(request)
    await limiter.check_rate_limit("reset_password", ip_addr or "local", max_requests=8, window_seconds=300)
    if payload.new_password != payload.confirm_password:
        raise AuraError("Passwords do not match.", code="PASSWORD_MISMATCH", status_code=400)
    validate_password_strength(payload.new_password)

    user: dict[str, Any] | None = None
    if payload.token:
        rec = await auth_repo.verify_and_consume_password_reset_token(payload.token)
        target_email = rec.get("target") or ""
        user = await auth_repo.get_user_by_email(target_email) if target_email else None
    elif payload.email and payload.code:
        email = normalize_and_validate_email(payload.email)
        user = await auth_repo.get_user_by_email(email)
        if user is None:
            raise AuraError("Invalid email or reset code.", code="INVALID_RESET_REQUEST", status_code=400)
        await auth_repo.verify_and_consume_code(
            secret_key=settings.auth_secret_key,
            target=email,
            channel="email",
            purpose="password_reset",
            submitted_code=payload.code,
        )
    else:
        raise AuraError("A valid password reset token is required.", code="RESET_TOKEN_MISSING", status_code=400)

    if user is None:
        raise AuraError("Invalid or expired password reset request.", code="INVALID_RESET_REQUEST", status_code=400)

    pw_hash = hash_password(payload.new_password)
    await auth_repo.set_user_password(user["id"], pw_hash, mark_email_verified=True)
    await auth_repo.revoke_all_user_sessions(user["id"])
    buckets_to_clear: list[str] = []
    if user.get("email"):
        buckets_to_clear.append(f"email_login:{hash_token(user['email'].strip().lower())}")
    if user.get("phone_number"):
        buckets_to_clear.append(f"phone_login:{hash_token(user['phone_number'])}")
    await limiter.clear_account_buckets(buckets_to_clear)

    await auth_repo.log_login_attempt(
        user_id=user["id"],
        identifier=user.get("email") or user["id"],
        auth_method="password_reset",
        success=True,
        ip_address=ip_addr,
        user_agent=ua,
    )
    return {"reset": True, "message": "Password reset successfully. All active sessions have been signed out."}


# ------------------------------------------------------------------
# Unified Google OAuth 2.0 + OIDC ID Token Flow (Automatic Founder Recognition)
# ------------------------------------------------------------------


async def _build_google_authorize_url(
    *,
    request: Request,
    settings: Settings,
    google_svc: GoogleOAuthService,
    limiter: PersistentAuthRateLimiter,
) -> str:
    ip_addr, _ua = extract_client_meta(request)
    await limiter.check_rate_limit("google_oauth_start", ip_addr or "local", max_requests=25, window_seconds=60)
    if not google_svc.is_configured:
        raise AuraError(
            google_svc.missing_config_message(),
            code="GOOGLE_OAUTH_NOT_CONFIGURED",
            status_code=503,
        )
    verifier, challenge = generate_pkce_pair()
    nonce = verifier[:24]
    state = sign_oauth_state(
        settings.auth_secret_key,
        flow="unified",
        code_verifier=verifier,
        nonce=nonce,
        redirect_to="/dashboard",
    )
    return google_svc.build_authorize_url(state=state, code_challenge=challenge, nonce=nonce)


async def _complete_google_oauth_login(
    *,
    code: str,
    state: str,
    request: Request,
    response: Response,
    settings: Settings,
    auth_repo: AuthRepository,
    google_svc: GoogleOAuthService,
    limiter: PersistentAuthRateLimiter,
) -> dict[str, Any]:
    ip_addr, ua = extract_client_meta(request)
    await limiter.check_rate_limit("google_oauth_cb", ip_addr or "local", max_requests=25, window_seconds=60)
    if not google_svc.is_configured:
        raise AuraError(
            google_svc.missing_config_message(),
            code="GOOGLE_OAUTH_NOT_CONFIGURED",
            status_code=503,
        )
    state_data = verify_oauth_state(settings.auth_secret_key, state)

    claims = await google_svc.exchange_code_and_verify_id_token(
        code=code,
        code_verifier=state_data["cv"],
        expected_nonce=state_data.get("nonce"),
    )
    google_sub = claims["sub"]
    google_email = claims["email"]

    user = await auth_repo.get_user_by_auth_identity("google", google_sub)
    if user is None:
        existing_by_email = await auth_repo.get_user_by_email(google_email)
        if existing_by_email is not None:
            if not existing_by_email["email_verified"] and not existing_by_email["is_founder"]:
                raise ConflictError(
                    "An unverified account exists with this email. Verify email ownership before linking Google Sign-In.",
                    code="UNVERIFIED_LINK_CONFLICT",
                )
            user = existing_by_email
            if not user["email_verified"]:
                await auth_repo.mark_email_verified(user["id"], google_email)
            await auth_repo.upsert_auth_identity(
                user_id=user["id"],
                provider="google",
                provider_subject=google_sub,
                verified=True,
                metadata={"email": google_email},
            )
        else:
            user = await auth_repo.create_user(
                full_name=claims["full_name"],
                email=google_email,
                email_verified=True,
                avatar_url=claims["avatar_url"],
            )
            await auth_repo.upsert_auth_identity(
                user_id=user["id"],
                provider="google",
                provider_subject=google_sub,
                verified=True,
                metadata={"email": google_email},
            )
    if claims.get("avatar_url") and not user.get("avatar_url"):
        user = await auth_repo.update_user_profile(
            user["id"],
            full_name=user["full_name"],
            avatar_url=claims["avatar_url"],
        )

    _check_account_not_locked(user)

    await auth_repo.log_login_attempt(
        user_id=user["id"],
        identifier=google_email,
        auth_method="google_oauth",
        success=True,
        ip_address=ip_addr,
        user_agent=ua,
    )
    sess = await _issue_session_response(
        response=response,
        request=request,
        settings=settings,
        auth_repo=auth_repo,
        user=user,
        auth_method="google_oauth",
    )
    sess["redirect_to"] = "/dashboard"
    return sess


@router.get("/google/start")
async def google_oauth_start(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    google_svc: GoogleOAuthService = Depends(get_google_oauth_service),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    auth_url = await _build_google_authorize_url(
        request=request,
        settings=settings,
        google_svc=google_svc,
        limiter=limiter,
    )
    return {"authorize_url": auth_url, "flow": "unified"}


@router.post("/google/callback")
async def google_oauth_callback(
    payload: GoogleCallbackRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    google_svc: GoogleOAuthService = Depends(get_google_oauth_service),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    return await _complete_google_oauth_login(
        code=payload.code,
        state=payload.state,
        request=request,
        response=response,
        settings=settings,
        auth_repo=auth_repo,
        google_svc=google_svc,
        limiter=limiter,
    )


@google_redirect_router.get("/google/login")
async def google_oauth_login_redirect(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    google_svc: GoogleOAuthService = Depends(get_google_oauth_service),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> RedirectResponse:
    """Direct browser redirect endpoint to start Google OAuth 2.0 via FastAPI backend."""
    frontend_base = settings.frontend_origin.rstrip("/")
    try:
        auth_url = await _build_google_authorize_url(
            request=request,
            settings=settings,
            google_svc=google_svc,
            limiter=limiter,
        )
    except AuraError as exc:
        return RedirectResponse(
            url=f"{frontend_base}/login?auth_error={quote(exc.message, safe='')}",
            status_code=302,
        )
    return RedirectResponse(url=auth_url, status_code=302)


@google_redirect_router.get("/google/callback")
async def google_oauth_callback_redirect(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    google_svc: GoogleOAuthService = Depends(get_google_oauth_service),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> RedirectResponse:
    """Direct FastAPI Google OAuth callback: verifies token, sets HttpOnly cookies, redirects to Vercel."""
    frontend_base = settings.frontend_origin.rstrip("/")
    if error:
        safe_err = f"Google sign-in declined: {error.strip()[:60]}"
        return RedirectResponse(
            url=f"{frontend_base}/login?auth_error={quote(safe_err, safe='')}",
            status_code=302,
        )
    if not code.strip() or not state.strip():
        return RedirectResponse(
            url=f"{frontend_base}/login?auth_error={quote('Invalid Google OAuth callback parameters.', safe='')}",
            status_code=302,
        )

    redirect_resp = RedirectResponse(url=f"{frontend_base}/dashboard", status_code=302)
    try:
        await _complete_google_oauth_login(
            code=code.strip(),
            state=state.strip(),
            request=request,
            response=redirect_resp,
            settings=settings,
            auth_repo=auth_repo,
            google_svc=google_svc,
            limiter=limiter,
        )
    except AuraError as exc:
        return RedirectResponse(
            url=f"{frontend_base}/login?auth_error={quote(exc.message, safe='')}",
            status_code=302,
        )
    except Exception:
        return RedirectResponse(
            url=f"{frontend_base}/login?auth_error={quote('Could not complete Google authentication.', safe='')}",
            status_code=302,
        )
    return redirect_resp


# ------------------------------------------------------------------
# Logout, Session Management & Self-Service Account
# ------------------------------------------------------------------


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    auth_repo: AuthRepository = Depends(get_auth_repo),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, bool]:
    raw_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    raw_refresh = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
    if raw_token or raw_refresh:
        await auth_repo.revoke_session(raw_token, raw_refresh)
    clear_auth_cookies(response, settings=settings)
    return {"logged_out": True}


@router.post("/logout-all")
async def logout_all_sessions(
    response: Response,
    current_user: dict[str, Any] = Depends(get_current_user),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, bool]:
    await auth_repo.revoke_all_user_sessions(current_user["id"])
    clear_auth_cookies(response, settings=settings)
    return {"logged_out": True}


@router.get("/sessions")
async def list_my_sessions(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> list[dict[str, Any]]:
    session = getattr(request.state, "session", {})
    return await auth_repo.list_user_sessions(
        current_user["id"],
        current_session_id=session.get("id"),
    )


@router.delete("/sessions/{session_id}")
async def revoke_my_session(
    session_id: str,
    request: Request,
    response: Response,
    current_user: dict[str, Any] = Depends(get_current_user),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    session = getattr(request.state, "session", {})
    revoked = await auth_repo.revoke_user_session_by_id(current_user["id"], session_id)
    is_current = bool(session.get("id") == session_id)
    if revoked and is_current:
        clear_auth_cookies(response, settings=settings)
    return {"revoked": revoked, "logged_out": bool(revoked and is_current)}


@router.patch("/profile", response_model=UserSafeOut)
async def update_my_profile(
    payload: ProfileUpdateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> UserSafeOut:
    updated = await auth_repo.update_user_profile(
        current_user["id"],
        full_name=payload.full_name,
        avatar_url=payload.avatar_url,
    )
    return UserSafeOut(**updated)


@router.post("/change-password")
async def change_my_password(
    payload: ChangePasswordRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    if payload.new_password != payload.confirm_password:
        raise AuraError("New password and confirmation do not match.", code="PASSWORD_MISMATCH", status_code=400)
    validate_password_strength(payload.new_password)

    full_row = await auth_repo.get_user_by_id(current_user["id"], include_secret_meta=True)
    if full_row is None:
        raise UnauthorizedError("User not found.")

    if full_row.get("password_hash"):
        if not payload.current_password or not verify_password(payload.current_password, full_row["password_hash"]):
            raise UnauthorizedError("Current password is incorrect.")

    await auth_repo.set_user_password(current_user["id"], hash_password(payload.new_password))
    return {"updated": True, "message": "Password updated cleanly."}
