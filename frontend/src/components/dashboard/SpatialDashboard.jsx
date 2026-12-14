import React from 'react';
import { Mic, Sparkles } from 'lucide-react';
import { AuraEmblem } from '../common/AuraLogo';

const STUDIO_QUICK_CHIPS = [
  {
    label: 'Generate Artwork',
    prompt: 'Generate a futuristic galaxy with a floating golden chakra',
  },
  {
    label: 'Deep Research Brief',
    prompt: 'Run live web research and synthesize a structured brief on ',
  },
  {
    label: 'Architect & Debug',
    prompt: 'Review and architect a clean solution for ',
  },
  {
    label: 'Analyze Documents',
    prompt: 'Summarize key findings and action items from my attached documents.',
  },
];

export function SpatialDashboard({
  showSubtext = true,
  showVoiceCta = true,
  onPromptCtaClick,
  onQuickPrompt,
  onStartVoiceMode,
}) {
  return (
    <div className="spatial-dashboard-clean fade-up">
      <div className="spatial-hero spatial-hero--centered">
        <div className="studio-hero-brand">
          <AuraEmblem size={46} animated={false} />
        </div>

        <h1 className="spatial-hero-title">
          <span className="hero-greeting-white">HELLO, I&apos;M </span>
          <span className="hero-aura-accent">AURA</span>
        </h1>

        {showSubtext && (
          <p className="spatial-hero-subtitle">
            <span className="studio-hero-highlight">Intelligence Beyond Imagination.</span>{' '}
            Unified AI intelligence for research, code, documents, and voice.
          </p>
        )}

        <div className="spatial-hero-actions">
          <button
            type="button"
            className="spatial-prompt-cta spatial-prompt-cta--musicwave"
            onClick={onPromptCtaClick}
          >
            <Sparkles size={15} />
            <span>What would you like to do today?</span>
          </button>

          {showVoiceCta && onStartVoiceMode && (
            <button
              type="button"
              className="glass-pill spatial-voice-launch spatial-voice-cta--musicwave"
              onClick={onStartVoiceMode}
            >
              <Mic size={15} />
              <span>Voice Mode</span>
            </button>
          )}
        </div>

        <div className="studio-hero-chips" aria-label="Quick studio starters">
          {STUDIO_QUICK_CHIPS.map((item) => (
            <button
              key={item.label}
              type="button"
              className="studio-hero-chip"
              onClick={() => {
                if (onQuickPrompt) {
                  onQuickPrompt(item.prompt);
                } else {
                  onPromptCtaClick?.();
                }
              }}
            >
              <Sparkles size={12} style={{ color: 'var(--accent-sky)' }} />
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}