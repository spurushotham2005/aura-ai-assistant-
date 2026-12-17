import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import pkg from '../../../package.json';

const AURA_VERSION = pkg?.version || '0.1.0';

/**
 * Interactive About AURA modal opened when clicking the AURA logo (never navigates away from chat).
 */
export function AuraAboutModal({ open, onClose }) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open || typeof document === 'undefined') return null;

  return createPortal(
    <div
      className="aura-about-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="About AURA AI"
      onClick={onClose}
    >
      <div
        className="aura-about-card glass-panel-elevated fade-up"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          className="icon-btn aura-about-close"
          onClick={onClose}
          aria-label="Close AURA information"
        >
          <X size={16} />
        </button>

        <div className="aura-about-brand">
          <img
            src="/assets/images/aura-logo.webp"
            alt="AURA AI logo"
            width={58}
            height={58}
            className="aura-emblem aura-about-logo"
            draggable={false}
          />
          <h2 className="aura-about-title">AURA &ndash; Intelligence Beyond Imagination.</h2>
        </div>

        <p className="aura-about-desc">
          AURA AI is a unified multi-agent assistant combining intelligent routing, coding and
          reasoning, live web research, document and vision analysis, image generation, persistent
          memory, and realtime voice conversations in one private workspace.
        </p>

        <div className="aura-about-meta">
          <div className="aura-about-meta-row">
            <span>Version</span>
            <strong>v{AURA_VERSION}</strong>
          </div>
          <div className="aura-about-meta-row">
            <span>Platform</span>
            <strong>AURA Unified Workspace</strong>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}

/**
 * Official AURA AI emblem rendered from the brand image asset while preserving square aspect ratio.
 * Interactive when clickable (default true in workspace views); opens the About AURA popup.
 */
export function AuraEmblem({
  size = 36,
  animated = false,
  state = 'idle',
  className = '',
  interactive = false,
}) {
  const [aboutOpen, setAboutOpen] = useState(false);

  const imgEl = (
    <img
      src="/assets/images/aura-logo.webp"
      alt="AURA AI logo"
      width={size}
      height={size}
      className={`aura-emblem ${animated ? 'aura-emblem--animated' : ''} aura-emblem--${state} ${className}`.trim()}
      style={{ width: `${size}px`, height: `${size}px` }}
      loading="eager"
      decoding="async"
      draggable={false}
    />
  );

  if (!interactive) {
    return imgEl;
  }

  return (
    <>
      <button
        type="button"
        className="aura-logo-trigger"
        onClick={(e) => {
          e.stopPropagation();
          setAboutOpen(true);
        }}
        title="About AURA AI"
        aria-label="About AURA AI"
      >
        {imgEl}
      </button>
      <AuraAboutModal open={aboutOpen} onClose={() => setAboutOpen(false)} />
    </>
  );
}

export function AuraWordmark({ compact = false }) {
  return (
    <span className={`aura-wordmark ${compact ? 'aura-wordmark--compact' : ''}`}>
      <span className="aura-wordmark-text">AURA</span>
      {!compact && <span className="aura-wordmark-badge">AI</span>}
    </span>
  );
}

export function AuraLogoMark({
  size = 38,
  animated = false,
  state = 'idle',
  showSubtitle = true,
  interactive = false,
}) {
  const [aboutOpen, setAboutOpen] = useState(false);

  const content = (
    <div className="aura-logo-lockup">
      <div className="aura-logo-icon-frame">
        <AuraEmblem size={size} animated={animated} state={state} />
      </div>
      <div className="aura-logo-text-group">
        <AuraWordmark />
        {showSubtitle && (
          <div className="aura-logo-tagline">Intelligence Beyond Imagination.</div>
        )}
      </div>
    </div>
  );

  if (!interactive) {
    return content;
  }

  return (
    <>
      <button
        type="button"
        className="aura-logo-trigger aura-logo-trigger--lockup"
        onClick={(e) => {
          e.stopPropagation();
          setAboutOpen(true);
        }}
        title="About AURA AI"
        aria-label="About AURA AI"
      >
        {content}
      </button>
      <AuraAboutModal open={aboutOpen} onClose={() => setAboutOpen(false)} />
    </>
  );
}
