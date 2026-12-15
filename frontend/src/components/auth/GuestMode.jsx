import React from 'react';
import { Lock, Sparkles, X } from 'lucide-react';
import { AuraEmblem } from '../common/AuraLogo';

export function GuestUsageBar({ guestSession, onSignIn, onCreateAccount }) {
  if (!guestSession?.active) return null;
  const used = Math.max(0, Number(guestSession.requestsUsed || 0));
  const limit = Math.max(1, Number(guestSession.requestLimit || 5));
  const remaining = Math.max(0, Number(guestSession.remaining ?? limit - used));
  const exhausted = Boolean(guestSession.exhausted || remaining === 0);
  const pctRemaining = Math.max(0, Math.min(100, Math.round((remaining / limit) * 100)));

  return (
    <div
      className={`guest-usage-bar ${exhausted ? 'guest-usage-bar--exhausted' : ''}`}
      role="status"
      aria-live="polite"
    >
      <div className="guest-usage-main">
        <div className="guest-usage-copy">
          <span className="guest-usage-text">
            {exhausted
              ? `Guest Usage: 0/${limit} requests remaining.`
              : `Guest Usage: ${remaining}/${limit} requests remaining.`}
          </span>
          <div
            className="guest-usage-track"
            role="progressbar"
            aria-label="Remaining guest requests"
            aria-valuemin={0}
            aria-valuemax={limit}
            aria-valuenow={remaining}
          >
            <span
              className="guest-usage-fill"
              style={{ width: `${pctRemaining}%` }}
            />
          </div>
        </div>
        <div className="guest-usage-actions">
          <button
            type="button"
            className="guest-usage-link"
            onClick={onSignIn}
          >
            Sign In
          </button>
          <button
            type="button"
            className="guest-usage-cta"
            onClick={onCreateAccount}
          >
            Create Account
          </button>
        </div>
      </div>
    </div>
  );
}

export function AccountUsageBar({ usage, isAdmin = false, onOpenAdmin }) {
  if (!usage) return null;
  const exempt = Boolean(usage.exempt);
  const dailyUsed = Math.max(0, Number(usage.daily_usage || 0));
  const monthlyUsed = Math.max(0, Number(usage.monthly_usage || 0));
  const dailyLimit = Number(usage.daily_limit || usage.configured_daily_limit || 0);
  const monthlyLimit = Number(usage.monthly_limit || usage.configured_monthly_limit || 0);
  const remaining = usage.remaining_tokens;
  const pct = exempt ? 100 : Math.max(0, Math.min(100, Math.round(100 - Number(usage.usage_percentage || 0))));
  const nearCap = !exempt && Number(usage.usage_percentage || 0) >= 85;

  const fmt = (n) => Number(n || 0).toLocaleString();

  return (
    <div
      className={`guest-usage-bar ${nearCap ? 'guest-usage-bar--exhausted' : ''}`}
      role="status"
      aria-live="polite"
    >
      <div className="guest-usage-main">
        <div className="guest-usage-copy">
          <span className="guest-usage-text">
            {exempt
              ? `Usage: ${fmt(dailyUsed)} today · ${fmt(monthlyUsed)} this month (Admin Exempt)`
              : `Tokens Remaining: ${fmt(remaining)} · Used ${fmt(dailyUsed)}/${fmt(dailyLimit)} today (${fmt(monthlyUsed)}/${fmt(monthlyLimit)} mo)`}
          </span>
          <div
            className="guest-usage-track"
            role="progressbar"
            aria-label={exempt ? 'Admin exempt token usage' : 'Remaining account token allowance'}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={pct}
          >
            <span className="guest-usage-fill" style={{ width: `${pct}%` }} />
          </div>
        </div>
        {isAdmin && onOpenAdmin && (
          <div className="guest-usage-actions">
            <button type="button" className="guest-usage-cta" onClick={onOpenAdmin}>
              Admin Usage
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

const FEATURE_LABELS = {
  history: 'Saved Chat History',
  memory: 'Personalized Memory',
  documents: 'Document Uploads & Analysis',
  research: 'Deep Web Research',
  tasks: 'Tasks & Reminders',
  settings: 'Account Settings',
  voice: 'Voice Assistant',
  image_generation: 'Image Generation',
  admin: 'Admin Dashboard',
};

export function GuestLimitModal({
  modalState,
  onSignIn,
  onCreateAccount,
  onClose,
}) {
  if (!modalState?.open) return null;

  const isFeatureGate = modalState.mode === 'feature';
  const featureName = FEATURE_LABELS[modalState.feature] || 'this feature';

  return (
    <div
      className="modal-backdrop guest-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="guest-modal-title"
      onClick={onClose}
    >
      <div
        className="guest-modal-card glass-panel-elevated"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          className="icon-btn icon-btn--xs guest-modal-close"
          onClick={onClose}
          aria-label="Close dialog"
        >
          <X size={15} />
        </button>

        <div className="guest-modal-icon">
          {isFeatureGate ? (
            <Lock size={22} />
          ) : (
            <AuraEmblem size={38} animated={false} />
          )}
        </div>

        <h2 id="guest-modal-title" className="guest-modal-title">
          {isFeatureGate
            ? `Sign in to unlock ${featureName}`
            : "You've reached your free guest limit!"}
        </h2>

        <p className="guest-modal-desc">
          {isFeatureGate
            ? modalState.message ||
              `${featureName} is available with a free AURA AI account. Sign in or create an account to save conversations and unlock the full workspace.`
            : "You've experienced Aura AI as a guest. Create an account or sign in to unlock more AI conversations and additional features."}
        </p>

        <div className="guest-modal-actions">
          <button
            type="button"
            className="auth-btn auth-btn--primary"
            onClick={onCreateAccount}
          >
            <Sparkles size={14} />
            <span>Create Account</span>
          </button>
          <button
            type="button"
            className="auth-btn auth-btn--secondary"
            onClick={onSignIn}
          >
            <span>Sign In</span>
          </button>
        </div>

        <button
          type="button"
          className="guest-modal-later"
          onClick={onClose}
        >
          Maybe Later
        </button>
      </div>
    </div>
  );
}
