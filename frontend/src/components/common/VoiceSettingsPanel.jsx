import React, { useMemo, useState } from 'react';
import { AlertTriangle, Check, Mic, Play, Square, Volume2 } from 'lucide-react';
import {
  DEFAULT_SARVAM_VOICES,
  RECOGNITION_LANGUAGES,
  checkVoiceLanguageCompatibility,
} from '../../services/voiceUtils';

/**
 * Reusable Voice Settings panel rendered inside both SettingsModal and VoiceExperience drawer.
 */
export function VoiceSettingsPanel({
  voicePrefs,
  onUpdateVoicePrefs,
  voiceCapabilities,
  availableVoices = [],
  synthesisSupported = true,
  onPreviewVoice,
  isPreviewPlaying = false,
  compact = false,
}) {
  const [previewError, setPreviewError] = useState('');
  const [isLoadingPreview, setIsLoadingPreview] = useState(false);

  const speakersCatalog = useMemo(() => {
    const raw =
      Array.isArray(voiceCapabilities?.speakers) && voiceCapabilities.speakers.length
        ? voiceCapabilities.speakers
        : DEFAULT_SARVAM_VOICES.filter((v) => v.id !== 'auto');
    return raw;
  }, [voiceCapabilities?.speakers]);

  const languagesCatalog = useMemo(() => {
    return Array.isArray(voiceCapabilities?.languages) && voiceCapabilities.languages.length
      ? voiceCapabilities.languages
      : RECOGNITION_LANGUAGES;
  }, [voiceCapabilities?.languages]);

  const compat = useMemo(
    () =>
      checkVoiceLanguageCompatibility(
        voicePrefs.sarvamSpeaker || 'auto',
        voicePrefs.recognitionLang || 'en-IN',
        speakersCatalog
      ),
    [speakersCatalog, voicePrefs.recognitionLang, voicePrefs.sarvamSpeaker]
  );

  const pitchOffset = Number(((Number(voicePrefs.speechPitch ?? 1.0)) - 1.0).toFixed(2));
  const volumePercent = Math.round(Number(voicePrefs.speechVolume ?? 1.0) * 100);

  const handlePreview = async () => {
    if (!onPreviewVoice || isLoadingPreview) return;
    setPreviewError('');
    setIsLoadingPreview(true);
    try {
      await onPreviewVoice({
        speaker: voicePrefs.sarvamSpeaker || 'auto',
        languageCode: voicePrefs.recognitionLang || 'en-IN',
        pace: Number(voicePrefs.speechRate || 1.0),
        pitch: pitchOffset,
        volume: Number(voicePrefs.speechVolume ?? 1.0),
      });
    } catch (err) {
      setPreviewError(err?.message || 'Could not play voice preview.');
    } finally {
      setIsLoadingPreview(false);
    }
  };

  return (
    <div className={`voice-settings-panel ${compact ? 'voice-settings-panel--compact' : ''}`}>
      {/* Primary Toggles */}
      <div className="settings-row">
        <div>
          <div className="settings-label">Enable Spoken Responses</div>
          <div className="settings-hint">
            Speak AURA&apos;s responses aloud using Sarvam Bulbul v4 Flash streaming TTS.
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={Boolean(voicePrefs.voiceEnabled)}
          className={`toggle-switch ${voicePrefs.voiceEnabled ? 'toggle-switch--on' : ''}`}
          onClick={() => onUpdateVoicePrefs({ voiceEnabled: !voicePrefs.voiceEnabled })}
        >
          <span className="toggle-thumb" />
        </button>
      </div>

      <div className="settings-row">
        <div>
          <div className="settings-label">Automatic Listening Mode</div>
          <div className="settings-hint">
            Automatically start listening in Voice Mode and resume listening after AURA finishes speaking.
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={voicePrefs.autoListen !== false}
          className={`toggle-switch ${voicePrefs.autoListen !== false ? 'toggle-switch--on' : ''}`}
          onClick={() => onUpdateVoicePrefs({ autoListen: !(voicePrefs.autoListen !== false) })}
        >
          <span className="toggle-thumb" />
        </button>
      </div>

      <div className="settings-row">
        <div>
          <div className="settings-label">Allow Natural Interruptions (Barge-In)</div>
          <div className="settings-hint">
            Interrupt AURA simply by speaking while she talks (with acoustic echo protection).
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={voicePrefs.bargeInEnabled !== false}
          className={`toggle-switch ${voicePrefs.bargeInEnabled !== false ? 'toggle-switch--on' : ''}`}
          onClick={() =>
            onUpdateVoicePrefs({ bargeInEnabled: !(voicePrefs.bargeInEnabled !== false) })
          }
        >
          <span className="toggle-thumb" />
        </button>
      </div>

      <div className="settings-row">
        <div>
          <div className="settings-label">Automatic Language Detection</div>
          <div className="settings-hint">
            Detect spoken language via Saaras v4 and reply in the user&apos;s active language.
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={Boolean(voicePrefs.autoDetectLanguage)}
          className={`toggle-switch ${voicePrefs.autoDetectLanguage ? 'toggle-switch--on' : ''}`}
          onClick={() =>
            onUpdateVoicePrefs({ autoDetectLanguage: !voicePrefs.autoDetectLanguage })
          }
        >
          <span className="toggle-thumb" />
        </button>
      </div>

      <div className="settings-row">
        <div>
          <div className="settings-label">Code-Mixed Speech (Hinglish / Regional)</div>
          <div className="settings-hint">
            Enable Saaras v4 code-mix mode when blending English with Indian languages.
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={voicePrefs.sttMode === 'codemix'}
          className={`toggle-switch ${voicePrefs.sttMode === 'codemix' ? 'toggle-switch--on' : ''}`}
          onClick={() =>
            onUpdateVoicePrefs({
              sttMode: voicePrefs.sttMode === 'codemix' ? 'transcribe' : 'codemix',
            })
          }
        >
          <span className="toggle-thumb" />
        </button>
      </div>

      {/* Voice + Preview Row */}
      <div className="settings-grid-2">
        <div className="settings-field">
          <span className="settings-label">Sarvam Voice Persona</span>
          <div className="voice-select-preview-row">
            <select
              className="glass-input"
              aria-label="Sarvam Voice Persona"
              value={voicePrefs.sarvamSpeaker || 'auto'}
              onChange={(e) => onUpdateVoicePrefs({ sarvamSpeaker: e.target.value })}
              disabled={voicePrefs.voiceEngine === 'browser'}
            >
              <option value="auto">AURA AUTO (Match spoken language)</option>
              {speakersCatalog.map((sp) => (
                <option key={sp.id} value={sp.id}>
                  {sp.label}
                </option>
              ))}
            </select>
            <button
              type="button"
              className={`glass-pill voice-preview-btn ${isPreviewPlaying ? 'glass-pill--active' : ''}`}
              onClick={handlePreview}
              disabled={isLoadingPreview || voicePrefs.voiceEngine === 'browser'}
              title="Preview selected voice"
              aria-label="Preview selected voice"
            >
              {isPreviewPlaying ? <Square size={12} /> : <Play size={12} />}
              <span>{isLoadingPreview ? '...' : isPreviewPlaying ? 'Playing' : 'Preview'}</span>
            </button>
          </div>
        </div>

        <label className="settings-field">
          <span className="settings-label">Voice Language</span>
          <select
            className="glass-input"
            aria-label="Voice Language"
            value={voicePrefs.recognitionLang || 'en-IN'}
            onChange={(e) => onUpdateVoicePrefs({ recognitionLang: e.target.value })}
          >
            {languagesCatalog.map((lang) => (
              <option key={lang.code} value={lang.code}>
                {lang.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {(compat.warning || previewError) && (
        <div
          className={`voice-compat-banner ${!compat.compatible || previewError ? 'voice-compat-banner--warn' : ''}`}
          role="status"
        >
          <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 2 }} />
          <div className="voice-compat-copy">
            <span>{previewError || compat.warning}</span>
            {!compat.compatible && compat.suggestedSpeaker && (
              <button
                type="button"
                className="voice-compat-fix-btn"
                onClick={() => onUpdateVoicePrefs({ sarvamSpeaker: compat.suggestedSpeaker })}
              >
                <Check size={12} />
                <span>Switch to compatible voice</span>
              </button>
            )}
          </div>
        </div>
      )}

      {/* Sliders: Speed, Pitch, Volume */}
      <div className="settings-grid-3">
        <label className="settings-field">
          <span className="settings-label">
            Speed ({Number(voicePrefs.speechRate ?? 1.0).toFixed(2)}x)
          </span>
          <input
            type="range"
            min="0.6"
            max="1.6"
            step="0.05"
            value={voicePrefs.speechRate ?? 1.0}
            onChange={(e) => onUpdateVoicePrefs({ speechRate: Number(e.target.value) })}
          />
        </label>

        <label className="settings-field">
          <span className="settings-label">
            Pitch ({pitchOffset >= 0 ? `+${pitchOffset.toFixed(2)}` : pitchOffset.toFixed(2)})
          </span>
          <input
            type="range"
            min="0.5"
            max="1.5"
            step="0.05"
            value={voicePrefs.speechPitch ?? 1.0}
            onChange={(e) => onUpdateVoicePrefs({ speechPitch: Number(e.target.value) })}
          />
        </label>

        <label className="settings-field">
          <span className="settings-label">Volume ({volumePercent}%)</span>
          <input
            type="range"
            min="0"
            max="1"
            step="0.05"
            value={voicePrefs.speechVolume ?? 1.0}
            onChange={(e) => onUpdateVoicePrefs({ speechVolume: Number(e.target.value) })}
          />
        </label>
      </div>

      {/* Engine + VAD Sensitivity */}
      <div className="settings-grid-2">
        <label className="settings-field">
          <span className="settings-label">Silence / Pause Threshold</span>
          <select
            className="glass-input"
            value={String(voicePrefs.silenceTimeoutMs || 750)}
            onChange={(e) => onUpdateVoicePrefs({ silenceTimeoutMs: Number(e.target.value) })}
          >
            <option value="550">Ultra-Fast (550 ms)</option>
            <option value="750">Responsive Balanced (750 ms)</option>
            <option value="1200">Relaxed / Long Pauses (1200 ms)</option>
          </select>
        </label>

        <label className="settings-field">
          <span className="settings-label">Voice Engine</span>
          <select
            className="glass-input"
            value={voicePrefs.voiceEngine || 'sarvam'}
            onChange={(e) => onUpdateVoicePrefs({ voiceEngine: e.target.value })}
          >
            <option value="sarvam">
              Sarvam AI ({voiceCapabilities?.sarvam_configured ? 'Realtime Saaras v4 + Bulbul v4' : 'Key Missing'})
            </option>
            <option value="browser">Browser Web Speech Fallback</option>
          </select>
        </label>
      </div>

      {voicePrefs.voiceEngine === 'browser' && (
        <label className="settings-field">
          <span className="settings-label">Browser System Voice</span>
          <select
            className="glass-input"
            value={voicePrefs.selectedVoiceURI || ''}
            onChange={(e) => onUpdateVoicePrefs({ selectedVoiceURI: e.target.value })}
            disabled={!synthesisSupported}
          >
            <option value="">Default browser voice</option>
            {availableVoices.map((v) => (
              <option key={v.voiceURI} value={v.voiceURI}>
                {v.name} ({v.lang})
              </option>
            ))}
          </select>
        </label>
      )}
    </div>
  );
}
