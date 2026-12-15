import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  ArrowUpRight,
  BookmarkCheck,
  Brain,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronRight,
  Compass,
  Edit2,
  FileText,
  FolderOpen,
  Home,
  MessageSquare,
  MessageSquarePlus,
  Mic,
  PanelLeftClose,
  Pin,
  Search,
  Settings,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import { AuraLogoMark } from '../common/AuraLogo';
import { AgentIcon } from '../agents/AgentIcon';
import { extractRecentResearchSessions, getSpatialAgentCopy } from '../../services/spatialData';
import {
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
  clampSidebarWidth,
  formatRelativeTime,
} from '../../services/workspacePrefs';

export function Sidebar({
  isCollapsed = false,
  isMobileOpen = false,
  onCloseMobile,
  onToggleCollapse,
  sidebarWidth = SIDEBAR_DEFAULT_WIDTH,
  onChangeSidebarWidth,
  currentUser = null,
  isGuest = false,
  onOpenSettings,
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
  memoryEnabled = true,
  openTasksCount = 0,
  researchReports = [],
  onSelectResearchReport,
  onStartDeepResearch,
  onOpenVoiceMode,
  responseMode,
  backendStatus,
  isLoadingList,
}) {
  const [historyOpen, setHistoryOpen] = useState(true);
  const [agentsOpen, setAgentsOpen] = useState(false);
  const [activityOpen, setActivityOpen] = useState(false);
  const [renamingId, setRenamingId] = useState(null);
  const [renameText, setRenameText] = useState('');
  const [isResizing, setIsResizing] = useState(false);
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

  const recentConversations = conversations.slice(0, 3);
  const recentDocuments = documents.slice(0, 2);
  const researchSessions = extractRecentResearchSessions(conversations);
  const savedResearchCount = researchReports.filter((r) => r.is_saved).length;
  const recentResearchList = researchReports.slice(0, 2);
  const latestMemory = memories[0]?.content || '';
  const isOnline =
    responseMode === 'mock' ||
    Boolean(
      backendStatus?.groqConfigured ||
        backendStatus?.sarvamConfigured ||
        backendStatus?.pollinationsConfigured
    );

  const initials = (currentUser?.full_name || 'A')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0].toUpperCase())
    .join('');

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
          isCollapsed ? 'slide-sidebar--collapsed' : '',
          isMobileOpen ? 'slide-sidebar--open' : '',
          isResizing ? 'slide-sidebar--resizing' : '',
        ]
          .filter(Boolean)
          .join(' ')}
        style={{ '--sidebar-width': `${sidebarWidth}px` }}
        aria-label="AURA Navigation Sidebar"
      >
        {/* Fixed Header: Emblem, Wordmark & Collapse / Mobile Close */}
        <div className="slide-sidebar-header">
          <button
            type="button"
            className="sidebar-brand-btn"
            onClick={() => {
              onChangeView('home');
              closeIfMobile();
            }}
            title="Return to Main Dashboard"
          >
            <AuraLogoMark size={32} animated={false} showSubtitle />
          </button>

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
            aria-label={isMobileOpen ? 'Close sidebar' : 'Collapse sidebar'}
            title={isMobileOpen ? 'Close sidebar' : 'Collapse sidebar'}
          >
            {isMobileOpen ? <X size={16} /> : <PanelLeftClose size={16} />}
          </button>
        </div>

        {/* Scrollable Content */}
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

          {/* A. MAIN NAVIGATION */}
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
              className={`spatial-nav-item ${activeView === 'chat' ? 'spatial-nav-item--active' : ''}`}
              onClick={() => {
                onChangeView('chat');
                setHistoryOpen(true);
              }}
            >
              <MessageSquare size={15} />
              <span className="spatial-nav-label">Chat History</span>
              <span className="spatial-nav-count">{conversations.length}</span>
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

          {/* Expandable Chat History List */}
          <section className="sidebar-section-block">
            <button
              type="button"
              className="sidebar-section-header"
              onClick={() => setHistoryOpen((v) => !v)}
              aria-expanded={historyOpen}
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                {historyOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                <span>Chats</span>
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

          {/* B. SPECIALIST AI AGENTS */}
          <section className="sidebar-section-block">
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
                        if (agent.id === 'research') {
                          onChangeView('research');
                        } else if (activeView === 'memory' || activeView === 'library' || activeView === 'tasks') {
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

          {/* C. MEMORY STATUS */}
          <section className="sidebar-memory-card glass-card">
            <div className="spatial-info-header">
              <div className="spatial-info-title-group">
                <span className="spatial-info-icon spatial-info-icon--cyan">
                  <Brain size={15} style={{ color: '#60a5fa' }} />
                </span>
                <div>
                  <div className="spatial-info-heading">Memory Status</div>
                  <div className="spatial-status-inline">
                    <span
                      className={`status-dot ${
                        memoryEnabled ? 'status-dot--blue' : 'status-dot--warn'
                      }`}
                    />
                    <span>{memoryEnabled ? 'Active' : 'Inactive'}</span>
                  </div>
                </div>
              </div>

              <span className="spatial-metric-pill">
                <strong>{memories.length}</strong>
                <span>saved</span>
              </span>
            </div>

            <p className="spatial-info-desc" style={{ fontSize: '0.74rem' }}>
              {memoryEnabled
                ? latestMemory
                  ? `Latest: “${latestMemory.length > 64 ? `${latestMemory.slice(0, 61)}...` : latestMemory}”`
                  : 'Long-term memory active across chats.'
                : 'Memory capture is currently paused.'}
            </p>

            <button
              type="button"
              className="spatial-panel-link"
              onClick={() => {
                onChangeView('memory');
                closeIfMobile();
              }}
            >
              <span>Open Memory Dashboard</span>
              <ArrowUpRight size={13} />
            </button>
          </section>

          {/* D. RECENT ACTIVITY */}
          <section className="sidebar-section-block">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <button
                type="button"
                className="sidebar-section-header"
                style={{ width: 'auto' }}
                onClick={() => setActivityOpen((v) => !v)}
                aria-expanded={activityOpen}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                  {activityOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                  <Activity size={12} color="#60a5fa" />
                  <span>Recent Activity</span>
                </span>
              </button>

              <button
                type="button"
                className="copy-code-btn"
                onClick={() => {
                  onChangeView('library');
                  closeIfMobile();
                }}
              >
                <span>View All</span>
                <ArrowUpRight size={11} />
              </button>
            </div>

            {activityOpen && (
              <div className="sidebar-activity-box">
                <div className="spatial-activity-block">
                  <div className="spatial-activity-label">
                    <MessageSquare size={11} />
                    <span>Conversations ({conversations.length})</span>
                  </div>
                  {recentConversations.length === 0 ? (
                    <div className="spatial-activity-empty">No recent conversations.</div>
                  ) : (
                    recentConversations.map((conv) => (
                      <button
                        key={conv.id}
                        type="button"
                        className="spatial-activity-row"
                        onClick={() => {
                          onChangeView('chat');
                          onSelect(conv.id);
                          closeIfMobile();
                        }}
                      >
                        <span className="spatial-activity-row-title">{conv.title}</span>
                        <span className="spatial-activity-row-meta">
                          {formatRelativeTime(conv.updated_at || conv.created_at) ||
                            `${conv.message_count ?? 0}m`}
                        </span>
                      </button>
                    ))
                  )}
                </div>

                <div className="spatial-activity-block">
                  <div className="spatial-activity-label">
                    <FileText size={11} />
                    <span>Uploaded Documents ({documents.length})</span>
                  </div>
                  {recentDocuments.length === 0 ? (
                    <div className="spatial-activity-empty">No uploaded documents yet.</div>
                  ) : (
                    recentDocuments.map((doc) => (
                      <button
                        key={doc.id}
                        type="button"
                        className="spatial-activity-row"
                        onClick={() => {
                          onChangeView('library');
                          closeIfMobile();
                        }}
                      >
                        <span className="spatial-activity-row-title">{doc.filename}</span>
                        <span className="spatial-activity-row-meta">
                          {formatRelativeTime(doc.created_at) || `${doc.chunk_count || 1}ch`}
                        </span>
                      </button>
                    ))
                  )}
                </div>

                <div className="spatial-activity-block">
                  <div className="spatial-activity-label">
                    <Compass size={11} />
                    <span>
                      Research ({researchReports.length || researchSessions.length})
                      {savedResearchCount > 0 ? ` • ${savedResearchCount} saved` : ''}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="spatial-activity-row"
                    onClick={() => {
                      onStartDeepResearch?.();
                      closeIfMobile();
                    }}
                  >
                    <span className="spatial-activity-row-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <Sparkles size={11} style={{ color: '#60a5fa' }} />
                      Deep Research Mode
                    </span>
                    <span className="spatial-activity-row-meta">Launch</span>
                  </button>

                  {recentResearchList.length > 0 ? (
                    recentResearchList.map((report) => (
                      <button
                        key={report.id}
                        type="button"
                        className="spatial-activity-row"
                        onClick={() => {
                          onSelectResearchReport?.(report);
                          closeIfMobile();
                        }}
                      >
                        <span className="spatial-activity-row-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                          {report.is_saved && (
                            <BookmarkCheck size={11} style={{ color: '#60a5fa' }} />
                          )}
                          {report.title}
                        </span>
                        <span className="spatial-activity-row-meta">
                          {formatRelativeTime(report.updated_at || report.created_at) || 'View'}
                        </span>
                      </button>
                    ))
                  ) : researchSessions.length > 0 ? (
                    <button
                      type="button"
                      className="spatial-activity-row"
                      onClick={() => {
                        onChangeView('chat');
                        onSelect(researchSessions[0].id);
                        closeIfMobile();
                      }}
                    >
                      <span className="spatial-activity-row-title">
                        {researchSessions[0].title}
                      </span>
                      <span className="spatial-activity-row-meta">
                        {formatRelativeTime(
                          researchSessions[0].updated_at || researchSessions[0].created_at
                        ) || 'Open'}
                      </span>
                    </button>
                  ) : null}
                </div>
              </div>
            )}
          </section>
        </div>

        {/* E. VOICE MODE, SETTINGS & USER PROFILE FOOTER */}
        <div className="sidebar-bottom">
          <div className="sidebar-quick-tools">
            <button
              type="button"
              className="sidebar-footer-action"
              onClick={() => {
                closeIfMobile();
                onOpenVoiceMode?.();
              }}
              title="Open Voice Assistant"
            >
              <Mic size={14} />
              <span>Voice</span>
            </button>

            <button
              type="button"
              className="sidebar-footer-action"
              onClick={() => {
                closeIfMobile();
                onOpenSettings?.('account');
              }}
              title="Open Settings"
            >
              <Settings size={14} />
              <span>Settings</span>
            </button>
          </div>

          <button
            type="button"
            className="sidebar-user-card"
            onClick={() => {
              closeIfMobile();
              onOpenSettings?.('account');
            }}
            title="Account & Profile Settings"
          >
            <span className="sidebar-user-avatar">
              {currentUser?.avatar_url ? (
                <img src={currentUser.avatar_url} alt={currentUser.full_name} />
              ) : (
                <span>{initials}</span>
              )}
            </span>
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
          </button>
        </div>

        {/* Draggable Vertical Resize Divider (Desktop & Tablet) */}
        {!isCollapsed && (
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
