import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  Shield,
} from 'lucide-react';
import { AgentIcon } from '../agents/AgentIcon';
import { WorkspaceSwitcher } from '../auth/WorkspaceSwitcher';
import { UserAvatar, UserIdentityBadge } from '../common/UserAvatar';

export function TopBar({
  sidebarCollapsed = false,
  mobileDrawerOpen = false,
  onToggleSidebar,
  showAgentIndicator = true,
  activeAgentMeta,
  routedAgentMeta,
  selectedAgent,
  isStreaming,
  isLoadingHistory,
  onOpenSettings,
  currentUser,
  isGuest = false,
  onNavigate,
  onRequestLogout,
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuPos, setMenuPos] = useState(null);
  const triggerRef = useRef(null);
  const dropdownRef = useRef(null);

  const updateMenuPosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger || typeof window === 'undefined') return;
    const rect = trigger.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const margin = 10;
    const menuWidth = Math.min(256, vw - margin * 2);
    const left = Math.max(margin, Math.min(rect.right - menuWidth, vw - menuWidth - margin));
    const top = Math.round(rect.bottom + 8);
    const maxHeight = Math.max(180, Math.round(vh - top - margin));

    setMenuPos({
      position: 'fixed',
      top: `${top}px`,
      left: `${Math.round(left)}px`,
      width: `${Math.round(menuWidth)}px`,
      maxHeight: `${maxHeight}px`,
      overflowY: 'auto',
      zIndex: 1350,
    });
  }, []);

  useLayoutEffect(() => {
    if (!menuOpen) return;
    updateMenuPosition();
  }, [menuOpen, updateMenuPosition]);

  useEffect(() => {
    if (!menuOpen) return undefined;
    const handlePointerDown = (e) => {
      if (triggerRef.current?.contains(e.target) || dropdownRef.current?.contains(e.target)) {
        return;
      }
      setMenuOpen(false);
    };
    const handleEsc = (e) => {
      if (e.key === 'Escape') {
        setMenuOpen(false);
        triggerRef.current?.focus();
      }
    };
    const handleReposition = () => updateMenuPosition();

    document.addEventListener('pointerdown', handlePointerDown);
    window.addEventListener('keydown', handleEsc);
    window.addEventListener('resize', handleReposition);
    window.addEventListener('scroll', handleReposition, true);
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown);
      window.removeEventListener('keydown', handleEsc);
      window.removeEventListener('resize', handleReposition);
      window.removeEventListener('scroll', handleReposition, true);
    };
  }, [menuOpen, updateMenuPosition]);

  const displayAgent =
    selectedAgent === 'auto'
      ? routedAgentMeta || {
          id: 'conversational',
          name: 'AURA Core',
          icon: 'core',
          accent_color: 'var(--accent-cyan)',
        }
      : activeAgentMeta || {
          id: 'conversational',
          name: 'AURA Core',
          icon: 'core',
          accent_color: 'var(--accent-sky)',
        };

  const dropdownPortal =
    menuOpen && currentUser && menuPos
      ? createPortal(
          <div
            ref={dropdownRef}
            className="topbar-profile-dropdown glass-panel-elevated"
            style={menuPos}
            role="menu"
            aria-label="Profile menu"
          >
            <div className="topbar-dropdown-head">
              <UserIdentityBadge
                user={currentUser}
                isGuest={false}
                avatarSize={36}
                showRole
                showVerified
              />
            </div>

            <button
              type="button"
              role="menuitem"
              className="topbar-dropdown-item"
              onClick={() => {
                setMenuOpen(false);
                onOpenSettings?.('account');
              }}
            >
              <Settings size={14} />
              <span>Settings</span>
            </button>

            {(currentUser.role === 'ADMIN' || currentUser.role === 'SUPER_ADMIN') && (
              <button
                type="button"
                role="menuitem"
                className="topbar-dropdown-item"
                onClick={() => {
                  setMenuOpen(false);
                  onNavigate?.('/admin/dashboard');
                }}
              >
                <Shield size={14} />
                <span>Admin Dashboard</span>
              </button>
            )}

            <div className="topbar-dropdown-sep" />

            <button
              type="button"
              role="menuitem"
              className="topbar-dropdown-item topbar-dropdown-item--danger"
              onClick={() => {
                setMenuOpen(false);
                onRequestLogout?.();
              }}
            >
              <LogOut size={14} />
              <span>Sign Out</span>
            </button>
          </div>,
          document.body
        )
      : null;

  return (
    <header className="aura-topbar glass-panel">
      <div className="topbar-left">
        <button
          type="button"
          className={`icon-btn topbar-menu-btn ${!sidebarCollapsed ? 'topbar-menu-btn--expanded' : ''}`}
          onClick={onToggleSidebar}
          aria-expanded={!sidebarCollapsed || mobileDrawerOpen}
          aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Toggle sidebar'}
          title={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          <Menu size={18} className="topbar-icon-mobile" />
          <span className="topbar-icon-desktop">
            {sidebarCollapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
          </span>
        </button>

        {showAgentIndicator && (
          <div className="topbar-agent-pill" title="Active AURA Agent">
            {displayAgent.name !== 'AURA Core' && (
              <AgentIcon
                icon={displayAgent.icon || 'core'}
                size={15}
                color={displayAgent.accent_color || 'var(--accent-cyan)'}
              />
            )}
            <span>
              {selectedAgent === 'auto' &&
              routedAgentMeta?.name &&
              routedAgentMeta.name !== 'AURA Core'
                ? `AURA Core → ${routedAgentMeta.name}`
                : displayAgent.name}
            </span>
            {(isStreaming || isLoadingHistory) && (
              <span
                className="status-dot status-dot--cyan status-dot--pulse"
                aria-label="Agent active"
              />
            )}
          </div>
        )}
      </div>

      <div className="topbar-right">
        <WorkspaceSwitcher
          activePortal="workspace"
          role={currentUser?.role}
          onNavigate={onNavigate}
          compact
        />

        {currentUser ? (
          <div className="topbar-profile-menu">
            <button
              ref={triggerRef}
              type="button"
              className="topbar-profile-trigger topbar-profile-trigger--avatar-only"
              onClick={() => setMenuOpen((v) => !v)}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-label="Account menu"
              title="Account menu"
            >
              <UserAvatar
                user={currentUser}
                isGuest={false}
                size={30}
                imgClassName="topbar-avatar-mini"
                fallbackClassName="topbar-avatar-badge"
              />
            </button>
          </div>
        ) : isGuest ? (
          <div className="topbar-guest-actions">
            <button
              type="button"
              className="topbar-guest-btn topbar-guest-btn--ghost"
              onClick={() => onNavigate?.('/login')}
            >
              Sign In
            </button>
            <button
              type="button"
              className="topbar-guest-btn topbar-guest-btn--primary"
              onClick={() => onNavigate?.('/register')}
            >
              Create Account
            </button>
          </div>
        ) : null}
      </div>

      {dropdownPortal}
    </header>
  );
}