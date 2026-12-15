import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { api, setInMemoryCsrfToken, setUnauthorizedHandler } from './services/api';
import { streamAuraChat, streamAuraResearch, streamGuestChat } from './services/sse';
import { useAppRouter } from './services/router';
import { AuthPages } from './components/auth/AuthPages';
import { GuestLimitModal, GuestUsageBar } from './components/auth/GuestMode';
import {
  INITIAL_CONVERSATIONS,
  INITIAL_DOCUMENTS,
  INITIAL_TASKS,
  MOCK_AGENTS,
  streamMockAuraChat,
} from './services/mockAi';
import { AmbientBackdrop } from './components/layout/AmbientBackdrop';
import { Sidebar } from './components/layout/Sidebar';
import { TopBar } from './components/layout/TopBar';
import { SpatialDashboard } from './components/dashboard/SpatialDashboard';
import { MessageList } from './components/chat/MessageList';
import { ComposerDock } from './components/chat/ComposerDock';
import { ConfirmDialog } from './components/common/ConfirmDialog';
import { ToastContainer } from './components/common/ToastContainer';
import { DEFAULT_VOICE_PREFS } from './services/voiceUtils';
import {
  DEFAULT_WORKSPACE_PREFS,
  SIDEBAR_DEFAULT_WIDTH,
  clampSidebarWidth,
} from './services/workspacePrefs';
import { openVoicePopoutWindow } from './services/popoutWindow';
import { useVoiceAssistant } from './hooks/useVoiceAssistant';

const AdminPortal = lazy(() =>
  import('./components/admin/AdminPortal').then((m) => ({ default: m.AdminPortal }))
);
const ResearchHub = lazy(() =>
  import('./components/research/ResearchHub').then((m) => ({ default: m.ResearchHub }))
);
const VoiceExperience = lazy(() =>
  import('./components/voice/VoiceExperience').then((m) => ({ default: m.VoiceExperience }))
);
const DocumentLibrary = lazy(() =>
  import('./components/documents/DocumentLibrary').then((m) => ({ default: m.DocumentLibrary }))
);
const ProductivityWorkspace = lazy(() =>
  import('./components/productivity/ProductivityWorkspace').then((m) => ({
    default: m.ProductivityWorkspace,
  }))
);
const MemoryDashboard = lazy(() =>
  import('./components/memory/MemoryDashboard').then((m) => ({ default: m.MemoryDashboard }))
);
const SettingsModal = lazy(() =>
  import('./components/common/SettingsModal').then((m) => ({ default: m.SettingsModal }))
);

const PREFS_STORAGE_KEY = 'aura_ai_prefs_v2';
const MOCK_STORAGE_KEY = 'aura_ai_mock_data_v2';
const VALID_SPEED_MODES = new Set(['aura-auto', 'high', 'medium', 'low']);
const VALID_VIEWS = new Set(['home', 'chat', 'memory', 'library', 'research', 'tasks']);
const MOBILE_BREAKPOINT_PX = 820;

class SettingsModalBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: '' };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, message: error?.message || 'Unable to render Settings right now.' };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          className="modal-backdrop"
          onClick={this.props.onClose}
          role="dialog"
          aria-modal="true"
          aria-label="Settings Error"
        >
          <div className="confirm-modal glass-panel-elevated" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-header">
              <div className="drawer-title">
                <span className="heading-cyan-highlight">Settings</span>
              </div>
              <button type="button" className="icon-btn" onClick={this.props.onClose} aria-label="Close settings">
                <X size={16} />
              </button>
            </div>
            <p className="settings-hint" style={{ color: '#fca5a5' }}>
              {this.state.message}
            </p>
            <div className="confirm-actions">
              <button
                type="button"
                className="btn-cyan"
                onClick={() => this.setState({ hasError: false, message: '' })}
              >
                Retry
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

const PUBLIC_AUTH_ROUTES = new Set([
  '/login',
  '/register',
  '/forgot-password',
  '/reset-password',
  '/verify-email',
  '/auth/callback',
]);

const ADMIN_ROUTES = new Set([
  '/admin/dashboard',
  '/admin/users',
  '/admin/analytics',
  '/admin/agents',
  '/admin/system',
  '/admin/audit-logs',
  '/admin/settings',
]);

const DEFAULT_PREFS = {
  memory_enabled: true,
  response_style: 'balanced',
  preferred_language: 'English',
  programming_languages: 'Python, JavaScript, React',
  ongoing_projects: '',
  explanation_level: 'intermediate',
  custom_instructions: '',
};

function loadSavedPrefs() {
  try {
    const raw = localStorage.getItem(PREFS_STORAGE_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function loadSavedMockData() {
  try {
    const raw = localStorage.getItem(MOCK_STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export default function App() {
  const { pathname, search: locationSearch, navigate } = useAppRouter();
  const savedPrefs = useMemo(() => loadSavedPrefs(), []);
  const savedMock = useMemo(() => loadSavedMockData(), []);

  const [authSession, setAuthSession] = useState({
    loading: true,
    authenticated: false,
    user: null,
    isAdminSession: false,
  });
  const [guestSession, setGuestSession] = useState({
    active: false,
    requestsUsed: 0,
    requestLimit: 5,
    remaining: 5,
    exhausted: false,
  });
  const [guestModal, setGuestModal] = useState({
    open: false,
    mode: 'limit',
    feature: null,
    message: '',
  });
  const [providersStatus, setProvidersStatus] = useState(null);
  const isGuest = !authSession.authenticated && guestSession.active;

  const [responseMode] = useState('backend');
  const [reducedMotion, setReducedMotion] = useState(Boolean(savedPrefs.reducedMotion));
  const [selectedSpeedMode, setSelectedSpeedMode] = useState(() =>
    VALID_SPEED_MODES.has(savedPrefs.speedMode) ? savedPrefs.speedMode : 'aura-auto'
  );
  const [voicePrefs, setVoicePrefs] = useState(() => ({
    ...DEFAULT_VOICE_PREFS,
    ...(savedPrefs.voicePrefs || {}),
  }));
  const workspacePrefs = DEFAULT_WORKSPACE_PREFS;

  const [sidebarWidth, setSidebarWidth] = useState(() =>
    clampSidebarWidth(
      savedPrefs.sidebarWidth ?? savedPrefs.workspacePrefs?.sidebarWidth ?? SIDEBAR_DEFAULT_WIDTH,
      typeof window !== 'undefined' ? window.innerWidth : 1440
    )
  );
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() =>
    Boolean(savedPrefs.sidebarCollapsed)
  );
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);

  const [activeView, setActiveView] = useState(() =>
    VALID_VIEWS.has(savedPrefs.lastView) ? savedPrefs.lastView : 'home'
  );
  const [backendStatus, setBackendStatus] = useState({
    connected: false,
    groqConfigured: false,
    sarvamConfigured: false,
    pollinationsConfigured: false,
    defaultModel: 'openai/gpt-oss-120b',
    defaultSarvamModel: 'sarvam-105b',
  });
  const [voiceCapabilities, setVoiceCapabilities] = useState(null);
  const [agents, setAgents] = useState(MOCK_AGENTS);
  const [speedModes, setSpeedModes] = useState([]);
  const [conversations, setConversations] = useState([]);
  const [activeConvId, setActiveConvId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [attachedDocs, setAttachedDocs] = useState([]);
  const [inspectedDoc, setInspectedDoc] = useState(null);
  const [isLoadingInspect, setIsLoadingInspect] = useState(false);

  const [productivityItems, setProductivityItems] = useState([]);
  const [memories, setMemories] = useState([]);
  const [isLoadingMemories, setIsLoadingMemories] = useState(false);
  const [preferences, setPreferences] = useState(DEFAULT_PREFS);
  const [isSavingPrefs, setIsSavingPrefs] = useState(false);

  const [researchStatus, setResearchStatus] = useState({
    jina_configured: false,
    provider: 'jina',
    max_search_results: 5,
  });
  const [researchReports, setResearchReports] = useState([]);
  const [activeResearchReport, setActiveResearchReport] = useState(null);
  const [researchPanelTab, setResearchPanelTab] = useState('web_search');
  const [isResearchRunning, setIsResearchRunning] = useState(false);
  const [researchStatusText, setResearchStatusText] = useState('');
  const [researchError, setResearchError] = useState('');
  const researchAbortRef = useRef(null);

  const [search, setSearch] = useState('');
  const [selectedAgent, setSelectedAgent] = useState('auto');
  const [routedAgentId, setRoutedAgentId] = useState(null);
  const [primaryModelInfo, setPrimaryModelInfo] = useState({
    id: 'openai/gpt-oss-120b',
    label: 'GPT-OSS 120B',
    provider: 'groq',
    provider_name: 'Groq',
    purpose: 'General conversation, reasoning, coding and research.',
  });
  const [routedModelMeta, setRoutedModelMeta] = useState(null);
  const [input, setInput] = useState('');
  const [isLoadingList, setIsLoadingList] = useState(false);
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [isStreaming, setIsStreaming] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadingFilename, setUploadingFilename] = useState('');
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState('account');
  const [errorBanner, setErrorBanner] = useState('');
  const [toasts, setToasts] = useState([]);
  const [confirmState, setConfirmState] = useState(null);

  const [voiceSessionStartIdx, setVoiceSessionStartIdx] = useState(0);
  const [popoutTarget, setPopoutTarget] = useState(null);
  const [composerHighlight, setComposerHighlight] = useState(false);

  const abortRef = useRef(null);
  const sendMessageRef = useRef(null);
  const voiceRef = useRef(null);
  const pendingVoiceTurnRef = useRef(null);
  const isStreamingRefState = useRef(false);
  const popoutTargetRef = useRef(null);
  const messagesLengthRef = useRef(0);
  const composerInputRef = useRef(null);
  const composerPulseTimerRef = useRef(null);
  const lastSearchRef = useRef('');
  const authEpochRef = useRef(0);
  const authVerifyPromiseRef = useRef(null);
  popoutTargetRef.current = popoutTarget;
  messagesLengthRef.current = messages.length;

  const notify = useCallback((message, type = 'success') => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((prev) => [...prev, { id, message, type }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 3600);
  }, []);

  const updateVoicePrefs = useCallback((patch) => {
    setVoicePrefs((prev) => {
      const next = typeof patch === 'function' ? patch(prev) : { ...prev, ...patch };
      if (next.muted || next.voiceEnabled === false) {
        voiceRef.current?.stopSpeaking();
      }
      return next;
    });
  }, []);

  const handleToggleVoiceMute = useCallback(() => {
    updateVoicePrefs((prev) => ({ muted: !prev.muted }));
  }, [updateVoicePrefs]);

  const handleVoiceTurnReady = useCallback((spokenText, turnMeta = null) => {
    setInput('');
    sendMessageRef.current?.(spokenText, null, turnMeta);
  }, []);

  const handleTranscriptUpdate = useCallback((txt) => {
    if (!voiceRef.current?.voiceModeActive) {
      setInput(txt);
    }
  }, []);

  const voice = useVoiceAssistant({
    voicePrefs,
    isStreaming,
    sarvamVoiceReady: Boolean(backendStatus.sarvamConfigured || voiceCapabilities?.sarvam_configured),
    responseMode,
    onTranscriptUpdate: handleTranscriptUpdate,
    onVoiceTurnReady: handleVoiceTurnReady,
    onInterruptAssistant: () => abortRef.current?.abort(),
    onNotify: notify,
  });
  voiceRef.current = voice;

  const closePopoutWindow = useCallback(() => {
    const activeWin = popoutTargetRef.current?.win;
    popoutTargetRef.current = null;
    setPopoutTarget(null);
    if (activeWin && !activeWin.closed) {
      try {
        activeWin.close();
      } catch {
        // ignore
      }
    }
  }, []);

  const handleOpenVoiceMode = useCallback(({ autoListen = true } = {}) => {
    setMobileDrawerOpen(false);
    setSettingsOpen(false);
    setErrorBanner('');
    setVoiceSessionStartIdx(messagesLengthRef.current);
    voiceRef.current?.startVoiceMode({ autoListen });
  }, []);

  const handleEndVoiceMode = useCallback(() => {
    closePopoutWindow();
    voiceRef.current?.stopVoiceMode();
  }, [closePopoutWindow]);

  const handleOpenPopout = useCallback(() => {
    if (popoutTargetRef.current?.win && !popoutTargetRef.current.win.closed) {
      popoutTargetRef.current.win.focus?.();
      return;
    }
    const opened = openVoicePopoutWindow({
      onClose: () => {
        popoutTargetRef.current = null;
        setPopoutTarget(null);
      },
    });
    if (opened.blocked) {
      notify(
        'Pop-up window was blocked by your browser. Continuing in full-screen Voice Mode.',
        'error'
      );
      return;
    }
    setPopoutTarget({ win: opened.win, container: opened.container });
  }, [notify]);

  // Monitor pop-out window closure & keep child window closing synchronized
  useEffect(() => {
    if (!popoutTarget?.win) return undefined;
    const childWin = popoutTarget.win;

    const timer = setInterval(() => {
      if (childWin.closed) {
        popoutTargetRef.current = null;
        setPopoutTarget(null);
      }
    }, 600);

    const handleMainUnload = () => {
      if (!childWin.closed) childWin.close();
    };
    window.addEventListener('beforeunload', handleMainUnload);

    return () => {
      clearInterval(timer);
      window.removeEventListener('beforeunload', handleMainUnload);
    };
  }, [popoutTarget]);

  // Sync MusicWave Studio theme & motion attributes into pop-out document if open
  useEffect(() => {
    const childDoc = popoutTarget?.win?.document;
    if (!childDoc || popoutTarget.win.closed) return;
    childDoc.documentElement.setAttribute('data-reduced-motion', String(reducedMotion));
    childDoc.documentElement.setAttribute('data-ui-theme', 'musicwave');
    childDoc.body.style.background = '#0a0a0b';
  }, [popoutTarget, reducedMotion]);

  const voiceSessionMessages = useMemo(
    () => messages.slice(Math.min(voiceSessionStartIdx, messages.length)),
    [messages, voiceSessionStartIdx]
  );

  const latestVoiceUserText = useMemo(() => {
    const found = [...voiceSessionMessages].reverse().find((m) => m.role === 'user');
    return found?.content || '';
  }, [voiceSessionMessages]);

  const latestVoiceAssistantMessage = useMemo(() => {
    const found = [...voiceSessionMessages].reverse().find((m) => m.role === 'assistant');
    return found || null;
  }, [voiceSessionMessages]);

  const agentMap = useMemo(() => {
    const map = {};
    for (const a of agents) map[a.id] = a;
    return map;
  }, [agents]);

  // Apply permanent MusicWave Studio theme & reduced-motion attributes on root element
  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute('data-ui-theme', 'musicwave');
    root.setAttribute('data-reduced-motion', String(reducedMotion));
    root.setAttribute('data-spacing-scale', workspacePrefs.spacingScale);
    root.style.setProperty('--workspace-max-width', `${workspacePrefs.workspaceMaxWidth}px`);
    root.style.setProperty('--workspace-text-scale', String(workspacePrefs.textScale / 100));
  }, [reducedMotion, workspacePrefs]);

  // Clamp sidebar width dynamically if browser window resizes
  useEffect(() => {
    if (typeof window === 'undefined') return undefined;
    const onResize = () => {
      if (window.innerWidth > MOBILE_BREAKPOINT_PX) {
        setMobileDrawerOpen(false);
        setSidebarWidth((prev) => clampSidebarWidth(prev, window.innerWidth));
      }
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  // Persist UI, speed, sidebar & workspace layout preferences across refreshes
  useEffect(() => {
    try {
      localStorage.setItem(
        PREFS_STORAGE_KEY,
        JSON.stringify({
          reducedMotion,
          speedMode: selectedSpeedMode,
          sidebarWidth,
          sidebarCollapsed,
          lastView: activeView,
          voicePrefs,
          workspacePrefs: {
            ...workspacePrefs,
            sidebarWidth,
            sidebarCollapsed,
          },
        })
      );
    } catch {
      // ignore storage quota errors
    }
  }, [
    reducedMotion,
    selectedSpeedMode,
    sidebarWidth,
    sidebarCollapsed,
    activeView,
    voicePrefs,
    workspacePrefs,
  ]);

  // Persist mock workspace only while in mock mode
  useEffect(() => {
    if (responseMode !== 'mock') return;
    try {
      localStorage.setItem(
        MOCK_STORAGE_KEY,
        JSON.stringify({ conversations, documents, productivityItems, memories, preferences, researchReports })
      );
    } catch {
      // ignore
    }
  }, [responseMode, conversations, documents, productivityItems, memories, preferences, researchReports]);

  const loadBackendBootstrap = useCallback(async () => {
    setErrorBanner('');
    setIsLoadingList(true);
    setIsLoadingMemories(true);
    try {
      const fastHealthPromise = api.getHealth().then((h) => {
        setBackendStatus((prev) => ({
          ...prev,
          connected: true,
          groqConfigured: Boolean(h?.groq_configured),
          sarvamConfigured: Boolean(h?.sarvam_configured),
          pollinationsConfigured: Boolean(h?.pollinations_configured),
          jinaConfigured: Boolean(h?.jina_configured || h?.tavily_configured),
          defaultModel: h?.default_model || 'openai/gpt-oss-120b',
          defaultSarvamModel: h?.default_sarvam_model || 'sarvam-105b',
        }));
        return h;
      });
      const fastVoiceCapsPromise = api
        .getVoiceCapabilities()
        .then((vc) => {
          if (vc) setVoiceCapabilities(vc);
          return vc;
        })
        .catch(() => null);

      const [h, a, provCatalog, voiceCaps, convs, docs, prod, mems, prefs, resStatus, resReports] =
        await Promise.all([
          fastHealthPromise,
          api.getAgents(),
          api.getProviders(false).catch(() => null),
          fastVoiceCapsPromise,
          api.listConversations(),
          api.listDocuments(),
          api.listProductivityItems(),
          api.listMemories(),
          api.getPreferences(),
          api.getResearchStatus().catch(() => null),
          api.listResearchReports().catch(() => []),
        ]);
      if (provCatalog?.primary_model?.id) {
        setPrimaryModelInfo(provCatalog.primary_model);
      }
      if (Array.isArray(provCatalog?.speed_modes)) {
        setSpeedModes(provCatalog.speed_modes);
      }
      setBackendStatus({
        connected: true,
        groqConfigured: Boolean(h?.groq_configured),
        sarvamConfigured: Boolean(h?.sarvam_configured),
        pollinationsConfigured: Boolean(h?.pollinations_configured),
        jinaConfigured: Boolean(
          h?.jina_configured || resStatus?.jina_configured || h?.tavily_configured
        ),
        defaultModel: h?.default_model || 'openai/gpt-oss-120b',
        defaultSarvamModel: h?.default_sarvam_model || 'sarvam-105b',
      });
      setVoiceCapabilities(voiceCaps);
      setResearchStatus(
        resStatus || {
          jina_configured: Boolean(h?.jina_configured),
          provider: 'jina',
          max_search_results: 5,
        }
      );
      setResearchReports(Array.isArray(resReports) ? resReports : []);
      setAgents(a);
      setConversations(convs);
      setDocuments(docs);
      setProductivityItems(prod);
      setMemories(mems);
      setPreferences(prefs);
      if (!h?.groq_configured && !h?.sarvam_configured && !h?.pollinations_configured) {
        setErrorBanner(
          'Backend connected, but no AI provider keys were detected in backend configuration.'
        );
      }
    } catch (err) {
      setBackendStatus({
        connected: false,
        groqConfigured: false,
        sarvamConfigured: false,
        defaultModel: 'openai/gpt-oss-120b',
        defaultSarvamModel: 'sarvam-105b',
      });
      setErrorBanner(
        `Unable to reach FastAPI backend (${err.message || 'connection refused'}). Start uvicorn on port 8000 or switch to Mock AI in Settings.`
      );
    } finally {
      setIsLoadingList(false);
      setIsLoadingMemories(false);
    }
  }, []);

  const clearWorkspaceState = useCallback(() => {
    setActiveConvId(null);
    setMessages([]);
    setConversations([]);
    setDocuments([]);
    setAttachedDocs([]);
    setProductivityItems([]);
    setMemories([]);
    setResearchReports([]);
    setActiveResearchReport(null);
    setPreferences(DEFAULT_PREFS);
    setErrorBanner('');
    closePopoutWindow();
    voiceRef.current?.stopVoiceMode?.();
  }, [closePopoutWindow]);

  const loadPublicGuestMetadata = useCallback(async () => {
    try {
      const [h, a, provCatalog] = await Promise.all([
        api.getHealth().catch(() => null),
        api.getAgents().catch(() => MOCK_AGENTS),
        api.getProviders(false).catch(() => null),
      ]);
      if (Array.isArray(a) && a.length > 0) setAgents(a);
      if (provCatalog?.primary_model?.id) {
        setPrimaryModelInfo(provCatalog.primary_model);
      }
      if (Array.isArray(provCatalog?.speed_modes)) {
        setSpeedModes(provCatalog.speed_modes);
      }
      if (h) {
        setBackendStatus({
          connected: true,
          groqConfigured: Boolean(h?.groq_configured),
          sarvamConfigured: Boolean(h?.sarvam_configured),
          pollinationsConfigured: Boolean(h?.pollinations_configured),
          jinaConfigured: Boolean(h?.jina_configured || h?.tavily_configured),
          defaultModel: h?.default_model || 'openai/gpt-oss-120b',
          defaultSarvamModel: h?.default_sarvam_model || 'sarvam-105b',
        });
      }
    } catch {
      // leave defaults silently for guest visitor
    }
  }, []);

  const syncGuestUsage = useCallback((info) => {
    if (!info) return;
    const limit = Math.max(1, Number(info.request_limit ?? info.requestLimit ?? 5));
    const used = Math.max(0, Number(info.requests_used ?? info.requestsUsed ?? 0));
    const remaining = Math.max(0, Number(info.remaining ?? limit - used));
    const exhausted = Boolean(info.exhausted || remaining === 0);
    setGuestSession({
      active: true,
      requestsUsed: used,
      requestLimit: limit,
      remaining,
      exhausted,
    });
  }, []);

  const openGuestFeaturePrompt = useCallback((feature, message = '') => {
    setGuestModal({
      open: true,
      mode: 'feature',
      feature,
      message,
    });
  }, []);

  const handleEnterGuestMode = useCallback(async () => {
    const res = await api.guest.start();
    if (!res?.active || !res?.guest) {
      throw new Error('Could not start guest session.');
    }
    syncGuestUsage(res.guest);
    setActiveConvId(null);
    setMessages([]);
    setAttachedDocs([]);
    setActiveView('home');
    setErrorBanner('');
    setGuestModal({ open: false, mode: 'limit', feature: null, message: '' });
    loadPublicGuestMetadata();
    navigate('/dashboard', { replace: true });
  }, [loadPublicGuestMetadata, navigate, syncGuestUsage]);

  const handleAuthSuccess = useCallback(
    (payload, targetPath = '/dashboard') => {
      authEpochRef.current += 1;
      if (payload?.csrf_token) {
        setInMemoryCsrfToken(payload.csrf_token);
      }
      setGuestSession({
        active: false,
        requestsUsed: 0,
        requestLimit: Number(providersStatus?.guest_request_limit || 5),
        remaining: Number(providersStatus?.guest_request_limit || 5),
        exhausted: false,
      });
      setGuestModal({ open: false, mode: 'limit', feature: null, message: '' });
      setAuthSession({
        loading: false,
        authenticated: true,
        user: payload.user,
        isAdminSession: Boolean(payload.is_admin_session),
      });
      navigate(targetPath || '/dashboard', { replace: true });
    },
    [navigate, providersStatus?.guest_request_limit]
  );

  const openSettingsModal = useCallback((tab = 'account') => {
    setSettingsTab(tab);
    setSettingsOpen(true);
  }, []);

  const handleLogout = useCallback(async () => {
    authEpochRef.current += 1;
    try {
      await api.auth.logout();
    } catch {
      // ignore network failures during logout
    }
    setInMemoryCsrfToken('');
    setSettingsOpen(false);
    setAuthSession({
      loading: false,
      authenticated: false,
      user: null,
      isAdminSession: false,
    });
    clearWorkspaceState();
    navigate('/login', { replace: true });
  }, [clearWorkspaceState, navigate]);

  const requestLogout = useCallback(
    ({ skipConfirm = false } = {}) => {
      if (skipConfirm) {
        handleLogout();
        return;
      }
      setConfirmState({
        title: 'Sign Out of AURA AI',
        message:
          'Are you sure you want to sign out? Your active session will be revoked on the server and authentication cookies will be cleared.',
        confirmLabel: 'Sign Out',
        onConfirm: () => {
          setConfirmState(null);
          handleLogout();
        },
      });
    },
    [handleLogout]
  );

  // Bootstrap authentication session & provider availability cleanly (no localStorage tokens)
  useEffect(() => {
    let cancelled = false;
    const bootEpoch = authEpochRef.current;

    setUnauthorizedHandler(() => {
      const checkEpoch = authEpochRef.current;
      // Confirm with /api/auth/session (single-flight) before dropping auth state so a single
      // stale or racing 401 never bounces a validly signed-in user back to /login.
      if (!authVerifyPromiseRef.current) {
        authVerifyPromiseRef.current = api.auth
          .getSession()
          .then((sess) => {
            if (cancelled || authEpochRef.current !== checkEpoch) return;
            if (sess?.authenticated && sess?.user) {
              if (sess.csrf_token) setInMemoryCsrfToken(sess.csrf_token);
              setAuthSession({
                loading: false,
                authenticated: true,
                user: sess.user,
                isAdminSession: Boolean(sess.is_admin_session),
              });
              return;
            }
            setInMemoryCsrfToken('');
            setAuthSession({
              loading: false,
              authenticated: false,
              user: null,
              isAdminSession: false,
            });
            clearWorkspaceState();
          })
          .catch(() => {
            // Keep existing state on transient network failure instead of forcing a login loop.
          })
          .finally(() => {
            authVerifyPromiseRef.current = null;
          });
      }
    });

    Promise.all([
      api.auth.getProvidersStatus().catch(() => null),
      api.auth.getSession().catch(() => null),
      api.guest.getSession().catch(() => null),
    ]).then(([provStat, sess, gSess]) => {
      if (cancelled || authEpochRef.current !== bootEpoch) return;
      if (provStat) setProvidersStatus(provStat);
      if (sess?.csrf_token) setInMemoryCsrfToken(sess.csrf_token);
      const isAuthenticated = Boolean(sess?.authenticated && sess?.user);
      setAuthSession({
        loading: false,
        authenticated: isAuthenticated,
        user: sess?.user || null,
        isAdminSession: Boolean(sess?.is_admin_session),
      });
      if (!isAuthenticated && gSess?.active) {
        syncGuestUsage(gSess);
      }
    });

    return () => {
      cancelled = true;
      setUnauthorizedHandler(null);
    };
  }, [clearWorkspaceState, syncGuestUsage]);

  // Synchronize SPA URL paths cleanly with workspace views & route guards
  useEffect(() => {
    if (authSession.loading) return;
    if (pathname === '/') {
      navigate(authSession.authenticated || guestSession.active ? '/dashboard' : '/login', {
        replace: true,
      });
      return;
    }
    if (pathname === '/admin') {
      if (authSession.authenticated) {
        navigate('/admin/dashboard', { replace: true });
      } else if (guestSession.active) {
        navigate('/dashboard', { replace: true });
        openGuestFeaturePrompt('admin');
      } else {
        navigate('/login', { replace: true });
      }
      return;
    }
    if (ADMIN_ROUTES.has(pathname) && !authSession.authenticated) {
      if (guestSession.active) {
        navigate('/dashboard', { replace: true });
        openGuestFeaturePrompt('admin');
      } else {
        navigate('/login', { replace: true });
      }
      return;
    }
    if (!authSession.authenticated && !guestSession.active && !PUBLIC_AUTH_ROUTES.has(pathname)) {
      navigate('/login', { replace: true });
      return;
    }
    if (
      authSession.authenticated &&
      ((PUBLIC_AUTH_ROUTES.has(pathname) && pathname !== '/auth/callback') ||
        (!ADMIN_ROUTES.has(pathname) &&
          pathname !== '/dashboard' &&
          pathname !== '/profile' &&
          pathname !== '/settings'))
    ) {
      navigate('/dashboard', { replace: true });
      return;
    }
    if (pathname === '/profile' || pathname === '/settings') {
      navigate('/dashboard', { replace: true });
      if (authSession.authenticated) {
        openSettingsModal('account');
      } else if (guestSession.active) {
        openGuestFeaturePrompt('settings');
      }
    }
  }, [
    authSession.authenticated,
    authSession.loading,
    guestSession.active,
    navigate,
    openGuestFeaturePrompt,
    openSettingsModal,
    pathname,
  ]);

  // Load public catalog metadata when entering dashboard as a guest (never hits private DB APIs)
  useEffect(() => {
    if (authSession.loading || authSession.authenticated || !guestSession.active) return;
    setActiveView((prev) => (prev === 'home' || prev === 'chat' ? prev : 'home'));
    loadPublicGuestMetadata();
  }, [authSession.authenticated, authSession.loading, guestSession.active, loadPublicGuestMetadata]);

  // Auto-select mock/backend data ONLY when authenticated
  useEffect(() => {
    if (authSession.loading || !authSession.authenticated) return;
    if (responseMode === 'backend') {
      setActiveConvId(null);
      setMessages([]);
      setAttachedDocs([]);
      lastSearchRef.current = '';
      loadBackendBootstrap();
    } else {
      setErrorBanner('');
      setAgents(MOCK_AGENTS);
      setConversations(savedMock?.conversations || INITIAL_CONVERSATIONS);
      setDocuments(savedMock?.documents || INITIAL_DOCUMENTS);
      setProductivityItems(savedMock?.productivityItems || INITIAL_TASKS);
      setMemories(savedMock?.memories || []);
      setPreferences(savedMock?.preferences || DEFAULT_PREFS);
      setResearchReports(savedMock?.researchReports || []);
      setResearchStatus({ jina_configured: false, provider: 'jina', max_search_results: 5 });
      setActiveConvId(null);
      setMessages([]);
      setAttachedDocs([]);
    }
  }, [authSession.authenticated, authSession.loading, authSession.user?.id, responseMode, loadBackendBootstrap, savedMock]);

  // Debounced conversation search in backend mode (avoids duplicate initial fetch on bootstrap)
  useEffect(() => {
    if (!authSession.authenticated || responseMode !== 'backend') return;
    if (search === lastSearchRef.current) return;
    const timer = setTimeout(() => {
      lastSearchRef.current = search;
      api.listConversations(search).then(setConversations).catch(() => {});
    }, 200);
    return () => clearTimeout(timer);
  }, [authSession.authenticated, search, responseMode]);

  // Escape closes dialogs, mobile drawer & settings
  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        setConfirmState(null);
        setSettingsOpen(false);
        setMobileDrawerOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const filteredConversations = useMemo(() => {
    const sorted = [...conversations].sort((a, b) => {
      if (Boolean(a.is_pinned) !== Boolean(b.is_pinned)) {
        return a.is_pinned ? -1 : 1;
      }
      return String(b.updated_at || '').localeCompare(String(a.updated_at || ''));
    });
    if (responseMode === 'backend') return sorted;
    const q = search.trim().toLowerCase();
    if (!q) return sorted;
    return sorted.filter(
      (c) =>
        c.title.toLowerCase().includes(q) ||
        (c.messages || []).some((m) => (m.content || '').toLowerCase().includes(q))
    );
  }, [conversations, search, responseMode]);

  const handleSelectConversation = async (convId) => {
    if (isStreaming) return;
    setErrorBanner('');
    voice.stopSpeaking();

    if (responseMode === 'mock') {
      const target = conversations.find((c) => c.id === convId);
      if (!target) return;
      setActiveConvId(convId);
      setMessages(target.messages || []);
      const lastAssistant = [...(target.messages || [])].reverse().find((m) => m.role === 'assistant');
      setRoutedAgentId(lastAssistant?.agent_id || null);
      if (target.default_agent) setSelectedAgent(target.default_agent);
      return;
    }

    setIsLoadingHistory(true);
    try {
      const detail = await api.getConversation(convId);
      setActiveConvId(convId);
      setMessages(detail.messages || []);
      const lastAssistant = [...(detail.messages || [])].reverse().find((m) => m.role === 'assistant');
      setRoutedAgentId(lastAssistant?.agent_id || null);
      if (detail.conversation?.default_agent) setSelectedAgent(detail.conversation.default_agent);
    } catch (err) {
      setErrorBanner(err.message || 'Could not load conversation history.');
      notify(err.message || 'Failed to load conversation.', 'error');
    } finally {
      setIsLoadingHistory(false);
    }
  };

  const handleNewChat = () => {
    if (isStreaming) abortRef.current?.abort();
    voice.stopSpeaking();
    voice.stopListening();
    voice.clearVoiceError();
    setActiveConvId(null);
    setMessages([]);
    setAttachedDocs([]);
    setRoutedAgentId(null);
    setErrorBanner('');
    setMobileDrawerOpen(false);
  };

  const handleTogglePin = async (conv) => {
    if (responseMode === 'mock') {
      setConversations((prev) =>
        prev.map((c) => (c.id === conv.id ? { ...c, is_pinned: !c.is_pinned } : c))
      );
      return;
    }
    try {
      await api.updateConversation(conv.id, { is_pinned: !conv.is_pinned });
      const list = await api.listConversations(search);
      setConversations(list);
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleRenameConversation = async (convId, newTitle) => {
    if (responseMode === 'mock') {
      setConversations((prev) =>
        prev.map((c) => (c.id === convId ? { ...c, title: newTitle } : c))
      );
      notify('Conversation renamed');
      return;
    }
    try {
      await api.updateConversation(convId, { title: newTitle });
      const list = await api.listConversations(search);
      setConversations(list);
      notify('Conversation renamed');
    } catch (err) {
      notify(err.message || 'Could not rename conversation.', 'error');
    }
  };

  const requestDeleteConversation = (conv) => {
    setConfirmState({
      title: 'Delete Conversation?',
      message: `Permanently delete "${conv.title}" and its stored message history?`,
      confirmLabel: 'Delete Chat',
      onConfirm: async () => {
        setConfirmState(null);
        if (responseMode === 'mock') {
          setConversations((prev) => prev.filter((c) => c.id !== conv.id));
          if (activeConvId === conv.id) {
            setActiveConvId(null);
            setMessages([]);
          }
          notify('Conversation deleted');
          return;
        }
        try {
          await api.deleteConversation(conv.id);
          if (activeConvId === conv.id) {
            setActiveConvId(null);
            setMessages([]);
          }
          const list = await api.listConversations(search);
          setConversations(list);
          notify('Conversation deleted');
        } catch (err) {
          notify(err.message || 'Failed to delete conversation.', 'error');
        }
      },
    });
  };

  const handleUploadFile = async (file, { replaceId = null } = {}) => {
    setIsUploading(true);
    setUploadingFilename(file?.name || '');
    setErrorBanner('');
    const isLocalImg =
      String(file?.type || '').startsWith('image/') ||
      /\.(png|jpg|jpeg|webp)$/i.test(file?.name || '');
    const previewUrl =
      isLocalImg && typeof URL !== 'undefined' && URL.createObjectURL
        ? URL.createObjectURL(file)
        : '';

    try {
      if (responseMode === 'mock') {
        const mockDoc = {
          id: `doc-${Date.now()}`,
          filename: file.name,
          mime_type: file.type || (isLocalImg ? 'image/png' : 'text/plain'),
          size_bytes: file.size || 512,
          char_count: Math.max(120, Math.round((file.size || 512) * 0.75)),
          chunk_count: Math.max(1, Math.ceil((file.size || 512) / 1600)),
          previewUrl,
          created_at: new Date().toISOString(),
        };
        setDocuments((prev) => [mockDoc, ...prev]);
        setAttachedDocs((prev) =>
          replaceId
            ? prev.map((d) => (d.id === replaceId ? mockDoc : d))
            : [...prev, mockDoc]
        );
        notify(`${replaceId ? 'Replaced' : 'Attached'} "${file.name}"`);
        return mockDoc;
      }
      const uploaded = await api.uploadDocument(file, activeConvId);
      const enriched = previewUrl ? { ...uploaded, previewUrl } : uploaded;
      setDocuments((prev) => [enriched, ...prev]);
      setAttachedDocs((prev) => {
        if (replaceId) {
          return prev.map((d) => (d.id === replaceId ? enriched : d));
        }
        return prev.some((d) => d.id === enriched.id) ? prev : [...prev, enriched];
      });
      const isImg =
        String(uploaded.mime_type || '').startsWith('image/') || isLocalImg;
      notify(
        replaceId
          ? `Replaced image with "${uploaded.filename}"`
          : isImg
          ? `Attached image "${uploaded.filename}"`
          : `Indexed "${uploaded.filename}" (${uploaded.chunk_count || 1} chunk(s))`
      );
      return enriched;
    } catch (err) {
      if (previewUrl && typeof URL !== 'undefined' && URL.revokeObjectURL) {
        URL.revokeObjectURL(previewUrl);
      }
      const msg = err.message || 'Document upload failed.';
      setErrorBanner(msg);
      notify(msg, 'error');
      throw err;
    } finally {
      setIsUploading(false);
      setUploadingFilename('');
    }
  };

  const handleReplaceAttachedDoc = (oldDocId, newFile) => {
    handleUploadFile(newFile, { replaceId: oldDocId }).catch(() => {});
  };

  const handleInspectDocument = async (docId) => {
    if (responseMode === 'mock') {
      const doc = documents.find((d) => d.id === docId);
      if (doc) {
        setInspectedDoc({
          ...doc,
          preview_text: 'Mock preview content for ' + doc.filename,
          summary: '',
        });
      }
      return;
    }
    setIsLoadingInspect(true);
    try {
      const detail = await api.getDocument(docId);
      setInspectedDoc(detail);
    } catch (err) {
      notify(err.message || 'Could not open document.', 'error');
    } finally {
      setIsLoadingInspect(false);
    }
  };

  const handleToggleAttachDoc = (doc) => {
    setAttachedDocs((prev) =>
      prev.some((d) => d.id === doc.id) ? prev.filter((d) => d.id !== doc.id) : [...prev, doc]
    );
  };

  const requestDeleteDocument = (doc) => {
    setConfirmState({
      title: 'Delete Document?',
      message: `Remove "${doc.filename}" and its indexed retrieval chunks from your Document Library?`,
      confirmLabel: 'Delete Document',
      onConfirm: async () => {
        setConfirmState(null);
        if (responseMode === 'mock') {
          setDocuments((prev) => prev.filter((d) => d.id !== doc.id));
          setAttachedDocs((prev) => prev.filter((d) => d.id !== doc.id));
          if (inspectedDoc?.id === doc.id) setInspectedDoc(null);
          notify('Document deleted');
          return;
        }
        try {
          await api.deleteDocument(doc.id);
          setDocuments((prev) => prev.filter((d) => d.id !== doc.id));
          setAttachedDocs((prev) => prev.filter((d) => d.id !== doc.id));
          if (inspectedDoc?.id === doc.id) setInspectedDoc(null);
          notify('Document deleted');
        } catch (err) {
          notify(err.message || 'Could not delete document.', 'error');
        }
      },
    });
  };

  // Memory Management
  const handleCreateMemory = async (payload) => {
    if (responseMode === 'mock') {
      const item = {
        id: `mem-${Date.now()}`,
        is_active: true,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        ...payload,
      };
      setMemories((prev) => [item, ...prev]);
      notify('Memory saved');
      return true;
    }
    try {
      const created = await api.createMemory(payload);
      setMemories((prev) => [created, ...prev]);
      notify('Memory saved');
      return true;
    } catch (err) {
      notify(err.message || 'Could not save memory.', 'error');
      return false;
    }
  };

  const handleUpdateMemory = async (memoryId, payload) => {
    if (responseMode === 'mock') {
      setMemories((prev) =>
        prev.map((m) =>
          m.id === memoryId ? { ...m, ...payload, updated_at: new Date().toISOString() } : m
        )
      );
      notify('Memory updated');
      return true;
    }
    try {
      const updated = await api.updateMemory(memoryId, payload);
      setMemories((prev) => prev.map((m) => (m.id === memoryId ? updated : m)));
      notify('Memory updated');
      return true;
    } catch (err) {
      notify(err.message || 'Could not update memory.', 'error');
      return false;
    }
  };

  const requestDeleteMemory = (mem) => {
    setConfirmState({
      title: 'Delete Memory?',
      message: `Remove this saved ${mem.category} memory?`,
      confirmLabel: 'Delete Memory',
      onConfirm: async () => {
        setConfirmState(null);
        if (responseMode === 'mock') {
          setMemories((prev) => prev.filter((m) => m.id !== mem.id));
          notify('Memory deleted');
          return;
        }
        try {
          await api.deleteMemory(mem.id);
          setMemories((prev) => prev.filter((m) => m.id !== mem.id));
          notify('Memory deleted');
        } catch (err) {
          notify(err.message || 'Could not delete memory.', 'error');
        }
      },
    });
  };

  const requestClearMemories = () => {
    setConfirmState({
      title: 'Clear All Memories?',
      message: 'This will permanently erase all saved long-term AI memories from SQLite.',
      confirmLabel: 'Clear All',
      onConfirm: async () => {
        setConfirmState(null);
        if (responseMode === 'mock') {
          setMemories([]);
          notify('All memories cleared');
          return;
        }
        try {
          await api.clearMemories();
          setMemories([]);
          notify('All memories cleared');
        } catch (err) {
          notify(err.message || 'Could not clear memories.', 'error');
        }
      },
    });
  };

  const handleSavePreferences = async (nextPrefs) => {
    setIsSavingPrefs(true);
    try {
      if (responseMode === 'mock') {
        setPreferences({ ...preferences, ...nextPrefs, updated_at: new Date().toISOString() });
        notify('Personalization & memory settings saved');
        return;
      }
      const saved = await api.updatePreferences(nextPrefs);
      setPreferences(saved);
      notify('Personalization & memory settings saved');
    } catch (err) {
      notify(err.message || 'Could not save preferences.', 'error');
    } finally {
      setIsSavingPrefs(false);
    }
  };

  const handleCreateTask = async (payload) => {
    if (responseMode === 'mock') {
      const created = {
        id: `task-${Date.now()}`,
        status: 'pending',
        details: '',
        ...payload,
      };
      setProductivityItems((prev) => [created, ...prev]);
      return;
    }
    const created = await api.createProductivityItem({
      ...payload,
      conversation_id: activeConvId,
    });
    setProductivityItems((prev) => [created, ...prev]);
  };

  const handleToggleTaskDone = async (item) => {
    const nextStatus = item.status === 'done' ? 'pending' : 'done';
    if (responseMode === 'mock') {
      setProductivityItems((prev) =>
        prev.map((it) => (it.id === item.id ? { ...it, status: nextStatus } : it))
      );
      return;
    }
    const updated = await api.updateProductivityItem(item.id, { status: nextStatus });
    setProductivityItems((prev) => prev.map((it) => (it.id === item.id ? updated : it)));
  };

  const handleDeleteTask = async (itemId) => {
    if (responseMode === 'mock') {
      setProductivityItems((prev) => prev.filter((it) => it.id !== itemId));
      return;
    }
    await api.deleteProductivityItem(itemId);
    setProductivityItems((prev) => prev.filter((it) => it.id !== itemId));
  };

  const handleResetWorkspace = () => {
    handleEndVoiceMode();
    localStorage.removeItem(MOCK_STORAGE_KEY);
    if (responseMode === 'mock') {
      setConversations(INITIAL_CONVERSATIONS);
      setDocuments(INITIAL_DOCUMENTS);
      setProductivityItems(INITIAL_TASKS);
      setMemories([]);
      setPreferences(DEFAULT_PREFS);
    } else {
      loadBackendBootstrap();
    }
    setActiveConvId(null);
    setMessages([]);
    setAttachedDocs([]);
    setSelectedAgent('auto');
    setSettingsOpen(false);
  };

  const sendMessage = async (overrideText = null, overrideAgent = null, turnMeta = null) => {
    const rawText = (overrideText ?? input).trim();
    const docsForTurn = overrideText === null ? [...attachedDocs] : [];
    const hasAttachedImgs = docsForTurn.some((d) =>
      String(d.mime_type || '').startsWith('image/') || /\.(png|jpg|jpeg|webp)$/i.test(d.filename || '')
    );
    const text = rawText || (hasAttachedImgs ? 'Analyze the attached image(s).' : docsForTurn.length ? 'Summarize the attached file(s).' : '');
    if (!text) return;
    if (isStreaming || isStreamingRefState.current) {
      if (turnMeta) {
        pendingVoiceTurnRef.current = { text, agent: overrideAgent, turnMeta };
      }
      return;
    }

    voiceRef.current?.stopSpeaking();
    if (voiceRef.current?.isListening && !voiceRef.current?.isVoiceModeActive?.() && !voiceRef.current?.voiceModeActive) {
      voiceRef.current.stopListening();
    }

    setActiveView('chat');
    const agentToUse = overrideAgent ?? selectedAgent;
    if (overrideAgent) setSelectedAgent(overrideAgent);

    if (isGuest) {
      if (guestSession.exhausted || guestSession.remaining <= 0) {
        setGuestModal({ open: true, mode: 'limit', feature: null, message: '' });
        return;
      }
      if (docsForTurn.length > 0) {
        openGuestFeaturePrompt('documents');
        return;
      }
      if (overrideText === null) setInput('');
      setErrorBanner('');

      const guestUserMsg = {
        id: `guest-user-${Date.now()}`,
        role: 'user',
        content: text,
        metadata: {},
        created_at: new Date().toISOString(),
      };
      const tempGuestAssistantId = `guest-assistant-${Date.now()}`;
      const guestPlaceholder = {
        id: tempGuestAssistantId,
        role: 'assistant',
        content: '',
        agent_id: 'conversational',
        statusText: 'AURA is thinking...',
        metadata: {},
        created_at: new Date().toISOString(),
      };
      const historyPayload = messages
        .filter((m) => (m.role === 'user' || m.role === 'assistant') && !m.error && (m.content || '').trim())
        .slice(-6)
        .map((m) => ({
          role: m.role,
          content: String(m.content).slice(0, 1200),
        }));

      setMessages((prev) => [...prev, guestUserMsg, guestPlaceholder]);
      const controller = new AbortController();
      abortRef.current = controller;
      isStreamingRefState.current = true;
      setIsStreaming(true);

      let pendingGuestDelta = '';
      let guestRafId = null;
      const flushGuestTokens = () => {
        guestRafId = null;
        if (!pendingGuestDelta) return;
        const chunk = pendingGuestDelta;
        pendingGuestDelta = '';
        setMessages((prev) =>
          prev.map((m) =>
            m.id === tempGuestAssistantId ? { ...m, content: (m.content || '') + chunk } : m
          )
        );
      };

      try {
        await streamGuestChat(
          {
            message: text,
            history: historyPayload,
            provider: 'auto',
            model: selectedSpeedMode || 'aura-auto',
            speed_mode: selectedSpeedMode || 'aura-auto',
          },
          {
            signal: controller.signal,
            onEvent: (eventName, data) => {
              if (eventName === 'routing') {
                if (data.guest_usage) syncGuestUsage(data.guest_usage);
                if (data.model) {
                  setRoutedModelMeta({
                    provider: data.provider,
                    model: data.model,
                    mode: data.model_mode,
                    speed_mode: data.speed_mode || selectedSpeedMode,
                    reason: data.strategy_reason,
                  });
                }
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === tempGuestAssistantId
                      ? { ...m, model: data.model, statusText: 'AURA is thinking...' }
                      : m
                  )
                );
              } else if (eventName === 'status') {
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === tempGuestAssistantId
                      ? { ...m, statusText: data.message || 'Generating response...' }
                      : m
                  )
                );
              } else if (eventName === 'token') {
                const delta = data.delta || '';
                if (delta) {
                  pendingGuestDelta += delta;
                  if (guestRafId === null && typeof window !== 'undefined' && window.requestAnimationFrame) {
                    guestRafId = window.requestAnimationFrame(flushGuestTokens);
                  } else if (guestRafId === null) {
                    flushGuestTokens();
                  }
                }
              } else if (eventName === 'done') {
                if (guestRafId !== null && typeof window !== 'undefined' && window.cancelAnimationFrame) {
                  window.cancelAnimationFrame(guestRafId);
                  guestRafId = null;
                }
                pendingGuestDelta = '';
                if (data.guest_usage) {
                  syncGuestUsage(data.guest_usage);
                  if (data.guest_usage.exhausted) {
                    setTimeout(() => {
                      setGuestModal({ open: true, mode: 'limit', feature: null, message: '' });
                    }, 350);
                  }
                }
                if (data.routing?.model) {
                  setRoutedModelMeta({
                    ...data.routing,
                    speed_mode: data.routing.speed_mode || selectedSpeedMode,
                  });
                }
                const savedMsg = data.message;
                if (savedMsg) {
                  setMessages((prev) =>
                    prev.map((m) => (m.id === tempGuestAssistantId ? savedMsg : m))
                  );
                }
              } else if (eventName === 'error') {
                if (data.guest_usage) syncGuestUsage(data.guest_usage);
                const msg = data.message || 'Guest response failed.';
                setErrorBanner(msg);
                setMessages((prev) =>
                  prev.map((m) => (m.id === tempGuestAssistantId ? { ...m, error: msg } : m))
                );
              }
            },
          }
        );
      } catch (err) {
        if (err.name === 'AbortError') {
          setMessages((prev) =>
            prev.filter((m) => !(m.id === tempGuestAssistantId && !(m.content || '').trim()))
          );
        } else if (err.code === 'GUEST_LIMIT_REACHED' || err.status === 429) {
          syncGuestUsage({
            requests_used: err.details?.requests_used ?? guestSession.requestLimit,
            request_limit: err.details?.request_limit ?? guestSession.requestLimit,
            remaining: 0,
            exhausted: true,
          });
          setMessages((prev) =>
            prev.filter((m) => m.id !== tempGuestAssistantId && m.id !== guestUserMsg.id)
          );
          setGuestModal({ open: true, mode: 'limit', feature: null, message: '' });
        } else if (err.code === 'GUEST_FEATURE_RESTRICTED') {
          setMessages((prev) =>
            prev.filter((m) => m.id !== tempGuestAssistantId && m.id !== guestUserMsg.id)
          );
          openGuestFeaturePrompt(err.details?.feature || 'image_generation', err.message);
        } else if (err.code === 'GUEST_MODE_DISABLED') {
          setMessages((prev) => prev.filter((m) => m.id !== tempGuestAssistantId));
          setErrorBanner(err.message || 'Guest mode has been disabled.');
        } else {
          const msg = err.message || 'Unable to stream guest response.';
          setErrorBanner(msg);
          setMessages((prev) =>
            prev.map((m) => (m.id === tempGuestAssistantId ? { ...m, error: msg } : m))
          );
        }
      } finally {
        if (guestRafId !== null && typeof window !== 'undefined' && window.cancelAnimationFrame) {
          window.cancelAnimationFrame(guestRafId);
        }
        isStreamingRefState.current = false;
        setIsStreaming(false);
        abortRef.current = null;
      }
      return;
    }
    if (overrideText === null) {
      setInput('');
      setAttachedDocs([]);
    }
    setErrorBanner('');

    const userImageAttachments = docsForTurn
      .filter((d) => String(d.mime_type || '').startsWith('image/') || /\.(png|jpg|jpeg|webp)$/i.test(d.filename || ''))
      .map((d) => ({
        id: d.id,
        filename: d.filename,
        mime_type: d.mime_type,
        url: responseMode === 'mock' ? d.previewUrl : `/api/documents/${d.id}/file`,
        previewUrl: responseMode === 'mock' ? d.previewUrl : `/api/documents/${d.id}/file`,
      }));

    const userMsg = {
      id: `user-${Date.now()}`,
      role: 'user',
      content: text,
      metadata: userImageAttachments.length ? { attachments: userImageAttachments } : {},
      created_at: new Date().toISOString(),
    };
    const tempAssistantId = `assistant-${Date.now()}`;
    const placeholderAssistant = {
      id: tempAssistantId,
      role: 'assistant',
      content: '',
      agent_id: agentToUse === 'auto' ? 'conversational' : agentToUse,
      statusText: 'AURA is thinking...',
      metadata: {},
      created_at: new Date().toISOString(),
    };

    const nextMessages = [...messages, userMsg, placeholderAssistant];
    setMessages(nextMessages);

    const controller = new AbortController();
    abortRef.current = controller;
    isStreamingRefState.current = true;
    setIsStreaming(true);

    if (responseMode === 'mock') {
      let convId = activeConvId;
      const derivedTitle = text.length > 48 ? `${text.slice(0, 45).trim()}...` : text;
      if (!convId) {
        convId = `conv-${Date.now()}`;
        setActiveConvId(convId);
      }

      try {
        await streamMockAuraChat(
          {
            message: text,
            selectedAgent: agentToUse,
            model: selectedSpeedMode,
            attachedDocs,
          },
          {
            signal: controller.signal,
            onRouting: (route) => {
              setRoutedAgentId(route.agent_id);
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === tempAssistantId
                    ? {
                        ...m,
                        agent_id: route.agent_id,
                        model: route.model,
                        metadata: { routing_reason: route.reason },
                        statusText: `${route.agent_name} is thinking...`,
                      }
                    : m
                )
              );
            },
            onToken: (delta) => {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === tempAssistantId ? { ...m, content: (m.content || '') + delta } : m
                )
              );
            },
            onDone: (finalData) => {
              const finalAssistant = {
                ...placeholderAssistant,
                content: finalData.content,
                agent_id: finalData.agent_id,
                model: finalData.model,
                metadata: finalData.metadata,
              };
              const completedMessages = [...messages, userMsg, finalAssistant];
              setMessages(completedMessages);
              setConversations((prev) => {
                const exists = prev.some((c) => c.id === convId);
                const now = new Date().toISOString();
                if (exists) {
                  return prev.map((c) =>
                    c.id === convId
                      ? {
                          ...c,
                          model: selectedSpeedMode,
                          updated_at: now,
                          message_count: completedMessages.length,
                          messages: completedMessages,
                        }
                      : c
                  );
                }
                return [
                  {
                    id: convId,
                    title: derivedTitle,
                    default_agent: agentToUse,
                    model: selectedSpeedMode,
                    is_pinned: false,
                    created_at: now,
                    updated_at: now,
                    message_count: completedMessages.length,
                    messages: completedMessages,
                  },
                  ...prev,
                ];
              });
              if (finalData.capturedTask) {
                setProductivityItems((prev) => [finalData.capturedTask, ...prev]);
              }
              voiceRef.current?.handleAssistantFinished(finalAssistant);
            },
          }
        );
      } catch (err) {
        if (err.name !== 'AbortError') {
          const msg = err.message || 'Mock streaming interrupted.';
          setErrorBanner(msg);
          setMessages((prev) =>
            prev.map((m) => (m.id === tempAssistantId ? { ...m, error: msg } : m))
          );
          voiceRef.current?.handleTurnError(msg);
        }
      } finally {
        isStreamingRefState.current = false;
        setIsStreaming(false);
        abortRef.current = null;
      }
      return;
    }

    // Live Unified FastAPI SSE Mode (Text, Reasoning, Code, Vision, Image Generation)
    const inVoiceMode = Boolean(
      voiceRef.current?.isVoiceModeActive?.() ?? voiceRef.current?.voiceModeActive
    );
    const activeVoiceLanguage =
      turnMeta?.languageCode ||
      voiceRef.current?.detectedLanguage ||
      voicePrefs.recognitionLang ||
      'en-IN';
    if (inVoiceMode) {
      voiceRef.current?.startStreamingSpeech({
        messageId: tempAssistantId,
        languageCode: activeVoiceLanguage,
      });
    }

    let pendingDelta = '';
    let rafTokenId = null;
    const flushPendingUiTokens = () => {
      rafTokenId = null;
      if (!pendingDelta) return;
      const chunkToCommit = pendingDelta;
      pendingDelta = '';
      setMessages((prev) =>
        prev.map((m) =>
          m.id === tempAssistantId ? { ...m, content: (m.content || '') + chunkToCommit } : m
        )
      );
    };

    let abortedByTimeout = false;
    let requestTimeoutId = null;
    const resetRequestWatchdog = () => {
      if (requestTimeoutId) clearTimeout(requestTimeoutId);
      requestTimeoutId = setTimeout(() => {
        abortedByTimeout = true;
        controller.abort();
      }, 75000);
    };
    resetRequestWatchdog();

    try {
      await streamAuraChat(
        {
          conversation_id: activeConvId,
          message: text,
          agent_id: agentToUse,
          provider: 'auto',
          model: selectedSpeedMode || 'aura-auto',
          speed_mode: selectedSpeedMode || 'aura-auto',
          document_ids: docsForTurn.map((d) => d.id),
          voice_mode: inVoiceMode,
          voice_language: inVoiceMode ? activeVoiceLanguage : null,
        },
        {
          signal: controller.signal,
          onEvent: (eventName, data) => {
            resetRequestWatchdog();
            if (eventName === 'routing') {
              setActiveConvId(data.conversation_id);
              setRoutedAgentId(data.agent_id);
              if (data.model) {
                setRoutedModelMeta({
                  provider: data.provider,
                  model: data.model,
                  mode: data.model_mode,
                  speed_mode: data.speed_mode || selectedSpeedMode,
                  strategy: data.execution_strategy,
                  reason: data.strategy_reason,
                });
              }
              const isImgTask =
                data.task_type === 'image_generation' || data.task_type === 'image_edit';
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === tempAssistantId
                    ? {
                        ...m,
                        agent_id: data.agent_id,
                        model: data.model,
                        metadata: {
                          ...m.metadata,
                          type: isImgTask ? 'image_generation' : m.metadata?.type,
                          image_progress: isImgTask ? 6 : m.metadata?.image_progress,
                          image_estimated: isImgTask ? true : m.metadata?.image_estimated,
                        },
                        statusText: isImgTask
                          ? 'Initializing Aura Image Engine...'
                          : `${data.agent_name || 'AURA'} is thinking...`,
                      }
                    : m
                )
              );
            } else if (eventName === 'image_progress') {
              const pct = Math.min(99, Number(data.progress ?? 12));
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === tempAssistantId
                    ? {
                        ...m,
                        statusText: data.status || 'Creating your image...',
                        metadata: {
                          ...(m.metadata || {}),
                          type: 'image_generation',
                          image_progress: pct,
                          image_estimated: data.estimated !== false,
                          dimensions:
                            data.width && data.height
                              ? `${data.width}×${data.height}`
                              : m.metadata?.dimensions,
                        },
                      }
                    : m
                )
              );
            } else if (eventName === 'status') {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === tempAssistantId
                    ? { ...m, statusText: data.message || 'Generating response...' }
                    : m
                )
              );
            } else if (eventName === 'token') {
              const delta = data.delta || '';
              if (delta) {
                voiceRef.current?.feedStreamingSpeech(delta);
                pendingDelta += delta;
                if (rafTokenId === null && typeof window !== 'undefined' && window.requestAnimationFrame) {
                  rafTokenId = window.requestAnimationFrame(flushPendingUiTokens);
                } else if (rafTokenId === null) {
                  flushPendingUiTokens();
                }
              }
            } else if (eventName === 'artifact') {
              if (data.kind === 'productivity_items' && Array.isArray(data.items)) {
                setProductivityItems((prev) => [...data.items, ...prev]);
                notify(`Captured ${data.items.length} productivity item(s)`);
              } else if (data.kind === 'memories' && Array.isArray(data.items)) {
                setMemories((prev) => [...data.items, ...prev]);
                notify(`Saved ${data.items.length} memory item(s)`);
              } else if (data.kind === 'research_report') {
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === tempAssistantId
                      ? {
                          ...m,
                          metadata: {
                            ...(m.metadata || {}),
                            citations: Array.isArray(data.citations) ? data.citations : [],
                            research_mode: data.mode || null,
                            sub_questions: Array.isArray(data.sub_questions) ? data.sub_questions : [],
                            research_report_id: data.report?.id || null,
                          },
                        }
                      : m
                  )
                );
                if (data.report) {
                  setResearchReports((prev) => [
                    data.report,
                    ...prev.filter((r) => r.id !== data.report.id),
                  ]);
                  setActiveResearchReport(data.report);
                }
              }
            } else if (eventName === 'done') {
              if (rafTokenId !== null && typeof window !== 'undefined' && window.cancelAnimationFrame) {
                window.cancelAnimationFrame(rafTokenId);
                rafTokenId = null;
              }
              pendingDelta = '';
              if (data.routing?.model) {
                setRoutedModelMeta({
                  ...data.routing,
                  speed_mode: data.routing.speed_mode || selectedSpeedMode,
                });
              }
              const saved = data.message;
              const nextSaved =
                saved?.metadata?.generated_image
                  ? { ...saved, _auraImageJustCompleted: true }
                  : saved;
              setMessages((prev) =>
                prev.map((m) => (m.id === tempAssistantId && nextSaved ? nextSaved : m))
              );
              voiceRef.current?.handleAssistantFinished(saved || { content: '', error: false });
              setTimeout(() => {
                api.listConversations(search).then(setConversations).catch(() => {});
                api.listDocuments().then(setDocuments).catch(() => {});
              }, inVoiceMode ? 220 : 0);
            } else if (eventName === 'error') {
              const msg = data.message || 'Streaming error occurred.';
              setErrorBanner(msg);
              notify(msg, 'error');
              setMessages((prev) =>
                prev.map((m) => (m.id === tempAssistantId ? { ...m, error: msg } : m))
              );
              voiceRef.current?.handleTurnError(msg);
            }
          },
        }
      );
    } catch (err) {
      if (err.name === 'AbortError') {
        setMessages((prev) =>
          prev.filter((m) => !(m.id === tempAssistantId && !(m.content || '').trim()))
        );
        if (abortedByTimeout && inVoiceMode) {
          const timeoutMsg = 'AI response timed out after 55 seconds. Click Retry to try again.';
          setErrorBanner(timeoutMsg);
          voiceRef.current?.handleTurnError(timeoutMsg);
        }
      } else {
        const msg = err.message || 'Failed to stream response from backend.';
        setErrorBanner(msg);
        notify(msg, 'error');
        setMessages((prev) =>
          prev.map((m) => (m.id === tempAssistantId ? { ...m, error: msg } : m))
        );
        voiceRef.current?.handleTurnError(msg);
      }
    } finally {
      clearTimeout(requestTimeoutId);
      if (rafTokenId !== null && typeof window !== 'undefined' && window.cancelAnimationFrame) {
        window.cancelAnimationFrame(rafTokenId);
      }
      isStreamingRefState.current = false;
      setIsStreaming(false);
      abortRef.current = null;
      if (
        pendingVoiceTurnRef.current &&
        (voiceRef.current?.isVoiceModeActive?.() ?? voiceRef.current?.voiceModeActive)
      ) {
        const queued = pendingVoiceTurnRef.current;
        pendingVoiceTurnRef.current = null;
        setTimeout(() => {
          sendMessageRef.current?.(queued.text, queued.agent, queued.turnMeta);
        }, 0);
      }
    }
  };

  sendMessageRef.current = sendMessage;

  const upsertResearchReport = useCallback((report) => {
    if (!report) return;
    setResearchReports((prev) => [report, ...prev.filter((r) => r.id !== report.id)]);
    setActiveResearchReport(report);
  }, []);

  const handleStopResearch = useCallback(() => {
    researchAbortRef.current?.abort();
  }, []);

  const handleRunResearchPanel = async ({ query, mode = 'web_search', targetUrl = null }) => {
    const cleanQuery = (query || '').trim();
    if (!cleanQuery && !targetUrl) return;
    if (isResearchRunning) return;

    setResearchError('');
    setIsResearchRunning(true);
    setResearchStatusText(
      mode === 'deep'
        ? 'Breaking research topic into focused sub-questions...'
        : 'Searching live multi-source web intelligence...'
    );

    const draftId = `draft-${Date.now()}`;
    setActiveResearchReport({
      id: '',
      _draftId: draftId,
      query: cleanQuery,
      mode,
      title: cleanQuery.slice(0, 72),
      summary: '',
      report_markdown: '',
      sub_questions: [],
      sources: [],
      is_saved: false,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    });

    if (responseMode === 'mock') {
      const now = new Date().toISOString();
      const mockReport = {
        id: `mock-res-${Date.now()}`,
        query: cleanQuery,
        mode,
        title: `[Preview Mode] ${cleanQuery.slice(0, 64)}`,
        summary: 'Preview Mode simulated research brief (connect FastAPI + Jina AI for live web results).',
        report_markdown:
          `> **[Preview Mode]** Real-time internet search is disabled while using Mock AI. Switch to Backend Mode in Settings with \`JINA_API_KEY\` configured to retrieve live verified sources.\n\n` +
          `## Summary\nSimulated structured framework for: **${cleanQuery}**`,
        sub_questions:
          mode === 'deep'
            ? [`Core facts: ${cleanQuery}`, `Trade-offs & comparison`, `Limitations`]
            : [],
        sources: [],
        is_saved: false,
        created_at: now,
        updated_at: now,
      };
      upsertResearchReport(mockReport);
      setIsResearchRunning(false);
      setResearchStatusText('');
      return;
    }

    const controller = new AbortController();
    researchAbortRef.current = controller;

    try {
      await streamAuraResearch(
        {
          query: cleanQuery,
          mode,
          target_url: targetUrl,
          provider: 'auto',
          model: selectedSpeedMode || 'aura-auto',
          save_report: true,
        },
        {
          signal: controller.signal,
          onEvent: (eventName, data) => {
            if (eventName === 'status') {
              setResearchStatusText(data.message || 'Researching...');
            } else if (eventName === 'token') {
              setActiveResearchReport((prev) =>
                prev
                  ? {
                      ...prev,
                      report_markdown: (prev.report_markdown || '') + (data.delta || ''),
                    }
                  : prev
              );
            } else if (eventName === 'artifact') {
              if (data.report) {
                upsertResearchReport(data.report);
              } else {
                setActiveResearchReport((prev) =>
                  prev
                    ? {
                        ...prev,
                        sources: Array.isArray(data.citations) ? data.citations : prev.sources,
                        sub_questions: Array.isArray(data.sub_questions)
                          ? data.sub_questions
                          : prev.sub_questions,
                      }
                    : prev
                );
              }
            } else if (eventName === 'done') {
              if (data.routing?.model) {
                setRoutedModelMeta(data.routing);
              }
              if (data.report) {
                upsertResearchReport(data.report);
              }
            } else if (eventName === 'error') {
              const msg = data.message || 'Research request failed.';
              setResearchError(msg);
              notify(msg, 'error');
            }
          },
        }
      );
    } catch (err) {
      if (err.name !== 'AbortError') {
        const msg = err.message || 'Research stream failed.';
        setResearchError(msg);
        notify(msg, 'error');
      }
    } finally {
      setIsResearchRunning(false);
      setResearchStatusText('');
      researchAbortRef.current = null;
    }
  };

  const handleSummarizeUrl = async ({ url, question }) => {
    const cleanUrl = (url || '').trim();
    if (!cleanUrl || isResearchRunning) return;
    if (responseMode === 'mock') {
      setResearchError('Website URL fetching requires FastAPI Backend mode.');
      return;
    }

    setResearchError('');
    setIsResearchRunning(true);
    setResearchStatusText('Validating URL safety (SSRF defense) and extracting content...');

    try {
      const res = await api.summarizeUrl({
        url: cleanUrl,
        question: question || null,
        provider: 'auto',
        model: selectedSpeedMode || 'aura-auto',
        save_report: true,
      });
      if (res?.report) {
        upsertResearchReport(res.report);
      } else {
        setActiveResearchReport({
          id: '',
          query: cleanUrl,
          mode: 'webpage',
          title: res.title || cleanUrl,
          summary: res.summary || '',
          report_markdown: res.markdown || '',
          sub_questions: [],
          sources: res.citations || [],
          is_saved: false,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        });
      }
      notify('Webpage summarized safely');
    } catch (err) {
      const msg = err.message || 'Unable to summarize URL.';
      setResearchError(msg);
      notify(msg, 'error');
    } finally {
      setIsResearchRunning(false);
      setResearchStatusText('');
    }
  };

  const handleToggleSaveReport = async (report) => {
    if (!report?.id) return;
    const nextSaved = !report.is_saved;
    if (responseMode === 'mock') {
      setResearchReports((prev) =>
        prev.map((r) => (r.id === report.id ? { ...r, is_saved: nextSaved } : r))
      );
      if (activeResearchReport?.id === report.id) {
        setActiveResearchReport((prev) => ({ ...prev, is_saved: nextSaved }));
      }
      return;
    }
    try {
      const updated = await api.updateResearchReport(report.id, { is_saved: nextSaved });
      setResearchReports((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      if (activeResearchReport?.id === updated.id) {
        setActiveResearchReport(updated);
      }
      notify(nextSaved ? 'Saved to Research Library' : 'Removed from Saved Research');
    } catch (err) {
      notify(err.message || 'Failed to update saved state', 'error');
    }
  };

  const handleDeleteResearchReport = async (reportId) => {
    if (!reportId) return;
    if (responseMode === 'mock') {
      setResearchReports((prev) => prev.filter((r) => r.id !== reportId));
      if (activeResearchReport?.id === reportId) setActiveResearchReport(null);
      return;
    }
    try {
      await api.deleteResearchReport(reportId);
      setResearchReports((prev) => prev.filter((r) => r.id !== reportId));
      if (activeResearchReport?.id === reportId) setActiveResearchReport(null);
      notify('Research report deleted');
    } catch (err) {
      notify(err.message || 'Failed to delete research report', 'error');
    }
  };

  const handleSaveReportToMemory = async (report) => {
    if (!report?.id) return;
    if (responseMode === 'mock') {
      notify('Switch to Backend Mode to save report insights to SQLite Memory', 'error');
      return;
    }
    try {
      const created = await api.saveResearchToMemory(report.id, {
        category: 'General Context',
        importance: 3,
      });
      setMemories((prev) => [created, ...prev]);
      notify('Saved research takeaway to AURA Memory');
    } catch (err) {
      notify(err.message || 'Could not save report takeaway to memory', 'error');
    }
  };

  const handleSelectResearchReport = (report) => {
    if (!report) return;
    setResearchError('');
    setActiveResearchReport(report);
    if (report.mode) setResearchPanelTab(report.mode);
    setSelectedAgent('research');
    setActiveView('research');
  };

  const handleStartDeepResearch = () => {
    setResearchError('');
    setSelectedAgent('research');
    setResearchPanelTab('deep');
    setActiveView('research');
  };

  const focusComposerInput = useCallback(() => {
    setComposerHighlight(true);
    if (composerPulseTimerRef.current) {
      clearTimeout(composerPulseTimerRef.current);
    }
    composerPulseTimerRef.current = setTimeout(() => {
      setComposerHighlight(false);
    }, 1100);
    composerInputRef.current?.focus();
    composerInputRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, []);

  const openTasksCount = useMemo(
    () => productivityItems.filter((i) => i.status !== 'done').length,
    [productivityItems]
  );

  const showFullScreenVoice = voice.voiceModeActive && !popoutTarget;
  const showHeroViewport =
    activeView === 'home' || (activeView === 'chat' && !isLoadingHistory && messages.length === 0);
  const showComposerDock =
    activeView === 'home' || activeView === 'chat' || activeView === 'research';

  const renderVoiceExperience = (isPopout) => (
    <Suspense fallback={null}>
      <VoiceExperience
        voice={voice}
        voicePrefs={voicePrefs}
        onUpdateVoicePrefs={updateVoicePrefs}
        voiceCapabilities={voiceCapabilities}
        agents={agents}
        agentMap={agentMap}
        selectedAgent={selectedAgent}
        routedAgentId={routedAgentId}
        onSelectAgent={setSelectedAgent}
        attachedDocsCount={attachedDocs.length}
        isStreaming={isStreaming}
        latestUserText={latestVoiceUserText}
        latestAssistantMessage={latestVoiceAssistantMessage}
        voiceMuted={voicePrefs.muted}
        onToggleAudioMute={handleToggleVoiceMute}
        onEndVoiceMode={handleEndVoiceMode}
        onOpenVoiceSettings={() => openSettingsModal('voice')}
        onOpenPopout={handleOpenPopout}
        onDockFromPopout={closePopoutWindow}
        isPopout={isPopout}
        reducedMotion={reducedMotion}
        selectedModel={selectedSpeedMode}
        routedModelMeta={routedModelMeta}
      />
    </Suspense>
  );

  let pageContent;
  if (authSession.loading && pathname !== '/auth/callback') {
    pageContent = (
      <div className={`auth-shell ${PUBLIC_AUTH_ROUTES.has(pathname) ? 'auth-shell--auth-bg' : ''}`}>
        <div className="auth-card" style={{ textAlign: 'center', padding: 36 }}>
          <div className="typing-indicator" style={{ justifyContent: 'center' }}>
            <div className="typing-dots">
              <span className="typing-dot" />
              <span className="typing-dot" />
              <span className="typing-dot" />
            </div>
            <span>Verifying AURA AI session...</span>
          </div>
        </div>
      </div>
    );
  } else if (ADMIN_ROUTES.has(pathname)) {
    pageContent = (
      <Suspense fallback={<div className="auth-shell">Loading Admin Console...</div>}>
        <AdminPortal
          route={pathname}
          navigate={navigate}
          currentUser={authSession.user}
          onRequestLogout={requestLogout}
          onNotify={notify}
        />
      </Suspense>
    );
  } else if (PUBLIC_AUTH_ROUTES.has(pathname) || (!authSession.authenticated && !guestSession.active)) {
    const effectiveAuthRoute = PUBLIC_AUTH_ROUTES.has(pathname) ? pathname : '/login';
    pageContent = (
      <AuthPages
        route={effectiveAuthRoute}
        search={locationSearch}
        navigate={navigate}
        providersStatus={providersStatus}
        reducedMotion={reducedMotion}
        onAuthSuccess={handleAuthSuccess}
        onEnterGuestMode={handleEnterGuestMode}
      />
    );
  } else {
    pageContent = (
      <>
        {!showFullScreenVoice && (
          <div className="aura-shell">
            <Sidebar
              isCollapsed={sidebarCollapsed}
              isMobileOpen={mobileDrawerOpen}
              onCloseMobile={() => setMobileDrawerOpen(false)}
              onToggleCollapse={() => setSidebarCollapsed((v) => !v)}
              sidebarWidth={sidebarWidth}
              onChangeSidebarWidth={setSidebarWidth}
              currentUser={authSession.user}
              isGuest={isGuest}
              onOpenSettings={(tab = 'account') => {
                if (isGuest) {
                  openGuestFeaturePrompt('settings');
                  return;
                }
                openSettingsModal(tab);
              }}
              activeView={activeView}
              onChangeView={(nextView) => {
                if (isGuest && nextView !== 'home' && nextView !== 'chat') {
                  openGuestFeaturePrompt(nextView === 'library' ? 'documents' : nextView);
                  return;
                }
                setActiveView(nextView);
                if (pathname !== '/dashboard') {
                  navigate('/dashboard');
                }
              }}
              conversations={filteredConversations}
              activeId={activeConvId}
              search={search}
              onSearchChange={setSearch}
              onSelect={(id) => {
                if (isGuest) {
                  openGuestFeaturePrompt('history');
                  return;
                }
                handleSelectConversation(id);
              }}
              onNewChat={handleNewChat}
              onTogglePin={(conv) => {
                if (isGuest) {
                  openGuestFeaturePrompt('history');
                  return;
                }
                handleTogglePin(conv);
              }}
              onRename={(id, title) => {
                if (isGuest) {
                  openGuestFeaturePrompt('history');
                  return;
                }
                handleRenameConversation(id, title);
              }}
              onDelete={(conv) => {
                if (isGuest) {
                  openGuestFeaturePrompt('history');
                  return;
                }
                requestDeleteConversation(conv);
              }}
              agents={agents}
              selectedAgent={selectedAgent}
              onSelectAgent={(agentId) => {
                setSelectedAgent(agentId);
                const meta = agentMap[agentId];
                if (meta) notify(`${meta.name} activated`);
              }}
              documents={documents}
              memories={memories}
              memoryEnabled={preferences.memory_enabled ?? true}
              openTasksCount={openTasksCount}
              researchReports={researchReports}
              onSelectResearchReport={(rep) => {
                if (isGuest) {
                  openGuestFeaturePrompt('research');
                  return;
                }
                handleSelectResearchReport(rep);
              }}
              onStartDeepResearch={() => {
                if (isGuest) {
                  openGuestFeaturePrompt('research');
                  return;
                }
                handleStartDeepResearch();
              }}
              onOpenVoiceMode={() => {
                if (isGuest) {
                  openGuestFeaturePrompt('voice');
                  return;
                }
                handleOpenVoiceMode();
              }}
              selectedModel={selectedSpeedMode}
              routedModelMeta={routedModelMeta}
              responseMode={responseMode}
              backendStatus={backendStatus}
              isLoadingList={isLoadingList}
            />

            <main className="aura-main aura-main--spatial">
              <TopBar
                sidebarCollapsed={sidebarCollapsed}
                mobileDrawerOpen={mobileDrawerOpen}
                onToggleSidebar={() => {
                  if (typeof window !== 'undefined' && window.innerWidth <= MOBILE_BREAKPOINT_PX) {
                    setMobileDrawerOpen((v) => !v);
                  } else {
                    setSidebarCollapsed((v) => !v);
                  }
                }}
                showAgentIndicator={workspacePrefs.showAgentIndicator}
                activeAgentMeta={agentMap[selectedAgent]}
                routedAgentMeta={routedAgentId ? agentMap[routedAgentId] : null}
                selectedAgent={selectedAgent}
                isStreaming={isStreaming}
                isLoadingHistory={isLoadingHistory}
                onOpenSettings={(tab = 'account') => {
                  if (isGuest) {
                    openGuestFeaturePrompt('settings');
                    return;
                  }
                  openSettingsModal(tab);
                }}
                currentUser={authSession.user}
                isGuest={isGuest}
                onNavigate={navigate}
                onRequestLogout={requestLogout}
              />

              {voice.voiceModeActive && popoutTarget && (
                <div className="voice-popout-banner" role="status">
                  <span>AURA Voice Mode is running in a separate window.</span>
                  <div className="voice-popout-banner-actions">
                    <button
                      type="button"
                      className="glass-pill"
                      style={{ padding: '4px 10px', fontSize: '0.75rem' }}
                      onClick={() => popoutTarget.win?.focus?.()}
                    >
                      Focus Window
                    </button>
                    <button
                      type="button"
                      className="glass-pill"
                      style={{ padding: '4px 10px', fontSize: '0.75rem' }}
                      onClick={closePopoutWindow}
                    >
                      Dock Here
                    </button>
                    <button
                      type="button"
                      className="btn-danger-glass"
                      style={{ padding: '4px 10px', fontSize: '0.75rem' }}
                      onClick={handleEndVoiceMode}
                    >
                      End Voice Mode
                    </button>
                  </div>
                </div>
              )}

              {errorBanner && (
                <div className="error-banner" role="alert">
                  <span>{errorBanner}</span>
                  <button
                    type="button"
                    className="icon-btn icon-btn--xs"
                    onClick={() => setErrorBanner('')}
                  >
                    <X size={13} />
                  </button>
                </div>
              )}

              <div className="aura-stage aura-stage--centered">
                <section
                  className={`aura-chat-viewport glass-panel ${
                    showHeroViewport ? 'aura-chat-viewport--hero' : ''
                  }`}
                >
                  {activeView === 'memory' ? (
                    <Suspense fallback={<div className="welcome-wrap">Loading memory...</div>}>
                      <MemoryDashboard
                        memories={memories}
                        memoryEnabled={preferences.memory_enabled ?? true}
                        onToggleMemoryEnabled={(val) =>
                          handleSavePreferences({ ...preferences, memory_enabled: val })
                        }
                        onCreateMemory={handleCreateMemory}
                        onUpdateMemory={handleUpdateMemory}
                        onDeleteMemory={requestDeleteMemory}
                        onClearMemories={requestClearMemories}
                        isLoading={isLoadingMemories}
                      />
                    </Suspense>
                  ) : activeView === 'library' ? (
                    <Suspense fallback={<div className="welcome-wrap">Loading documents...</div>}>
                      <DocumentLibrary
                        documents={documents}
                        attachedIds={attachedDocs.map((d) => d.id)}
                        onUpload={handleUploadFile}
                        onToggleAttach={handleToggleAttachDoc}
                        onInspectDocument={handleInspectDocument}
                        inspectedDoc={inspectedDoc}
                        onCloseInspect={() => setInspectedDoc(null)}
                        onDeleteDocument={requestDeleteDocument}
                        isUploading={isUploading}
                        uploadingFilename={uploadingFilename}
                        isLoadingInspect={isLoadingInspect}
                      />
                    </Suspense>
                  ) : activeView === 'tasks' ? (
                    <Suspense fallback={<div className="welcome-wrap">Loading tasks...</div>}>
                      <ProductivityWorkspace
                        items={productivityItems}
                        onCreate={handleCreateTask}
                        onToggleDone={handleToggleTaskDone}
                        onDelete={handleDeleteTask}
                      />
                    </Suspense>
                  ) : activeView === 'research' ? (
                    <Suspense fallback={<div className="welcome-wrap">Loading research...</div>}>
                      <ResearchHub
                        researchAgent={agentMap.research}
                        researchStatus={researchStatus}
                        researchReports={researchReports}
                        activeReport={activeResearchReport}
                        activeTab={researchPanelTab}
                        onChangeTab={(nextTab) => {
                          setResearchError('');
                          setResearchPanelTab(nextTab);
                        }}
                        isRunning={isResearchRunning}
                        statusText={researchStatusText}
                        errorMessage={researchError}
                        conversations={conversations}
                        onRunResearch={handleRunResearchPanel}
                        onStopResearch={handleStopResearch}
                        onSummarizeUrl={handleSummarizeUrl}
                        onSelectReport={handleSelectResearchReport}
                        onToggleSaveReport={handleToggleSaveReport}
                        onDeleteReport={handleDeleteResearchReport}
                        onSaveReportToMemory={handleSaveReportToMemory}
                        onContinueInChat={(promptText) => sendMessage(promptText, 'research')}
                        onSelectConversation={(convId) => {
                          setActiveView('chat');
                          handleSelectConversation(convId);
                        }}
                      />
                    </Suspense>
                  ) : activeView === 'home' ? (
                    <SpatialDashboard
                      showSubtext={workspacePrefs.showDashboardSubtext}
                      showVoiceCta={workspacePrefs.showVoiceCta}
                      onPromptCtaClick={focusComposerInput}
                      onQuickPrompt={(promptText) => {
                        setInput(promptText);
                        focusComposerInput();
                      }}
                      onStartVoiceMode={() => {
                        if (isGuest) {
                          openGuestFeaturePrompt('voice');
                          return;
                        }
                        handleOpenVoiceMode();
                      }}
                    />
                  ) : isLoadingHistory ? (
                    <div className="welcome-wrap">
                      <div className="typing-indicator">
                        <div className="typing-dots">
                          <span className="typing-dot" />
                          <span className="typing-dot" />
                          <span className="typing-dot" />
                        </div>
                        <span>Loading conversation history...</span>
                      </div>
                    </div>
                  ) : messages.length === 0 ? (
                    <SpatialDashboard
                      showSubtext={workspacePrefs.showDashboardSubtext}
                      showVoiceCta={workspacePrefs.showVoiceCta}
                      onPromptCtaClick={focusComposerInput}
                      onQuickPrompt={(promptText) => {
                        setInput(promptText);
                        focusComposerInput();
                      }}
                      onStartVoiceMode={() => {
                        if (isGuest) {
                          openGuestFeaturePrompt('voice');
                          return;
                        }
                        handleOpenVoiceMode();
                      }}
                    />
                  ) : (
                    <MessageList
                      messages={messages}
                      agentMap={agentMap}
                      isStreaming={isStreaming}
                      speakingMessageId={voice.speakingMessageId}
                      synthesisSupported={voice.synthesisSupported}
                      voiceEnabled={voicePrefs.voiceEnabled}
                      onSpeakMessage={(msg) => voice.speakText(msg.content, { messageId: msg.id })}
                      onStopSpeaking={voice.stopSpeaking}
                      onStopGenerating={() => abortRef.current?.abort()}
                      onRegenerateImage={(imgPrompt) => {
                        if (isGuest) {
                          openGuestFeaturePrompt('image_generation');
                          return;
                        }
                        const clean = String(imgPrompt || '').trim();
                        if (clean) sendMessage(`Generate an image of ${clean}`);
                      }}
                    />
                  )}

                  {isGuest && showComposerDock && (
                    <GuestUsageBar
                      guestSession={guestSession}
                      onSignIn={() => navigate('/login')}
                      onCreateAccount={() => navigate('/register')}
                    />
                  )}

                  {showComposerDock && (
                    <ComposerDock
                      input={input}
                      onInputChange={setInput}
                      onSend={() => sendMessage()}
                      onStop={() => abortRef.current?.abort()}
                      isStreaming={isStreaming}
                      attachedDocs={attachedDocs}
                      onAttachFile={(file) => {
                        if (isGuest) {
                          openGuestFeaturePrompt('documents');
                          return;
                        }
                        handleUploadFile(file).catch(() => {});
                      }}
                      onReplaceAttachedDoc={handleReplaceAttachedDoc}
                      onRemoveAttachedDoc={(id) =>
                        setAttachedDocs((prev) => prev.filter((d) => d.id !== id))
                      }
                      isUploading={isUploading}
                      uploadingFilename={uploadingFilename}
                      onOpenVoiceMode={() => {
                        if (isGuest) {
                          openGuestFeaturePrompt('voice');
                          return;
                        }
                        handleOpenVoiceMode();
                      }}
                      recognitionSupported={voice.recognitionSupported}
                      composerInputRef={composerInputRef}
                      highlightPulse={composerHighlight}
                      chatInputHeight={workspacePrefs.chatInputHeight}
                      speedModes={speedModes}
                      selectedSpeedMode={selectedSpeedMode}
                      routedModelMeta={routedModelMeta}
                      onSelectSpeedMode={(nextMode) => {
                        const cleanMode = VALID_SPEED_MODES.has(nextMode) ? nextMode : 'aura-auto';
                        setSelectedSpeedMode(cleanMode);
                        setRoutedModelMeta((prev) =>
                          prev && prev.speed_mode && prev.speed_mode !== cleanMode ? null : prev
                        );
                      }}
                    />
                  )}
                </section>
              </div>
            </main>
          </div>
        )}

        {showFullScreenVoice && renderVoiceExperience(false)}

        {voice.voiceModeActive &&
          popoutTarget?.container &&
          createPortal(renderVoiceExperience(true), popoutTarget.container)}

        {settingsOpen && (
          <SettingsModalBoundary onClose={() => setSettingsOpen(false)}>
            <Suspense
              fallback={
                <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Loading Settings">
                  <div className="confirm-modal glass-panel-elevated">
                    <div className="typing-indicator" style={{ justifyContent: 'center', padding: 14 }}>
                      <div className="typing-dots">
                        <span className="typing-dot" />
                        <span className="typing-dot" />
                        <span className="typing-dot" />
                      </div>
                      <span>Loading Settings...</span>
                    </div>
                  </div>
                </div>
              }
            >
              <SettingsModal
                isOpen={settingsOpen}
                onClose={() => setSettingsOpen(false)}
                initialTab={settingsTab}
                currentUser={authSession.user}
                onUserUpdated={(updatedUser) =>
                  setAuthSession((prev) => ({ ...prev, user: updatedUser }))
                }
                onRequestLogout={requestLogout}
                onNotify={notify}
                reducedMotion={reducedMotion}
                onToggleReducedMotion={() => setReducedMotion((v) => !v)}
                selectedSpeedMode={selectedSpeedMode}
                primaryModelInfo={primaryModelInfo}
                preferences={preferences}
                onSavePreferences={handleSavePreferences}
                isSavingPrefs={isSavingPrefs}
                voicePrefs={voicePrefs}
                onUpdateVoicePrefs={updateVoicePrefs}
                voiceCapabilities={voiceCapabilities}
                availableVoices={voice.availableVoices}
                synthesisSupported={voice.synthesisSupported}
                voiceModeActive={voice.voiceModeActive}
                onToggleVoiceMode={() =>
                  voice.voiceModeActive ? handleEndVoiceMode() : handleOpenVoiceMode()
                }
                onPreviewVoice={voice.previewVoice}
                isPreviewPlaying={voice.isPreviewPlaying}
              />
            </Suspense>
          </SettingsModalBoundary>
        )}
      </>
    );
  }

  return (
    <>
      <AmbientBackdrop hidden={showFullScreenVoice} />
      <ToastContainer
        toasts={toasts}
        onDismiss={(id) => setToasts((prev) => prev.filter((t) => t.id !== id))}
      />
      {pageContent}
      <ConfirmDialog
        isOpen={Boolean(confirmState)}
        title={confirmState?.title || ''}
        message={confirmState?.message || ''}
        confirmLabel={confirmState?.confirmLabel || 'Confirm'}
        onConfirm={confirmState?.onConfirm || (() => setConfirmState(null))}
        onCancel={() => setConfirmState(null)}
      />
      <GuestLimitModal
        modalState={guestModal}
        onSignIn={() => {
          setGuestModal({ open: false, mode: 'limit', feature: null, message: '' });
          navigate('/login');
        }}
        onCreateAccount={() => {
          setGuestModal({ open: false, mode: 'limit', feature: null, message: '' });
          navigate('/register');
        }}
        onClose={() =>
          setGuestModal((prev) => ({ ...prev, open: false }))
        }
      />
    </>
  );
}
