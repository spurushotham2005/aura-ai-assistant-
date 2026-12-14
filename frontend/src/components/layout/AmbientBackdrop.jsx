import React from 'react';

export function AmbientBackdrop({ hidden = false }) {
  return (
    <div
      className="aura-site-bg"
      style={hidden ? { display: 'none' } : undefined}
      aria-hidden="true"
    />
  );
}