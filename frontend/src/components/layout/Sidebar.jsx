import React, { useEffect, useRef, useState } from 'react';
import {
  Brain,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronRight,
  Compass,
  Edit2,
  FolderOpen,
  Gauge,
  Home,
  MessageSquare,
  MessageSquarePlus,
  Mic,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Search,
  Settings,
  Trash2,
  X,
} from 'lucide-react';
import { AuraLogoMark } from '../common/AuraLogo';
import { UserAvatar } from '../common/UserAvatar';
import { AgentIcon } from '../agents/AgentIcon';
import { getSpatialAgentCopy } from '../../services/spatialData';
import {
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
  clampSidebarWidth,
} from '../../services/workspacePrefs';

function formatTokenCount(value) {
  const n = Math.max(0, Number(value || 0));
  return n.toLocaleString();
}

export function Sidebar({
  isCollapsed = false,
  isMobileOpen = false,
  onCloseMobile,
  onToggleCollapse,
  sidebarWidth = SIDEBAR_DEFAULT_WIDTH,
  onChangeSidebarWidth,
  currentUser = null,
  isGuest = false,
  guestSession = null,
  accountUsage = null,
  onOpenSettings,
  onNavigateAuth,
  activeView,
  onChangeView,
  conversations,
  activeId,
  search,
  onSearchChange,
  onSelect,
  onNewChat,
  onTogglePin,
  onRename,
  onDelete,
  agents,
  selectedAgent,
  onSelectAgent,
  documents,
  memories,
  openTasksCount = 0,
  researchReports = [],
  onOpenVoiceMode,
  responseMode,
  backendStatus,
  isLoadingList,
}) {
  const [historyOpen, setHistoryOpen] = useState(true);
  const [agentsOpen, setAgentsOpen] = useState(false);
  const [renamingId, setRenamingId] = useState(null);
  const [renameText, setRenameText] = useState('');
  const [isResizing, setIsResizing] = useState(false);
  const railMode = isCollapsed && !isMobileOpen;
  const asideRef = useRef(null);
  const activeResizeWidthRef = useRef(sidebarWidth);

  activeResizeWidthRef.current = sidebarWidth;

  useEffect(() => {
    if (!isMobileOpen) return undefined;
    const onEsc = (e) => {
      if (e.key === 'Escape') onCloseMobile?.();
    };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [isMobileOpen, onCloseMobile]);

  const closeIfMobile = () => {
    if (isMobileOpen || (typeof window !== 'undefined' && window.innerWidth <= 820)) {
      onCloseMobile?.();
    }
  };

  const handleResizePointerDown = (e) => {
    if (e.button !== 0 || isCollapsed) return;
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = activeResizeWidthRef.current || sidebarWidth;
    let latestWidth = startWidth;
    setIsResizing(true);
    if (typeof document !== 'undefined') {
      document.body.classList.add('aura-resizing-sidebar');
    }

    const onPointerMove = (moveEvent) => {
      const delta = moveEvent.clientX - startX;
      const vw = typeof window !== 'undefined' ? window.innerWidth : 1440;
      latestWidth = clampSidebarWidth(startWidth + delta, vw);
      if (asideRef.current) {
        asideRef.current.style.setProperty('--sidebar-width', `${latestWidth}px`);
      }
    };

    const finishDrag = () => {
      setIsResizing(false);
      if (typeof document !== 'undefined') {
        document.body.classList.remove('aura-resizing-sidebar');
      }
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', finishDrag);
      window.removeEventListener('pointercancel', finishDrag);
      onChangeSidebarWidth?.(latestWidth);
    };

    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', finishDrag);
    window.addEventListener('pointercancel', finishDrag);
  };

  const handleResizerKeyDown = (e) => {
    const vw = typeof window !== 'undefined' ? window.innerWidth : 1440;
    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      onChangeSidebarWidth?.(clampSidebarWidth(sidebarWidth - 16, vw));
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      onChangeSidebarWidth?.(clampSidebarWidth(sidebarWidth + 16, vw));
    } else if (e.key === 'Home') {
      e.preventDefault();
      onChangeSidebarWidth?.(SIDEBAR_MIN_WIDTH);
    } else if (e.key === 'End') {
      e.preventDefault();
      onChangeSidebarWidth?.(clampSidebarWidth(SIDEBAR_MAX_WIDTH, vw));
    }
  };

  const isOnline =
    responseMode === 'mock' ||
    Boolean(
      backendStatus?.groqConfigured ||
        backendStatus?.sarvamConfigured ||
        backendStatus?.pollinationsConfigured
    );

  // Real backend token usage calculation (never hardcoded)
  const hasAccountUsage = Boolean(!isGuest && accountUsage);
  const quotaExempt = Boolean(accountUsage?.exempt);
  const dailyUsed = Math.max(0, Number(accountUsage?.daily_usage || 0));
  const monthlyUsed = Math.max(0, Number(accountUsage?.monthly_usage || 0));
  const dailyLimit = Math.max(
    0,
    Number(accountUsage?.daily_limit ?? accountUsage?.configured_daily_limit ?? 0)
  );
  const monthlyLimit = Math.max(
    0,
    Number(accountUsage?.monthly_limit ?? accountUsage?.configured_monthly_limit ?? 0)
  );
  const remainingTokens = accountUsage?.remaining_tokens;
  const backendUsagePct = Number(accountUsage?.usage_percentage);
  const computedUsedPct = (() => {
    if (quotaExempt) return 0;
    if (Number.isFinite(backendUsagePct) && backendUsagePct >= 0) {
      return Math.max(0, Math.min(100, Math.round(backendUsagePct)));
    }
    const dailyPct = dailyLimit > 0 ? (dailyUsed / dailyLimit) * 100 : 0;
    const monthlyPct = monthlyLimit > 0 ? (monthlyUsed / monthlyLimit) * 100 : 0;
    return Math.max(0, Math.min(100, Math.round(Math.max(dailyPct, monthlyPct))));
  })();
  const usageNearCap = !quotaExempt && computedUsedPct >= 85;

  const hasGuestUsage = Boolean(isGuest && guestSession?.active);
  const guestLimit = Math.max(1, Number(guestSession?.requestLimit || 5));
  const guestUsed = Math.max(0, Number(guestSession?.requestsUsed || 0));
  const guestRemaining = Math.max(
    0,
    Number(guestSession?.remaining ?? guestLimit - guestUsed)
  );
  const guestUsedPct = Math.max(0, Math.min(100, Math.round((guestUsed / guestLimit) * 100)));

  const usageTooltip = hasAccountUsage
    ? quotaExempt
      ? `Token Usage — Admin Exempt | Daily: ${formatTokenCount(dailyUsed)} | Monthly: ${formatTokenCount(monthlyUsed)}`
      : `Token Usage — Remaining: ${formatTokenCount(remainingTokens)} | Daily: ${formatTokenCount(dailyUsed)}${dailyLimit ? `/${formatTokenCount(dailyLimit)}` : ''} | Monthly: ${formatTokenCount(monthlyUsed)}${monthlyLimit ? `/${formatTokenCount(monthlyLimit)}` : ''}`
    : hasGuestUsage
    ? `Guest Usage — Remaining: ${guestRemaining}/${guestLimit} requests`
    : 'Token Usage';

  const startRename = (conv) => {
    setRenamingId(conv.id);
    setRenameText(conv.title);
  };

  const commitRename = async (convId) => {
    const trimmed = renameText.trim();
    if (trimmed) {
      await onRename(convId, trimmed);
    }
    setRenamingId(null);
  };

  return (
    <>
      <div
        className={`drawer-scrim ${isMobileOpen ? 'drawer-scrim--open' : ''}`}
        onClick={onCloseMobile}
        aria-hidden={!isMobileOpen}
      />

      <aside
        ref={asideRef}
        className={[
          'slide-sidebar',
          'glass-panel-elevated',
          railMode ? 'slide-sidebar--collapsed' : '',
          isMobileOpen ? 'slide-sidebar--open' : '',
          isResizing ? 'slide-sidebar--resizing' : '',
        ]
          .filter(Boolean)
          .join(' ')}
        style={{ '--sidebar-width': `${sidebarWidth}px` }}
        aria-label="AURA Navigation Sidebar"
      >
        {/* Fixed Header: Interactive Aura Logo & SINGLE Sidebar Expand/Collapse Toggle */}
        <div className="slide-sidebar-header">
          {!railMode && (
            <div className="sidebar-brand-wrap">
              <AuraLogoMark size={30} animated={false} showSubtitle interactive />
            </div>
          )}

          <button
            type="button"
            className="icon-btn sidebar-collapse-btn"
            onClick={() => {
              if (isMobileOpen) {
                onCloseMobile?.();
              } else {
                onToggleCollapse?.();
              }
            }}
            aria-label={
              isMobileOpen
                ? 'Close sidebar'
                : railMode
                ? 'Expand sidebar'
                : 'Collapse sidebar'
            }
            title={
              isMobileOpen
                ? 'Close sidebar'
                : railMode
                ? 'Expand sidebar'
                : 'Collapse sidebar'
            }
          >
            {isMobileOpen ? (
              <X size={16} />
            ) : railMode ? (
              <PanelLeftOpen size={16} />
            ) : (
              <PanelLeftClose size={16} />
            )}
          </button>
        </div>

        {/* Scrollable Content */}
        {railMode ? (
          <div className="sidebar-collapsed-rail">
            <button
              type="button"
              className="icon-btn sidebar-rail-btn"
              onClick={() => {
                onNewChat();
                onChangeView('chat');
              }}
              title="New Chat"
              aria-label="New Chat"
            >
              <MessageSquarePlus size={16} />
            </button>
            <button
              type="button"
              className={`icon-btn sidebar-rail-btn ${activeView === 'home' ? 'sidebar-rail-btn--active' : ''}`}
              onClick={() => onChangeView('home')}
              title="Home"
              aria-label="Home"
            >
              <Home size={16} />
            </button>
            <button
              type="button"
              className={`icon-btn sidebar-rail-btn ${activeView === 'chat' ? 'sidebar-rail-btn--active' : ''}`}
              onClick={() => {
                onChangeView('chat');
                setHistoryOpen(true);
              }}
              title="Chat History"
              aria-label="Chat History"
            >
              <MessageSquare size={16} />
            </button>
            <button
              type="button"
              className={`icon-btn sidebar-rail-btn ${activeView === 'memory' ? 'sidebar-rail-btn--active' : ''}`}
              onClick={() => onChangeView('memory')}
              title="Memory"
              aria-label="Memory"
            >
              <Brain size={16} />
            </button>
            <button
              type="button"
              className={`icon-btn sidebar-rail-btn ${activeView === 'library' ? 'sidebar-rail-btn--active' : ''}`}
              onClick={() => onChangeView('library')}
              title="Documents"
              aria-label="Documents"
            >
              <FolderOpen size={16} />
            </button>
            <button
              type="button"
              className={`icon-btn sidebar-rail-btn ${activeView === 'research' ? 'sidebar-rail-btn--active' : ''}`}
              onClick={() => {
                onSelectAgent('research');
                onChangeView('research');
              }}
              title="Research"
              aria-label="Research"
            >
              <Compass size={16} />
            </button>
            <button
              type="button"
              className={`icon-btn sidebar-rail-btn ${activeView === 'tasks' ? 'sidebar-rail-btn--active' : ''}`}
              onClick={() => onChangeView('tasks')}
              title="Tasks"
              aria-label="Tasks"
            >
              <CheckSquare size={16} />
            </button>
          </div>
        ) : (
          <div className="slide-sidebar-scroll">
            {/* Top Quick Actions: New Chat & Search Chats */}
            <div className="sidebar-top-actions">
              <button
                type="button"
                className="spatial-nav-item spatial-nav-item--cta"
                onClick={() => {
                  onNewChat();
                  onChangeView('chat');
                  closeIfMobile();
                }}
              >
                <MessageSquarePlus size={16} />
                <span className="spatial-nav-label">New Chat</span>
              </button>

              <div className="sidebar-search">
                <Search size={14} className="sidebar-search-icon" />
                <input
                  type="text"
                  className="glass-input sidebar-search-input"
                  placeholder="Search chats..."
                  value={search}
                  onChange={(e) => {
                    onSearchChange(e.target.value);
                    if (!historyOpen) setHistoryOpen(true);
                  }}
                  aria-label="Search chats"
                />
              </div>
            </div>

            {/* A. MAIN NAVIGATION (Zero duplicates) */}
            <nav className="spatial-nav-list" aria-label="Main Navigation">
              <button
                type="button"
                className={`spatial-nav-item ${activeView === 'home' ? 'spatial-nav-item--active' : ''}`}
                onClick={() => {
                  onChangeView('home');
                  closeIfMobile();
                }}
              >
                <Home size={15} />
                <span className="spatial-nav-label">Home</span>
              </button>

              <button
                type="button"
                className={`spatial-nav-item ${activeView === 'memory' ? 'spatial-nav-item--active' : ''}`}
                onClick={() => {
                  onChangeView('memory');
                  closeIfMobile();
                }}
              >
                <Brain size={15} />
                <span className="spatial-nav-label">Memory</span>
                <span className="spatial-nav-count">{memories.length}</span>
              </button>

              <button
                type="button"
                className={`spatial-nav-item ${activeView === 'library' ? 'spatial-nav-item--active' : ''}`}
                onClick={() => {
                  onChangeView('library');
                  closeIfMobile();
                }}
              >
                <FolderOpen size={15} />
                <span className="spatial-nav-label">Documents</span>
                <span className="spatial-nav-count">{documents.length}</span>
              </button>

              <button
                type="button"
                className={`spatial-nav-item ${activeView === 'research' ? 'spatial-nav-item--active' : ''}`}
                onClick={() => {
                  onSelectAgent('research');
                  onChangeView('research');
                  closeIfMobile();
                }}
              >
                <Compass size={15} />
                <span className="spatial-nav-label">Research</span>
                {researchReports.length > 0 && (
                  <span className="spatial-nav-count">{researchReports.length}</span>
                )}
              </button>

              <button
                type="button"
                className={`spatial-nav-item ${activeView === 'tasks' ? 'spatial-nav-item--active' : ''}`}
                onClick={() => {
                  onChangeView('tasks');
                  closeIfMobile();
                }}
              >
                <CheckSquare size={15} />
                <span className="spatial-nav-label">Tasks</span>
                {openTasksCount > 0 && <span className="spatial-nav-count">{openTasksCount}</span>}
              </button>
            </nav>

            {/* B. SINGLE CHAT HISTORY SECTION */}
            <section className="sidebar-section-block" aria-label="Chat History">
              <button
                type="button"
                className="sidebar-section-header"
                onClick={() => setHistoryOpen((v) => !v)}
                aria-expanded={historyOpen}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                  {historyOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                  <MessageSquare size={12} />
                  <span>Chat History</span>
                </span>
                <span>{conversations.length}</span>
              </button>

              {historyOpen && (
                <div className="sidebar-collapsible-content">
                  <div className="sidebar-list">
                    {isLoadingList && conversations.length === 0 ? (
                      <div className="sidebar-empty">Loading conversations...</div>
                    ) : conversations.length === 0 ? (
                      <div className="sidebar-empty">No conversations match your search.</div>
                    ) : (
                      conversations.map((conv) => {
                        const isActive = activeView === 'chat' && conv.id === activeId;
                        const isRenaming = renamingId === conv.id;
                        return (
                          <div
                            key={conv.id}
                            className={`conv-item ${isActive ? 'conv-item--active' : ''}`}
                            onClick={() => {
                              if (isRenaming) return;
                              onChangeView('chat');
                              onSelect(conv.id);
                              closeIfMobile();
                            }}
                            role="button"
                            tabIndex={0}
                            onKeyDown={(e) => {
                              if (!isRenaming && (e.key === 'Enter' || e.key === ' ')) {
                                e.preventDefault();
                                onChangeView('chat');
                                onSelect(conv.id);
                                closeIfMobile();
                              }
                            }}
                          >
                            <div className="conv-item-main">
                              {isRenaming ? (
                                <input
                                  type="text"
                                  className="glass-input conv-rename-input"
                                  value={renameText}
                                  autoFocus
                                  onClick={(e) => e.stopPropagation()}
                                  onChange={(e) => setRenameText(e.target.value)}
                                  onKeyDown={(e) => {
                                    e.stopPropagation();
                                    if (e.key === 'Enter') commitRename(conv.id);
                                    if (e.key === 'Escape') setRenamingId(null);
                                  }}
                                />
                              ) : (
                                <div className="conv-item-title">{conv.title}</div>
                              )}
                              <div className="conv-item-meta">
                                <span>{conv.message_count ?? conv.messages?.length ?? 0} msgs</span>
                                {conv.is_pinned && <Pin size={10} className="conv-pin-indicator" />}
                              </div>
                            </div>

                            <div className="conv-item-actions" onClick={(e) => e.stopPropagation()}>
                              {isRenaming ? (
                                <button
                                  type="button"
                                  className="icon-btn icon-btn--xs icon-btn--pinned"
                                  title="Save title"
                                  onClick={() => commitRename(conv.id)}
                                >
                                  <Check size={11} />
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="icon-btn icon-btn--xs"
                                  title="Rename chat"
                                  aria-label="Rename chat"
                                  onClick={() => startRename(conv)}
                                >
                                  <Edit2 size={11} />
                                </button>
                              )}
                              <button
                                type="button"
                                className={`icon-btn icon-btn--xs ${
                                  conv.is_pinned ? 'icon-btn--pinned' : ''
                                }`}
                                title={conv.is_pinned ? 'Unpin chat' : 'Pin chat'}
                                onClick={() => onTogglePin(conv)}
                              >
                                <Pin size={11} />
                              </button>
                              <button
                                type="button"
                                className="icon-btn icon-btn--xs icon-btn--danger"
                                title="Delete chat"
                                aria-label="Delete chat"
                                onClick={() => onDelete(conv)}
                              >
                                <Trash2 size={11} />
                              </button>
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>
              )}
            </section>

            {/* C. EXPANDABLE AI AGENTS SECTION */}
            <section className="sidebar-section-block" aria-label="AI Agents">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <button
                  type="button"
                  className="sidebar-section-header"
                  style={{ width: 'auto' }}
                  onClick={() => setAgentsOpen((v) => !v)}
                  aria-expanded={agentsOpen}
                >
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                    {agentsOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                    <span>AI Agents</span>
                  </span>
                </button>

                <button
                  type="button"
                  className="copy-code-btn"
                  onClick={() => onSelectAgent('auto')}
                  title="Switch back to Auto Orchestrator"
                >
                  <span>{selectedAgent === 'auto' ? 'Auto On' : 'Set Auto'}</span>
                </button>
              </div>

              {agentsOpen && (
                <div className="sidebar-agents-list">
                  {agents.map((agent) => {
                    const active = selectedAgent === agent.id;
                    const copy = getSpatialAgentCopy(agent);
                    return (
                      <button
                        key={agent.id}
                        type="button"
                        className={`sidebar-agent-row ${active ? 'sidebar-agent-row--active' : ''}`}
                        onClick={() => {
                          onSelectAgent(agent.id);
                          if (activeView !== 'chat' && activeView !== 'home') {
                            onChangeView('chat');
                          }
                          closeIfMobile();
                        }}
                        title={agent.description}
                      >
                        <span
                          className="sidebar-agent-icon"
                          style={{
                            background: 'rgba(255, 255, 255, 0.05)',
                            borderColor: 'rgba(255, 255, 255, 0.14)',
                          }}
                        >
                          {agent.id === 'conversational' ? (
                            <span style={{ fontSize: '0.72rem', fontWeight: 700, color: '#f8fafc' }}>
                              A
                            </span>
                          ) : (
                            <AgentIcon
                              icon={agent.icon}
                              size={14}
                              color={agent.accent_color || '#93c5fd'}
                            />
                          )}
                        </span>
                        <div className="sidebar-agent-info">
                          <div className="sidebar-agent-name">{copy.title}</div>
                          <div className="sidebar-agent-tag">{copy.summary}</div>
                        </div>
                        {active && (
                          <span className="sidebar-active-check" aria-label="Selected agent">
                            <Check size={12} />
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              )}
            </section>
          </div>
        )}

        {/* D. BOTTOM FOOTER: TOKEN USAGE (RELOCATED FROM HOME), VOICE, SETTINGS & PROFILE */}
        <div className="sidebar-bottom">
          {/* Compact Token Usage Panel (Expanded) or Icon + Tooltip (Collapsed) */}
          {(hasAccountUsage || hasGuestUsage) &&
            (railMode ? (
              <div
                className={`sidebar-usage-collapsed ${usageNearCap || (hasGuestUsage && guestRemaining === 0) ? 'sidebar-usage-collapsed--warn' : ''}`}
                title={usageTooltip}
                aria-label={usageTooltip}
                role="status"
              >
                <Gauge size={16} />
              </div>
            ) : hasAccountUsage ? (
              <section
                className={`sidebar-token-card ${usageNearCap ? 'sidebar-token-card--warn' : ''}`}
                aria-label="Token usage"
              >
                <div className="sidebar-token-head">
                  <span className="sidebar-token-title">
                    <Gauge size={12} />
                    <span>TOKEN USAGE</span>
                  </span>
                  {quotaExempt && <span className="sidebar-token-badge">Exempt</span>}
                </div>

                <div className="sidebar-token-rows">
                  <div className="sidebar-token-row">
                    <span>Remaining</span>
                    <strong>
                      {quotaExempt ? 'Unlimited' : formatTokenCount(remainingTokens)}
                    </strong>
                  </div>
                  <div className="sidebar-token-row">
                    <span>Daily</span>
                    <span>
                      {formatTokenCount(dailyUsed)}
                      {!quotaExempt && dailyLimit > 0 ? ` / ${formatTokenCount(dailyLimit)}` : ''}
                    </span>
                  </div>
                  <div className="sidebar-token-row">
                    <span>Monthly</span>
                    <span>
                      {formatTokenCount(monthlyUsed)}
                      {!quotaExempt && monthlyLimit > 0
                        ? ` / ${formatTokenCount(monthlyLimit)}`
                        : ''}
                    </span>
                  </div>
                </div>

                <div
                  className="sidebar-token-track"
                  role="progressbar"
                  aria-label="Token quota usage percentage"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={quotaExempt ? 0 : computedUsedPct}
                >
                  <span
                    className="sidebar-token-fill"
                    style={{ width: `${quotaExempt ? 0 : computedUsedPct}%` }}
                  />
                </div>
              </section>
            ) : (
              <section
                className={`sidebar-token-card ${guestRemaining === 0 ? 'sidebar-token-card--warn' : ''}`}
                aria-label="Guest usage"
              >
                <div className="sidebar-token-head">
                  <span className="sidebar-token-title">
                    <Gauge size={12} />
                    <span>GUEST USAGE</span>
                  </span>
                </div>
                <div className="sidebar-token-rows">
                  <div className="sidebar-token-row">
                    <span>Remaining</span>
                    <strong>
                      {guestRemaining} / {guestLimit}
                    </strong>
                  </div>
                </div>
                <div
                  className="sidebar-token-track"
                  role="progressbar"
                  aria-label="Guest requests used"
                  aria-valuemin={0}
                  aria-valuemax={guestLimit}
                  aria-valuenow={guestUsed}
                >
                  <span
                    className="sidebar-token-fill"
                    style={{ width: `${guestUsedPct}%` }}
                  />
                </div>
                {onNavigateAuth && (
                  <button
                    type="button"
                    className="sidebar-guest-signin-link"
                    onClick={() => onNavigateAuth('/login')}
                  >
                    Sign in for full quota
                  </button>
                )}
              </section>
            ))}

          <div className="sidebar-quick-tools">
            <button
              type="button"
              className="sidebar-footer-action"
              onClick={() => {
                closeIfMobile();
                onOpenVoiceMode?.();
              }}
              title="Voice Mode"
              aria-label="Voice Mode"
            >
              <Mic size={14} />
              {!railMode && <span>Voice</span>}
            </button>

            <button
              type="button"
              className="sidebar-footer-action"
              onClick={() => {
                closeIfMobile();
                onOpenSettings?.('account');
              }}
              title="Settings"
              aria-label="Settings"
            >
              <Settings size={14} />
              {!railMode && <span>Settings</span>}
            </button>
          </div>

          <button
            type="button"
            className="sidebar-user-card"
            onClick={() => {
              closeIfMobile();
              onOpenSettings?.('account');
            }}
            title={isGuest ? 'Guest Visitor — Sign in to save' : currentUser?.full_name || 'Account'}
            aria-label="User Profile"
          >
            <span className="sidebar-user-avatar">
              <UserAvatar
                user={currentUser}
                isGuest={isGuest}
                size={railMode ? 28 : 32}
                imgClassName="sidebar-user-avatar-img"
                fallbackClassName="sidebar-user-avatar-initials"
              />
            </span>
            {!railMode && (
              <span className="sidebar-user-meta">
                <strong>{isGuest ? 'Guest Visitor' : currentUser?.full_name || 'AURA User'}</strong>
                <span>
                  <span
                    className={`status-dot ${
                      isOnline ? 'status-dot--blue' : 'status-dot--warn'
                    }`}
                  />
                  {isGuest
                    ? 'Guest Mode · Sign in to save'
                    : responseMode === 'mock'
                    ? 'Preview Mode'
                    : isOnline
                    ? 'Online'
                    : backendStatus?.connected
                    ? 'Connected'
                    : 'Offline'}
                </span>
              </span>
            )}
          </button>
        </div>

        {/* Draggable Vertical Resize Divider (Desktop & Tablet) */}
        {!railMode && (
          <div
            className={`sidebar-resizer ${isResizing ? 'sidebar-resizer--active' : ''}`}
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize sidebar"
            aria-valuemin={SIDEBAR_MIN_WIDTH}
            aria-valuemax={SIDEBAR_MAX_WIDTH}
            aria-valuenow={sidebarWidth}
            tabIndex={0}
            onPointerDown={handleResizePointerDown}
            onDoubleClick={() => onChangeSidebarWidth?.(SIDEBAR_DEFAULT_WIDTH)}
            onKeyDown={handleResizerKeyDown}
            title="Drag to resize sidebar (double-click to reset)"
          />
        )}
      </aside>
    </>
  );
}
