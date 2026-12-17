import React from 'react';
import { AuraEmblem } from '../common/AuraLogo';

/**
 * Minimal, distraction-free home hero displaying only the interactive Aura emblem
 * and the main "HELLO, I'M AURA" heading above the composer dock.
 */
export function SpatialDashboard() {
  return (
    <div className="spatial-dashboard-clean fade-up">
      <div className="spatial-hero spatial-hero--centered spatial-hero--minimal">
        <div className="studio-hero-brand">
          <AuraEmblem size={52} animated={false} interactive />
        </div>

        <h1 className="spatial-hero-title">
          <span className="hero-greeting-white">HELLO, I&apos;M </span>
          <span className="hero-aura-accent">AURA</span>
        </h1>
      </div>
    </div>
  );
}
