-- Canonical Supabase PostgreSQL Schema, Relationships, Indexes & Row Level Security (RLS) for AURA AI
-- Idempotent migration script: safe to run repeatedly without duplicating tables or policies.

CREATE TABLE IF NOT EXISTS public.roles (
    name TEXT PRIMARY KEY CHECK (name IN ('USER', 'ADMIN', 'SUPER_ADMIN')),
    description TEXT NOT NULL,
    permissions_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.users (
    id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    email TEXT UNIQUE,
    phone_number TEXT UNIQUE,
    password_hash TEXT,
    role TEXT NOT NULL DEFAULT 'USER' REFERENCES public.roles(name) CHECK (role IN ('USER', 'ADMIN', 'SUPER_ADMIN')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'deleted')),
    email_verified INTEGER NOT NULL DEFAULT 0,
    phone_verified INTEGER NOT NULL DEFAULT 0,
    avatar_url TEXT NOT NULL DEFAULT '',
    is_founder INTEGER NOT NULL DEFAULT 0,
    failed_login_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    last_login_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_users_email ON public.users(email);
CREATE INDEX IF NOT EXISTS idx_users_email_lower ON public.users(LOWER(email));
CREATE INDEX IF NOT EXISTS idx_users_phone ON public.users(phone_number);
CREATE INDEX IF NOT EXISTS idx_users_role_status ON public.users(role, status);

CREATE TABLE IF NOT EXISTS public.auth_identities (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL CHECK (provider IN ('email', 'phone', 'google')),
    provider_subject TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (provider, provider_subject)
);

CREATE INDEX IF NOT EXISTS idx_auth_identities_user ON public.auth_identities(user_id);

CREATE TABLE IF NOT EXISTS public.verification_codes (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES public.users(id) ON DELETE CASCADE,
    target TEXT NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('email', 'phone')),
    purpose TEXT NOT NULL CHECK (purpose IN ('email_verify', 'password_reset', 'phone_register', 'phone_login', 'founder_setup')),
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_verification_codes_lookup
    ON public.verification_codes(target, channel, purpose, created_at);
CREATE INDEX IF NOT EXISTS idx_verification_codes_expires
    ON public.verification_codes(expires_at);

CREATE TABLE IF NOT EXISTS public.sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    refresh_token_hash TEXT,
    prev_refresh_token_hash TEXT,
    csrf_token_hash TEXT NOT NULL,
    is_admin_session INTEGER NOT NULL DEFAULT 0,
    ip_address TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL,
    refresh_expires_at TEXT,
    rotated_at TEXT,
    revoked_at TEXT,
    last_seen_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON public.sessions(user_id, revoked_at);
CREATE INDEX IF NOT EXISTS idx_sessions_token ON public.sessions(token_hash);
CREATE INDEX IF NOT EXISTS idx_sessions_refresh ON public.sessions(refresh_token_hash);
CREATE INDEX IF NOT EXISTS idx_sessions_prev_refresh ON public.sessions(prev_refresh_token_hash);

CREATE TABLE IF NOT EXISTS public.login_history (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES public.users(id) ON DELETE SET NULL,
    identifier TEXT NOT NULL,
    auth_method TEXT NOT NULL,
    success INTEGER NOT NULL,
    failure_reason TEXT NOT NULL DEFAULT '',
    ip_address TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_login_history_user_time ON public.login_history(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_login_history_created ON public.login_history(created_at);

CREATE TABLE IF NOT EXISTS public.admin_audit_logs (
    id TEXT PRIMARY KEY,
    actor_user_id TEXT REFERENCES public.users(id) ON DELETE SET NULL,
    actor_email TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_admin_audit_created ON public.admin_audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_admin_audit_actor ON public.admin_audit_logs(actor_user_id);

CREATE TABLE IF NOT EXISTS public.system_events (
    id TEXT PRIMARY KEY,
    level TEXT NOT NULL DEFAULT 'INFO' CHECK (level IN ('INFO', 'WARN', 'ERROR', 'SECURITY')),
    category TEXT NOT NULL DEFAULT 'system',
    message TEXT NOT NULL,
    user_id TEXT REFERENCES public.users(id) ON DELETE SET NULL,
    status_code INTEGER NOT NULL DEFAULT 200,
    path TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_system_events_created ON public.system_events(created_at, level);

CREATE TABLE IF NOT EXISTS public.auth_rate_limits (
    bucket_key TEXT PRIMARY KEY,
    window_started_at DOUBLE PRECISION NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    in_flight_count INTEGER NOT NULL DEFAULT 0,
    blocked_until DOUBLE PRECISION,
    violation_count INTEGER NOT NULL DEFAULT 0,
    challenge_required INTEGER NOT NULL DEFAULT 0,
    last_attempt_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS public.auth_ip_targets (
    ip_address TEXT NOT NULL,
    identifier_hash TEXT NOT NULL,
    first_seen_at DOUBLE PRECISION NOT NULL,
    last_seen_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (ip_address, identifier_hash)
);

CREATE INDEX IF NOT EXISTS idx_auth_ip_targets_recent
    ON public.auth_ip_targets(ip_address, last_seen_at);

CREATE TABLE IF NOT EXISTS public.conversations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    default_agent TEXT NOT NULL DEFAULT 'auto',
    model TEXT NOT NULL,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    summarized_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conversations_user_id ON public.conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_conversations_user_pinned_updated
    ON public.conversations(user_id, is_pinned DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS public.messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES public.conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    agent_id TEXT,
    model TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation_created
    ON public.messages(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS public.agent_runs (
    id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL REFERENCES public.messages(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL,
    routing_mode TEXT NOT NULL,
    routing_reason TEXT NOT NULL DEFAULT '',
    latency_ms INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_runs_message ON public.agent_runs(message_id);

CREATE TABLE IF NOT EXISTS public.documents (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES public.conversations(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    storage_path TEXT NOT NULL,
    storage_provider TEXT NOT NULL DEFAULT 'local',
    extracted_text TEXT NOT NULL,
    char_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

ALTER TABLE public.documents
    ADD COLUMN IF NOT EXISTS storage_provider TEXT NOT NULL DEFAULT 'local';

CREATE INDEX IF NOT EXISTS idx_documents_user_id ON public.documents(user_id);
CREATE INDEX IF NOT EXISTS idx_documents_conversation ON public.documents(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS public.document_chunks (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    page_label TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    token_estimate INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_document_chunks_doc_idx
    ON public.document_chunks(document_id, chunk_index);

CREATE TABLE IF NOT EXISTS public.productivity_items (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES public.conversations(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'task' CHECK (kind IN ('task', 'note', 'reminder')),
    title TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'done')),
    priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high')),
    due_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_productivity_user_id ON public.productivity_items(user_id);
CREATE INDEX IF NOT EXISTS idx_productivity_status_created
    ON public.productivity_items(user_id, status, created_at);

CREATE TABLE IF NOT EXISTS public.memories (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    category TEXT NOT NULL CHECK (category IN ('Preferences', 'Projects', 'Goals', 'General Context')),
    content TEXT NOT NULL,
    source_conversation_id TEXT REFERENCES public.conversations(id) ON DELETE SET NULL,
    importance INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_user_id ON public.memories(user_id);
CREATE INDEX IF NOT EXISTS idx_memories_category_active
    ON public.memories(user_id, category, is_active, updated_at);

CREATE TABLE IF NOT EXISTS public.user_preferences (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL UNIQUE REFERENCES public.users(id) ON DELETE CASCADE,
    memory_enabled INTEGER NOT NULL DEFAULT 1,
    response_style TEXT NOT NULL DEFAULT 'balanced',
    preferred_language TEXT NOT NULL DEFAULT 'English',
    programming_languages TEXT NOT NULL DEFAULT 'Python, JavaScript, React',
    ongoing_projects TEXT NOT NULL DEFAULT '',
    explanation_level TEXT NOT NULL DEFAULT 'intermediate',
    custom_instructions TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_preferences_user_id ON public.user_preferences(user_id);

CREATE TABLE IF NOT EXISTS public.research_reports (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES public.conversations(id) ON DELETE SET NULL,
    message_id TEXT REFERENCES public.messages(id) ON DELETE SET NULL,
    query TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'web_search',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    report_markdown TEXT NOT NULL DEFAULT '',
    sub_questions_json TEXT NOT NULL DEFAULT '[]',
    sources_json TEXT NOT NULL DEFAULT '[]',
    is_saved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_research_reports_user_id ON public.research_reports(user_id);
CREATE INDEX IF NOT EXISTS idx_research_reports_saved_updated
    ON public.research_reports(user_id, is_saved, updated_at);

CREATE TABLE IF NOT EXISTS public.ai_usage_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES public.users(id) ON DELETE SET NULL,
    conversation_id TEXT REFERENCES public.conversations(id) ON DELETE SET NULL,
    agent_id TEXT NOT NULL DEFAULT 'conversational',
    provider TEXT NOT NULL DEFAULT 'groq',
    model TEXT NOT NULL DEFAULT '',
    feature TEXT NOT NULL DEFAULT 'chat',
    success INTEGER NOT NULL DEFAULT 1,
    error_code TEXT NOT NULL DEFAULT '',
    latency_ms INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ai_usage_created ON public.ai_usage_logs(created_at, provider, agent_id);
CREATE INDEX IF NOT EXISTS idx_ai_usage_user ON public.ai_usage_logs(user_id, created_at);

CREATE TABLE IF NOT EXISTS public.generated_images (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES public.conversations(id) ON DELETE SET NULL,
    prompt TEXT NOT NULL,
    model TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    width INTEGER NOT NULL DEFAULT 1024,
    height INTEGER NOT NULL DEFAULT 1024,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    storage_path TEXT NOT NULL,
    storage_provider TEXT NOT NULL DEFAULT 'local',
    created_at TEXT NOT NULL
);

ALTER TABLE public.generated_images
    ADD COLUMN IF NOT EXISTS storage_provider TEXT NOT NULL DEFAULT 'local';

CREATE INDEX IF NOT EXISTS idx_generated_images_user_created
    ON public.generated_images(user_id, created_at);

CREATE TABLE IF NOT EXISTS public.app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.guest_sessions (
    id TEXT PRIMARY KEY,
    token_hash TEXT UNIQUE NOT NULL,
    requests_used INTEGER NOT NULL DEFAULT 0,
    request_limit INTEGER NOT NULL DEFAULT 5,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'exhausted', 'converted', 'revoked')),
    ip_hash TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    total_tokens INTEGER NOT NULL DEFAULT 0,
    last_provider TEXT,
    last_model TEXT,
    converted_user_id TEXT REFERENCES public.users(id) ON DELETE SET NULL,
    converted_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_active_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_guest_sessions_status_created
    ON public.guest_sessions(status, created_at);
CREATE INDEX IF NOT EXISTS idx_guest_sessions_ip_created
    ON public.guest_sessions(ip_hash, created_at);

CREATE TABLE IF NOT EXISTS public.user_quota_overrides (
    user_id TEXT PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    daily_token_limit INTEGER,
    monthly_token_limit INTEGER,
    exempt INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.quota_reservations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    feature TEXT NOT NULL DEFAULT 'chat',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_quota_reservations_user_created
    ON public.quota_reservations(user_id, created_at);

-- ============================================================================
-- Row Level Security (RLS) Helpers & Private Isolation Policies
-- ============================================================================

CREATE OR REPLACE FUNCTION public.aura_actor_user_id()
RETURNS TEXT
LANGUAGE sql
STABLE
SET search_path = public, pg_catalog
AS $$
    SELECT COALESCE(
        NULLIF(current_setting('app.current_user_id', true), ''),
        NULLIF(current_setting('request.jwt.claim.sub', true), '')
    );
$$;

CREATE OR REPLACE FUNCTION public.aura_is_admin()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SET search_path = public, pg_catalog
AS $$
    SELECT COALESCE(NULLIF(current_setting('app.current_user_role', true), ''), '') IN ('ADMIN', 'SUPER_ADMIN');
$$;

ALTER TABLE public.roles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_identities ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.verification_codes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.login_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.admin_audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.system_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_rate_limits ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_ip_targets ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.document_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.productivity_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.memories ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.research_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_usage_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.generated_images ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.app_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.guest_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_quota_overrides ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.quota_reservations ENABLE ROW LEVEL SECURITY;

-- Private workspace isolation policies (strict per-user ownership)
DROP POLICY IF EXISTS aura_conversations_owner ON public.conversations;
CREATE POLICY aura_conversations_owner ON public.conversations
    FOR ALL
    USING (user_id = public.aura_actor_user_id())
    WITH CHECK (user_id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_messages_owner ON public.messages;
CREATE POLICY aura_messages_owner ON public.messages
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM public.conversations c
            WHERE c.id = messages.conversation_id AND c.user_id = public.aura_actor_user_id()
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM public.conversations c
            WHERE c.id = messages.conversation_id AND c.user_id = public.aura_actor_user_id()
        )
    );

DROP POLICY IF EXISTS aura_agent_runs_owner ON public.agent_runs;
CREATE POLICY aura_agent_runs_owner ON public.agent_runs
    FOR ALL
    USING (
        EXISTS (
            SELECT 1
            FROM public.messages m
            JOIN public.conversations c ON c.id = m.conversation_id
            WHERE m.id = agent_runs.message_id AND c.user_id = public.aura_actor_user_id()
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1
            FROM public.messages m
            JOIN public.conversations c ON c.id = m.conversation_id
            WHERE m.id = agent_runs.message_id AND c.user_id = public.aura_actor_user_id()
        )
    );

DROP POLICY IF EXISTS aura_documents_owner ON public.documents;
CREATE POLICY aura_documents_owner ON public.documents
    FOR ALL
    USING (user_id = public.aura_actor_user_id())
    WITH CHECK (user_id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_document_chunks_owner ON public.document_chunks;
CREATE POLICY aura_document_chunks_owner ON public.document_chunks
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM public.documents d
            WHERE d.id = document_chunks.document_id AND d.user_id = public.aura_actor_user_id()
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM public.documents d
            WHERE d.id = document_chunks.document_id AND d.user_id = public.aura_actor_user_id()
        )
    );

DROP POLICY IF EXISTS aura_productivity_owner ON public.productivity_items;
CREATE POLICY aura_productivity_owner ON public.productivity_items
    FOR ALL
    USING (user_id = public.aura_actor_user_id())
    WITH CHECK (user_id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_memories_owner ON public.memories;
CREATE POLICY aura_memories_owner ON public.memories
    FOR ALL
    USING (user_id = public.aura_actor_user_id())
    WITH CHECK (user_id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_preferences_owner ON public.user_preferences;
CREATE POLICY aura_preferences_owner ON public.user_preferences
    FOR ALL
    USING (user_id = public.aura_actor_user_id())
    WITH CHECK (user_id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_research_owner ON public.research_reports;
CREATE POLICY aura_research_owner ON public.research_reports
    FOR ALL
    USING (user_id = public.aura_actor_user_id())
    WITH CHECK (user_id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_generated_images_owner ON public.generated_images;
CREATE POLICY aura_generated_images_owner ON public.generated_images
    FOR ALL
    USING (user_id = public.aura_actor_user_id())
    WITH CHECK (user_id = public.aura_actor_user_id());

-- Account / Identity / Admin governance policies (block anonymous public access; allow own account or verified admin)
DROP POLICY IF EXISTS aura_users_self_or_admin ON public.users;
CREATE POLICY aura_users_self_or_admin ON public.users
    FOR SELECT
    USING (id = public.aura_actor_user_id() OR public.aura_is_admin());

DROP POLICY IF EXISTS aura_users_self_update ON public.users;
CREATE POLICY aura_users_self_update ON public.users
    FOR UPDATE
    USING (id = public.aura_actor_user_id())
    WITH CHECK (id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_identities_owner ON public.auth_identities;
CREATE POLICY aura_identities_owner ON public.auth_identities
    FOR SELECT
    USING (user_id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_sessions_owner ON public.sessions;
CREATE POLICY aura_sessions_owner ON public.sessions
    FOR ALL
    USING (user_id = public.aura_actor_user_id())
    WITH CHECK (user_id = public.aura_actor_user_id());

DROP POLICY IF EXISTS aura_login_history_owner ON public.login_history;
CREATE POLICY aura_login_history_owner ON public.login_history
    FOR SELECT
    USING (user_id = public.aura_actor_user_id() OR public.aura_is_admin());

DROP POLICY IF EXISTS aura_ai_usage_owner ON public.ai_usage_logs;
CREATE POLICY aura_ai_usage_owner ON public.ai_usage_logs
    FOR SELECT
    USING (user_id = public.aura_actor_user_id() OR public.aura_is_admin());

DROP POLICY IF EXISTS aura_admin_audit_admin_only ON public.admin_audit_logs;
CREATE POLICY aura_admin_audit_admin_only ON public.admin_audit_logs
    FOR SELECT
    USING (public.aura_is_admin());

DROP POLICY IF EXISTS aura_system_events_admin_only ON public.system_events;
CREATE POLICY aura_system_events_admin_only ON public.system_events
    FOR SELECT
    USING (public.aura_is_admin());

DROP POLICY IF EXISTS aura_app_settings_admin_only ON public.app_settings;
CREATE POLICY aura_app_settings_admin_only ON public.app_settings
    FOR SELECT
    USING (public.aura_is_admin());

DROP POLICY IF EXISTS aura_guest_sessions_admin_only ON public.guest_sessions;
CREATE POLICY aura_guest_sessions_admin_only ON public.guest_sessions
    FOR SELECT
    USING (public.aura_is_admin());

DROP POLICY IF EXISTS aura_user_quota_overrides_self_or_admin ON public.user_quota_overrides;
CREATE POLICY aura_user_quota_overrides_self_or_admin ON public.user_quota_overrides
    FOR SELECT
    USING (user_id = public.aura_actor_user_id() OR public.aura_is_admin());

DROP POLICY IF EXISTS aura_quota_reservations_self_or_admin ON public.quota_reservations;
CREATE POLICY aura_quota_reservations_self_or_admin ON public.quota_reservations
    FOR SELECT
    USING (user_id = public.aura_actor_user_id() OR public.aura_is_admin());
