import React from 'react';

/**
 * Official AURA AI emblem rendered from the brand image asset while preserving square aspect ratio.
 */
export function AuraEmblem({
  size = 36,
  animated = false,
  state = 'idle',
  className = '',
}) {
  return (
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
}) {
  return (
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
}
