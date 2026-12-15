"""Reusable StorageBackend abstraction for local disk (dev) and Supabase Storage (production)."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.core.exceptions import AuraError, sanitize_error_message

logger = logging.getLogger("aura.storage")

_SAFE_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9._\-/]+")


def sanitize_storage_key(raw_key: str) -> str:
    """Normalize an object key and block path traversal segments."""
    cleaned = (raw_key or "").replace("\\", "/").strip().lstrip("/")
    if not cleaned:
        raise AuraError("Invalid empty storage key.", code="INVALID_STORAGE_KEY", status_code=400)
    parts = [p for p in cleaned.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise AuraError("Storage path traversal is forbidden.", code="INVALID_STORAGE_KEY", status_code=400)
    safe_parts = [_SAFE_SEGMENT_RE.sub("_", p) for p in parts]
    return "/".join(safe_parts)


def verify_owner_key(key: str, *, user_id: str) -> bool:
    """Confirm an owner-scoped object key belongs strictly to user_id."""
    norm = (key or "").replace("\\", "/").lstrip("/")
    parts = norm.split("/")
    if len(parts) < 3:
        return False
    return parts[1] == str(user_id)


class StorageBackend(Protocol):
    """Protocol for persistent binary storage backends."""

    provider: str

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> str: ...

    async def get_bytes(self, key: str) -> bytes | None: ...

    async def delete_object(self, key: str) -> None: ...

    async def close(self) -> None: ...


class LocalStorageBackend:
    """Local filesystem storage backend used in development / SQLite deployments."""

    provider = "local"

    def __init__(self, *, root_dir: Path, extra_allowed_roots: list[Path] | None = None) -> None:
        self.root_dir = root_dir.resolve()
        self.allowed_roots = [self.root_dir]
        for extra in extra_allowed_roots or []:
            resolved = extra.resolve()
            if resolved not in self.allowed_roots:
                self.allowed_roots.append(resolved)

    def _resolve_read_path(self, key_or_path: str) -> Path | None:
        raw = (key_or_path or "").strip()
        if not raw:
            return None
        candidate = Path(raw)
        if candidate.is_absolute():
            resolved = candidate.resolve()
            if any(root == resolved or root in resolved.parents for root in self.allowed_roots):
                return resolved
            return None
        safe_key = sanitize_storage_key(raw)
        resolved = (self.root_dir / safe_key).resolve()
        if self.root_dir not in resolved.parents:
            return None
        return resolved

    def _resolve_write_path(self, key: str) -> Path:
        safe_key = sanitize_storage_key(key)
        resolved = (self.root_dir / safe_key).resolve()
        if self.root_dir not in resolved.parents:
            raise AuraError("Invalid storage destination.", code="INVALID_STORAGE_KEY", status_code=400)
        return resolved

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        if not data:
            raise AuraError("Refusing to store empty file payload.", code="EMPTY_STORAGE_PAYLOAD", status_code=400)
        target = self._resolve_write_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return str(target)

    async def get_bytes(self, key: str) -> bytes | None:
        path = self._resolve_read_path(key)
        if path is None or not path.is_file():
            return None
        try:
            return path.read_bytes()
        except OSError:
            return None

    async def delete_object(self, key: str) -> None:
        path = self._resolve_read_path(key)
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    async def close(self) -> None:
        return None


class SupabaseStorageBackend:
    """Private Supabase Storage REST API backend (zero extra SDK dependencies)."""

    provider = "supabase"

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        bucket: str = "aura-assets",
        timeout_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = supabase_url.strip().rstrip("/")
        self._service_role_key = service_role_key.strip()
        self.bucket = bucket.strip().strip("/") or "aura-assets"
        self._timeout = timeout_seconds
        self._transport = transport
        self._http: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
                follow_redirects=True,
            )
        return self._http

    def _headers(self, *, content_type: str | None = None, upsert: bool = False) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._service_role_key}",
            "apikey": self._service_role_key,
        }
        if content_type:
            headers["Content-Type"] = content_type
        if upsert:
            headers["x-upsert"] = "true"
        return headers

    def _object_url(self, key: str) -> str:
        safe_key = sanitize_storage_key(key)
        encoded_key = quote(safe_key, safe="/")
        encoded_bucket = quote(self.bucket, safe="")
        return f"{self.base_url}/storage/v1/object/{encoded_bucket}/{encoded_key}"

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        if not data:
            raise AuraError("Refusing to upload empty file payload.", code="EMPTY_STORAGE_PAYLOAD", status_code=400)
        safe_key = sanitize_storage_key(key)
        url = self._object_url(safe_key)
        try:
            resp = await self._get_client().post(
                url,
                content=data,
                headers=self._headers(content_type=content_type, upsert=True),
            )
        except httpx.HTTPError as exc:
            raise AuraError(
                f"Persistent storage upload failed: {sanitize_error_message(str(exc))}",
                code="STORAGE_UPLOAD_FAILED",
                status_code=502,
            ) from exc

        if resp.status_code >= 400:
            detail = sanitize_error_message(resp.text[:240]) or f"HTTP {resp.status_code}"
            logger.warning("Supabase storage upload failed (%s): %s", resp.status_code, detail)
            raise AuraError(
                f"Persistent storage upload failed (status {resp.status_code}). Check SUPABASE_STORAGE_BUCKET and credentials.",
                code="STORAGE_UPLOAD_FAILED",
                status_code=502,
            )
        return safe_key

    async def get_bytes(self, key: str) -> bytes | None:
        safe_key = sanitize_storage_key(key)
        url = self._object_url(safe_key)
        try:
            resp = await self._get_client().get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            logger.warning("Supabase storage fetch error: %s", sanitize_error_message(str(exc)))
            raise AuraError(
                "Unable to retrieve file from persistent storage right now.",
                code="STORAGE_READ_FAILED",
                status_code=502,
            ) from exc

        if resp.status_code in (400, 404):
            # Supabase returns 400/404 with "not_found" when object does not exist
            return None
        if resp.status_code >= 400:
            logger.warning("Supabase storage fetch returned HTTP %s", resp.status_code)
            raise AuraError(
                f"Persistent storage retrieval failed (status {resp.status_code}).",
                code="STORAGE_READ_FAILED",
                status_code=502,
            )
        return resp.content

    async def delete_object(self, key: str) -> None:
        safe_key = sanitize_storage_key(key)
        url = self._object_url(safe_key)
        try:
            await self._get_client().delete(url, headers=self._headers())
        except httpx.HTTPError as exc:
            logger.warning("Supabase storage delete failed: %s", sanitize_error_message(str(exc)))

    async def create_signed_url(self, key: str, *, expires_in: int = 300) -> str | None:
        """Create a short-lived signed URL for private bucket reads (never public)."""
        safe_key = sanitize_storage_key(key)
        encoded_bucket = quote(self.bucket, safe="")
        encoded_key = quote(safe_key, safe="/")
        url = f"{self.base_url}/storage/v1/object/sign/{encoded_bucket}/{encoded_key}"
        try:
            resp = await self._get_client().post(
                url,
                json={"expiresIn": max(30, min(3600, int(expires_in)))},
                headers=self._headers(content_type="application/json"),
            )
            if resp.status_code >= 400:
                return None
            signed_path = str((resp.json() or {}).get("signedURL") or "").strip()
            if not signed_path:
                return None
            if signed_path.startswith("http"):
                return signed_path
            return f"{self.base_url}/storage/v1{signed_path}" if signed_path.startswith("/object/") else f"{self.base_url}{signed_path}"
        except Exception:
            return None

    async def close(self) -> None:
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
        self._http = None


class StorageManager:
    """Coordinates active write backend plus safe legacy 'local' fallback reads."""

    def __init__(
        self,
        *,
        active: StorageBackend,
        local_fallback: LocalStorageBackend,
    ) -> None:
        self.active = active
        self.local = local_fallback

    @property
    def provider(self) -> str:
        return self.active.provider

    def backend_for(self, provider: str | None) -> StorageBackend:
        norm = (provider or "local").strip().lower()
        if norm == "supabase" and self.active.provider == "supabase":
            return self.active
        return self.local

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> tuple[str, str]:
        """Persist bytes using the active backend; returns (storage_provider, storage_path)."""
        stored_path = await self.active.put_bytes(key, data, content_type=content_type)
        return self.active.provider, stored_path

    async def get_bytes(self, storage_path: str, *, storage_provider: str | None = None) -> bytes | None:
        """Read bytes from the recorded storage_provider with clean None when missing/expired."""
        norm = (storage_provider or "").strip().lower()
        if norm == "supabase":
            if self.active.provider != "supabase":
                # Production row stored in Supabase, but current runtime lacks Supabase storage creds
                return None
            return await self.active.get_bytes(storage_path)
        if norm == "local" or not norm:
            return await self.local.get_bytes(storage_path)
        return await self.backend_for(norm).get_bytes(storage_path)

    async def delete_object(self, storage_path: str, *, storage_provider: str | None = None) -> None:
        norm = (storage_provider or "local").strip().lower()
        if norm == "supabase" and self.active.provider == "supabase":
            await self.active.delete_object(storage_path)
        else:
            await self.local.delete_object(storage_path)

    async def close(self) -> None:
        await self.active.close()
        if self.local is not self.active:
            await self.local.close()


def build_storage_manager(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> StorageManager:
    """Select Supabase Storage in production when configured, else LocalStorageBackend."""
    local_root = settings.upload_dir.parent
    local_backend = LocalStorageBackend(
        root_dir=local_root,
        extra_allowed_roots=[settings.upload_dir, settings.generated_images_dir],
    )
    if settings.is_supabase_storage_configured:
        active: StorageBackend = SupabaseStorageBackend(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
            bucket=settings.supabase_storage_bucket,
            transport=transport,
        )
        return StorageManager(active=active, local_fallback=local_backend)
    return StorageManager(active=local_backend, local_fallback=local_backend)
