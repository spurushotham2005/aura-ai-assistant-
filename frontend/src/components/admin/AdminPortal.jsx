import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  BarChart3,
  Bot,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Database,
  Eye,
  FileText,
  Lock,
  LogOut,
  Menu,
  RefreshCw,
  Search,
  Server,
  Settings,
  Shield,
  ShieldAlert,
  Trash2,
  UserCheck,
  Users,
  UserX,
  X,
} from 'lucide-react';
import { api } from '../../services/api';
import { WorkspaceSwitcher } from '../auth/WorkspaceSwitcher';
import { AuraEmblem, AuraLogoMark } from '../common/AuraLogo';

const ADMIN_NAV = [
  { route: '/admin/dashboard', label: 'Overview', icon: BarChart3 },
  { route: '/admin/users', label: 'Users', icon: Users },
  { route: '/admin/analytics', label: 'AI & Analytics', icon: Activity },
  { route: '/admin/agents', label: 'AI Agents', icon: Bot },
  { route: '/admin/system', label: 'System Monitor', icon: Server },
  { route: '/admin/audit-logs', label: 'Audit Logs', icon: FileText },
  { route: '/admin/settings', label: 'Settings', icon: Settings },
];

function formatBytes(bytes) {
  const num = Number(bytes || 0);
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(2)} MB`;
}

function ActivityBarChart({ title, series }) {
  if (!Array.isArray(series) || series.length === 0) return null;
  const maxVal = Math.max(
    1,
    ...series.map((d) => Math.max(Number(d.requests || 0), Number(d.registrations || 0)))
  );

  return (
    <div className="adm-panel">
      <div className="adm-panel-head">
        <h3>{title}</h3>
        <div className="adm-legend">
          <span className="adm-legend-item">
            <span className="adm-dot adm-dot--cyan" /> AI Usage
          </span>
          <span className="adm-legend-item">
            <span className="adm-dot adm-dot--violet" /> New Signups
          </span>
        </div>
      </div>
      <div className="adm-chart-bars" role="img" aria-label={title}>
        {series.map((pt, idx) => {
          const reqH = Math.max(4, Math.round((Number(pt.requests || 0) / maxVal) * 116));
          const regH = Math.max(3, Math.round((Number(pt.registrations || 0) / maxVal) * 116));
          const showLbl = series.length <= 8 || idx % 2 === 0 || idx === series.length - 1;
          return (
            <div
              key={pt.label}
              className="adm-bar-col"
              title={`${pt.label}: ${pt.requests} AI requests, ${pt.registrations} registrations`}
            >
              <div className="adm-bar-pair">
                <span className="adm-bar adm-bar--cyan" style={{ height: `${reqH}px` }} />
                <span className="adm-bar adm-bar--violet" style={{ height: `${regH}px` }} />
              </div>
              <span className="adm-bar-lbl">{showLbl ? pt.label : '\u00A0'}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function AdminPortal({
  route,
  navigate,
  currentUser,
  onRequestLogout,
  onNotify,
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [loading, setLoading] = useState(false);

  const [overview, setOverview] = useState(null);
  const [users, setUsers] = useState([]);
  const [userFilters, setUserFilters] = useState({ search: '', role: '', status: '', verified: '' });
  const [selectedUserDetail, setSelectedUserDetail] = useState(null);
  const [actionModal, setActionModal] = useState(null); // { type: 'delete'|'suspend', user }
  const [actionReason, setActionReason] = useState('');

  const [analytics, setAnalytics] = useState(null);
  const [agentsData, setAgentsData] = useState([]);
  const [systemData, setSystemData] = useState(null);
  const [auditLogs, setAuditLogs] = useState([]);
  const [auditSearch, setAuditSearch] = useState('');
  const [adminSettings, setAdminSettings] = useState(null);
  const [guestStats, setGuestStats] = useState(null);
  const [guestEnabledDraft, setGuestEnabledDraft] = useState(true);
  const [guestLimitDraft, setGuestLimitDraft] = useState(5);
  const [guestSaving, setGuestSaving] = useState(false);
  const [quotaOverview, setQuotaOverview] = useState(null);
  const [quotaDraft, setQuotaDraft] = useState({
    enabled: true,
    user_daily_tokens: 50000,
    user_monthly_tokens: 500000,
    admin_exempt: true,
    image_token_cost: 4000,
    research_token_reserve: 2500,
  });
  const [quotaSaving, setQuotaSaving] = useState(false);

  // Audited support conversation inspection
  const [supportConvId, setSupportConvId] = useState('');
  const [supportReason, setSupportReason] = useState('');
  const [supportResult, setSupportResult] = useState(null);

  const isAuthorizedAdmin =
    Boolean(currentUser) &&
    (currentUser.role === 'ADMIN' || currentUser.role === 'SUPER_ADMIN');

  const loadSectionData = useCallback(async () => {
    if (!isAuthorizedAdmin) return;
    setLoading(true);
    try {
      if (route === '/admin/dashboard') {
        const res = await api.admin.getOverview();
        setOverview(res.overview);
      } else if (route === '/admin/users') {
        const res = await api.admin.listUsers(userFilters);
        setUsers(res);
      } else if (route === '/admin/analytics') {
        const res = await api.admin.getAnalytics();
        setAnalytics(res);
      } else if (route === '/admin/agents') {
        const res = await api.admin.getAgents();
        setAgentsData(res);
      } else if (route === '/admin/system') {
        const res = await api.admin.getSystem();
        setSystemData(res);
      } else if (route === '/admin/audit-logs') {
        const res = await api.admin.listAuditLogs(auditSearch);
        setAuditLogs(res);
      } else if (route === '/admin/settings') {
        const [res, gStats, qStats] = await Promise.all([
          api.admin.getSettings(),
          api.admin.getGuestOverview(),
          api.admin.getQuotas(),
        ]);
        setAdminSettings(res);
        setGuestStats(gStats);
        setGuestEnabledDraft(Boolean(gStats?.enabled));
        setGuestLimitDraft(Number(gStats?.request_limit || 5));
        setQuotaOverview(qStats);
        if (qStats?.settings) {
          setQuotaDraft({
            enabled: Boolean(qStats.settings.enabled),
            user_daily_tokens: Number(qStats.settings.user_daily_tokens || 50000),
            user_monthly_tokens: Number(qStats.settings.user_monthly_tokens || 500000),
            admin_exempt: Boolean(qStats.settings.admin_exempt),
            image_token_cost: Number(qStats.settings.image_token_cost || 4000),
            research_token_reserve: Number(qStats.settings.research_token_reserve || 2500),
          });
        }
      }
    } catch (err) {
      onNotify?.(err.message || 'Failed to load admin telemetry', 'error');
    } finally {
      setLoading(false);
    }
  }, [auditSearch, isAuthorizedAdmin, onNotify, route, userFilters]);

  useEffect(() => {
    loadSectionData();
  }, [loadSectionData]);

  useEffect(() => {
    if (!currentUser) {
      navigate('/login', { replace: true });
    }
  }, [currentUser, navigate]);

  // Strict frontend RBAC guard (paired with backend 403)
  if (!currentUser) {
    return null;
  }

  if (currentUser.role !== 'ADMIN' && currentUser.role !== 'SUPER_ADMIN') {
    return (
      <div className="auth-shell">
        <div className="auth-card auth-card-enter">
          <div className="auth-brand-head">
            <AuraLogoMark size={38} animated showSubtitle={false} />
            <span className="admin-access-pill admin-access-pill--danger">
              <ShieldAlert size={13} />
              <span>HTTP 403 FORBIDDEN</span>
            </span>
          </div>
          <h1 className="auth-title">Access Denied</h1>
          <p className="auth-subtitle">
            Account <strong>{currentUser.email || currentUser.phone_number}</strong> does not hold
            administrator privileges. This unauthorized attempt has been logged.
          </p>
          <button
            type="button"
            className="auth-btn auth-btn--primary"
            onClick={() => navigate('/dashboard')}
          >
            <ArrowLeft size={15} />
            <span>Return to AURA Workspace</span>
          </button>
        </div>
      </div>
    );
  }

  const handleSaveQuotaSettings = async (e) => {
    e.preventDefault();
    setQuotaSaving(true);
    try {
      const updated = await api.admin.updateQuotaSettings({
        enabled: quotaDraft.enabled,
        user_daily_tokens: Math.max(100, Number(quotaDraft.user_daily_tokens) || 50000),
        user_monthly_tokens: Math.max(100, Number(quotaDraft.user_monthly_tokens) || 500000),
        admin_exempt: quotaDraft.admin_exempt,
        image_token_cost: Math.max(100, Number(quotaDraft.image_token_cost) || 4000),
        research_token_reserve: Math.max(100, Number(quotaDraft.research_token_reserve) || 2500),
      });
      setQuotaOverview(updated);
      onNotify?.('Token quota settings updated cleanly');
    } catch (err) {
      onNotify?.(err.message || 'Could not update token quota settings', 'error');
    } finally {
      setQuotaSaving(false);
    }
  };

  const handleSaveGuestSettings = async (e) => {
    e.preventDefault();
    const numericLimit = Math.max(1, Math.min(100, Number(guestLimitDraft) || 5));
    setGuestSaving(true);
    try {
      const updated = await api.admin.updateGuestSettings({
        enabled: guestEnabledDraft,
        request_limit: numericLimit,
      });
      setGuestStats(updated);
      setGuestEnabledDraft(Boolean(updated.enabled));
      setGuestLimitDraft(Number(updated.request_limit || 5));
      onNotify?.(
        `Guest Mode ${updated.enabled ? 'enabled' : 'disabled'} (limit: ${updated.request_limit} requests)`
      );
    } catch (err) {
      onNotify?.(err.message || 'Could not update guest mode settings', 'error');
    } finally {
      setGuestSaving(false);
    }
  };

  const handleOpenUserDetail = async (userId) => {
    try {
      const detail = await api.admin.getUserDetail(userId);
      setSelectedUserDetail(detail);
    } catch (err) {
      onNotify?.(err.message || 'Could not load user profile', 'error');
    }
  };

  const handleToggleUserStatus = async (user) => {
    const nextStatus = user.status === 'active' ? 'suspended' : 'active';
    try {
      await api.admin.updateUserStatus(user.id, {
        status: nextStatus,
        reason: `Admin status update by ${currentUser.email}`,
      });
      onNotify?.(`Account ${nextStatus === 'suspended' ? 'suspended' : 'reactivated'}`);
      loadSectionData();
      if (selectedUserDetail?.user?.id === user.id) {
        handleOpenUserDetail(user.id);
      }
    } catch (err) {
      onNotify?.(err.message || 'Status update failed', 'error');
    }
  };

  const handleRoleChange = async (userId, nextRole) => {
    try {
      await api.admin.updateUserRole(userId, {
        role: nextRole,
        reason: `Role assigned by SUPER_ADMIN ${currentUser.email}`,
      });
      onNotify?.(`Role updated to ${nextRole}`);
      loadSectionData();
      if (selectedUserDetail?.user?.id === userId) {
        handleOpenUserDetail(userId);
      }
    } catch (err) {
      onNotify?.(err.message || 'Role update failed', 'error');
    }
  };

  const handleConfirmDeleteUser = async (e) => {
    e.preventDefault();
    if (!actionModal?.user) return;
    try {
      await api.admin.deleteUser(actionModal.user.id, actionReason);
      onNotify?.('User account permanently deleted');
      setActionModal(null);
      setActionReason('');
      setSelectedUserDetail(null);
      loadSectionData();
    } catch (err) {
      onNotify?.(err.message || 'Account deletion failed', 'error');
    }
  };

  const handleSupportInspect = async (e) => {
    e.preventDefault();
    try {
      const res = await api.admin.inspectConversation(supportConvId.trim(), supportReason.trim());
      setSupportResult(res);
      onNotify?.('Audited support inspection recorded in Admin Audit Logs');
    } catch (err) {
      onNotify?.(err.message || 'Support inspection rejected', 'error');
    }
  };

  const activeNavLabel = ADMIN_NAV.find((n) => n.route === route)?.label || 'Overview';

  return (
    <div className="adm-shell" data-portal="admin">
      {mobileNavOpen && (
        <div
          className="adm-mobile-scrim"
          onClick={() => setMobileNavOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Executive Collapsible Admin Sidebar */}
      <aside
        className={`adm-sidebar ${collapsed ? 'adm-sidebar--collapsed' : ''} ${
          mobileNavOpen ? 'adm-sidebar--mobile-open' : ''
        }`}
      >
        <div className="adm-sidebar-top">
          <div className="adm-brand">
            <AuraEmblem size={30} animated={false} />
            {!collapsed && (
              <div className="adm-brand-copy">
                <strong>AURA ADMIN</strong>
                <span>SUPER_ADMIN Console</span>
              </div>
            )}
          </div>
          <button
            type="button"
            className="adm-icon-btn adm-hide-mobile"
            onClick={() => setCollapsed((v) => !v)}
            aria-label={collapsed ? 'Expand admin sidebar' : 'Collapse admin sidebar'}
          >
            {collapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
          </button>
          <button
            type="button"
            className="adm-icon-btn adm-mobile-only"
            onClick={() => setMobileNavOpen(false)}
            aria-label="Close menu"
          >
            <X size={16} />
          </button>
        </div>

        <nav className="adm-nav" aria-label="Admin Navigation">
          {ADMIN_NAV.map((item) => {
            const Icon = item.icon;
            const active = route === item.route;
            return (
              <button
                key={item.route}
                type="button"
                className={`adm-nav-item ${active ? 'adm-nav-item--active' : ''}`}
                onClick={() => {
                  navigate(item.route);
                  setMobileNavOpen(false);
                }}
                title={item.label}
              >
                <Icon size={16} />
                {!collapsed && <span>{item.label}</span>}
              </button>
            );
          })}
        </nav>

        <div className="adm-sidebar-footer">
          <button
            type="button"
            className="adm-nav-item"
            onClick={() => navigate('/dashboard')}
            title="Switch to Personal AURA Workspace"
          >
            <ArrowLeft size={16} />
            {!collapsed && <span>User Workspace</span>}
          </button>
          <button
            type="button"
            className="adm-nav-item adm-nav-item--danger"
            onClick={() => onRequestLogout?.()}
            title="Sign Out"
          >
            <LogOut size={16} />
            {!collapsed && <span>Sign Out</span>}
          </button>
        </div>
      </aside>

      {/* Main Executive Viewport */}
      <div className="adm-main">
        <header className="adm-topbar">
          <div className="adm-topbar-left">
            <button
              type="button"
              className="adm-icon-btn adm-mobile-only"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open admin menu"
            >
              <Menu size={17} />
            </button>
            <div>
              <h1 className="adm-page-title">{activeNavLabel}</h1>
              <p className="adm-page-sub">
                AURA AI Governance · Founder: S Purushotham ({currentUser.role})
              </p>
            </div>
          </div>

          <div className="adm-topbar-right">
            <WorkspaceSwitcher
              activePortal="admin"
              role={currentUser.role}
              onNavigate={navigate}
              compact
            />
            <span className="adm-founder-chip">
              <Shield size={13} />
              <span>{currentUser.email || currentUser.full_name}</span>
            </span>
            <button
              type="button"
              className="adm-refresh-btn"
              onClick={loadSectionData}
              disabled={loading}
              aria-label="Refresh telemetry"
            >
              <RefreshCw size={14} className={loading ? 'spin-slow' : ''} />
              <span>Refresh</span>
            </button>
          </div>
        </header>

        <div className="adm-content">
          {/* 1. OVERVIEW */}
          {route === '/admin/dashboard' && overview && (
            <>
              <div className="adm-kpi-grid">
                {[
                  ['Total Users', overview.total_users, `${overview.new_registrations_7d} new (7d)`, 'cyan'],
                  ['Active Users', overview.active_users, `${overview.active_users_24h} active in 24h`, 'emerald'],
                  ['Verified Accounts', overview.verified_accounts, `${overview.new_registrations_30d} new (30d)`, 'violet'],
                  ['Suspended Accounts', overview.suspended_users ?? overview.suspended_accounts ?? 0, 'Enforced server-side', 'rose'],
                  ['Daily AI Usage', overview.daily_requests, `${overview.monthly_requests} monthly requests`, 'amber'],
                  ['Document Storage', formatBytes(overview.total_doc_bytes), `${overview.total_documents} docs · ${overview.total_voice_requests} voice ops`, 'sky'],
                ].map(([label, val, sub, tone]) => (
                  <div key={label} className={`adm-kpi-card adm-kpi-card--${tone}`}>
                    <span className="adm-kpi-label">{label}</span>
                    <strong className="adm-kpi-val">{val}</strong>
                    <span className="adm-kpi-sub">{sub}</span>
                  </div>
                ))}
              </div>

              <div className="adm-charts-grid">
                <ActivityBarChart title="Daily Activity (Last 14 Days)" series={overview.daily_series} />
                <ActivityBarChart title="Monthly Growth & Usage (6 Months)" series={overview.monthly_series} />
              </div>

              <div className="adm-panel">
                <h3>Platform Summary (Privacy-Safe Aggregates)</h3>
                <div className="adm-mini-grid">
                  <div>
                    <span>Conversations</span>
                    <strong>{overview.total_conversations}</strong>
                  </div>
                  <div>
                    <span>Messages Processed</span>
                    <strong>{overview.total_messages}</strong>
                  </div>
                  <div>
                    <span>Research Reports</span>
                    <strong>{overview.total_research_reports}</strong>
                  </div>
                  <div>
                    <span>Voice STT / TTS Calls</span>
                    <strong>{overview.total_voice_requests}</strong>
                  </div>
                </div>
              </div>
            </>
          )}

          {/* 2. USER MANAGEMENT */}
          {route === '/admin/users' && (
            <div className="adm-stack">
              <div className="adm-toolbar">
                <div className="adm-search-box">
                  <Search size={14} />
                  <input
                    type="text"
                    placeholder="Search users by name, email, or phone..."
                    value={userFilters.search}
                    onChange={(e) => setUserFilters((p) => ({ ...p, search: e.target.value }))}
                  />
                </div>
                <select
                  className="adm-select"
                  value={userFilters.role}
                  onChange={(e) => setUserFilters((p) => ({ ...p, role: e.target.value }))}
                >
                  <option value="">All Roles</option>
                  <option value="USER">USER</option>
                  <option value="ADMIN">ADMIN</option>
                  <option value="SUPER_ADMIN">SUPER_ADMIN</option>
                </select>
                <select
                  className="adm-select"
                  value={userFilters.status}
                  onChange={(e) => setUserFilters((p) => ({ ...p, status: e.target.value }))}
                >
                  <option value="">All Status</option>
                  <option value="active">Active</option>
                  <option value="suspended">Suspended</option>
                </select>
                <select
                  className="adm-select"
                  value={userFilters.verified}
                  onChange={(e) => setUserFilters((p) => ({ ...p, verified: e.target.value }))}
                >
                  <option value="">Verification: All</option>
                  <option value="true">Verified Only</option>
                  <option value="false">Unverified Only</option>
                </select>
              </div>

              <div className="adm-table-wrap">
                <table className="adm-table">
                  <thead>
                    <tr>
                      <th>User</th>
                      <th>Contact</th>
                      <th>Role</th>
                      <th>Verification</th>
                      <th>Status</th>
                      <th>Registered</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {users.map((u) => (
                      <tr key={u.id}>
                        <td>
                          <strong>{u.full_name}</strong>
                          <div className="adm-subtext">
                            {u.conversation_count} chats · {u.document_count} docs
                          </div>
                        </td>
                        <td>
                          <div>{u.email || '—'}</div>
                          <div className="adm-subtext">{u.phone_number || ''}</div>
                        </td>
                        <td>
                          <span className={`adm-pill adm-pill--role-${u.role.toLowerCase()}`}>
                            {u.role}
                          </span>
                        </td>
                        <td>
                          {u.email_verified || u.phone_verified ? (
                            <span className="adm-pill adm-pill--ok">Verified</span>
                          ) : (
                            <span className="adm-pill adm-pill--warn">Pending</span>
                          )}
                        </td>
                        <td>
                          <span
                            className={`adm-pill ${
                              u.status === 'active' ? 'adm-pill--ok' : 'adm-pill--danger'
                            }`}
                          >
                            {u.status}
                          </span>
                        </td>
                        <td className="adm-subtext">
                          {new Date(u.created_at).toLocaleDateString()}
                        </td>
                        <td>
                          <div className="adm-row-actions">
                            <button
                              type="button"
                              className="adm-mini-btn"
                              onClick={() => handleOpenUserDetail(u.id)}
                              title="Inspect metadata profile"
                            >
                              <Eye size={13} />
                            </button>
                            {!u.is_founder && (
                              <>
                                <button
                                  type="button"
                                  className="adm-mini-btn"
                                  onClick={() => handleToggleUserStatus(u)}
                                  title={u.status === 'active' ? 'Suspend account' : 'Reactivate account'}
                                >
                                  {u.status === 'active' ? (
                                    <UserX size={13} />
                                  ) : (
                                    <UserCheck size={13} />
                                  )}
                                </button>
                                {currentUser.role === 'SUPER_ADMIN' && (
                                  <button
                                    type="button"
                                    className="adm-mini-btn adm-mini-btn--danger"
                                    onClick={() => {
                                      setActionModal({ type: 'delete', user: u });
                                      setActionReason('');
                                    }}
                                    title="Delete account"
                                  >
                                    <Trash2 size={13} />
                                  </button>
                                )}
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {selectedUserDetail && (
                <div className="adm-panel">
                  <div className="adm-panel-head">
                    <h3>Account Metadata: {selectedUserDetail.user.full_name}</h3>
                    <button
                      type="button"
                      className="adm-icon-btn"
                      onClick={() => setSelectedUserDetail(null)}
                    >
                      <X size={15} />
                    </button>
                  </div>
                  <div className="adm-mini-grid">
                    <div>
                      <span>Email</span>
                      <strong>{selectedUserDetail.user.email || 'None'}</strong>
                    </div>
                    <div>
                      <span>Phone</span>
                      <strong>{selectedUserDetail.user.phone_number || 'None'}</strong>
                    </div>
                    <div>
                      <span>Role Assignment</span>
                      {currentUser.role === 'SUPER_ADMIN' && !selectedUserDetail.user.is_founder ? (
                        <select
                          className="adm-select"
                          value={selectedUserDetail.user.role}
                          onChange={(e) =>
                            handleRoleChange(selectedUserDetail.user.id, e.target.value)
                          }
                        >
                          <option value="USER">USER</option>
                          <option value="ADMIN">ADMIN</option>
                        </select>
                      ) : (
                        <strong>{selectedUserDetail.user.role}</strong>
                      )}
                    </div>
                    <div>
                      <span>Stored Records</span>
                      <strong>
                        {selectedUserDetail.workspace_counts.conversations} chats /{' '}
                        {selectedUserDetail.workspace_counts.documents} docs /{' '}
                        {selectedUserDetail.workspace_counts.memories} memories
                      </strong>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 3. AI & ANALYTICS */}
          {route === '/admin/analytics' && analytics && (
            <div className="adm-stack">
              <div className="adm-kpi-grid">
                {[
                  ['Groq Integration', analytics.integrations.groq.configured ? 'Ready' : 'Offline', analytics.integrations.groq.default_model, analytics.integrations.groq.configured ? 'emerald' : 'rose'],
                  ['Sarvam Integration', analytics.integrations.sarvam.configured ? 'Ready' : 'Offline', analytics.integrations.sarvam.default_model, analytics.integrations.sarvam.configured ? 'emerald' : 'rose'],
                  ['Jina Research', analytics.integrations.jina.configured ? 'Ready' : 'Offline', `${analytics.integrations.jina.rate_limit_rpm} req/min cap`, analytics.integrations.jina.configured ? 'emerald' : 'rose'],
                  ['Document Storage', formatBytes(analytics.usage.document_storage.doc_bytes), `${analytics.usage.document_storage.doc_count} docs · ${analytics.usage.document_storage.doc_chunks} chunks`, 'sky'],
                ].map(([label, val, sub, tone]) => (
                  <div key={label} className={`adm-kpi-card adm-kpi-card--${tone}`}>
                    <span className="adm-kpi-label">{label}</span>
                    <strong className="adm-kpi-val">{val}</strong>
                    <span className="adm-kpi-sub">{sub}</span>
                  </div>
                ))}
              </div>

              <div className="adm-panel">
                <h3>Provider Latency, Failures &amp; Token Telemetry</h3>
                <div className="adm-table-wrap">
                  <table className="adm-table">
                    <thead>
                      <tr>
                        <th>Provider</th>
                        <th>Model</th>
                        <th>Feature</th>
                        <th>Requests</th>
                        <th>Failures</th>
                        <th>Avg Latency</th>
                        <th>Tokens</th>
                      </tr>
                    </thead>
                    <tbody>
                      {analytics.usage.model_breakdown.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="adm-subtext">
                            No AI telemetry logged yet.
                          </td>
                        </tr>
                      ) : (
                        analytics.usage.model_breakdown.map((row, idx) => (
                          <tr key={`${row.provider}-${row.model}-${idx}`}>
                            <td>{row.provider}</td>
                            <td>
                              <code>{row.model || 'auto'}</code>
                            </td>
                            <td>{row.feature}</td>
                            <td>{row.requests}</td>
                            <td>{row.failures}</td>
                            <td>{Math.round(row.avg_latency_ms || 0)} ms</td>
                            <td>{row.total_tokens}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="adm-panel">
                <h3>Available Models Catalog ({analytics.available_models.length})</h3>
                <div className="adm-models-pills">
                  {analytics.available_models.map((m) => (
                    <span
                      key={m.id}
                      className={`adm-pill ${m.available !== false ? 'adm-pill--ok' : 'adm-pill--warn'}`}
                    >
                      {m.provider}: {m.label || m.id}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 4. AI AGENTS */}
          {route === '/admin/agents' && (
            <div className="adm-agents-grid">
              {agentsData.map((ag) => (
                <div key={ag.id} className="adm-panel">
                  <div className="adm-panel-head">
                    <h3>{ag.name}</h3>
                    <span className="adm-pill adm-pill--ok">{ag.total_runs} runs</span>
                  </div>
                  <p className="adm-subtext">{ag.tagline}</p>
                  <div className="adm-mini-grid" style={{ marginTop: 12 }}>
                    <div>
                      <span>Avg Latency</span>
                      <strong>{ag.avg_latency_ms} ms</strong>
                    </div>
                    <div>
                      <span>Total Tokens</span>
                      <strong>{ag.prompt_tokens + ag.completion_tokens}</strong>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* 5. SYSTEM MONITORING */}
          {route === '/admin/system' && systemData && (
            <div className="adm-stack">
              <div className="adm-kpi-grid">
                <div className="adm-kpi-card adm-kpi-card--emerald">
                  <span className="adm-kpi-label">Backend API</span>
                  <strong className="adm-kpi-val">{systemData.backend_status}</strong>
                  <span className="adm-kpi-sub">FastAPI Uvicorn operational</span>
                </div>
                <div className="adm-kpi-card adm-kpi-card--cyan">
                  <span className="adm-kpi-label">Frontend Origin</span>
                  <strong className="adm-kpi-val">Active</strong>
                  <span className="adm-kpi-sub">{systemData.frontend_origin}</span>
                </div>
                <div className="adm-kpi-card adm-kpi-card--violet">
                  <span className="adm-kpi-label">SQLite Database</span>
                  <strong className="adm-kpi-val">{systemData.database_health}</strong>
                  <span className="adm-kpi-sub">{formatBytes(systemData.database_size_bytes)}</span>
                </div>
              </div>

              <div className="adm-panel">
                <h3>Authentication Failures &amp; API Errors</h3>
                <div className="adm-table-wrap">
                  <table className="adm-table">
                    <thead>
                      <tr>
                        <th>Time</th>
                        <th>Type</th>
                        <th>Target / Model</th>
                        <th>Detail</th>
                      </tr>
                    </thead>
                    <tbody>
                      {systemData.monitoring.auth_failures.map((f, i) => (
                        <tr key={`af-${i}`}>
                          <td className="adm-subtext">{new Date(f.created_at).toLocaleString()}</td>
                          <td>
                            <span className="adm-pill adm-pill--danger">{f.auth_method}</span>
                          </td>
                          <td>{f.identifier}</td>
                          <td>{f.failure_reason}</td>
                        </tr>
                      ))}
                      {systemData.monitoring.api_errors.map((e, i) => (
                        <tr key={`ae-${i}`}>
                          <td className="adm-subtext">{new Date(e.created_at).toLocaleString()}</td>
                          <td>
                            <span className="adm-pill adm-pill--warn">{e.provider}</span>
                          </td>
                          <td>{e.model || e.feature}</td>
                          <td>{e.error_code}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="adm-panel">
                <h3>Recent System Events</h3>
                <div className="adm-events-list">
                  {systemData.monitoring.recent_events.map((ev, i) => (
                    <div key={i} className="adm-event-row">
                      <span
                        className={`adm-pill ${
                          ev.level === 'SECURITY' || ev.level === 'ERROR'
                            ? 'adm-pill--danger'
                            : 'adm-pill--ok'
                        }`}
                      >
                        {ev.level}
                      </span>
                      <span className="adm-event-msg">{ev.message}</span>
                      <span className="adm-subtext">{new Date(ev.created_at).toLocaleString()}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 6. AUDIT LOGS */}
          {route === '/admin/audit-logs' && (
            <div className="adm-stack">
              <div className="adm-toolbar">
                <div className="adm-search-box">
                  <Search size={14} />
                  <input
                    type="text"
                    placeholder="Filter audit actions, actors, targets..."
                    value={auditSearch}
                    onChange={(e) => setAuditSearch(e.target.value)}
                  />
                </div>
              </div>

              <div className="adm-panel">
                <div className="adm-table-wrap">
                  <table className="adm-table">
                    <thead>
                      <tr>
                        <th>Timestamp</th>
                        <th>Action</th>
                        <th>Actor</th>
                        <th>Target</th>
                        <th>Details</th>
                      </tr>
                    </thead>
                    <tbody>
                      {auditLogs.map((log) => (
                        <tr key={log.id}>
                          <td className="adm-subtext">{new Date(log.created_at).toLocaleString()}</td>
                          <td>
                            <span className="adm-pill adm-pill--role-super_admin">{log.action}</span>
                          </td>
                          <td>{log.actor_email}</td>
                          <td>
                            {log.target_type}: <code>{log.target_id}</code>
                          </td>
                          <td className="adm-subtext">{JSON.stringify(log.details)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {/* 7. SAFE SETTINGS & AUDITED SUPPORT ACCESS */}
          {route === '/admin/settings' && adminSettings && (
            <div className="adm-stack">
              <div className="adm-panel">
                <h3>Founder Governance &amp; Integration Matrix (Secrets Hidden)</h3>
                <div className="adm-mini-grid">
                  <div>
                    <span>Product</span>
                    <strong>{adminSettings.product_name}</strong>
                  </div>
                  <div>
                    <span>Founder</span>
                    <strong>{adminSettings.founder_name}</strong>
                  </div>
                  <div>
                    <span>Designated SUPER_ADMIN Email</span>
                    <strong>{adminSettings.founder_email}</strong>
                  </div>
                  <div>
                    <span>Session Policy</span>
                    <strong>
                      User {adminSettings.session_ttl_hours}h · Admin {adminSettings.admin_session_ttl_hours}h
                    </strong>
                  </div>
                </div>
                <div className="adm-models-pills" style={{ marginTop: 14 }}>
                  {Object.entries(adminSettings.providers_configured).map(([k, ok]) => (
                    <span key={k} className={`adm-pill ${ok ? 'adm-pill--ok' : 'adm-pill--warn'}`}>
                      {ok ? <CheckCircle2 size={12} /> : <AlertTriangle size={12} />} {k}:{' '}
                      {ok ? 'Configured' : 'Not Configured'}
                    </span>
                  ))}
                </div>
              </div>

              {quotaOverview && (
                <div className="adm-panel">
                  <div className="adm-panel-head">
                    <h3>Token Usage &amp; Quota Controls</h3>
                    <span className={`adm-pill ${quotaDraft.enabled ? 'adm-pill--ok' : 'adm-pill--warn'}`}>
                      {quotaDraft.enabled ? 'Enforced' : 'Disabled'}
                    </span>
                  </div>
                  <form onSubmit={handleSaveQuotaSettings} className="adm-guest-form">
                    <label className="adm-guest-toggle">
                      <input
                        type="checkbox"
                        checked={quotaDraft.enabled}
                        onChange={(e) => setQuotaDraft((p) => ({ ...p, enabled: e.target.checked }))}
                      />
                      <span>Enforce daily &amp; monthly token quotas for USER accounts</span>
                    </label>
                    <label className="adm-guest-toggle">
                      <input
                        type="checkbox"
                        checked={quotaDraft.admin_exempt}
                        onChange={(e) => setQuotaDraft((p) => ({ ...p, admin_exempt: e.target.checked }))}
                      />
                      <span>Exempt ADMIN / SUPER_ADMIN accounts from token caps</span>
                    </label>
                    <div className="adm-mini-grid">
                      <div>
                        <span>User Daily Limit</span>
                        <input
                          type="number"
                          className="adm-input"
                          min={100}
                          value={quotaDraft.user_daily_tokens}
                          onChange={(e) => setQuotaDraft((p) => ({ ...p, user_daily_tokens: e.target.value }))}
                        />
                      </div>
                      <div>
                        <span>User Monthly Limit</span>
                        <input
                          type="number"
                          className="adm-input"
                          min={100}
                          value={quotaDraft.user_monthly_tokens}
                          onChange={(e) => setQuotaDraft((p) => ({ ...p, user_monthly_tokens: e.target.value }))}
                        />
                      </div>
                      <div>
                        <span>Image Token Cost</span>
                        <input
                          type="number"
                          className="adm-input"
                          min={100}
                          value={quotaDraft.image_token_cost}
                          onChange={(e) => setQuotaDraft((p) => ({ ...p, image_token_cost: e.target.value }))}
                        />
                      </div>
                      <div>
                        <span>Research Reserve</span>
                        <input
                          type="number"
                          className="adm-input"
                          min={100}
                          value={quotaDraft.research_token_reserve}
                          onChange={(e) => setQuotaDraft((p) => ({ ...p, research_token_reserve: e.target.value }))}
                        />
                      </div>
                    </div>
                    <div>
                      <button type="submit" className="adm-refresh-btn" disabled={quotaSaving}>
                        <span>{quotaSaving ? 'Saving...' : 'Save Quota Settings'}</span>
                      </button>
                    </div>
                  </form>
                  {Array.isArray(quotaOverview.by_provider) && quotaOverview.by_provider.length > 0 && (
                    <div className="adm-models-pills" style={{ marginTop: 12 }}>
                      {quotaOverview.by_provider.map((p) => (
                        <span key={p.provider} className="adm-pill">
                          {p.provider}: {Number(p.daily_tokens || 0).toLocaleString()} today ·{' '}
                          {Number(p.monthly_tokens || 0).toLocaleString()} mo
                        </span>
                      ))}
                    </div>
                  )}
                  {Array.isArray(quotaOverview.users_usage) && quotaOverview.users_usage.length > 0 && (
                    <div className="adm-table-wrap" style={{ marginTop: 14 }}>
                      <table className="adm-table">
                        <thead>
                          <tr>
                            <th>User</th>
                            <th>Role</th>
                            <th>Today</th>
                            <th>Month</th>
                            <th>Total</th>
                          </tr>
                        </thead>
                        <tbody>
                          {quotaOverview.users_usage.slice(0, 15).map((u) => (
                            <tr key={u.user_id}>
                              <td>{u.email || u.full_name}</td>
                              <td>{u.role}</td>
                              <td>{Number(u.daily_tokens || 0).toLocaleString()}</td>
                              <td>{Number(u.monthly_tokens || 0).toLocaleString()}</td>
                              <td>{Number(u.total_tokens || 0).toLocaleString()}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}

              {guestStats && (
                <div className="adm-panel">
                  <div className="adm-panel-head">
                    <h3>Guest Mode Controls &amp; Usage</h3>
                    <span className={`adm-pill ${guestStats.enabled ? 'adm-pill--ok' : 'adm-pill--warn'}`}>
                      {guestStats.enabled ? 'Enabled' : 'Disabled'}
                    </span>
                  </div>
                  <p className="adm-subtext">
                    Configure anonymous visitor access and monitor guest session consumption and
                    account conversions across all chat providers.
                  </p>
                  <form onSubmit={handleSaveGuestSettings} className="adm-guest-form">
                    <label className="adm-guest-toggle">
                      <input
                        type="checkbox"
                        checked={guestEnabledDraft}
                        onChange={(e) => setGuestEnabledDraft(e.target.checked)}
                      />
                      <span>Allow visitors to try AURA AI as guests</span>
                    </label>
                    <div className="adm-guest-limit-row">
                      <label htmlFor="adm-guest-limit-input">Requests per guest</label>
                      <input
                        id="adm-guest-limit-input"
                        type="number"
                        className="adm-input"
                        min={1}
                        max={100}
                        value={guestLimitDraft}
                        onChange={(e) => setGuestLimitDraft(e.target.value)}
                      />
                      <button
                        type="submit"
                        className="adm-refresh-btn"
                        disabled={guestSaving}
                      >
                        <span>{guestSaving ? 'Saving...' : 'Save Guest Settings'}</span>
                      </button>
                    </div>
                  </form>
                  <div className="adm-mini-grid" style={{ marginTop: 14 }}>
                    <div>
                      <span>Total Guest Sessions</span>
                      <strong>{guestStats.total_sessions}</strong>
                    </div>
                    <div>
                      <span>Active / Exhausted</span>
                      <strong>
                        {guestStats.active_sessions} / {guestStats.exhausted_sessions}
                      </strong>
                    </div>
                    <div>
                      <span>Converted to Accounts</span>
                      <strong>
                        {guestStats.converted_sessions} ({guestStats.conversion_rate}%)
                      </strong>
                    </div>
                    <div>
                      <span>Guest AI Consumption</span>
                      <strong>
                        {guestStats.total_requests} req · {guestStats.total_tokens} tok
                      </strong>
                    </div>
                  </div>
                  {Array.isArray(guestStats.by_provider) && guestStats.by_provider.length > 0 && (
                    <div className="adm-models-pills" style={{ marginTop: 12 }}>
                      {guestStats.by_provider.map((row) => (
                        <span key={`${row.provider}-${row.model}`} className="adm-pill">
                          {row.provider}/{row.model}: {row.requests} req · {row.total_tokens} tok
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {currentUser.role === 'SUPER_ADMIN' && (
                <div className="adm-panel">
                  <h3>Restricted Audited Support Access (Conversations)</h3>
                  <p className="adm-subtext">
                    Private user conversations are hidden by default across all admin screens.
                    Inspecting a specific conversation for user support requires a documented ticket
                    reason and writes an immutable entry to <code>admin_audit_logs</code>.
                  </p>
                  <form onSubmit={handleSupportInspect} className="adm-support-form">
                    <input
                      type="text"
                      className="adm-input"
                      required
                      placeholder="Target Conversation UUID"
                      value={supportConvId}
                      onChange={(e) => setSupportConvId(e.target.value)}
                    />
                    <input
                      type="text"
                      className="adm-input"
                      required
                      minLength={10}
                      placeholder="Mandatory Support Ticket / Audit Reason (>= 10 chars)"
                      value={supportReason}
                      onChange={(e) => setSupportReason(e.target.value)}
                    />
                    <button type="submit" className="adm-refresh-btn">
                      <Lock size={13} />
                      <span>Audited Support Inspect</span>
                    </button>
                  </form>
                  {supportResult && (
                    <div className="adm-support-output">
                      <strong>{supportResult.conversation.title}</strong> ({supportResult.messages.length} msgs)
                      <ul>
                        {supportResult.messages.map((m) => (
                          <li key={m.id}>
                            <strong>{m.role}:</strong> {m.content.slice(0, 260)}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Controlled Account Deletion Modal */}
      {actionModal?.type === 'delete' && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="adm-panel adm-modal-card">
            <h3>Confirm Account Deletion</h3>
            <p className="adm-subtext">
              Permanently delete user <strong>{actionModal.user.email || actionModal.user.full_name}</strong>{' '}
              and all owned records. Provide an administrative audit reason:
            </p>
            <form onSubmit={handleConfirmDeleteUser} className="auth-form">
              <input
                type="text"
                className="adm-input"
                required
                minLength={5}
                value={actionReason}
                onChange={(e) => setActionReason(e.target.value)}
                placeholder="Reason for controlled account deletion..."
              />
              <div className="confirm-actions">
                <button
                  type="button"
                  className="adm-mini-btn"
                  onClick={() => setActionModal(null)}
                >
                  Cancel
                </button>
                <button type="submit" className="btn-danger-glass">
                  Delete Account Permanently
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
