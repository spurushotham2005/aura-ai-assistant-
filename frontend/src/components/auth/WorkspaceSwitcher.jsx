import React from 'react';
import { Shield, Sparkles } from 'lucide-react';

/**
 * Compact workspace switcher rendered strictly for authenticated ADMIN / SUPER_ADMIN accounts.
 * Allows instant switching between AURA User Workspace and AURA Admin Dashboard without re-login.
 */
export function WorkspaceSwitcher({ activePortal = 'workspace', role, onNavigate, compact = false }) {
  if (role !== 'ADMIN' && role !== 'SUPER_ADMIN') {
    return null;
  }

  return (
    <div
      className={`ws-switcher ${compact ? 'ws-switcher--compact' : ''}`}
      role="group"
      aria-label="Workspace Switcher"
    >
      <button
        type="button"
        className={`ws-switcher-btn ${activePortal === 'workspace' ? 'ws-switcher-btn--active' : ''}`}
        onClick={() => onNavigate?.('/dashboard')}
        title="Switch to AURA User Workspace"
      >
        <Sparkles size={13} />
        <span>AURA Workspace</span>
      </button>
      <button
        type="button"
        className={`ws-switcher-btn ${activePortal === 'admin' ? 'ws-switcher-btn--active' : ''}`}
        onClick={() => onNavigate?.('/admin/dashboard')}
        title="Switch to AURA Admin Dashboard"
      >
        <Shield size={13} />
        <span>Admin Dashboard</span>
      </button>
    </div>
  );
}
