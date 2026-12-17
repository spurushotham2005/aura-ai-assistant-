import { normalizeRecordedAudioMeta } from './voiceUtils';

/**
 * REST client for AURA AI FastAPI backend.
 * Uses HTTP-only session cookies (credentials: 'include') + double-submit X-CSRF-Token headers.
 * Never persists auth tokens inside localStorage or sessionStorage.
 */

export const RAW_API_BASE = (import.meta.env.VITE_API_BASE || '').trim().replace(/\/+$/, '');

function resolveHttpApiBase() {
  if (typeof window !== 'undefined' && window.location?.hostname) {
    const host = window.location.hostname.toLowerCase();
    // On Vercel deployments, route REST/SSE traffic through same-origin vercel.json rewrites
    // so HttpOnly session cookies stay strictly first-party (preventing browser third-party
    // cookie blocking and login redirect loops).
    if (host.endsWith('.vercel.app')) {
      return '';
    }
  }
  return RAW_API_BASE;
}

export const API_BASE = resolveHttpApiBase();

export function buildApiUrl(path = '') {
  if (!path) return '';
  if (/^https?:\/\//i.test(path)) return path;
  const normalized = path.startsWith('/') ? path : `/${path}`;
  return API_BASE ? `${API_BASE}${normalized}` : normalized;
}

let inMemoryCsrfToken = '';
let unauthorizedHandler = null;
let refreshInFlightPromise = null;

export function setInMemoryCsrfToken(token) {
  inMemoryCsrfToken = token || '';
}

export function getCsrfToken() {
  if (inMemoryCsrfToken) return inMemoryCsrfToken;
  if (typeof document !== 'undefined') {
    const match = document.cookie
      .split(';')
      .map((s) => s.trim())
      .find((part) => part.startsWith('aura_csrf='));
    if (match) {
      return decodeURIComponent(match.slice('aura_csrf='.length));
    }
  }
  return '';
}

export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = typeof fn === 'function' ? fn : null;
}

const DEFAULT_REQUEST_TIMEOUT_MS = 45000;
const REFRESH_TIMEOUT_MS = 20000;
const SAFE_RETRY_DELAY_MS = 1200;
const RETRYABLE_GATEWAY_STATUSES = new Set([502, 503, 504]);

function createApiError(message, { status = 0, code = '', details = {} } = {}) {
  const err = new Error(message);
  err.status = status;
  err.code = code;
  err.details = details;
  return err;
}

function isHtmlBody(text = '') {
  const sample = String(text || '').trim().slice(0, 240).toLowerCase();
  return sample.startsWith('<!doctype') || sample.startsWith('<html') || sample.includes('<body');
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchWithTimeout(url, options = {}, timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS) {
  const externalSignal = options.signal;
  const controller = new AbortController();
  let timedOut = false;

  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener('abort', onExternalAbort, { once: true });
    }
  }

  const timer =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, timeoutMs)
      : null;

  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } catch (err) {
    if (timedOut) {
      throw createApiError(
        'The AURA server took too long to respond (it may be waking up). Please wait a few seconds and try again.',
        { status: 504, code: 'REQUEST_TIMEOUT' }
      );
    }
    if (err?.name === 'AbortError') {
      throw err;
    }
    throw createApiError(
      'Unable to reach the AURA server right now. It may be waking up from sleep, or your network connection was interrupted. Please try again in a few seconds.',
      { status: 0, code: 'NETWORK_ERROR' }
    );
  } finally {
    if (timer) clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener('abort', onExternalAbort);
    }
  }
}

async function performSingleFlightRefresh() {
  if (refreshInFlightPromise) {
    return refreshInFlightPromise;
  }
  refreshInFlightPromise = (async () => {
    try {
      const res = await fetchWithTimeout(
        buildApiUrl('/api/auth/refresh'),
        {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
        },
        REFRESH_TIMEOUT_MS
      );
      if (!res.ok) return false;
      const data = await res.json().catch(() => null);
      if (data?.csrf_token) {
        setInMemoryCsrfToken(data.csrf_token);
      }
      return Boolean(data?.authenticated);
    } catch {
      return false;
    } finally {
      refreshInFlightPromise = null;
    }
  })();
  return refreshInFlightPromise;
}

async function request(path, options = {}) {
  const {
    _retriedAfterRefresh = false,
    _retriedTransient = false,
    timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
    ...fetchOptions
  } = options;
  const method = (fetchOptions.method || 'GET').toUpperCase();
  const isSafeRetryMethod = method === 'GET' || method === 'HEAD';
  const headers = { ...(fetchOptions.headers || {}) };
  if (!(fetchOptions.body instanceof FormData) && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf && !headers['X-CSRF-Token']) {
      headers['X-CSRF-Token'] = csrf;
    }
  }

  let res;
  try {
    res = await fetchWithTimeout(
      buildApiUrl(path),
      {
        ...fetchOptions,
        credentials: 'include',
        headers,
      },
      timeoutMs
    );
  } catch (err) {
    if (isSafeRetryMethod && !_retriedTransient && err?.code === 'NETWORK_ERROR') {
      await delay(SAFE_RETRY_DELAY_MS);
      return request(path, { ...options, _retriedTransient: true });
    }
    throw err;
  }

  if (
    isSafeRetryMethod &&
    !_retriedTransient &&
    RETRYABLE_GATEWAY_STATUSES.has(res.status)
  ) {
    await delay(SAFE_RETRY_DELAY_MS);
    return request(path, { ...options, _retriedTransient: true });
  }

  if (res.status === 204) {
    return null;
  }

  const contentType = res.headers.get('content-type') || '';
  const payload = contentType.includes('application/json') ? await res.json() : await res.text();

  if (payload && typeof payload === 'object' && payload.csrf_token) {
    setInMemoryCsrfToken(payload.csrf_token);
  }

  if (
    res.status === 401 &&
    !_retriedAfterRefresh &&
    !path.startsWith('/api/auth/') &&
    !path.startsWith('/api/guest/')
  ) {
    const refreshedOk = await performSingleFlightRefresh();
    if (refreshedOk) {
      return request(path, { ...options, _retriedAfterRefresh: true });
    }
  }

  if (
    res.status === 401 &&
    unauthorizedHandler &&
    !path.startsWith('/api/auth/') &&
    !path.startsWith('/api/guest/')
  ) {
    unauthorizedHandler(payload?.error?.code || 'UNAUTHORIZED');
  }

  if (!res.ok) {
    let message =
      payload?.error?.message ||
      payload?.detail ||
      (typeof payload === 'string' && !isHtmlBody(payload) && payload.trim()) ||
      '';
    if (!message && RETRYABLE_GATEWAY_STATUSES.has(res.status)) {
      message = `The AURA server is temporarily unavailable or waking up (HTTP ${res.status}). Please try again in a few seconds.`;
    } else if (!message) {
      message = `Request failed (${res.status})`;
    }
    throw createApiError(message, {
      status: res.status,
      code: payload?.error?.code || (RETRYABLE_GATEWAY_STATUSES.has(res.status) ? 'SERVER_UNAVAILABLE' : ''),
      details: payload?.error?.details || {},
    });
  }
  return payload;
}

export const api = {
  // Stage 11 Auth & Profile
  auth: {
    getProvidersStatus: () => request('/api/auth/providers-status'),
    getSession: () => request('/api/auth/session'),
    getUsage: () => request('/api/auth/usage'),
    getProfile: () => request('/api/auth/me'),
    registerEmail: (data) =>
      request('/api/auth/register/email', { method: 'POST', body: JSON.stringify(data) }),
    verifyEmail: (data) =>
      request('/api/auth/verify-email', { method: 'POST', body: JSON.stringify(data) }),
    resendEmailVerification: (email) =>
      request('/api/auth/verify-email/resend', {
        method: 'POST',
        body: JSON.stringify({ email }),
      }),
    loginEmail: (data) =>
      request('/api/auth/login/email', { method: 'POST', body: JSON.stringify(data) }),
    forgotPassword: (email) =>
      request('/api/auth/forgot-password', { method: 'POST', body: JSON.stringify({ email }) }),
    resetPassword: (data) =>
      request('/api/auth/reset-password', { method: 'POST', body: JSON.stringify(data) }),
    startGoogleAuth: () => request('/api/auth/google/start'),
    completeGoogleCallback: (data) =>
      request('/api/auth/google/callback', { method: 'POST', body: JSON.stringify(data) }),
    refreshSession: () => request('/api/auth/refresh', { method: 'POST' }),
    listSessions: () => request('/api/auth/sessions'),
    revokeSession: (sessionId) =>
      request(`/api/auth/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' }),
    logout: () => request('/api/auth/logout', { method: 'POST' }),
    logoutAll: () => request('/api/auth/logout-all', { method: 'POST' }),
    updateProfile: (data) =>
      request('/api/auth/profile', { method: 'PATCH', body: JSON.stringify(data) }),
    changePassword: (data) =>
      request('/api/auth/change-password', { method: 'POST', body: JSON.stringify(data) }),
  },

  // Stage 11 Founder / Admin Governance Console
  admin: {
    getOverview: () => request('/api/admin/overview'),
    listUsers: (filters = {}) => {
      const p = new URLSearchParams();
      if (filters.search) p.set('search', filters.search);
      if (filters.role) p.set('role', filters.role);
      if (filters.status) p.set('status', filters.status);
      if (filters.verified === 'true' || filters.verified === 'false') {
        p.set('verified', filters.verified);
      }
      const qs = p.toString() ? `?${p.toString()}` : '';
      return request(`/api/admin/users${qs}`);
    },
    getUserDetail: (id) => request(`/api/admin/users/${id}`),
    updateUserStatus: (id, data) =>
      request(`/api/admin/users/${id}/status`, { method: 'PATCH', body: JSON.stringify(data) }),
    updateUserRole: (id, data) =>
      request(`/api/admin/users/${id}/role`, { method: 'PATCH', body: JSON.stringify(data) }),
    deleteUser: (id, reason) =>
      request(`/api/admin/users/${id}`, { method: 'DELETE', body: JSON.stringify({ reason }) }),
    getAnalytics: () => request('/api/admin/analytics'),
    getAgents: () => request('/api/admin/agents'),
    getSystem: () => request('/api/admin/system'),
    listAuditLogs: (search = '') => {
      const qs = search ? `?search=${encodeURIComponent(search)}` : '';
      return request(`/api/admin/audit-logs${qs}`);
    },
    getSettings: () => request('/api/admin/settings'),
    getGuestOverview: () => request('/api/admin/guest'),
    updateGuestSettings: (data) =>
      request('/api/admin/guest/settings', { method: 'PATCH', body: JSON.stringify(data) }),
    getQuotas: () => request('/api/admin/quotas'),
    updateQuotaSettings: (data) =>
      request('/api/admin/quotas/settings', { method: 'PATCH', body: JSON.stringify(data) }),
    updateUserQuota: (userId, data) =>
      request(`/api/admin/users/${encodeURIComponent(userId)}/quota`, {
        method: 'PATCH',
        body: JSON.stringify(data),
      }),
    inspectConversation: (conversationId, ticketReason) =>
      request(`/api/admin/support/inspect-conversation/${conversationId}`, {
        method: 'POST',
        body: JSON.stringify({ ticket_reason: ticketReason }),
      }),
  },

  guest: {
    getStatus: () => request('/api/guest/status'),
    start: () => request('/api/guest/start', { method: 'POST' }),
    getSession: () => request('/api/guest/session'),
  },

  getHealth: () => request('/api/health'),
  getAgents: () => request('/api/agents'),
  getModels: (refresh = false) =>
    request(
      refresh
        ? '/api/models?available_only=false&refresh=true'
        : '/api/models?available_only=false'
    ),
  getProviders: (refresh = false) =>
    request(refresh ? '/api/providers?refresh=true' : '/api/providers'),
  getImageModels: (refresh = false) =>
    request(refresh ? '/api/images/models?refresh=true' : '/api/images/models'),
  generateImage: ({ prompt, model = null, width = 1024, height = 1024, seed = null, conversation_id = null }) =>
    request('/api/images/generate', {
      method: 'POST',
      body: JSON.stringify({ prompt, model, width, height, seed, conversation_id }),
    }),

  listConversations: (search = '') => {
    const qs = search ? `?search=${encodeURIComponent(search)}` : '';
    return request(`/api/conversations${qs}`);
  },
  createConversation: (data = {}) =>
    request('/api/conversations', { method: 'POST', body: JSON.stringify(data) }),
  getConversation: (id) => request(`/api/conversations/${id}`),
  updateConversation: (id, data) =>
    request(`/api/conversations/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteConversation: (id) => request(`/api/conversations/${id}`, { method: 'DELETE' }),

  listDocuments: (conversationId = null) => {
    const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : '';
    return request(`/api/documents${qs}`);
  },
  uploadDocument: (file, conversationId = null) => {
    const form = new FormData();
    form.append('file', file);
    if (conversationId) {
      form.append('conversation_id', conversationId);
    }
    return request('/api/documents/upload', { method: 'POST', body: form });
  },
  getDocument: (id) => request(`/api/documents/${id}`),
  deleteDocument: (id) => request(`/api/documents/${id}`, { method: 'DELETE' }),

  listProductivityItems: (filters = {}) => {
    const params = new URLSearchParams();
    if (filters.status) params.set('status', filters.status);
    if (filters.kind) params.set('kind', filters.kind);
    const qs = params.toString() ? `?${params.toString()}` : '';
    return request(`/api/productivity/items${qs}`);
  },
  createProductivityItem: (data) =>
    request('/api/productivity/items', { method: 'POST', body: JSON.stringify(data) }),
  updateProductivityItem: (id, data) =>
    request(`/api/productivity/items/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteProductivityItem: (id) =>
    request(`/api/productivity/items/${id}`, { method: 'DELETE' }),

  listMemories: (filters = {}) => {
    const params = new URLSearchParams();
    if (filters.category) params.set('category', filters.category);
    if (filters.search) params.set('search', filters.search);
    if (filters.activeOnly) params.set('active_only', 'true');
    const qs = params.toString() ? `?${params.toString()}` : '';
    return request(`/api/memories${qs}`);
  },
  createMemory: (data) =>
    request('/api/memories', { method: 'POST', body: JSON.stringify(data) }),
  updateMemory: (id, data) =>
    request(`/api/memories/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteMemory: (id) => request(`/api/memories/${id}`, { method: 'DELETE' }),
  clearMemories: () => request('/api/memories', { method: 'DELETE' }),

  getPreferences: () => request('/api/preferences'),
  updatePreferences: (data) =>
    request('/api/preferences', { method: 'PUT', body: JSON.stringify(data) }),

  getResearchStatus: () => request('/api/research/status'),
  summarizeUrl: (data) =>
    request('/api/research/summarize-url', { method: 'POST', body: JSON.stringify(data) }),
  listResearchReports: (filters = {}) => {
    const params = new URLSearchParams();
    if (filters.search) params.set('search', filters.search);
    if (filters.savedOnly) params.set('saved_only', 'true');
    if (filters.limit) params.set('limit', String(filters.limit));
    const qs = params.toString() ? `?${params.toString()}` : '';
    return request(`/api/research/history${qs}`);
  },
  getResearchReport: (id) => request(`/api/research/history/${id}`),
  updateResearchReport: (id, data) =>
    request(`/api/research/history/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteResearchReport: (id) => request(`/api/research/history/${id}`, { method: 'DELETE' }),
  saveResearchToMemory: (id, data = {}) =>
    request(`/api/research/history/${id}/save-memory`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  getVoiceCapabilities: () => request('/api/voice/capabilities'),
  createVoiceWsTicket: (purpose = 'stt') =>
    request('/api/voice/ws-ticket', {
      method: 'POST',
      body: JSON.stringify({ purpose }),
    }),
  transcribeVoiceAudio: (
    audioBlob,
    { filename = 'recording.webm', languageCode = 'unknown', mode = 'transcribe' } = {}
  ) => {
    const rawType = String(audioBlob?.type || '');
    const meta = normalizeRecordedAudioMeta(rawType || 'audio/webm', filename || 'recording');
    const uploadBlob =
      rawType && rawType !== meta.mimeType
        ? new Blob([audioBlob], { type: meta.mimeType })
        : audioBlob;
    const form = new FormData();
    form.append('file', uploadBlob, meta.filename);
    form.append('language_code', languageCode || 'unknown');
    form.append('mode', mode || 'transcribe');
    return request('/api/voice/transcribe', { method: 'POST', body: form });
  },
  synthesizeVoiceSpeech: ({
    text,
    language_code = 'en-IN',
    speaker = null,
    auto_detect_language = true,
    pace = 1.0,
    pitch = 0.0,
    loudness = 1.0,
    output_format = 'wav',
  }) =>
    request('/api/voice/speak', {
      method: 'POST',
      body: JSON.stringify({
        text,
        language_code,
        speaker,
        auto_detect_language,
        pace,
        pitch,
        loudness,
        output_format,
      }),
    }),
  detectTextLanguage: (text) =>
    request('/api/voice/detect-language', {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),
};

export function buildVoiceWebSocketUrl(wsPath, queryParams = {}) {
  let wsOrigin = '';
  if (RAW_API_BASE) {
    wsOrigin = RAW_API_BASE.replace(/^https:\/\//i, 'wss://').replace(/^http:\/\//i, 'ws://');
  } else {
    const proto = typeof window !== 'undefined' && window.location?.protocol === 'https:' ? 'wss:' : 'ws:';
    const host =
      typeof window !== 'undefined' && window.location?.host
        ? window.location.host
        : '127.0.0.1:5173';
    wsOrigin = `${proto}//${host}`;
  }
  const normalizedPath = wsPath.startsWith('/') ? wsPath : `/${wsPath}`;
  const params = new URLSearchParams();
  for (const [key, val] of Object.entries(queryParams)) {
    if (val !== undefined && val !== null && val !== '') {
      params.set(key, String(val));
    }
  }
  const qs = params.toString();
  return `${wsOrigin}${normalizedPath}${qs ? `?${qs}` : ''}`;
}
