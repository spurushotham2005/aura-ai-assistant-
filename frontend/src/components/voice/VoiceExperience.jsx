import React, { memo, useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeHighlight from 'rehype-highlight';
import {
  AlertCircle,
  AlertTriangle,
  ExternalLink,
  FileText,
  Globe,
  Mic,
  MicOff,
  Minimize2,
  Play,
  RotateCcw,
  Send,
  Settings,
  Square,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { AuraEmblem, AuraLogoMark } from '../common/AuraLogo';
import { AgentIcon } from '../agents/AgentIcon';
import { VoiceSettingsPanel } from '../common/VoiceSettingsPanel';
import { CitationList } from '../research/CitationList';
import {
  getLanguageDisplayName,
  getSpeakerDisplayName,
} from '../../services/voiceUtils';

export const VoiceExperience = memo(function VoiceExperience({
  voice,
  voicePrefs,
  onUpdateVoicePrefs,
  voiceCapabilities,
  agents,
  agentMap,
  selectedAgent,
  routedAgentId,
  onSelectAgent,
  attachedDocsCount,
  isStreaming,
  latestUserText,
  latestAssistantMessage,
  voiceMuted,
  onToggleAudioMute,
  onEndVoiceMode,
  onOpenVoiceSettings,
  onOpenPopout,
  onDockFromPopout,
  isPopout = false,
  reducedMotion = false,
  selectedModel = 'aura-auto',
  routedModelMeta = null,
}) {
  const [voiceSettingsOpen, setVoiceSettingsOpen] = useState(false);
  const [videoReady, setVideoReady] = useState(false);
  const [videoFailed, setVideoFailed] = useState(false);
  const [voiceSendAnim, setVoiceSendAnim] = useState(false);
  const bgVideoRef = useRef(null);
  const voiceSendTimerRef = useRef(null);

  useEffect(() => {
    const vid = bgVideoRef.current;
    if (!vid) return undefined;
    vid.defaultMuted = true;
    vid.muted = true;
    vid.loop = true;
    vid.playsInline = true;
    if (vid.readyState >= 2) {
      setVideoReady(true);
    }
    if (!reducedMotion) {
      const p = vid.play?.();
      if (p && typeof p.catch === 'function') {
        p.catch(() => {});
      }
    } else {
      vid.pause?.();
    }
    return () => {
      if (voiceSendTimerRef.current) {
        clearTimeout(voiceSendTimerRef.current);
      }
      try {
        vid.pause();
        vid.removeAttribute('src');
        vid.load();
      } catch {
        // ignore cleanup errors
      }
    };
  }, [reducedMotion]);

  const voiceState = voice.voiceState;
  const activeAgentMeta =
    selectedAgent === 'auto'
      ? (routedAgentId && agentMap[routedAgentId]) || {
          id: 'auto',
          name: 'AURA Core',
          icon: 'core',
          accent_color: 'var(--accent-cyan)',
        }
      : agentMap[selectedAgent] || {
          id: 'conversational',
          name: 'AURA Core',
          icon: 'core',
          accent_color: 'var(--accent-sky)',
        };

  const assistantAgent =
    latestAssistantMessage?.agent_id && agentMap[latestAssistantMessage.agent_id]
      ? agentMap[latestAssistantMessage.agent_id]
      : activeAgentMeta;

  const activeSpeakerName =
    voicePrefs.voiceEngine === 'browser'
      ? 'Browser Voice'
      : getSpeakerDisplayName(
          voicePrefs.sarvamSpeaker || 'auto',
          voiceCapabilities?.speakers
        );
  const activeLangCode = voice.detectedLanguage || voicePrefs.recognitionLang || 'en-IN';
  const activeLangLabel = getLanguageDisplayName(activeLangCode, voiceCapabilities?.languages);

  const stateTitle = (() => {
    switch (voiceState) {
      case 'listening':
        return 'Listening...';
      case 'thinking':
        return 'AURA is thinking...';
      case 'speaking':
        return 'AURA is speaking...';
      case 'paused':
        return voice.isMicMuted ? 'Microphone Muted' : 'Listening Paused';
      case 'error':
        return 'Voice Notice';
      case 'idle':
      default:
        return 'Ready to Talk';
    }
  })();

  const stateSubtitle = (() => {
    switch (voiceState) {
      case 'listening':
        return voicePrefs.autoListen !== false
          ? 'Automatic conversation active — speak naturally anytime.'
          : 'Speak naturally. Tap Send when finished.';
      case 'thinking':
        return voice.isTranscribing
          ? 'Transcribing speech via Sarvam Saaras v4...'
          : routedAgentId && selectedAgent === 'auto'
          ? `Routing through ${activeAgentMeta.name}...`
          : `Processing with ${activeAgentMeta.name}...`;
      case 'speaking':
        return voiceMuted
          ? 'Audio output is muted. Tap Audio Muted above to hear AURA.'
          : voicePrefs.bargeInEnabled !== false
          ? 'Speak naturally anytime to interrupt, or listen as AURA replies.'
          : 'Streaming voice via Sarvam Bulbul v4 Flash...';
      case 'paused':
        return voice.isMicMuted
          ? 'Microphone is muted. Click Unmute Mic below to continue hands-free.'
          : 'Auto-listening is turned off. Tap Start Listening or enable Auto-Listen in Settings.';
      case 'error':
        return null;
      case 'idle':
      default:
        return 'Tap Start Listening to begin speaking with AURA.';
    }
  })();

  const displayUserText = voice.interimTranscript || latestUserText;
  const displayAssistantText =
    latestAssistantMessage && !latestAssistantMessage.error
      ? latestAssistantMessage.content
      : '';

  const metrics = voice.voiceMetrics;

  const handleOpenSettings = () => {
    if (!isPopout && typeof onOpenVoiceSettings === 'function') {
      onOpenVoiceSettings();
      return;
    }
    setVoiceSettingsOpen((prev) => !prev);
  };

  return (
    <div
      className={`voice-experience-root ${isPopout ? 'voice-experience-root--popout' : ''}`}
      data-voice-state={voiceState}
      role="region"
      aria-label="AURA Voice Assistant"
    >
      {/* Exclusive Voice Assistant Background Video + Fallback Dark Canvas */}
      <div className="voice-video-stage" aria-hidden="true">
        {!videoFailed && (
          <video
            ref={bgVideoRef}
            className={`voice-bg-video ${videoReady ? 'voice-bg-video--ready' : ''}`}
            src="/assets/videos/voice-background.mp4"
            autoPlay
            loop
            muted
            playsInline
            preload="auto"
            onLoadedData={() => setVideoReady(true)}
            onCanPlay={() => setVideoReady(true)}
            onPlaying={() => setVideoReady(true)}
            onError={() => {
              setVideoFailed(true);
              setVideoReady(false);
            }}
          />
        )}
        <div className="voice-video-scrim" />
      </div>

      {/* Top HUD Bar */}
      <header className="voice-topbar">
        <div className="voice-topbar-left">
          <div className="voice-brand-pill">
            <AuraLogoMark
              size={22}
              animated={false}
              state={voice.orbState}
              showSubtitle={false}
            />
            <span className="voice-brand-tag">VOICE</span>
          </div>

          <label className="voice-agent-pill" title="Active AI Agent">
            <AgentIcon
              icon={activeAgentMeta.icon || 'sparkles'}
              size={14}
              color={activeAgentMeta.accent_color || 'var(--accent-cyan)'}
            />
            <select
              className="voice-agent-select"
              value={selectedAgent}
              disabled={isStreaming}
              onChange={(e) => onSelectAgent(e.target.value)}
              aria-label="Select AI agent for Voice Mode"
            >
              <option value="auto">Auto Router</option>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>

          {/* Active Voice & Language Status Badge */}
          <div className="glass-pill voice-meta-pill" title="Active voice persona and language">
            <Volume2 size={13} style={{ color: 'var(--accent-sky)' }} />
            <span>{activeSpeakerName}</span>
            <span className="voice-meta-sep">·</span>
            <Globe size={12} style={{ color: 'var(--accent-cyan)' }} />
            <span>{activeLangLabel}</span>
          </div>

          {attachedDocsCount > 0 && (
            <span className="voice-doc-pill" title="Attached documents remain active in Voice Mode">
              <FileText size={13} />
              <span>
                {attachedDocsCount} doc{attachedDocsCount > 1 ? 's' : ''}
              </span>
            </span>
          )}
        </div>

        <div className="voice-topbar-right">
          {metrics && (metrics.sttLatencyMs || metrics.ttsFirstAudioMs) && (
            <span
              className="voice-latency-pill hide-sm"
              title="Measured realtime STT, AI first-token, and TTS first-audio latency"
            >
              {metrics.sttLatencyMs ? `STT ${metrics.sttLatencyMs}ms` : ''}
              {metrics.aiFirstTokenMs ? ` · AI ${metrics.aiFirstTokenMs}ms` : ''}
              {metrics.ttsFirstAudioMs ? ` · Audio ${metrics.ttsFirstAudioMs}ms` : ''}
            </span>
          )}

          <button
            type="button"
            className={`glass-pill voice-util-pill ${voiceMuted ? 'glass-pill--active' : ''}`}
            onClick={() => {
              onToggleAudioMute();
              voice.unlockAudioPlayback?.();
            }}
            title={voiceMuted ? 'Unmute AURA voice output' : 'Mute AURA voice output'}
            aria-label={voiceMuted ? 'Unmute AURA voice output' : 'Mute AURA voice output'}
          >
            {voiceMuted ? <VolumeX size={14} /> : <Volume2 size={14} />}
            <span className="hide-sm">{voiceMuted ? 'Audio Muted' : 'Audio On'}</span>
          </button>

          {!isPopout && onOpenPopout && (
            <button
              type="button"
              className="glass-pill voice-util-pill"
              onClick={onOpenPopout}
              title="Open Voice Mode in a separate window"
              aria-label="Open in New Window"
            >
              <ExternalLink size={14} />
              <span className="hide-sm">Popout</span>
            </button>
          )}

          {isPopout && onDockFromPopout && (
            <button
              type="button"
              className="glass-pill voice-util-pill"
              onClick={onDockFromPopout}
              title="Return Voice Mode to main tab"
              aria-label="Dock to Main Tab"
            >
              <Minimize2 size={14} />
              <span>Dock to Tab</span>
            </button>
          )}
        </div>
      </header>

      {/* Main Centered Experience */}
      <main className="voice-center-stage">
        <div className={`voice-emblem-stage voice-emblem-stage--${voiceState}`}>
          <AuraEmblem size={isPopout ? 50 : 62} animated={false} state={voice.orbState} />
        </div>

        <div className="voice-state-block" aria-live="polite">
          <div className="voice-state-heading-row">
            {voiceState === 'listening' && (
              <div className="voice-mic-bars" aria-hidden="true">
                <span className="voice-mic-bar" />
                <span className="voice-mic-bar" />
                <span className="voice-mic-bar" />
                <span className="voice-mic-bar" />
                <span className="voice-mic-bar" />
              </div>
            )}
            <h1 className="voice-state-title gradient-title heading-cyan-highlight">
              {stateTitle}
            </h1>
          </div>

          {stateSubtitle && <p className="voice-state-subtitle">{stateSubtitle}</p>}

          {(voiceMuted || !voicePrefs.voiceEnabled) && voiceState !== 'error' && (
            <div className="voice-compat-banner voice-compat-banner--inline" role="status">
              <VolumeX size={14} />
              <span>
                {voiceMuted
                  ? 'Speaker output is muted — click Audio Muted above to hear AURA speak.'
                  : 'Spoken responses are disabled in Voice Preferences.'}
              </span>
            </div>
          )}

          {voice.audioBlockedNotice && voiceState !== 'error' && (
            <div className="voice-compat-banner voice-compat-banner--inline" role="status">
              <AlertTriangle size={14} />
              <span>{voice.audioBlockedNotice}</span>
              <button
                type="button"
                className="voice-compat-fix-btn"
                onClick={() => voice.unlockAudioPlayback?.()}
              >
                Enable Audio
              </button>
            </div>
          )}

          {voice.compatibilityNotice && (
            <div className="voice-compat-banner voice-compat-banner--inline" role="status">
              <AlertTriangle size={14} />
              <span>{voice.compatibilityNotice}</span>
            </div>
          )}

          {voiceState === 'idle' && (
            <button
              type="button"
              className="btn-cyan voice-primary-cta"
              onClick={voice.startListeningTurn}
            >
              <Mic size={16} />
              <span>Start Listening</span>
            </button>
          )}

          {voiceState === 'paused' && !voice.isMicMuted && (
            <button
              type="button"
              className="btn-cyan voice-primary-cta"
              disabled={isStreaming || voice.isSpeaking}
              onClick={voice.resumeListening}
            >
              <Play size={15} />
              <span>Start Listening</span>
            </button>
          )}

          {voiceState === 'speaking' && (
            <button
              type="button"
              className="glass-pill glass-pill--active voice-primary-cta"
              onClick={voice.interruptAndListen || voice.stopSpeaking}
            >
              <Square size={13} />
              <span>Interrupt / Stop Speaking</span>
            </button>
          )}

          {voiceState === 'error' && (
            <div className="voice-error-card" role="alert">
              <div className="voice-error-body">
                <AlertCircle size={17} />
                <span>{voice.voiceError}</span>
              </div>
              <div className="voice-error-actions">
                <button
                  type="button"
                  className="btn-cyan"
                  onClick={voice.retryListening}
                >
                  <RotateCcw size={14} />
                  <span>Retry</span>
                </button>
                <button
                  type="button"
                  className="glass-pill"
                  onClick={onEndVoiceMode}
                >
                  <span>End Voice</span>
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Live Transcription + Response Captions */}
        {(displayUserText || displayAssistantText) && (
          <div className="voice-turn-captions fade-up">
            {displayUserText && (
              <div className="voice-transcript-card glass-card">
                <span className="voice-caption-label">
                  {voice.interimTranscript ? 'Live Speech Transcript' : 'You'}
                </span>
                <p className="voice-transcript-text">{displayUserText}</p>
              </div>
            )}

            {displayAssistantText && (
              <div className="voice-response-card glass-panel">
                <div className="voice-response-header">
                  <div className="voice-response-agent">
                    <AgentIcon
                      icon={assistantAgent?.icon || 'sparkles'}
                      size={13}
                      color={assistantAgent?.accent_color || 'var(--accent-cyan)'}
                    />
                    <span>{assistantAgent?.name || 'AURA'}</span>
                    {(latestAssistantMessage?.model || routedModelMeta?.model) && (
                      <span className="msg-provider-pill">
                        {['aura-auto', 'auto', 'high', 'medium', 'low'].includes(
                          String(selectedModel || '').toLowerCase()
                        )
                          ? `${selectedModel === 'aura-auto' || selectedModel === 'auto' ? 'Auto' : selectedModel.toUpperCase()} · ${(latestAssistantMessage?.model || routedModelMeta?.model || '').split('/').pop()}`
                          : (latestAssistantMessage?.model || selectedModel).split('/').pop()}
                      </span>
                    )}
                  </div>
                  {!isStreaming && !voice.isSpeaking && voice.synthesisSupported && (
                    <button
                      type="button"
                      className="icon-btn icon-btn--xs"
                      onClick={() =>
                        voice.speakText(displayAssistantText, {
                          messageId: latestAssistantMessage?.id,
                        })
                      }
                      title="Replay response"
                      aria-label="Replay response"
                    >
                      <Volume2 size={12} />
                    </button>
                  )}
                </div>
                <div className="voice-response-scroll aura-prose">
                  {isStreaming ? (
                    <div className="voice-response-stream-text">{displayAssistantText}</div>
                  ) : (
                    <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]}>
                      {displayAssistantText}
                    </ReactMarkdown>
                  )}
                </div>
                {Array.isArray(latestAssistantMessage?.metadata?.citations) &&
                  latestAssistantMessage.metadata.citations.length > 0 && (
                    <div className="voice-citations-wrap">
                      <CitationList citations={latestAssistantMessage.metadata.citations} compact />
                    </div>
                  )}
              </div>
            )}
          </div>
        )}
      </main>

      {/* Focused Bottom Dock: Mute Mic, Optional Finish/Stop, Single Settings Control, End */}
      <footer className="voice-bottom-footer">
        <nav className="voice-control-dock glass-panel-elevated" aria-label="Voice controls">
          <div className="voice-control-slot">
            <button
              type="button"
              className={`voice-circle-btn ${
                voice.isMicMuted ? 'voice-circle-btn--muted' : 'voice-circle-btn--active'
              }`}
              onClick={voice.toggleMicMute}
              title={voice.isMicMuted ? 'Unmute microphone' : 'Mute microphone'}
              aria-label={voice.isMicMuted ? 'Unmute microphone' : 'Mute microphone'}
            >
              {voice.isMicMuted ? <MicOff size={20} /> : <Mic size={20} />}
            </button>
            <span className="voice-control-label">
              {voice.isMicMuted ? 'Unmute Mic' : 'Mute Mic'}
            </span>
          </div>

          {voice.isListening && (
            <div className="voice-control-slot">
              <button
                type="button"
                className={`voice-circle-btn aura-arrow-send ${
                  voiceSendAnim ? 'aura-arrow-send--sending' : ''
                }`}
                onClick={() => {
                  setVoiceSendAnim(true);
                  if (voiceSendTimerRef.current) clearTimeout(voiceSendTimerRef.current);
                  voiceSendTimerRef.current = setTimeout(() => setVoiceSendAnim(false), 320);
                  voice.finishRecordingTurn();
                }}
                title="Send current speech immediately"
                aria-label="Send current speech immediately"
              >
                <Send size={18} strokeWidth={2.2} className="aura-arrow-send-icon" />
              </button>
              <span className="voice-control-label">Send Now</span>
            </div>
          )}

          {voice.isSpeaking && (
            <div className="voice-control-slot">
              <button
                type="button"
                className="voice-circle-btn voice-circle-btn--speaking"
                onClick={voice.interruptAndListen || voice.stopSpeaking}
                title="Interrupt and listen immediately"
                aria-label="Interrupt speaking"
              >
                <Square size={18} />
              </button>
              <span className="voice-control-label">Stop Speaking</span>
            </div>
          )}

          <div className="voice-control-slot">
            <button
              type="button"
              className={`voice-circle-btn ${
                voiceSettingsOpen ? 'voice-circle-btn--active' : ''
              }`}
              onClick={handleOpenSettings}
              title="Settings"
              aria-label="Settings"
            >
              <Settings size={19} />
            </button>
            <span className="voice-control-label">Settings</span>
          </div>

          <div className="voice-control-slot">
            <button
              type="button"
              className="voice-circle-btn voice-circle-btn--danger"
              onClick={onEndVoiceMode}
              title="End Voice Conversation"
              aria-label="End Conversation"
            >
              <X size={21} />
            </button>
            <span className="voice-control-label">End</span>
          </div>
        </nav>
      </footer>

      {/* Popout-window fallback drawer (main tab uses the single unified SettingsModal) */}
      {isPopout && voiceSettingsOpen && (
        <div
          className="voice-settings-overlay"
          onClick={() => setVoiceSettingsOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-label="Voice Settings"
        >
          <aside
            className="voice-settings-drawer glass-panel-elevated"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="drawer-header">
              <div className="drawer-title">
                <Volume2 size={16} color="#22d3ee" />
                <span className="heading-cyan-highlight">Voice Preferences</span>
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setVoiceSettingsOpen(false)}
                aria-label="Close voice settings"
              >
                <X size={16} />
              </button>
            </div>
            <div className="voice-settings-drawer-scroll">
              <VoiceSettingsPanel
                voicePrefs={voicePrefs}
                onUpdateVoicePrefs={onUpdateVoicePrefs}
                voiceCapabilities={voiceCapabilities}
                availableVoices={voice.availableVoices}
                synthesisSupported={voice.synthesisSupported}
                onPreviewVoice={voice.previewVoice}
                isPreviewPlaying={voice.isPreviewPlaying}
                compact
              />
            </div>
          </aside>
        </div>
      )}
    </div>
  );
});