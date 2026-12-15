"""Genuine Email, SMS OTP, and Google OAuth 2.0 integration services."""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.core.config import Settings
from app.core.exceptions import AuraError

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")


class EmailDeliveryService:
    """Sends verification & password reset emails via configured SMTP or Resend API."""

    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return self.settings.is_email_configured

    @property
    def provider_name(self) -> str:
        if self.settings.resend_api_key:
            return "resend"
        if self.settings.smtp_host and self.settings.smtp_user and self.settings.smtp_password:
            return "smtp"
        return "none"

    @staticmethod
    def missing_config_message() -> str:
        return (
            "Email delivery is not configured on the backend. Configure either SMTP_HOST, SMTP_USER, SMTP_PASSWORD "
            "(and SMTP_FROM_EMAIL) or RESEND_API_KEY in backend/.env."
        )

    async def _dispatch_email(
        self,
        *,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str,
    ) -> None:
        if not self.is_configured:
            raise AuraError(
                self.missing_config_message(),
                code="EMAIL_PROVIDER_NOT_CONFIGURED",
                status_code=503,
            )

        if self.settings.resend_api_key:
            async with httpx.AsyncClient(timeout=15.0, transport=self._transport) as client:
                resp = await client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {self.settings.resend_api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "from": self.settings.email_from,
                        "to": [to_email],
                        "subject": subject,
                        "html": html_body,
                        "text": text_body,
                    },
                )
            if resp.status_code >= 400:
                raise AuraError(
                    f"Email provider rejected message ({resp.status_code}).",
                    code="EMAIL_DELIVERY_FAILED",
                    status_code=502,
                )
            return

        await asyncio.to_thread(
            self._send_smtp_sync,
            to_email=to_email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )

    async def send_verification_email(
        self,
        *,
        to_email: str,
        recipient_name: str,
        code: str,
        purpose_label: str,
        expires_minutes: int = 10,
    ) -> None:
        subject = f"{self.settings.app_name} — {purpose_label} Verification Code"
        text_body = (
            f"Hello {recipient_name or 'there'},\n\n"
            f"Your {self.settings.app_name} {purpose_label.lower()} code is: {code}\n"
            f"This code expires in {expires_minutes} minutes and can only be used once.\n\n"
            f"If you did not request this, you can safely ignore this message."
        )
        html_body = (
            f"<div style='font-family:Arial,sans-serif;max-width:520px;padding:20px;background:#0f1117;color:#f4f4f5;border-radius:12px;'>"
            f"<h2 style='margin:0 0 12px;color:#f0abfc;'>{self.settings.app_name}</h2>"
            f"<p>Hello {recipient_name or 'there'},</p>"
            f"<p>Use this verification code to complete your <strong>{purpose_label.lower()}</strong>:</p>"
            f"<div style='font-size:28px;font-weight:700;letter-spacing:6px;padding:14px 18px;background:#18181f;border:1px solid #3f3f46;border-radius:10px;display:inline-block;margin:10px 0;color:#ffffff;'>{code}</div>"
            f"<p style='color:#a1a1aa;font-size:13px;'>Valid for {expires_minutes} minutes. Never share this code with anyone.</p>"
            f"</div>"
        )
        await self._dispatch_email(
            to_email=to_email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )

    async def send_password_reset_link_email(
        self,
        *,
        to_email: str,
        recipient_name: str,
        reset_url: str,
        expires_minutes: int = 15,
    ) -> None:
        subject = f"{self.settings.app_name} — Reset Your Password"
        text_body = (
            f"Hello {recipient_name or 'there'},\n\n"
            f"A password reset was requested for your {self.settings.app_name} account.\n"
            f"Open this single-use link within {expires_minutes} minutes to choose a new password:\n\n"
            f"{reset_url}\n\n"
            f"If you did not request this reset, you can safely ignore this email."
        )
        html_body = (
            f"<div style='font-family:Arial,sans-serif;max-width:520px;padding:22px;background:#0a0b12;color:#f4f4f5;border-radius:14px;'>"
            f"<h2 style='margin:0 0 12px;color:#38bdf8;'>{self.settings.app_name}</h2>"
            f"<p>Hello {recipient_name or 'there'},</p>"
            f"<p>Click below within <strong>{expires_minutes} minutes</strong> to reset your password:</p>"
            f"<p style='margin:18px 0;'><a href='{reset_url}' style='display:inline-block;padding:11px 20px;border-radius:999px;background:#22d3ee;color:#080a0f;font-weight:700;text-decoration:none;'>Reset Password</a></p>"
            f"<p style='color:#a1a1aa;font-size:12px;word-break:break-all;'>Or paste this single-use link: {reset_url}</p>"
            f"</div>"
        )
        await self._dispatch_email(
            to_email=to_email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )

    def _send_smtp_sync(self, *, to_email: str, subject: str, text_body: str, html_body: str) -> None:
        from_addr = (self.settings.smtp_from_email or self.settings.smtp_user or "noreply@aura-ai.local").strip()
        msg = EmailMessage()
        msg["From"] = from_addr
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")

        try:
            ctx = ssl.create_default_context()
            if self.settings.smtp_port == 465:
                with smtplib.SMTP_SSL(self.settings.smtp_host, self.settings.smtp_port, timeout=15, context=ctx) as server:
                    server.login(self.settings.smtp_user, self.settings.smtp_password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=15) as server:
                    if self.settings.smtp_use_tls:
                        server.starttls(context=ctx)
                    server.login(self.settings.smtp_user, self.settings.smtp_password)
                    server.send_message(msg)
        except Exception as exc:
            raise AuraError(
                f"Failed to deliver email via SMTP: {type(exc).__name__}",
                code="EMAIL_DELIVERY_FAILED",
                status_code=502,
            ) from exc


class SmsDeliveryService:
    """Sends SMS OTPs via official Twilio Messages API (fails closed if unconfigured)."""

    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return self.settings.is_sms_configured

    @staticmethod
    def missing_config_message() -> str:
        return (
            "Mobile SMS OTP delivery is not configured on the backend. Add TWILIO_ACCOUNT_SID, "
            "TWILIO_AUTH_TOKEN, and TWILIO_PHONE_NUMBER in backend/.env."
        )

    async def send_otp(self, *, to_phone_e164: str, code: str, expires_minutes: int = 5) -> None:
        if not self.is_configured:
            raise AuraError(
                self.missing_config_message(),
                code="SMS_PROVIDER_NOT_CONFIGURED",
                status_code=503,
            )

        sid = self.settings.twilio_account_sid
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        body = f"Your {self.settings.app_name} verification code is {code}. Valid for {expires_minutes} minutes."

        async with httpx.AsyncClient(timeout=15.0, transport=self._transport) as client:
            resp = await client.post(
                url,
                auth=(sid, self.settings.twilio_auth_token),
                data={
                    "From": self.settings.twilio_phone_number,
                    "To": to_phone_e164,
                    "Body": body,
                },
            )
        if resp.status_code >= 400:
            raise AuraError(
                f"SMS provider rejected OTP request ({resp.status_code}).",
                code="SMS_DELIVERY_FAILED",
                status_code=502,
            )


class GoogleOAuthService:
    """Official Google OAuth 2.0 + OIDC ID Token RS256 JWKS verification service."""

    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return self.settings.is_google_oauth_configured

    def missing_config_message(self) -> str:
        missing = self.settings.missing_google_oauth_vars or [
            "GOOGLE_CLIENT_ID",
            "GOOGLE_CLIENT_SECRET",
            "GOOGLE_REDIRECT_URI",
        ]
        return (
            f"Google Sign-In is not configured on the backend. Missing: {', '.join(missing)}. "
            "Set them in Render Environment Variables (or backend/.env locally)."
        )

    def build_authorize_url(self, *, state: str, code_challenge: str, nonce: str) -> str:
        if not self.is_configured:
            raise AuraError(
                self.missing_config_message(),
                code="GOOGLE_OAUTH_NOT_CONFIGURED",
                status_code=503,
            )
        params = {
            "client_id": self.settings.google_client_id,
            "redirect_uri": self.settings.google_redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "online",
            "prompt": "select_account",
        }
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    async def exchange_code_and_verify_id_token(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str | None = None,
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise AuraError(
                self.missing_config_message(),
                code="GOOGLE_OAUTH_NOT_CONFIGURED",
                status_code=503,
            )

        async with httpx.AsyncClient(timeout=15.0, transport=self._transport) as client:
            token_resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": self.settings.google_client_id,
                    "client_secret": self.settings.google_client_secret,
                    "code": code,
                    "code_verifier": code_verifier,
                    "grant_type": "authorization_code",
                    "redirect_uri": self.settings.google_redirect_uri,
                },
            )
            if token_resp.status_code >= 400:
                google_err = ""
                try:
                    err_body = token_resp.json()
                    if isinstance(err_body, dict) and isinstance(err_body.get("error"), str):
                        google_err = err_body["error"].strip()
                except Exception:
                    google_err = ""
                detail_suffix = f" ({google_err})" if google_err else ""
                raise AuraError(
                    f"Google OAuth authorization code exchange failed{detail_suffix}.",
                    code="GOOGLE_TOKEN_EXCHANGE_FAILED",
                    status_code=401,
                )
            token_data = token_resp.json()
            raw_id_token = token_data.get("id_token")
            if not raw_id_token or not isinstance(raw_id_token, str):
                raise AuraError("Google response did not contain a valid ID token.", code="INVALID_ID_TOKEN", status_code=401)

            jwks_resp = await client.get(GOOGLE_JWKS_URL)
            if jwks_resp.status_code >= 400:
                raise AuraError("Could not fetch Google signing keys.", code="GOOGLE_JWKS_ERROR", status_code=502)
            jwks_data = jwks_resp.json()

        return self.verify_id_token_claims(
            raw_id_token=raw_id_token,
            jwks_data=jwks_data,
            expected_nonce=expected_nonce,
        )

    def verify_id_token_claims(
        self,
        *,
        raw_id_token: str,
        jwks_data: dict[str, Any],
        expected_nonce: str | None = None,
    ) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(raw_id_token)
            kid = header.get("kid")
            keys = jwks_data.get("keys") or []
            jwk_dict = next((k for k in keys if k.get("kid") == kid), None)
            if jwk_dict is None:
                raise AuraError("Matching Google signing key not found.", code="INVALID_ID_TOKEN", status_code=401)
            signing_key = jwt.PyJWK.from_dict(jwk_dict).key
            claims = jwt.decode(
                raw_id_token,
                key=signing_key,
                algorithms=["RS256"],
                audience=self.settings.google_client_id,
                leeway=30,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except AuraError:
            raise
        except jwt.ExpiredSignatureError as exc:
            raise AuraError("Google ID token has expired.", code="ID_TOKEN_EXPIRED", status_code=401) from exc
        except jwt.InvalidAudienceError as exc:
            raise AuraError("Google ID token audience mismatch.", code="INVALID_ID_TOKEN_AUDIENCE", status_code=401) from exc
        except jwt.PyJWTError as exc:
            raise AuraError("Google ID token signature or claims verification failed.", code="INVALID_ID_TOKEN", status_code=401) from exc

        if claims.get("iss") not in GOOGLE_ISSUERS:
            raise AuraError("Invalid Google ID token issuer.", code="INVALID_ID_TOKEN_ISSUER", status_code=401)

        if expected_nonce and claims.get("nonce") != expected_nonce:
            raise AuraError("Google ID token nonce mismatch.", code="INVALID_ID_TOKEN_NONCE", status_code=401)

        if claims.get("email_verified") is not True:
            raise AuraError(
                "Google account email is not verified.",
                code="GOOGLE_EMAIL_NOT_VERIFIED",
                status_code=401,
            )

        email = str(claims.get("email") or "").strip().lower()
        sub = str(claims.get("sub") or "").strip()
        if not email or not sub:
            raise AuraError("Google ID token missing subject or email.", code="INVALID_ID_TOKEN", status_code=401)

        return {
            "sub": sub,
            "email": email,
            "email_verified": True,
            "full_name": str(claims.get("name") or email.split("@")[0]).strip(),
            "avatar_url": str(claims.get("picture") or "").strip(),
        }
