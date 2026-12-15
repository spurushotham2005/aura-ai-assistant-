import React, { useEffect, useState } from 'react';
import { CheckCircle2 } from 'lucide-react';

export function getUserInitials(user, { isGuest = false } = {}) {
  if (isGuest || !user) return 'G';
  const rawName = String(user.full_name || '').trim();
  if (rawName) {
    const parts = rawName.split(/\s+/).filter(Boolean);
    return parts
      .slice(0, 2)
      .map((p) => p[0].toUpperCase())
      .join('');
  }
  const email = String(user.email || '').trim();
  return email ? email[0].toUpperCase() : 'U';
}

export function UserAvatar({
  user = null,
  isGuest = false,
  size = 32,
  className = '',
  imgClassName = '',
  fallbackClassName = '',
  alt = '',
}) {
  const [imgFailed, setImgFailed] = useState(false);
  const avatarUrl = !isGuest ? String(user?.avatar_url || '').trim() : '';

  useEffect(() => {
    setImgFailed(false);
  }, [avatarUrl]);

  const initials = getUserInitials(user, { isGuest });
  const label = alt || (isGuest ? 'Guest Visitor' : user?.full_name || 'AURA User');
  const style = {
    width: `${size}px`,
    height: `${size}px`,
    fontSize: `${Math.max(10, Math.round(size * 0.36))}px`,
  };

  if (avatarUrl && !imgFailed) {
    return (
      <img
        src={avatarUrl}
        alt={label}
        referrerPolicy="no-referrer"
        className={`aura-user-avatar-img ${imgClassName} ${className}`.trim()}
        style={style}
        onError={() => setImgFailed(true)}
      />
    );
  }

  return (
    <span
      className={`aura-user-avatar-fallback ${fallbackClassName} ${className}`.trim()}
      style={style}
      aria-hidden="true"
    >
      {initials}
    </span>
  );
}

export function UserIdentityBadge({
  user = null,
  isGuest = false,
  avatarSize = 36,
  subtitle = '',
  showRole = true,
  showVerified = true,
  className = '',
}) {
  const displayName = isGuest ? 'Guest Visitor' : user?.full_name || 'AURA User';
  const secondaryText = subtitle || (isGuest ? 'Try Mode' : user?.email || '');
  const isVerified = Boolean(!isGuest && showVerified && user?.email_verified === true);

  return (
    <div className={`aura-user-identity ${className}`.trim()}>
      <UserAvatar user={user} isGuest={isGuest} size={avatarSize} />
      <div className="aura-user-identity-meta">
        <div className="aura-user-identity-row">
          <strong className="aura-user-identity-name">{displayName}</strong>
          {showRole && !isGuest && user?.role && (
            <span className="profile-role-badge">{user.role}</span>
          )}
          {isVerified && (
            <span className="topbar-verified-chip" title="Email verified">
              <CheckCircle2 size={11} />
              <span>Verified</span>
            </span>
          )}
        </div>
        {secondaryText && (
          <span className="aura-user-identity-sub">{secondaryText}</span>
        )}
      </div>
    </div>
  );
}
