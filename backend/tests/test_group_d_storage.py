"""Group D tests: persistent StorageBackend (local + Supabase mock), owner isolation, expired images, and document persistence."""

from __future__ import annotations

import base64
import tempfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport

from app.core.config import Settings
from app.core.exceptions import AuraError
from app.main import create_app
from app.services.storage import (
    LocalStorageBackend,
    SupabaseStorageBackend,
    build_storage_manager,
    sanitize_storage_key,
)

# Valid minimal 1x1 PNG (>64 bytes via safe padding chunk)
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
) + (b"\x00" * 32)


def _settings(tmp: str, *, supabase_url: str = "", supabase_key: str = "") -> Settings:
    return Settings(
        APP_ENV="development",
        DATABASE_URL="",
        DATABASE_PATH=str(Path(tmp) / "storage_test.db"),
        UPLOAD_DIR=str(Path(tmp) / "data" / "uploads"),
        GENERATED_IMAGES_DIR=str(Path(tmp) / "data" / "generated_images"),
        POLLINATIONS_API_KEY="fake-pollinations-key",
        GROQ_API_KEY="fake-groq-key",
        REQUIRE_EMAIL_VERIFICATION=False,
        AUTH_SECRET_KEY="test-group-d-storage-secret-at-least-32-bytes",
        FOUNDER_ADMIN_EMAIL="founder@example.com",
        FOUNDER_NAME="Founder",
        FOUNDER_ADMIN_PASSWORD="FounderPassword!123",
        SUPABASE_URL=supabase_url,
        SUPABASE_SERVICE_ROLE_KEY=supabase_key,
        SUPABASE_STORAGE_BUCKET="aura-assets",
    )


class _FakePollinations:
    is_configured = True
    last_live_error = None

    def __init__(self, payload_bytes: bytes = _TINY_PNG) -> None:
        self.payload_bytes = payload_bytes

    async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        return [{"id": "black-forest-labs/flux.1-schnell", "available": True, "paid_only": False}]

    async def generate_image(self, *, prompt: str, model: str | None = None, width: int = 1024, height: int = 1024, seed: int | None = None) -> dict[str, Any]:
        return {
            "bytes": self.payload_bytes,
            "mime_type": "image/png",
            "ext": "png",
            "model": model or "black-forest-labs/flux.1-schnell",
            "width": width,
            "height": height,
            "latency_ms": 120,
        }

    async def close(self) -> None:
        return None


def _make_mock_supabase_transport(store: dict[str, tuple[bytes, str]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/storage/v1/object/sign/"):
            return httpx.Response(200, json={"signedURL": "/object/sign/aura-assets/demo?token=signed123"})
        prefix = "/storage/v1/object/aura-assets/"
        if not path.startswith(prefix):
            return httpx.Response(404, json={"error": "not_found"})
        key = path[len(prefix) :]
        if request.method == "POST":
            store[key] = (request.content, request.headers.get("content-type", "application/octet-stream"))
            return httpx.Response(200, json={"Key": f"aura-assets/{key}"})
        if request.method == "GET":
            item = store.get(key)
            if item is None:
                return httpx.Response(404, json={"error": "not_found"})
            data, ctype = item
            return httpx.Response(200, content=data, headers={"content-type": ctype})
        if request.method == "DELETE":
            store.pop(key, None)
            return httpx.Response(200, json={"message": "Deleted"})
        return httpx.Response(405)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_local_and_supabase_storage_backends():
    with tempfile.TemporaryDirectory() as tmp:
        local = LocalStorageBackend(root_dir=Path(tmp))
        # Path traversal blocked
        with pytest.raises(AuraError):
            sanitize_storage_key("../secret.txt")
        with pytest.raises(AuraError):
            await local.put_bytes("a/../../escape.txt", b"bad")

        stored = await local.put_bytes("generated_images/u1/test.png", _TINY_PNG, content_type="image/png")
        assert await local.get_bytes(stored) == _TINY_PNG
        await local.delete_object(stored)
        assert await local.get_bytes(stored) is None

    # Supabase Storage REST backend via mocked transport
    objects: dict[str, tuple[bytes, str]] = {}
    sb = SupabaseStorageBackend(
        supabase_url="https://demo.supabase.co",
        service_role_key="service-role-secret-do-not-leak",
        bucket="aura-assets",
        transport=_make_mock_supabase_transport(objects),
    )
    try:
        key = await sb.put_bytes("documents/u1/report.txt", b"hello persistent world", content_type="text/plain")
        assert key == "documents/u1/report.txt"
        assert await sb.get_bytes(key) == b"hello persistent world"
        signed = await sb.create_signed_url(key, expires_in=120)
        assert signed is not None and "signed123" in signed
        await sb.delete_object(key)
        assert await sb.get_bytes(key) is None
    finally:
        await sb.close()


@pytest.mark.asyncio
async def test_images_and_documents_persist_in_supabase_with_owner_isolation_and_expired_handling():
    objects: dict[str, tuple[bytes, str]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        settings = _settings(
            tmp,
            supabase_url="https://demo.supabase.co",
            supabase_key="service-role-secret-value",
        )
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            storage_mgr = build_storage_manager(
                settings,
                transport=_make_mock_supabase_transport(objects),
            )
            fake_poll = _FakePollinations(_TINY_PNG)
            app.state.storage = storage_mgr
            app.state.pollinations = fake_poll
            app.state.image_manager.storage = storage_mgr
            app.state.image_manager.pollinations = fake_poll

            async with httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client_a, httpx.AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client_b:
                # Register User A & User B
                reg_a = await client_a.post(
                    "/api/auth/register/email",
                    json={
                        "full_name": "Alice",
                        "email": "alice@example.com",
                        "password": "StrongPassword!1",
                        "confirm_password": "StrongPassword!1",
                    },
                )
                assert reg_a.status_code == 201
                csrf_a = reg_a.json()["csrf_token"]

                reg_b = await client_b.post(
                    "/api/auth/register/email",
                    json={
                        "full_name": "Bob",
                        "email": "bob@example.com",
                        "password": "StrongPassword!1",
                        "confirm_password": "StrongPassword!1",
                    },
                )
                assert reg_b.status_code == 201

                # 1. Generate image -> persisted in mocked Supabase Storage
                gen = await client_a.post(
                    "/api/images/generate",
                    json={"prompt": "A serene glowing nebula over mountains"},
                    headers={"X-CSRF-Token": csrf_a},
                )
                assert gen.status_code == 200, gen.text
                img_id = gen.json()["image"]["id"]
                assert any(k.startswith("generated_images/") for k in objects.keys())

                # DB row records storage_provider='supabase'
                async with app.state.db.conn.execute(
                    "SELECT storage_provider, storage_path FROM generated_images WHERE id = ?",
                    (img_id,),
                ) as cur:
                    row = await cur.fetchone()
                assert row["storage_provider"] == "supabase"

                # 2. Owner can view & download; another user gets 404
                img_get = await client_a.get(f"/api/images/{img_id}")
                assert img_get.status_code == 200
                assert img_get.content == _TINY_PNG

                img_dl = await client_a.get(f"/api/images/{img_id}?download=true")
                assert img_dl.status_code == 200
                assert "attachment;" in img_dl.headers.get("content-disposition", "")

                assert (await client_b.get(f"/api/images/{img_id}")).status_code == 404

                # 3. Missing/expired object returns clean 404 IMAGE_EXPIRED
                objects.pop(row["storage_path"], None)
                expired = await client_a.get(f"/api/images/{img_id}")
                assert expired.status_code == 404
                assert expired.json()["error"]["code"] == "IMAGE_EXPIRED"

                # 4. Empty/corrupt provider bytes rejected (never stored or reported as success)
                app.state.pollinations = _FakePollinations(b"bad")
                app.state.image_manager.pollinations = app.state.pollinations
                bad_gen = await client_a.post(
                    "/api/images/generate",
                    json={"prompt": "Corrupt payload test"},
                    headers={"X-CSRF-Token": csrf_a},
                )
                assert bad_gen.status_code == 502
                assert bad_gen.json()["error"]["code"] == "INVALID_IMAGE_BYTES"
                app.state.pollinations = fake_poll
                app.state.image_manager.pollinations = fake_poll

                # 5. Document upload persisted in Supabase Storage with owner isolation + delete cleanup
                up = await client_a.post(
                    "/api/documents/upload",
                    files={"file": ("notes.txt", b"Persistent doc survives Render deploys.", "text/plain")},
                    headers={"X-CSRF-Token": csrf_a},
                )
                assert up.status_code == 201, up.text
                doc_id = up.json()["id"]
                assert any(k.startswith("documents/") for k in objects.keys())

                doc_file = await client_a.get(f"/api/documents/{doc_id}/file")
                assert doc_file.status_code == 200
                assert b"Persistent doc survives" in doc_file.content

                assert (await client_b.get(f"/api/documents/{doc_id}/file")).status_code == 404

                # Delete cleans up Supabase object
                del_res = await client_a.delete(
                    f"/api/documents/{doc_id}",
                    headers={"X-CSRF-Token": csrf_a},
                )
                assert del_res.status_code == 204
                assert not any(k.startswith("documents/") for k in objects.keys())

            await storage_mgr.close()
