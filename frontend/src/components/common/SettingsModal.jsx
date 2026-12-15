import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  KeyRound,
  LogOut,
  Mic,
  RefreshCw,
  Save,
  Shield,
  ShieldCheck,
  Sliders,
  Sparkles,
  User,
  Volume2,
  X,
} from 'lucide-react';
import { api } from '../../services/api';
import { UserIdentityBadge } from './UserAvatar';
import { VoiceSettingsPanel } from './VoiceSettingsPanel';

export function SettingsModal({
  isOpen,
  onClose,
  initialTab = 'account',
  currentUser,
  onUserUpdated,
  onRequestLogout,
  onNotify,
  reducedMotion,
  onToggleReducedMotion,
  selectedSpeedMode = 'aura-auto',
  primaryModelInfo = null,
  preferences,
  onSavePreferences,
  isSavingPrefs,
  voicePrefs,
  onUpdateVoicePrefs,
  voiceCapabilities,
  availableVoices,
  synthesisSupported,
  voiceModeActive,
  onToggleVoiceMode,
  onPreviewVoice,
  isPreviewPlaying = false,
}) {
  const [activeTab, setActiveTab] = useState(initialTab || 'account');
  const [profileDetail, setProfileDetail] = useState(null);
  const [loadingProfile, setLoadingProfile] = useState(false);
  const [profileError, setProfileError] = useState('');
  const [fullName, setFullName] = useState(currentUser?.full_name || '');
  const [savingName, setSavingName] = useState(false);

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [savingPw, setSavingPw] = useState(false);

  useEffect(() => {
    if (isOpen && initialTab) {
      setActiveTab(initialTab);
    }
  }, [initialTab, isOpen]);

  const userId = currentUser?.id;
  const loadAccountDetails = useCallback(() => {
    if (!isOpen || !userId) return;
    setLoadingProfile(true);
    setProfileError('');
    api.auth
      .getProfile()
      .then((res) => {
        setProfileDetail(res || null);
      })
      .catch((err) => {
        setProfileError(err?.message || 'Unable to load Settings details. Please try again.');
      })
      .finally(() => {
        setLoadingProfile(false);
      });
  }, [userId, isOpen]);

  useEffect(() => {
    setFullName(currentUser?.full_name || '');
  }, [currentUser?.full_name]);

  useEffect(() => {
    loadAccountDetails();
  }, [loadAccountDetails]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isOpen, onClose]);

  const memoryEnabled = preferences?.memory_enabled ?? true;

  const handleToggleMemory = async () => {
    if (!onSavePreferences || isSavingPrefs) return;
    await onSavePreferences({ ...preferences, memory_enabled: !memoryEnabled });
  };

  if (!isOpen) return null;

  const identities = profileDetail?.identities || [];
  const googleConnected = identities.some((idn) => idn.provider === 'google');

  const handleSaveName = async (e) => {
    e.preventDefault();
    setSavingName(true);
    try {
      const updated = await api.auth.updateProfile({ full_name: fullName });
      onUserUpdated?.(updated);
      onNotify?.('Account profile updated cleanly');
    } catch (err) {
      onNotify?.(err.message || 'Could not update profile', 'error');
    } finally {
      setSavingName(false);
    }
  };

  const handlePasswordChange = async (e) => {
    e.preventDefault();
    setSavingPw(true);
    try {
      await api.auth.changePassword({
        current_password: currentUser?.has_password ? currentPassword : null,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      onNotify?.('Password updated securely');
    } catch (err) {
      onNotify?.(err.message || 'Password update failed', 'error');
    } finally {
      setSavingPw(false);
    }
  };

  const primaryLabel = primaryModelInfo?.label || 'GPT-OSS 120B';
  const primaryProviderName = primaryModelInfo?.provider_name || 'Groq';
  const primaryPurpose =
    primaryModelInfo?.purpose || 'General conversation, reasoning, coding and research.';

  return (
    <div
      className="modal-backdrop"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="AURA Settings"
    >
      <div className="settings-modal glass-panel-elevated" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-header">
          <div className="drawer-title">
            <Sliders size={17} style={{ color: 'var(--accent-cyan)' }} />
            <span className="heading-cyan-highlight">Settings</span>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close settings">
            <X size={16} />
          </button>
        </div>

        {/* Single organized 5-tab navigation */}
        <div className="settings-tabs" role="tablist" aria-label="Settings sections">
          {[
            ['account', 'Account', User],
            ['security', 'Security', Shield],
            ['voice', 'Voice Preferences', Volume2],
            ['personalization', 'Memory Preferences', Sparkles],
            ['workspace', 'Application Preferences', Sliders],
          ].map(([tabKey, label, Icon]) => (
            <button
              key={tabKey}
              type="button"
              role="tab"
              aria-selected={activeTab === tabKey}
              className={`settings-tab-btn ${activeTab === tabKey ? 'settings-tab-btn--active' : ''}`}
              onClick={() => setActiveTab(tabKey)}
            >
              <Icon size={13} />
              <span>{label}</span>
            </button>
          ))}
        </div>

        {loadingProfile && !profileDetail && (
          <div className="settings-status-banner" role="status" aria-live="polite">
            <RefreshCw size={14} className="spin-slow" />
            <span>Loading your account &amp; settings data...</span>
          </div>
        )}

        {profileError && (
          <div className="settings-error-banner" role="alert">
            <AlertCircle size={15} />
            <span style={{ flex: 1 }}>{profileError}</span>
            <button type="button" className="glass-pill" onClick={loadAccountDetails}>
              <RefreshCw size={12} />
              <span>Retry</span>
            </button>
          </div>
        )}

        {/* 1. ACCOUNT */}
        {activeTab === 'account' && (
          <div className="settings-section" role="tabpanel" aria-label="Account">
            <div className="settings-account-hero">
              <UserIdentityBadge
                user={currentUser}
                isGuest={false}
                avatarSize={52}
                subtitle={currentUser?.email || 'No email linked'}
                showRole
                showVerified
              />
            </div>

            <form onSubmit={handleSaveName} className="settings-inline-form">
              <label className="settings-field" style={{ flex: 1 }}>
                <span className="settings-label">Full Name</span>
                <input
                  type="text"
                  className="glass-input"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                />
              </label>
              <button type="submit" className="btn-cyan" disabled={savingName} style={{ alignSelf: 'flex-end' }}>
                <Save size={14} />
                <span>{savingName ? 'Saving...' : 'Save Name'}</span>
              </button>
            </form>

            <div className="settings-row">
              <div>
                <div className="settings-label">Connected Google Account</div>
                <div className="settings-hint">
                  {googleConnected
                    ? `Linked cleanly with Google (${currentUser?.email})`
                    : 'Not linked yet — signing in with Google using the same verified email links automatically.'}
                </div>
              </div>
              <span className={googleConnected ? 'badge-active' : 'settings-badge-muted'}>
                {googleConnected ? 'Connected' : 'Not Connected'}
              </span>
            </div>

            <div className="settings-row">
              <div>
                <div className="settings-label">Password &amp; Credentials</div>
                <div className="settings-hint">
                  {currentUser?.has_password ? 'Password authentication enabled.' : 'Set a local password for email sign-in.'}
                </div>
              </div>
              <button
                type="button"
                className="glass-pill"
                onClick={() => setActiveTab('security')}
              >
                <KeyRound size={13} />
                <span>Change Password</span>
              </button>
            </div>

            <div className="settings-signout-bar">
              <div>
                <div className="settings-label">Sign Out</div>
                <div className="settings-hint">
                  End your active AURA AI session and clear authentication cookies on this browser.
                </div>
              </div>
              <button
                type="button"
                className="btn-danger-glass settings-signout-btn"
                onClick={() => onRequestLogout?.()}
              >
                <LogOut size={14} />
                <span>Sign Out</span>
              </button>
            </div>
          </div>
        )}

        {/* 2. SECURITY */}
        {activeTab === 'security' && (
          <div className="settings-section" role="tabpanel" aria-label="Security">
            <form onSubmit={handlePasswordChange} className="settings-subsection">
              <div className="drawer-title" style={{ fontSize: '0.88rem' }}>
                <KeyRound size={15} style={{ color: 'var(--accent-cyan)' }} />
                <span>{currentUser?.has_password ? 'Change Password' : 'Set Local Password'}</span>
              </div>

              {currentUser?.has_password && (
                <label className="settings-field">
                  <span className="settings-label">Current Password</span>
                  <input
                    type="password"
                    className="glass-input"
                    required
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                  />
                </label>
              )}

              <div className="settings-grid-2">
                <label className="settings-field">
                  <span className="settings-label">New Password</span>
                  <input
                    type="password"
                    className="glass-input"
                    required
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="Min 8 chars, letters + numbers"
                  />
                </label>

                <label className="settings-field">
                  <span className="settings-label">Confirm Password</span>
                  <input
                    type="password"
                    className="glass-input"
                    required
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                  />
                </label>
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: 10 }}>
                <button type="submit" className="btn-cyan" disabled={savingPw}>
                  <Shield size={14} />
                  <span>{savingPw ? 'Updating...' : 'Update Password'}</span>
                </button>
              </div>
            </form>
          </div>
        )}

        {/* 3. VOICE PREFERENCES */}
        {activeTab === 'voice' && (
          <div className="settings-section" role="tabpanel" aria-label="Voice Preferences">
            <div className="settings-row">
              <div>
                <div className="settings-label">Full-Screen Voice Mode</div>
                <div className="settings-hint">
                  Open hands-free continuous conversation overlay with realtime VAD &amp; streaming audio.
                </div>
              </div>
              <button
                type="button"
                className={`glass-pill ${voiceModeActive ? 'glass-pill--active' : ''}`}
                onClick={onToggleVoiceMode}
              >
                <Mic size={13} />
                <span>{voiceModeActive ? 'Close Voice Mode' : 'Launch Voice Mode'}</span>
              </button>
            </div>

            <VoiceSettingsPanel
              voicePrefs={voicePrefs}
              onUpdateVoicePrefs={onUpdateVoicePrefs}
              voiceCapabilities={voiceCapabilities}
              availableVoices={availableVoices}
              synthesisSupported={synthesisSupported}
              onPreviewVoice={onPreviewVoice}
              isPreviewPlaying={isPreviewPlaying}
            />
          </div>
        )}

        {/* 4. MEMORY PREFERENCES */}
        {activeTab === 'personalization' && (
          <div className="settings-section" role="tabpanel" aria-label="Memory Preferences">
            <div className="drawer-title" style={{ fontSize: '0.88rem' }}>
              <Sparkles size={15} style={{ color: 'var(--accent-sky)' }} />
              <span>Automatic Memory &amp; Privacy</span>
            </div>

            <div className="settings-row">
              <div>
                <div className="settings-label">Long-Term AI Memory</div>
                <div className="settings-hint">
                  Automatically remembers useful preferences, ongoing projects, and relevant context across conversations.
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={memoryEnabled}
                disabled={isSavingPrefs}
                className={`toggle-switch ${memoryEnabled ? 'toggle-switch--on' : ''}`}
                onClick={handleToggleMemory}
              >
                <span className="toggle-thumb" />
              </button>
            </div>

            <div className="settings-privacy-card">
              <div className="settings-privacy-head">
                <ShieldCheck size={15} style={{ color: 'var(--accent-cyan)' }} />
                <strong>Privacy &amp; Automatic Adaptation</strong>
              </div>
              <p className="settings-hint">
                Response length, explanation depth, and technical detail adapt automatically to each request. Passwords, API keys, and sensitive data are always blocked, and phrases like &quot;don&apos;t remember this&quot; are automatically respected.
              </p>
            </div>
          </div>
        )}

        {/* 5. APPLICATION PREFERENCES */}
        {activeTab === 'workspace' && (
          <div className="settings-section" role="tabpanel" aria-label="Application Preferences">
            <div className="settings-row">
              <div>
                <div className="settings-label">
                  AI Speed Mode:{' '}
                  {selectedSpeedMode === 'high'
                    ? 'HIGH (Maximum Intelligence)'
                    : selectedSpeedMode === 'medium'
                    ? 'MEDIUM (Balanced Performance)'
                    : selectedSpeedMode === 'low'
                    ? 'LOW (Fast Responses)'
                    : 'AURA AUTO (Automatic)'}
                </div>
                <div className="settings-hint">
                  Primary engine: {primaryLabel} ({primaryProviderName}) — {primaryPurpose} Switch modes anytime from the chat bar.
                </div>
              </div>
              <span className="badge-active" style={{ padding: '4px 10px', borderRadius: 999, fontSize: '0.73rem' }}>
                Speed Managed
              </span>
            </div>

            <div className="settings-row">
              <div>
                <div className="settings-label">Reduced Motion</div>
                <div className="settings-hint">Minimize UI animations and subtle visual transitions.</div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={reducedMotion}
                className={`toggle-switch ${reducedMotion ? 'toggle-switch--on' : ''}`}
                onClick={onToggleReducedMotion}
              >
                <span className="toggle-thumb" />
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
