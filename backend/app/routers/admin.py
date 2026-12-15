"""Stage 11 Protected Founder / Admin Governance, Monitoring & Privacy-Safe Data API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from app.agents.registry import AgentRegistry
from app.core.config import Settings
from app.core.exceptions import AuraError
from app.db.auth_repository import AuthRepository
from app.db.database import Database
from app.routers.deps import (
    extract_client_meta,
    get_agent_registry,
    get_app_settings,
    get_auth_repo,
    get_current_admin,
    get_database,
    get_provider_router,
    require_super_admin,
)
from app.schemas.admin import (
    AdminGuestSettingsUpdate,
    AdminQuotaSettingsUpdate,
    AdminSupportInspectRequest,
    AdminUserDeleteRequest,
    AdminUserQuotaOverrideUpdate,
    AdminUserRoleUpdate,
    AdminUserStatusUpdate,
)
from app.services.provider_router import MultiProviderLLMService

router = APIRouter(prefix="/api/admin", tags=["admin governance"])


@router.get("/overview")
async def admin_overview(
    current_admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    stats = await auth_repo.get_admin_overview_stats()
    return {"admin": {"name": current_admin["full_name"], "role": current_admin["role"]}, "overview": stats}


@router.get("/users")
async def admin_list_users(
    search: str | None = Query(default=None, max_length=120),
    role: str | None = Query(default=None),
    status: str | None = Query(default=None),
    verified: bool | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=250),
    _admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> list[dict[str, Any]]:
    return await auth_repo.list_admin_users(
        search=search,
        role=role,
        status=status,
        verified=verified,
        limit=limit,
    )


@router.get("/users/{user_id}")
async def admin_get_user_detail(
    user_id: str,
    _admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    return await auth_repo.get_admin_user_detail(user_id)


@router.patch("/users/{user_id}/status")
async def admin_update_user_status(
    user_id: str,
    payload: AdminUserStatusUpdate,
    request: Request,
    current_admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    if user_id == current_admin["id"] and payload.status != "active":
        raise AuraError("You cannot suspend your own active admin account.", code="SELF_SUSPEND_FORBIDDEN", status_code=400)
    updated = await auth_repo.admin_update_user_status(user_id, payload.status)
    ip_addr, _ua = extract_client_meta(request)
    await auth_repo.log_admin_action(
        actor_user_id=current_admin["id"],
        actor_email=current_admin.get("email") or current_admin["id"],
        action="USER_SUSPENDED" if payload.status == "suspended" else "USER_REACTIVATED",
        target_type="user",
        target_id=user_id,
        details={"new_status": payload.status, "reason": payload.reason},
        ip_address=ip_addr,
    )
    return updated


@router.patch("/users/{user_id}/role")
async def admin_update_user_role(
    user_id: str,
    payload: AdminUserRoleUpdate,
    request: Request,
    current_admin: dict[str, Any] = Depends(require_super_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    updated = await auth_repo.admin_update_user_role(user_id, payload.role)
    ip_addr, _ua = extract_client_meta(request)
    await auth_repo.log_admin_action(
        actor_user_id=current_admin["id"],
        actor_email=current_admin.get("email") or current_admin["id"],
        action="USER_ROLE_CHANGED",
        target_type="user",
        target_id=user_id,
        details={"new_role": payload.role, "reason": payload.reason},
        ip_address=ip_addr,
    )
    return updated


@router.delete("/users/{user_id}")
async def admin_delete_user(
    user_id: str,
    payload: AdminUserDeleteRequest,
    request: Request,
    current_admin: dict[str, Any] = Depends(require_super_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    if user_id == current_admin["id"]:
        raise AuraError("Founder / SUPER_ADMIN cannot self-delete via admin console.", code="SELF_DELETE_FORBIDDEN", status_code=400)
    deleted = await auth_repo.admin_delete_user(user_id)
    ip_addr, _ua = extract_client_meta(request)
    await auth_repo.log_admin_action(
        actor_user_id=current_admin["id"],
        actor_email=current_admin.get("email") or current_admin["id"],
        action="USER_DELETED",
        target_type="user",
        target_id=user_id,
        details={"deleted_email": deleted.get("email"), "reason": payload.reason},
        ip_address=ip_addr,
    )
    return {"deleted": True, "user_id": user_id}


@router.get("/analytics")
async def admin_ai_analytics(
    settings: Settings = Depends(get_app_settings),
    provider_router: MultiProviderLLMService = Depends(get_provider_router),
    _admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    providers = await provider_router.get_provider_status(refresh=False)
    models = await provider_router.list_all_models(include_unavailable=True)
    usage = await auth_repo.get_admin_ai_analytics()
    return {
        "integrations": {
            "groq": {"configured": settings.is_groq_configured, "default_model": settings.default_groq_model},
            "sarvam": {"configured": settings.is_sarvam_configured, "default_model": settings.default_sarvam_model},
            "pollinations": {"configured": settings.is_pollinations_configured, "default_model": settings.default_pollinations_model},
            "jina": {"configured": settings.is_jina_configured, "rate_limit_rpm": settings.research_rate_limit_rpm},
        },
        "providers_catalog": providers.get("providers", []),
        "available_models": models,
        "usage": usage,
    }


@router.get("/agents")
async def admin_agents_status(
    registry: AgentRegistry = Depends(get_agent_registry),
    _admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> list[dict[str, Any]]:
    stats_list = await auth_repo.get_admin_agent_stats()
    stats_map = {s["agent_id"]: s for s in stats_list}
    results: list[dict[str, Any]] = []
    for d in registry.list_definitions():
        st = stats_map.get(d.id, {})
        results.append(
            {
                "id": d.id,
                "name": d.name,
                "tagline": d.tagline,
                "accent_color": d.accent_color,
                "capabilities": d.capabilities,
                "total_runs": int(st.get("total_runs") or 0),
                "avg_latency_ms": round(float(st.get("avg_latency_ms") or 0.0), 1),
                "prompt_tokens": int(st.get("prompt_tokens") or 0),
                "completion_tokens": int(st.get("completion_tokens") or 0),
                "last_run_at": st.get("last_run_at"),
            }
        )
    return results


@router.get("/system")
async def admin_system_health(
    settings: Settings = Depends(get_app_settings),
    db: Database = Depends(get_database),
    _admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    db_ok = await db.ping()
    db_size = await db.database_size_bytes()
    monitoring = await auth_repo.get_admin_system_monitoring()
    return {
        "backend_status": "healthy",
        "frontend_origin": settings.frontend_origin,
        "database_health": "connected" if db_ok else "degraded",
        "database_backend": db.backend,
        "database_provider": db.provider,
        "database_size_bytes": db_size,
        "last_backup_path": db.last_backup_path,
        "monitoring": monitoring,
    }


@router.get("/audit-logs")
async def admin_audit_logs(
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=80, ge=1, le=200),
    _admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> list[dict[str, Any]]:
    return await auth_repo.list_admin_audit_logs(search=search, limit=limit)


@router.get("/settings")
async def admin_safe_settings(
    settings: Settings = Depends(get_app_settings),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    """Return privacy-safe configuration summary; never exposes API keys, passwords, or secrets."""
    return {
        "product_name": settings.app_name,
        "founder_name": settings.founder_name,
        "founder_email": settings.founder_email.lower(),
        "environment": settings.app_env,
        "require_email_verification": settings.require_email_verification,
        "session_ttl_hours": settings.session_ttl_hours,
        "admin_session_ttl_hours": settings.admin_session_ttl_hours,
        "providers_configured": {
            "groq": settings.is_groq_configured,
            "sarvam": settings.is_sarvam_configured,
            "pollinations": settings.is_pollinations_configured,
            "jina": settings.is_jina_configured,
            "google_oauth": settings.is_google_oauth_configured,
            "email_delivery": settings.is_email_configured,
            "sms_otp": settings.is_sms_configured,
        },
    }


@router.get("/guest")
async def admin_guest_overview(
    _admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    """Return guest mode configuration and aggregated usage/conversion statistics."""
    return await auth_repo.get_admin_guest_stats()


@router.get("/quotas")
async def admin_quota_overview(
    _admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    """Return global token quota settings, per-user usage/overrides, provider totals, and guest summary."""
    return await auth_repo.get_admin_quota_overview()


@router.patch("/quotas/settings")
async def admin_update_quota_settings(
    payload: AdminQuotaSettingsUpdate,
    request: Request,
    current_admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    """Update global daily/monthly token limits and feature token costs (audited)."""
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    updated = await auth_repo.update_quota_config(patch)
    ip_addr, _ua = extract_client_meta(request)
    await auth_repo.log_admin_action(
        actor_user_id=current_admin["id"],
        actor_email=current_admin.get("email") or current_admin["id"],
        action="QUOTA_SETTINGS_UPDATED",
        target_type="app_settings",
        target_id="usage_quotas",
        details=updated,
        ip_address=ip_addr,
    )
    return await auth_repo.get_admin_quota_overview()


@router.patch("/users/{user_id}/quota")
async def admin_update_user_quota(
    user_id: str,
    payload: AdminUserQuotaOverrideUpdate,
    request: Request,
    current_admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    """Configure per-user daily/monthly token limits or exemption override (audited)."""
    override = await auth_repo.set_user_quota_override(
        user_id,
        daily_token_limit=payload.daily_token_limit,
        monthly_token_limit=payload.monthly_token_limit,
        exempt=payload.exempt,
    )
    ip_addr, _ua = extract_client_meta(request)
    await auth_repo.log_admin_action(
        actor_user_id=current_admin["id"],
        actor_email=current_admin.get("email") or current_admin["id"],
        action="USER_QUOTA_UPDATED",
        target_type="user",
        target_id=user_id,
        details=override,
        ip_address=ip_addr,
    )
    return override


@router.patch("/guest/settings")
async def admin_update_guest_settings(
    payload: AdminGuestSettingsUpdate,
    request: Request,
    current_admin: dict[str, Any] = Depends(get_current_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    """Enable/disable Guest Mode or adjust the default per-guest request allowance."""
    updated = await auth_repo.update_guest_config(
        enabled=payload.enabled,
        request_limit=payload.request_limit,
    )
    ip_addr, _ua = extract_client_meta(request)
    await auth_repo.log_admin_action(
        actor_user_id=current_admin["id"],
        actor_email=current_admin.get("email") or current_admin["id"],
        action="GUEST_SETTINGS_UPDATED",
        target_type="app_settings",
        target_id="guest_mode",
        details={"enabled": updated["enabled"], "request_limit": updated["request_limit"]},
        ip_address=ip_addr,
    )
    return await auth_repo.get_admin_guest_stats()


@router.post("/support/inspect-conversation/{conversation_id}")
async def admin_audited_support_inspect(
    conversation_id: str,
    payload: AdminSupportInspectRequest,
    request: Request,
    current_admin: dict[str, Any] = Depends(require_super_admin),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    """Audited privacy-controlled support access: restricted strictly to SUPER_ADMIN with ticket reason."""
    result = await auth_repo.admin_support_inspect_conversation(conversation_id)
    ip_addr, _ua = extract_client_meta(request)
    await auth_repo.log_admin_action(
        actor_user_id=current_admin["id"],
        actor_email=current_admin.get("email") or current_admin["id"],
        action="SUPPORT_CONVERSATION_INSPECTED",
        target_type="conversation",
        target_id=conversation_id,
        details={"ticket_reason": payload.ticket_reason, "owner_user_id": result["conversation"]["user_id"]},
        ip_address=ip_addr,
    )
    return result
