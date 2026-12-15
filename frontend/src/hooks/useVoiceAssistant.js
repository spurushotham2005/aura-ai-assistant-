import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, buildVoiceWebSocketUrl } from '../services/api';
import {
  buildVoiceSummaryText,
  cleanTextForSpeech,
  downsampleToInt16PCM,
  encodeInt16PCMToWavBlob,
  extractSpeakableSentenceChunks,
  getSpeechRecognitionConstructor,
  isMediaRecorderSupported,
  isSpeechRecognitionSupported,
  isSpeechSynthesisSupported,
  mapRecognitionError,
  parseWavPcmChunk,
  resolveVoiceState,
} from '../services/voiceUtils';

const PREVIEW_GREETINGS = {
  'en-IN': 'Hello! I am AURA, ready for smooth, natural conversations.',
  'hi-IN': 'नमस्ते! मैं ओरा हूँ, आपकी आवाज़ में सहायता करने के लिए तैयार हूँ।',
  'gu-IN': 'નમસ્તે! હું ઓરા છું, તમારી સાથે સહજ વાતચીત કરવા તૈયાર છું.',
  'te-IN': 'నమస్కారం! నేను ఆరా, మీతో మాట్లాడటానికి సిద్ధంగా ఉన్నాను.',
  'ta-IN': 'வணக்கம்! நான் ஆரா, உங்களுடன் பேசத் தயாராக இருக்கிறேன்.',
  'kn-IN': 'ನಮಸ್ಕಾರ! ನಾನು ಆರ, ನಿಮ್ಮೊಂದಿಗೆ ಮಾತನಾಡಲು ಸಿದ್ಧವಾಗಿದ್ದೇನೆ.',
  'mr-IN': 'नमस्कार! मी ऑरा आहे, तुमच्याशी संवाद साधण्यासाठी तयार आहे.',
  'bn-IN': 'নমস্কার! আমি অরা, আপনার সাথে কথা বলার জন্য প্রস্তুত।',
  'pa-IN': 'ਸਤ ਸ੍ਰੀ ਅਕਾਲ! ਮੈਂ ਔਰਾ ਹਾਂ, ਤੁਹਾਡੀ ਮਦਦ ਕਰਨ ਲਈ ਤਿਆਰ ਹਾਂ।',
  'ml-IN': 'നമസ്കാരം! ഞാൻ ഓറ ആണ്, സംസാരിക്കാൻ തയ്യാറാണ്.',
  'od-IN': 'ନମସ୍କାର! ମୁଁ ଓରା, ଆପଣଙ୍କ ସହିତ କଥା ହେବାକୁ ପ୍ରସ୍ତୁତ।',
};

function logVoicePerf(stage, detail = {}) {
  try {
    console.info('[AURA Voice Perf]', stage, detail);
  } catch {
    // ignore environments without console.info
  }
}

/**
 * Low-latency full-duplex Voice Assistant controller:
 * - Pre-warmed Sarvam Realtime STT WebSocket (saaras:v4, 16kHz PCM + VAD signals)
 * - Automatic WAV REST fallback if WS flush stalls or drops
 * - Pre-warmed Sarvam Streaming TTS WebSocket (bulbul:v4-flash WAV chunks)
 * - Zero-stuck state machine: IDLE -> LISTENING -> PROCESSING -> SPEAKING -> LISTENING
 * - Echo-protected barge-in interruption + developer console latency telemetry
 */
export function useVoiceAssistant({
  voicePrefs,
  isStreaming,
  sarvamVoiceReady = false,
  responseMode = 'backend',
  onTranscriptUpdate,
  onVoiceTurnReady,
  onInterruptAssistant,
  onNotify,
}) {
  const [isListening, setIsListening] = useState(false);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [isSynthesizingSpeech, setIsSynthesizingSpeech] = useState(false);
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [isPreviewPlaying, setIsPreviewPlaying] = useState(false);
  const [speakingMessageId, setSpeakingMessageId] = useState(null);
  const [voiceModeActive, setVoiceModeActive] = useState(false);
  const [voiceModePaused, setVoiceModePaused] = useState(false);
  const [isMicMuted, setIsMicMuted] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [voiceError, setVoiceError] = useState('');
  const [audioBlockedNotice, setAudioBlockedNotice] = useState('');
  const [micLevel, setMicLevel] = useState(0);
  const [voiceMetrics, setVoiceMetrics] = useState(null);
  const [detectedLanguage, setDetectedLanguage] = useState(voicePrefs.recognitionLang || 'en-IN');
  const [compatibilityNotice, setCompatibilityNotice] = useState('');
  const [availableVoices, setAvailableVoices] = useState([]);

  const mediaRecorderSupported = useMemo(() => isMediaRecorderSupported(), []);
  const browserRecognitionSupported = useMemo(() => isSpeechRecognitionSupported(), []);
  const browserSynthesisSupported = useMemo(() => isSpeechSynthesisSupported(), []);
  const sarvamActive = useMemo(
    () => (voicePrefs.voiceEngine || 'sarvam') === 'sarvam' && sarvamVoiceReady && responseMode === 'backend',
    [responseMode, sarvamVoiceReady, voicePrefs.voiceEngine]
  );

  const recognitionSupported = sarvamActive ? mediaRecorderSupported : browserRecognitionSupported;
  const synthesisSupported = sarvamActive ? true : browserSynthesisSupported;

  // Mutable state refs
  const prefsRef = useRef(voicePrefs);
  prefsRef.current = voicePrefs;
  const isStreamingRef = useRef(isStreaming);
  isStreamingRef.current = isStreaming;
  const voiceModeActiveRef = useRef(false);
  const isMicMutedRef = useRef(false);
  const isSpeakingRef = useRef(false);
  const listeningLoopRef = useRef(false);
  const sarvamActiveRef = useRef(sarvamActive);
  sarvamActiveRef.current = sarvamActive;

  // Audio capture & adaptive VAD refs
  const micStreamRef = useRef(null);
  const captureCtxRef = useRef(null);
  const processorNodeRef = useRef(null);
  const preRollRef = useRef([]);
  const utterancePcmRef = useRef([]);
  const noiseFloorRef = useRef(0.003);
  const lastMicUiMsRef = useRef(0);
  const speechActiveRef = useRef(false);
  const speechHitFramesRef = useRef(0);
  const utteranceStartMsRef = useRef(0);
  const lastVoiceMsRef = useRef(0);
  const aiTurnStartMsRef = useRef(0);
  const bargeFramesRef = useRef(0);
  const speechStartedAtMsRef = useRef(0);

  // Sarvam STT WebSocket & watchdog refs
  const sttWsRef = useRef(null);
  const sttReadyRef = useRef(false);
  const sttConnectingRef = useRef(false);
  const sttConnectAttemptRef = useRef(0);
  const sttOpenedAtMsRef = useRef(0);
  const sttPendingAudioRef = useRef([]);
  const sttTranscriptRef = useRef('');
  const sttLangRef = useRef(voicePrefs.recognitionLang || 'en-IN');
  const sttAwaitingFinalRef = useRef(false);
  const sttLastDataMsRef = useRef(0);
  const sttFlushRequestedAtRef = useRef(0);
  const sttFlushTimerRef = useRef(null);
  const sttPingTimerRef = useRef(null);
  const detectedLangRef = useRef(voicePrefs.recognitionLang || 'en-IN');

  // Web Speech fallback refs
  const recognitionRef = useRef(null);
  const manualStopRecRef = useRef(false);
  const browserTranscriptRef = useRef('');
  const browserTtsTimerRef = useRef(null);

  // Streaming TTS WebSocket & Web Audio playback scheduler refs
  const playbackCtxRef = useRef(null);
  const masterGainRef = useRef(null);
  const playbackAnalyserRef = useRef(null);
  const analyserDataRef = useRef(null);
  const activeSourcesRef = useRef(new Set());
  const nextPlayTimeRef = useRef(0);
  const ttsWsRef = useRef(null);
  const ttsConnectingRef = useRef(false);
  const ttsConnectAttemptRef = useRef(0);
  const ttsStreamOpenRef = useRef(false);
  const ttsPendingMsgsRef = useRef([]);
  const ttsTokenBufferRef = useRef('');
  const ttsTotalSentCharsRef = useRef(0);
  const ttsSentAnyTextRef = useRef(false);
  const ttsStreamFinalRef = useRef(false);
  const ttsFlushSentRef = useRef(false);
  const ttsWsFailedRef = useRef(false);
  const ttsDecodingCountRef = useRef(0);
  const ttsAudioChunksReceivedRef = useRef(0);
  const ttsBufferedSpeechTextRef = useRef('');
  const ttsMessageIdRef = useRef(null);
  const ttsWatchdogRef = useRef(null);
  const speechGenRef = useRef(0);
  const previewAudioRef = useRef(null);
  const simpleAudioRef = useRef(null);
  const htmlAudioQueueRef = useRef([]);
  const htmlAudioPlayingRef = useRef(false);

  // Latency measurement timestamps
  const turnPerfRef = useRef({
    speechEndMs: 0,
    sttDoneMs: 0,
    sttLatencyMs: 0,
    aiStartMs: 0,
    aiFirstTokenMs: 0,
    ttsFirstAudioMs: 0,
  });

  // Callback refs
  const onTranscriptUpdateRef = useRef(onTranscriptUpdate);
  onTranscriptUpdateRef.current = onTranscriptUpdate;
  const onVoiceTurnReadyRef = useRef(onVoiceTurnReady);
  onVoiceTurnReadyRef.current = onVoiceTurnReady;
  const onInterruptAssistantRef = useRef(onInterruptAssistant);
  onInterruptAssistantRef.current = onInterruptAssistant;
  const onNotifyRef = useRef(onNotify);
  onNotifyRef.current = onNotify;

  useEffect(() => {
    if (!browserSynthesisSupported) return undefined;
    const syncVoices = () => {
      try {
        setAvailableVoices(window.speechSynthesis.getVoices() || []);
      } catch {
        setAvailableVoices([]);
      }
    };
    syncVoices();
    window.speechSynthesis.addEventListener?.('voiceschanged', syncVoices);
    return () => window.speechSynthesis.removeEventListener?.('voiceschanged', syncVoices);
  }, [browserSynthesisSupported]);

  // Live volume adjustment via GainNode
  useEffect(() => {
    if (masterGainRef.current && playbackCtxRef.current) {
      const vol = voicePrefs.muted ? 0 : Math.max(0, Math.min(1, Number(voicePrefs.speechVolume ?? 1.0)));
      masterGainRef.current.gain.setTargetAtTime(vol, playbackCtxRef.current.currentTime, 0.02);
    }
    if (simpleAudioRef.current) {
      simpleAudioRef.current.volume = voicePrefs.muted
        ? 0
        : Math.max(0, Math.min(1, Number(voicePrefs.speechVolume ?? 1.0)));
    }
  }, [voicePrefs.muted, voicePrefs.speechVolume]);

  const clearVoiceError = useCallback(() => {
    setVoiceError('');
    setAudioBlockedNotice('');
  }, []);

  const ensurePlaybackCtx = useCallback(() => {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!playbackCtxRef.current || playbackCtxRef.current.state === 'closed') {
      const ctx = new AudioCtx();
      const gain = ctx.createGain();
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      const p = prefsRef.current;
      gain.gain.value = p.muted ? 0 : Math.max(0, Math.min(1, Number(p.speechVolume ?? 1.0)));
      gain.connect(analyser);
      analyser.connect(ctx.destination);
      playbackCtxRef.current = ctx;
      masterGainRef.current = gain;
      playbackAnalyserRef.current = analyser;
      analyserDataRef.current = new Uint8Array(analyser.fftSize);
      nextPlayTimeRef.current = ctx.currentTime;
    }
    if (playbackCtxRef.current.state === 'suspended') {
      playbackCtxRef.current.resume().catch(() => {});
    }
    return playbackCtxRef.current;
  }, []);

  const unlockAudioPlayback = useCallback(async () => {
    setAudioBlockedNotice('');
    const ctx = ensurePlaybackCtx();
    if (ctx && ctx.state === 'suspended') {
      try {
        await ctx.resume();
      } catch {
        // ignore
      }
    }
    if (simpleAudioRef.current && simpleAudioRef.current.paused) {
      try {
        await simpleAudioRef.current.play();
      } catch {
        // ignore
      }
    }
  }, [ensurePlaybackCtx]);

  const closeSttWs = useCallback(() => {
    sttConnectAttemptRef.current += 1;
    sttConnectingRef.current = false;
    if (sttFlushTimerRef.current) {
      clearTimeout(sttFlushTimerRef.current);
      sttFlushTimerRef.current = null;
    }
    if (sttPingTimerRef.current) {
      clearInterval(sttPingTimerRef.current);
      sttPingTimerRef.current = null;
    }
    sttReadyRef.current = false;
    sttAwaitingFinalRef.current = false;
    sttPendingAudioRef.current = [];
    const ws = sttWsRef.current;
    sttWsRef.current = null;
    if (ws) {
      try {
        ws.onopen = null;
        ws.onclose = null;
        ws.onerror = null;
        ws.onmessage = null;
        if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
          ws.close(1000, 'STT closed');
        }
      } catch {
        // ignore
      }
    }
  }, []);

  const stopMicPipeline = useCallback(() => {
    listeningLoopRef.current = false;
    speechActiveRef.current = false;
    speechHitFramesRef.current = 0;
    bargeFramesRef.current = 0;
    preRollRef.current = [];
    utterancePcmRef.current = [];
    closeSttWs();

    if (processorNodeRef.current) {
      try {
        processorNodeRef.current.disconnect();
        processorNodeRef.current.onaudioprocess = null;
      } catch {
        // ignore
      }
      processorNodeRef.current = null;
    }
    if (captureCtxRef.current) {
      try {
        captureCtxRef.current.close();
      } catch {
        // ignore
      }
      captureCtxRef.current = null;
    }
    if (micStreamRef.current) {
      try {
        micStreamRef.current.getTracks().forEach((t) => t.stop());
      } catch {
        // ignore
      }
      micStreamRef.current = null;
    }
    if (recognitionRef.current) {
      try {
        manualStopRecRef.current = true;
        recognitionRef.current.stop();
      } catch {
        // ignore
      }
      recognitionRef.current = null;
    }
    setIsListening(false);
    setMicLevel(0);
    setInterimTranscript('');
  }, [closeSttWs]);

  const stopSpeaking = useCallback(() => {
    speechGenRef.current += 1;
    bargeFramesRef.current = 0;
    if (ttsWatchdogRef.current) {
      clearTimeout(ttsWatchdogRef.current);
      ttsWatchdogRef.current = null;
    }
    if (browserTtsTimerRef.current) {
      clearTimeout(browserTtsTimerRef.current);
      browserTtsTimerRef.current = null;
    }
    ttsTokenBufferRef.current = '';
    ttsTotalSentCharsRef.current = 0;
    ttsPendingMsgsRef.current = [];
    ttsSentAnyTextRef.current = false;
    ttsStreamFinalRef.current = false;
    ttsFlushSentRef.current = false;
    ttsWsFailedRef.current = false;
    ttsDecodingCountRef.current = 0;
    ttsAudioChunksReceivedRef.current = 0;
    ttsBufferedSpeechTextRef.current = '';
    ttsMessageIdRef.current = null;
    ttsConnectAttemptRef.current += 1;
    ttsConnectingRef.current = false;
    ttsStreamOpenRef.current = false;

    for (const url of htmlAudioQueueRef.current.splice(0)) {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // ignore
      }
    }
    htmlAudioPlayingRef.current = false;

    for (const src of activeSourcesRef.current) {
      try {
        src.onended = null;
        src.stop();
        src.disconnect();
      } catch {
        // ignore
      }
    }
    activeSourcesRef.current.clear();

    if (playbackCtxRef.current) {
      nextPlayTimeRef.current = playbackCtxRef.current.currentTime;
    }

    const ws = ttsWsRef.current;
    ttsWsRef.current = null;
    if (ws) {
      try {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: 'cancel' }));
        }
        ws.onopen = null;
        ws.onclose = null;
        ws.onerror = null;
        ws.onmessage = null;
        ws.close(1000, 'Stopped speech');
      } catch {
        // ignore
      }
    }

    if (simpleAudioRef.current) {
      try {
        simpleAudioRef.current.onended = null;
        simpleAudioRef.current.onerror = null;
        simpleAudioRef.current.pause();
        if (simpleAudioRef.current.src?.startsWith('blob:')) {
          URL.revokeObjectURL(simpleAudioRef.current.src);
        }
        simpleAudioRef.current.src = '';
      } catch {
        // ignore
      }
      simpleAudioRef.current = null;
    }

    if (browserSynthesisSupported) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
    }

    isSpeakingRef.current = false;
    setIsSynthesizingSpeech(false);
    setIsSpeaking(false);
    setSpeakingMessageId(null);
  }, [browserSynthesisSupported]);

  // Enter LISTENING state and keep STT WebSocket pre-warmed (0ms connect overhead when user speaks)
  const warmSttSocketRef = useRef(null);

  const enterListeningState = useCallback(() => {
    if (!voiceModeActiveRef.current || isMicMutedRef.current) {
      listeningLoopRef.current = false;
      setIsListening(false);
      return;
    }
    speechActiveRef.current = false;
    speechHitFramesRef.current = 0;
    bargeFramesRef.current = 0;
    sttTranscriptRef.current = '';
    sttLastDataMsRef.current = 0;
    utterancePcmRef.current = [];
    listeningLoopRef.current = true;
    setVoiceModePaused(false);
    setIsTranscribing(false);
    setInterimTranscript('');
    setIsListening(true);
    warmSttSocketRef.current?.();
  }, []);

  const completeUtteranceTurn = useCallback(
    (overrideTranscript = null, overrideLang = null) => {
      if (!sttAwaitingFinalRef.current && overrideTranscript === null) {
        return;
      }
      sttAwaitingFinalRef.current = false;
      const finalTranscript = (overrideTranscript ?? sttTranscriptRef.current).trim();
      const resolvedLang = overrideLang || detectedLangRef.current || prefsRef.current.recognitionLang || 'en-IN';
      const sttLatency = Math.max(
        1,
        Math.round(performance.now() - (sttFlushRequestedAtRef.current || performance.now()))
      );
      closeSttWs();
      utterancePcmRef.current = [];
      setIsTranscribing(false);
      speechActiveRef.current = false;
      speechHitFramesRef.current = 0;
      bargeFramesRef.current = 0;

      if (!finalTranscript) {
        setInterimTranscript('');
        if (voiceModeActiveRef.current && !isMicMutedRef.current && prefsRef.current.autoListen !== false) {
          enterListeningState();
        }
        return;
      }

      aiTurnStartMsRef.current = performance.now();
      turnPerfRef.current = {
        speechEndMs: sttFlushRequestedAtRef.current || performance.now(),
        sttDoneMs: performance.now(),
        sttLatencyMs: sttLatency,
        aiStartMs: performance.now(),
        aiFirstTokenMs: 0,
        ttsFirstAudioMs: 0,
      };
      setVoiceMetrics((prev) => ({
        ...(prev || {}),
        sttLatencyMs: sttLatency,
      }));
      logVoicePerf('stt_complete', {
        sttLatencyMs: sttLatency,
        languageCode: resolvedLang,
        charCount: finalTranscript.length,
      });

      setInterimTranscript(finalTranscript);
      onTranscriptUpdateRef.current?.(finalTranscript);
      listeningLoopRef.current = false;
      setIsListening(false);
      onVoiceTurnReadyRef.current?.(finalTranscript, {
        sttLatencyMs: sttLatency,
        languageCode: resolvedLang,
      });
    },
    [closeSttWs, enterListeningState]
  );

  // Automatic 1-shot WAV REST fallback if WS STT drops or exceeds 2.2s flush deadline
  const runWavSttFallback = useCallback(
    async (pcmChunksSnapshot) => {
      if (!pcmChunksSnapshot || pcmChunksSnapshot.length === 0) {
        completeUtteranceTurn('');
        return;
      }
      logVoicePerf('stt_fallback_wav', { frames: pcmChunksSnapshot.length });
      const p = prefsRef.current;
      const wavBlob = encodeInt16PCMToWavBlob(pcmChunksSnapshot, 16000);
      try {
        const res = await Promise.race([
          api.transcribeVoiceAudio(wavBlob, {
            filename: 'aura-utterance.wav',
            languageCode: p.autoDetectLanguage ? 'unknown' : p.recognitionLang || 'en-IN',
            mode: p.sttMode || 'transcribe',
          }),
          new Promise((_, rej) => setTimeout(() => rej(new Error('Speech recognition timed out.')), 7500)),
        ]);
        const txt = String(res?.transcript || '').trim();
        const lang = String(res?.language_code || '').trim();
        if (lang && lang !== 'unknown') {
          detectedLangRef.current = lang;
          setDetectedLanguage(lang);
        }
        completeUtteranceTurn(txt, lang || null);
      } catch (err) {
        const msg = err?.message || 'Speech recognition timed out or failed.';
        setIsTranscribing(false);
        sttAwaitingFinalRef.current = false;
        setVoiceError(msg);
        onNotifyRef.current?.(msg, 'error');
      }
    },
    [completeUtteranceTurn]
  );

  const openSarvamSttSocket = useCallback(
    (utteranceGen = speechGenRef.current) => {
      if (!sarvamActiveRef.current) return null;
      const existing = sttWsRef.current;
      if (
        existing &&
        (existing.readyState === WebSocket.OPEN || existing.readyState === WebSocket.CONNECTING)
      ) {
        const idleAgeMs = sttOpenedAtMsRef.current ? performance.now() - sttOpenedAtMsRef.current : 0;
        if (!speechActiveRef.current && idleAgeMs > 20000) {
          closeSttWs();
        } else {
          return existing;
        }
      }
      if (sttConnectingRef.current) {
        return null;
      }

      closeSttWs();

      const attemptId = ++sttConnectAttemptRef.current;
      sttConnectingRef.current = true;
      const p = prefsRef.current;
      const langParam = p.autoDetectLanguage ? 'unknown' : p.recognitionLang || 'en-IN';
      sttTranscriptRef.current = '';
      sttLangRef.current = p.recognitionLang || 'en-IN';

      const attachSocket = (wsUrl) => {
        const ws = new WebSocket(wsUrl);
        ws.binaryType = 'arraybuffer';
        sttWsRef.current = ws;
        sttOpenedAtMsRef.current = performance.now();

        ws.onopen = () => {
          if (sttWsRef.current !== ws || speechGenRef.current !== utteranceGen) {
            ws.close();
            return;
          }
          sttReadyRef.current = true;
          sttOpenedAtMsRef.current = performance.now();
          const queued = sttPendingAudioRef.current.splice(0);
          for (const buf of queued) {
            if (ws.readyState === WebSocket.OPEN) {
              ws.send(buf);
            }
          }
          if (sttPingTimerRef.current) clearInterval(sttPingTimerRef.current);
          sttPingTimerRef.current = setInterval(() => {
            if (ws.readyState === WebSocket.OPEN) {
              try {
                ws.send(JSON.stringify({ type: 'ping' }));
              } catch {
                // ignore
              }
            }
          }, 12000);
        };

        ws.onmessage = (evt) => {
          if (sttWsRef.current !== ws) return;
          let msg;
          try {
            msg = JSON.parse(evt.data);
          } catch {
            return;
          }

          if (msg.type === 'pong' || msg.type === 'ready') return;

          if (msg.type === 'events') {
            const sig = msg.data?.signal_type;
            if (sig === 'END_SPEECH' && speechActiveRef.current) {
              const sinceLastVoice = performance.now() - lastVoiceMsRef.current;
              const breathPauseGuardMs = Math.min(480, Math.round(Number(prefsRef.current.silenceTimeoutMs || 750) * 0.65));
              if (sinceLastVoice >= breathPauseGuardMs && performance.now() - utteranceStartMsRef.current >= 360) {
                finalizeSttUtterance();
              }
            }
            return;
          }

          if (msg.type === 'data') {
            if (!speechActiveRef.current && !sttAwaitingFinalRef.current) {
              return;
            }
            const chunkText = String(msg.data?.transcript || '').trim();
            const lang = String(msg.data?.language_code || '').trim();
            if (lang && lang !== 'unknown') {
              sttLangRef.current = lang;
              detectedLangRef.current = lang;
              setDetectedLanguage(lang);
            }
            if (chunkText) {
              sttLastDataMsRef.current = performance.now();
              sttTranscriptRef.current = sttTranscriptRef.current
                ? `${sttTranscriptRef.current} ${chunkText}`.trim()
                : chunkText;
              setInterimTranscript(sttTranscriptRef.current);
            }
            if (sttAwaitingFinalRef.current && (chunkText || sttTranscriptRef.current)) {
              if (sttFlushTimerRef.current) {
                clearTimeout(sttFlushTimerRef.current);
                sttFlushTimerRef.current = null;
              }
              completeUtteranceTurn();
            }
            return;
          }

          if (msg.type === 'error') {
            const pcmSnap = [...utterancePcmRef.current];
            const wasAwaiting = sttAwaitingFinalRef.current;
            closeSttWs();
            if (wasAwaiting && pcmSnap.length > 0) {
              runWavSttFallback(pcmSnap);
            } else {
              const errMsg = msg.message || 'Sarvam realtime speech recognition error.';
              setVoiceError(errMsg);
              onNotifyRef.current?.(errMsg, 'error');
              setIsTranscribing(false);
              setIsListening(false);
            }
          }
        };

        ws.onerror = () => {
          if (sttWsRef.current !== ws) return;
          const pcmSnap = [...utterancePcmRef.current];
          const wasAwaiting = sttAwaitingFinalRef.current;
          closeSttWs();
          if (wasAwaiting && pcmSnap.length > 0) {
            runWavSttFallback(pcmSnap);
          }
        };

        ws.onclose = () => {
          if (sttWsRef.current !== ws) return;
          const pcmSnap = [...utterancePcmRef.current];
          const wasAwaiting = sttAwaitingFinalRef.current;
          closeSttWs();
          if (wasAwaiting) {
            if (sttTranscriptRef.current.trim()) {
              completeUtteranceTurn();
            } else if (pcmSnap.length > 0) {
              runWavSttFallback(pcmSnap);
            } else {
              completeUtteranceTurn('');
            }
            return;
          }
          // If idle listening connection expired quietly, transparently re-warm
          if (voiceModeActiveRef.current && listeningLoopRef.current && !isMicMutedRef.current) {
            setTimeout(() => {
              if (voiceModeActiveRef.current && listeningLoopRef.current && !isMicMutedRef.current) {
                openSarvamSttSocket(speechGenRef.current);
              }
            }, 250);
          }
        };

        return ws;
      };

      (async () => {
        try {
          const ticketRes = await api.createVoiceWsTicket('stt');
          if (sttConnectAttemptRef.current !== attemptId || !sarvamActiveRef.current) {
            return;
          }
          const ticket = String(ticketRes?.ticket || '').trim();
          if (!ticket) {
            throw new Error('Could not obtain a secure voice session ticket.');
          }
          sttConnectingRef.current = false;
          const wsUrl = buildVoiceWebSocketUrl('/api/voice/ws/stt', {
            ticket,
            language_code: langParam,
            mode: p.sttMode || 'transcribe',
            vad_signals: 'true',
            high_vad_sensitivity: 'true',
            sample_rate: '16000',
          });
          attachSocket(wsUrl);
        } catch (err) {
          if (sttConnectAttemptRef.current !== attemptId) {
            return;
          }
          sttConnectingRef.current = false;
          const errCode = String(err?.code || '');
          const pcmSnap = [...utterancePcmRef.current];
          const wasAwaiting = sttAwaitingFinalRef.current;
          if (wasAwaiting && pcmSnap.length > 0 && errCode !== 'SARVAM_NOT_CONFIGURED' && err?.status !== 401) {
            runWavSttFallback(pcmSnap);
            return;
          }
          const errMsg =
            errCode === 'SARVAM_NOT_CONFIGURED'
              ? err?.message || 'Sarvam voice is unavailable because SARVAM_API_KEY is not configured.'
              : err?.message || 'Could not authenticate realtime speech stream.';
          setVoiceError(errMsg);
          onNotifyRef.current?.(errMsg, 'error');
        }
      })();

      return null;
    },
    [closeSttWs, completeUtteranceTurn, runWavSttFallback] // eslint-disable-line react-hooks/exhaustive-deps
  );

  warmSttSocketRef.current = () => openSarvamSttSocket(speechGenRef.current);

  const finalizeSttUtterance = useCallback(
    ({ force = false } = {}) => {
      if (!speechActiveRef.current && !force) return;
      speechActiveRef.current = false;
      speechHitFramesRef.current = 0;
      bargeFramesRef.current = 0;
      listeningLoopRef.current = false;

      const pcmSnap = utterancePcmRef.current.length > 0 ? [...utterancePcmRef.current] : [...preRollRef.current];
      let totalSamples = 0;
      let peakSample = 0;
      for (const chunk of pcmSnap) {
        totalSamples += chunk.length;
        for (let i = 0; i < chunk.length; i += 8) {
          const abs = Math.abs(chunk[i]);
          if (abs > peakSample) peakSample = abs;
        }
      }

      // Discard tiny silence/click bursts cleanly without stalling in "Transcribing..."
      if (!force && !sttTranscriptRef.current.trim() && (totalSamples < 2400 || peakSample < 120)) {
        sttAwaitingFinalRef.current = false;
        utterancePcmRef.current = [];
        setIsTranscribing(false);
        enterListeningState();
        return;
      }

      if (pcmSnap.length === 0 && !sttTranscriptRef.current.trim()) {
        sttAwaitingFinalRef.current = true;
        completeUtteranceTurn('');
        return;
      }

      sttAwaitingFinalRef.current = true;
      setIsListening(false);
      setIsTranscribing(true);
      sttFlushRequestedAtRef.current = performance.now();

      const ws = sttWsRef.current;
      if (ws && ws.readyState === WebSocket.OPEN && sttReadyRef.current) {
        try {
          const queued = sttPendingAudioRef.current.splice(0);
          for (const buf of queued) ws.send(buf);
          ws.send(JSON.stringify({ type: 'flush' }));
        } catch {
          // fallback handled by timer below
        }
      } else if (pcmSnap.length > 0) {
        runWavSttFallback(pcmSnap);
        return;
      }

      if (sttFlushTimerRef.current) clearTimeout(sttFlushTimerRef.current);
      const hasFreshData =
        Boolean(sttTranscriptRef.current.trim()) &&
        sttLastDataMsRef.current >= lastVoiceMsRef.current - 200;

      sttFlushTimerRef.current = setTimeout(() => {
        sttFlushTimerRef.current = null;
        if (!sttAwaitingFinalRef.current) return;
        if (sttTranscriptRef.current.trim()) {
          completeUtteranceTurn();
        } else {
          runWavSttFallback(pcmSnap);
        }
      }, hasFreshData ? 120 : 2200);
    },
    [completeUtteranceTurn, enterListeningState, runWavSttFallback]
  );

  const startContinuousMicCapture = useCallback(async () => {
    if (!voiceModeActiveRef.current || isMicMutedRef.current) return;

    if (!sarvamActiveRef.current) {
      const SpeechRec = getSpeechRecognitionConstructor();
      if (!SpeechRec) {
        setVoiceError('Speech recognition is unavailable. Enable Sarvam AI or switch to Chrome.');
        return;
      }
      try {
        manualStopRecRef.current = false;
        const rec = new SpeechRec();
        rec.lang = prefsRef.current.recognitionLang || 'en-IN';
        rec.continuous = false;
        rec.interimResults = true;
        browserTranscriptRef.current = '';
        rec.onstart = () => {
          setIsListening(true);
          setVoiceModePaused(false);
        };
        rec.onresult = (event) => {
          let finalPart = '';
          let interimPart = '';
          for (let i = 0; i < event.results.length; i++) {
            const t = event.results[i][0]?.transcript || '';
            if (event.results[i].isFinal) finalPart += t;
            else interimPart += t;
          }
          const combined = `${finalPart}${interimPart}`.trim();
          browserTranscriptRef.current = finalPart.trim() || combined;
          setInterimTranscript(combined);
          if (combined) onTranscriptUpdateRef.current?.(combined);
        };
        rec.onerror = (event) => {
          if (event.error === 'no-speech' && voiceModeActiveRef.current && prefsRef.current.autoListen !== false) {
            return;
          }
          const msg = mapRecognitionError(event.error);
          if (msg) setVoiceError(msg);
          setIsListening(false);
        };
        rec.onend = () => {
          recognitionRef.current = null;
          setIsListening(false);
          const text = browserTranscriptRef.current.trim();
          if (manualStopRecRef.current) return;
          if (text) {
            onVoiceTurnReadyRef.current?.(text);
          } else if (voiceModeActiveRef.current && !isMicMutedRef.current && prefsRef.current.autoListen !== false) {
            setTimeout(() => startContinuousMicCapture(), 180);
          }
        };
        recognitionRef.current = rec;
        rec.start();
      } catch (err) {
        setVoiceError(err?.message || 'Unable to start speech recognition.');
      }
      return;
    }

    if (!mediaRecorderSupported) {
      setVoiceError('Microphone capture is unsupported in this browser.');
      return;
    }

    // Reuse active AudioContext + live MediaStream cleanly across turns without re-prompting
    const existingTracks = micStreamRef.current?.getAudioTracks?.() || [];
    const hasLiveTrack = existingTracks.some((t) => t.readyState === 'live' && t.enabled);
    if (
      hasLiveTrack &&
      captureCtxRef.current &&
      captureCtxRef.current.state !== 'closed' &&
      processorNodeRef.current
    ) {
      if (captureCtxRef.current.state === 'suspended') {
        await captureCtxRef.current.resume().catch(() => {});
      }
      enterListeningState();
      return;
    }

    // Clean up stale ended stream/context before reacquiring microphone
    if (micStreamRef.current || captureCtxRef.current || processorNodeRef.current) {
      stopMicPipeline();
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
      if (!voiceModeActiveRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      micStreamRef.current = stream;

      const track = stream.getAudioTracks()[0];
      if (!track || track.readyState !== 'live') {
        throw new Error('No active microphone audio track was available.');
      }
      track.onended = () => {
        if (voiceModeActiveRef.current) {
          stopMicPipeline();
          setVoiceError('Microphone was disconnected. Reconnect your microphone and click Retry.');
        }
      };

      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      captureCtxRef.current = ctx;
      if (ctx.state === 'suspended') {
        await ctx.resume().catch(() => {});
      }

      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(2048, 1, 1);
      const silentGain = ctx.createGain();
      silentGain.gain.value = 0;

      source.connect(processor);
      processor.connect(silentGain);
      silentGain.connect(ctx.destination);
      processorNodeRef.current = processor;

      const beginUtterance = () => {
        const currentGen = speechGenRef.current;
        speechActiveRef.current = true;
        utteranceStartMsRef.current = performance.now();
        lastVoiceMsRef.current = performance.now();
        utterancePcmRef.current = [];
        sttTranscriptRef.current = '';

        const ws = openSarvamSttSocket(currentGen);
        const preRoll = [...preRollRef.current];
        for (const int16 of preRoll) {
          utterancePcmRef.current.push(int16);
          if (ws && ws.readyState === WebSocket.OPEN && sttReadyRef.current) {
            ws.send(int16.buffer);
          } else {
            sttPendingAudioRef.current.push(int16.buffer);
          }
        }
      };

      const samplePlaybackRms = () => {
        const analyser = playbackAnalyserRef.current;
        const buf = analyserDataRef.current;
        if (!analyser || !buf || !isSpeakingRef.current) return 0;
        try {
          analyser.getByteTimeDomainData(buf);
          let sumSq = 0;
          for (let i = 0; i < buf.length; i++) {
            const norm = (buf[i] - 128) / 128;
            sumSq += norm * norm;
          }
          return Math.sqrt(sumSq / buf.length);
        } catch {
          return 0;
        }
      };

      processor.onaudioprocess = (evt) => {
        if (!voiceModeActiveRef.current || isMicMutedRef.current) return;
        const floatSamples = evt.inputBuffer.getChannelData(0);
        let sumSq = 0;
        for (let i = 0; i < floatSamples.length; i++) {
          sumSq += floatSamples[i] * floatSamples[i];
        }
        const rms = Math.sqrt(sumSq / floatSamples.length);
        const pcm16 = downsampleToInt16PCM(floatSamples, ctx.sampleRate, 16000);
        const now = performance.now();

        if (now - lastMicUiMsRef.current >= 120) {
          lastMicUiMsRef.current = now;
          const level = Math.min(1, Number((rms * 14).toFixed(2)));
          setMicLevel((prev) => (Math.abs(prev - level) >= 0.05 ? level : prev));
        }

        preRollRef.current.push(pcm16);
        if (preRollRef.current.length > 8) preRollRef.current.shift();

        // Adapt ambient noise baseline conservatively during quiet frames so speech never gets locked out
        if (!speechActiveRef.current && !isSpeakingRef.current && !isStreamingRef.current) {
          const clampedRms = Math.min(0.009, rms);
          noiseFloorRef.current = noiseFloorRef.current * 0.94 + clampedRms * 0.06;
        }

        // Echo-protected barge-in detection while AURA is thinking or speaking
        if ((isSpeakingRef.current || isStreamingRef.current) && prefsRef.current.bargeInEnabled !== false) {
          if (!isSpeakingRef.current) {
            if (now - aiTurnStartMsRef.current < 1000) {
              return;
            }
            const thinkInterruptThreshold = Math.max(noiseFloorRef.current * 6.5, 0.075);
            if (rms > thinkInterruptThreshold) {
              bargeFramesRef.current += 1;
              if (bargeFramesRef.current >= 10) {
                bargeFramesRef.current = 0;
                logVoicePerf('barge_in_triggered', { phase: 'thinking', rms: Number(rms.toFixed(4)) });
                stopSpeaking();
                onInterruptAssistantRef.current?.();
                listeningLoopRef.current = true;
                setIsListening(true);
                setIsTranscribing(false);
                beginUtterance();
              }
            } else {
              bargeFramesRef.current = Math.max(0, bargeFramesRef.current - 1);
            }
            return;
          }

          if (now - speechStartedAtMsRef.current < 450) {
            return;
          }
          const outputRms = samplePlaybackRms();
          const bargeThreshold = Math.max(noiseFloorRef.current * 5.8, 0.062, outputRms * 1.15);
          if (rms > bargeThreshold) {
            bargeFramesRef.current += 1;
            if (bargeFramesRef.current >= 7) {
              bargeFramesRef.current = 0;
              logVoicePerf('barge_in_triggered', {
                phase: 'speaking',
                rms: Number(rms.toFixed(4)),
                outputRms: Number(outputRms.toFixed(4)),
              });
              stopSpeaking();
              onInterruptAssistantRef.current?.();
              listeningLoopRef.current = true;
              setIsListening(true);
              setIsTranscribing(false);
              beginUtterance();
            }
          } else {
            bargeFramesRef.current = Math.max(0, bargeFramesRef.current - 1);
          }
          return;
        }

        if (!listeningLoopRef.current) return;

        if (!speechActiveRef.current) {
          const startThreshold = Math.max(noiseFloorRef.current * 2.1, 0.008);
          if (rms > startThreshold) {
            speechHitFramesRef.current += 1;
            if (speechHitFramesRef.current >= 2) {
              speechHitFramesRef.current = 0;
              beginUtterance();
            }
          } else {
            speechHitFramesRef.current = 0;
          }
          return;
        }

        // Keep fallback PCM buffer (capped at ~30s = 700 blocks) & stream live PCM frame
        if (utterancePcmRef.current.length < 700) {
          utterancePcmRef.current.push(pcm16);
        }
        const ws = sttWsRef.current;
        if (ws && ws.readyState === WebSocket.OPEN && sttReadyRef.current) {
          ws.send(pcm16.buffer);
        } else if (ws && ws.readyState === WebSocket.CONNECTING) {
          sttPendingAudioRef.current.push(pcm16.buffer);
        }

        const sustainThreshold = Math.max(noiseFloorRef.current * 1.5, 0.006);
        if (rms > sustainThreshold) {
          lastVoiceMsRef.current = now;
        }

        const silenceWindow = Number(prefsRef.current.silenceTimeoutMs || 750);
        if (now - lastVoiceMsRef.current >= silenceWindow && now - utteranceStartMsRef.current >= 380) {
          finalizeSttUtterance();
        }
      };

      enterListeningState();
    } catch (err) {
      const name = err?.name || '';
      const mapped =
        name === 'NotAllowedError' || name === 'PermissionDeniedError'
          ? mapRecognitionError('not-allowed')
          : name === 'NotFoundError' || name === 'DevicesNotFoundError'
          ? mapRecognitionError('audio-capture')
          : err?.message || 'Unable to access microphone. Check browser permissions.';
      setVoiceError(mapped);
      stopMicPipeline();
    }
  }, [
    enterListeningState,
    finalizeSttUtterance,
    mediaRecorderSupported,
    openSarvamSttSocket,
    stopMicPipeline,
    stopSpeaking,
  ]);

  const scheduleAutoResumeListening = useCallback(() => {
    if (!voiceModeActiveRef.current || isMicMutedRef.current) return;
    if (prefsRef.current.autoListen === false) {
      setVoiceModePaused(true);
      return;
    }
    // Keep visual UI in listening while delaying acoustic VAD loop slightly to let room tail decay
    const tracks = micStreamRef.current?.getAudioTracks?.() || [];
    const live = tracks.some((t) => t.readyState === 'live' && t.enabled);
    if (live && captureCtxRef.current && processorNodeRef.current) {
      setIsListening(true);
    }
    setTimeout(() => {
      if (voiceModeActiveRef.current && !isMicMutedRef.current && !isSpeakingRef.current && !isStreamingRef.current) {
        startContinuousMicCapture();
      }
    }, 140);
  }, [startContinuousMicCapture]);

  const finishPlaybackCleanly = useCallback(
    (genId) => {
      if (speechGenRef.current !== genId) return;
      if (ttsWatchdogRef.current) {
        clearTimeout(ttsWatchdogRef.current);
        ttsWatchdogRef.current = null;
      }
      if (browserTtsTimerRef.current) {
        clearTimeout(browserTtsTimerRef.current);
        browserTtsTimerRef.current = null;
      }
      setIsSynthesizingSpeech(false);
      isSpeakingRef.current = false;
      setIsSpeaking(false);
      setSpeakingMessageId(null);
      scheduleAutoResumeListening();
    },
    [scheduleAutoResumeListening]
  );

  const maybeCompleteAudioPlayback = useCallback(
    (genId) => {
      if (speechGenRef.current !== genId) return;
      if (
        ttsStreamFinalRef.current &&
        ttsDecodingCountRef.current === 0 &&
        activeSourcesRef.current.size === 0 &&
        !htmlAudioPlayingRef.current &&
        htmlAudioQueueRef.current.length === 0
      ) {
        finishPlaybackCleanly(genId);
      }
    },
    [finishPlaybackCleanly]
  );

  const recordFirstAudioMetric = useCallback(() => {
    if (!turnPerfRef.current.ttsFirstAudioMs && turnPerfRef.current.aiStartMs) {
      const now = performance.now();
      turnPerfRef.current.ttsFirstAudioMs = now;
      const ttsFirstAudioMs = Math.max(
        1,
        Math.round(now - (turnPerfRef.current.aiFirstTokenMs || turnPerfRef.current.aiStartMs))
      );
      const totalTurnMs = Math.max(
        1,
        Math.round((turnPerfRef.current.sttLatencyMs || 0) + (now - (turnPerfRef.current.aiStartMs || now)))
      );
      setVoiceMetrics((prev) => ({
        ...(prev || {}),
        ttsFirstAudioMs,
        totalTurnMs,
      }));
      logVoicePerf('turn_first_audio', {
        sttLatencyMs: turnPerfRef.current.sttLatencyMs,
        aiFirstTokenMs: turnPerfRef.current.aiFirstTokenMs
          ? Math.round(turnPerfRef.current.aiFirstTokenMs - turnPerfRef.current.aiStartMs)
          : null,
        ttsFirstAudioMs,
        totalTurnMs,
        codec: 'wav',
        languageCode: detectedLangRef.current,
      });
    }
  }, []);

  const drainHtmlAudioQueue = useCallback(
    (genId) => {
      if (speechGenRef.current !== genId || htmlAudioPlayingRef.current) return;
      const nextUrl = htmlAudioQueueRef.current.shift();
      if (!nextUrl) {
        maybeCompleteAudioPlayback(genId);
        return;
      }

      htmlAudioPlayingRef.current = true;
      const p = prefsRef.current;
      const audio = new Audio(nextUrl);
      audio.volume = p.muted ? 0 : Math.max(0, Math.min(1, Number(p.speechVolume ?? 1.0)));
      simpleAudioRef.current = audio;

      if (!isSpeakingRef.current) {
        isSpeakingRef.current = true;
        speechStartedAtMsRef.current = performance.now();
        setIsSynthesizingSpeech(false);
        setIsSpeaking(true);
      }

      const cleanupAndAdvance = () => {
        try {
          URL.revokeObjectURL(nextUrl);
        } catch {
          // ignore
        }
        if (simpleAudioRef.current === audio) {
          simpleAudioRef.current = null;
        }
        htmlAudioPlayingRef.current = false;
        if (speechGenRef.current === genId) {
          drainHtmlAudioQueue(genId);
        }
      };

      audio.onended = cleanupAndAdvance;
      audio.onerror = cleanupAndAdvance;
      audio.play().catch((err) => {
        if (err?.name === 'NotAllowedError') {
          setAudioBlockedNotice('Browser blocked automatic audio playback. Tap Audio On or Replay to hear AURA.');
        }
        cleanupAndAdvance();
      });
    },
    [maybeCompleteAudioPlayback]
  );

  const enqueueHtmlAudioFallback = useCallback(
    (bytes, mimeType, genId, isFirstChunk) => {
      if (speechGenRef.current !== genId) return;
      const blob = new Blob([bytes], { type: mimeType || 'audio/wav' });
      const url = URL.createObjectURL(blob);
      htmlAudioQueueRef.current.push(url);
      if (isFirstChunk) recordFirstAudioMetric();
      drainHtmlAudioQueue(genId);
    },
    [drainHtmlAudioQueue, recordFirstAudioMetric]
  );

  const enqueueAudioChunkBase64 = useCallback(
    async (base64Audio, genId, isFirstChunk, chunkMeta = null) => {
      if (speechGenRef.current !== genId) return;

      let bytes;
      try {
        const binary = atob(base64Audio);
        bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
      } catch {
        return;
      }
      if (!bytes.length || speechGenRef.current !== genId) return;

      ttsDecodingCountRef.current += 1;
      try {
        const ctx = ensurePlaybackCtx();
        if (!ctx) {
          enqueueHtmlAudioFallback(bytes, chunkMeta?.content_type || 'audio/wav', genId, isFirstChunk);
          return;
        }

        if (ctx.state === 'suspended') {
          try {
            await ctx.resume();
          } catch {
            // handled by state check below
          }
        }
        if (speechGenRef.current !== genId) return;

        if (ctx.state !== 'running') {
          enqueueHtmlAudioFallback(bytes, chunkMeta?.content_type || 'audio/wav', genId, isFirstChunk);
          return;
        }

        let audioBuffer = null;
        const parsedPcm = parseWavPcmChunk(bytes.buffer);
        if (parsedPcm && parsedPcm.pcmInt16.length > 0) {
          const { sampleRate, numChannels, pcmInt16 } = parsedPcm;
          const frameCount = Math.floor(pcmInt16.length / numChannels);
          if (frameCount > 0) {
            audioBuffer = ctx.createBuffer(numChannels, frameCount, sampleRate);
            if (numChannels === 1) {
              const ch = audioBuffer.getChannelData(0);
              for (let i = 0; i < frameCount; i++) {
                ch[i] = pcmInt16[i] / 32768.0;
              }
            } else {
              for (let c = 0; c < numChannels; c++) {
                const ch = audioBuffer.getChannelData(c);
                for (let f = 0; f < frameCount; f++) {
                  ch[f] = pcmInt16[f * numChannels + c] / 32768.0;
                }
              }
            }
          }
        }

        if (!audioBuffer) {
          try {
            audioBuffer = await ctx.decodeAudioData(bytes.buffer.slice(0));
          } catch {
            enqueueHtmlAudioFallback(bytes, chunkMeta?.content_type || 'audio/wav', genId, isFirstChunk);
            return;
          }
        }

        if (speechGenRef.current !== genId || !audioBuffer || audioBuffer.duration <= 0) return;

        const src = ctx.createBufferSource();
        src.buffer = audioBuffer;
        src.connect(masterGainRef.current);

        const startAt = Math.max(ctx.currentTime + 0.015, nextPlayTimeRef.current);
        nextPlayTimeRef.current = startAt + audioBuffer.duration;
        activeSourcesRef.current.add(src);
        bargeFramesRef.current = 0;

        if (!isSpeakingRef.current) {
          isSpeakingRef.current = true;
          speechStartedAtMsRef.current = performance.now();
          setIsSynthesizingSpeech(false);
          setIsSpeaking(true);
        }

        if (isFirstChunk) {
          recordFirstAudioMetric();
        }

        src.onended = () => {
          activeSourcesRef.current.delete(src);
          maybeCompleteAudioPlayback(genId);
        };

        src.start(startAt);
      } finally {
        ttsDecodingCountRef.current = Math.max(0, ttsDecodingCountRef.current - 1);
        maybeCompleteAudioPlayback(genId);
      }
    },
    [enqueueHtmlAudioFallback, ensurePlaybackCtx, maybeCompleteAudioPlayback, recordFirstAudioMetric]
  );

  // Pre-warm Streaming TTS WebSocket (WAV codec = low-latency PCM framing) as AI begins
  const startStreamingSpeech = useCallback(
    ({ messageId = null, languageCode = null } = {}) => {
      if (!voiceModeActiveRef.current || !prefsRef.current.voiceEnabled || prefsRef.current.muted) {
        return;
      }
      if (!sarvamActiveRef.current) {
        ttsTokenBufferRef.current = '';
        return;
      }

      stopSpeaking();
      const genId = speechGenRef.current;
      const p = prefsRef.current;
      const ctx = ensurePlaybackCtx();
      if (ctx) nextPlayTimeRef.current = ctx.currentTime;

      setAudioBlockedNotice('');
      setSpeakingMessageId(messageId);
      setCompatibilityNotice('');
      ttsMessageIdRef.current = messageId;
      ttsTokenBufferRef.current = '';
      ttsTotalSentCharsRef.current = 0;
      ttsSentAnyTextRef.current = false;
      ttsStreamFinalRef.current = false;
      ttsFlushSentRef.current = false;
      ttsWsFailedRef.current = false;
      ttsDecodingCountRef.current = 0;
      ttsAudioChunksReceivedRef.current = 0;
      ttsBufferedSpeechTextRef.current = '';
      ttsStreamOpenRef.current = false;
      ttsPendingMsgsRef.current = [];
      const ttsAttemptId = ++ttsConnectAttemptRef.current;
      ttsConnectingRef.current = true;

      const knownLang = languageCode && languageCode !== 'unknown' ? languageCode : detectedLangRef.current;
      const resolvedLang =
        knownLang && knownLang !== 'auto'
          ? knownLang
          : p.autoDetectLanguage
          ? 'auto'
          : p.recognitionLang || 'en-IN';
      const pitchOffset = Number(((Number(p.speechPitch ?? 1.0)) - 1.0).toFixed(2));
      const cfgMsg = JSON.stringify({
        type: 'config',
        data: {
          language_code: resolvedLang,
          speaker: p.sarvamSpeaker || 'auto',
          auto_detect_language: resolvedLang === 'auto',
          pace: Number(p.speechRate || 1.0),
          pitch: Math.max(-0.5, Math.min(0.5, pitchOffset)),
          loudness: 1.0,
          output_audio_codec: 'wav',
        },
      });

      const refreshTtsWatchdog = (timeoutMs = 35000, activeWs = null) => {
        if (ttsWatchdogRef.current) clearTimeout(ttsWatchdogRef.current);
        ttsWatchdogRef.current = setTimeout(() => {
          if (speechGenRef.current !== genId) return;
          if (activeWs && ttsWsRef.current !== activeWs) return;
          // Never kill TTS state prematurely while AI is still streaming its initial answer
          if (!ttsFlushSentRef.current && isStreamingRef.current) {
            refreshTtsWatchdog(15000, activeWs);
            return;
          }
          ttsStreamFinalRef.current = true;
          maybeCompleteAudioPlayback(genId);
        }, timeoutMs);
      };
      refreshTtsWatchdog(35000);

      (async () => {
        let ws;
        try {
          const ticketRes = await api.createVoiceWsTicket('tts');
          if (ttsConnectAttemptRef.current !== ttsAttemptId || speechGenRef.current !== genId || !sarvamActiveRef.current) {
            return;
          }
          const ticket = String(ticketRes?.ticket || '').trim();
          if (!ticket) {
            throw new Error('Could not obtain a secure TTS WebSocket ticket.');
          }
          ttsConnectingRef.current = false;
          const wsUrl = buildVoiceWebSocketUrl('/api/voice/ws/tts', { ticket });
          ws = new WebSocket(wsUrl);
          ttsWsRef.current = ws;
        } catch (err) {
          if (ttsConnectAttemptRef.current !== ttsAttemptId || speechGenRef.current !== genId) {
            return;
          }
          ttsConnectingRef.current = false;
          ttsWsFailedRef.current = true;
          if (ttsFlushSentRef.current && ttsBufferedSpeechTextRef.current) {
            setVoiceError(err?.message || 'Could not authenticate streaming voice playback.');
          }
          return;
        }

        ws.onopen = () => {
          if (ttsWsRef.current !== ws || speechGenRef.current !== genId) {
            ws.close();
            return;
          }
          ws.send(cfgMsg);
          ttsStreamOpenRef.current = true;
          const pending = ttsPendingMsgsRef.current.splice(0);
          for (const item of pending) {
            ws.send(item);
          }
        };

        ws.onmessage = (evt) => {
          if (ttsWsRef.current !== ws || speechGenRef.current !== genId) return;
          refreshTtsWatchdog(ttsFlushSentRef.current ? 12000 : 35000, ws);
          let msg;
          try {
            msg = JSON.parse(evt.data);
          } catch {
            return;
          }
          if (msg.type === 'config_resolved' && msg.data) {
            if (msg.data.language_code) {
              detectedLangRef.current = msg.data.language_code;
              setDetectedLanguage(msg.data.language_code);
            }
            if (msg.data.compatibility_note) {
              setCompatibilityNotice(msg.data.compatibility_note);
            }
            return;
          }
          if (msg.type === 'audio' && msg.data?.audio) {
            ttsAudioChunksReceivedRef.current += 1;
            const isFirst = ttsAudioChunksReceivedRef.current === 1;
            enqueueAudioChunkBase64(msg.data.audio, genId, isFirst, msg.data);
            return;
          }
          if (msg.type === 'final') {
            ttsStreamFinalRef.current = true;
            maybeCompleteAudioPlayback(genId);
            return;
          }
          if (msg.type === 'error') {
            ttsWsFailedRef.current = true;
            if (!ttsFlushSentRef.current) {
              // Let finishStreamingSpeech execute REST /api/voice/speak fallback once AI completes
              return;
            }
            const errMsg = msg.message || 'Sarvam streaming TTS error.';
            setVoiceError(errMsg);
            onNotifyRef.current?.(errMsg, 'error');
            finishPlaybackCleanly(genId);
          }
        };

        ws.onerror = () => {
          if (ttsWsRef.current !== ws || speechGenRef.current !== genId) return;
          ttsWsFailedRef.current = true;
          if (!ttsFlushSentRef.current) {
            return;
          }
          ttsStreamFinalRef.current = true;
          maybeCompleteAudioPlayback(genId);
        };

        ws.onclose = () => {
          if (ttsWsRef.current !== ws || speechGenRef.current !== genId) return;
          if (!ttsFlushSentRef.current && ttsAudioChunksReceivedRef.current === 0) {
            ttsWsFailedRef.current = true;
            return;
          }
          ttsStreamFinalRef.current = true;
          maybeCompleteAudioPlayback(genId);
        };
      })();
    },
    [ensurePlaybackCtx, enqueueAudioChunkBase64, finishPlaybackCleanly, maybeCompleteAudioPlayback, stopSpeaking]
  );

  const sendTtsFrame = useCallback((frameObj) => {
    const raw = JSON.stringify(frameObj);
    const ws = ttsWsRef.current;
    if (ttsConnectingRef.current && !ws) {
      ttsPendingMsgsRef.current.push(raw);
      return true;
    }
    if (!ws) return false;
    if (ttsStreamOpenRef.current && ws.readyState === WebSocket.OPEN) {
      ws.send(raw);
      return true;
    }
    if (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN) {
      ttsPendingMsgsRef.current.push(raw);
      return true;
    }
    return false;
  }, []);

  const feedStreamingSpeech = useCallback(
    (delta) => {
      if (!voiceModeActiveRef.current || !prefsRef.current.voiceEnabled || prefsRef.current.muted) {
        return;
      }
      if (!delta) return;

      if (!turnPerfRef.current.aiFirstTokenMs && turnPerfRef.current.aiStartMs) {
        const now = performance.now();
        turnPerfRef.current.aiFirstTokenMs = now;
        const aiFirstTokenMs = Math.max(1, Math.round(now - turnPerfRef.current.aiStartMs));
        setVoiceMetrics((prev) => ({
          ...(prev || {}),
          aiFirstTokenMs,
        }));
      }

      if (!sarvamActiveRef.current || ttsWsFailedRef.current) return;
      if (ttsTotalSentCharsRef.current >= 1600) return;

      ttsTokenBufferRef.current += delta;
      const { readyChunks, remainder } = extractSpeakableSentenceChunks(ttsTokenBufferRef.current, {
        flushAll: false,
      });
      ttsTokenBufferRef.current = remainder;
      for (const chunk of readyChunks) {
        if (ttsTotalSentCharsRef.current >= 1600) break;
        const sent = sendTtsFrame({ type: 'text', data: { text: chunk } });
        if (sent) {
          ttsSentAnyTextRef.current = true;
          ttsTotalSentCharsRef.current += chunk.length;
        }
      }
    },
    [sendTtsFrame]
  );

  const speakText = useCallback(
    async (rawText, { messageId = null } = {}) => {
      const textToRead = buildVoiceSummaryText(rawText, 1200) || cleanTextForSpeech(rawText);
      if (!textToRead) {
        scheduleAutoResumeListening();
        return;
      }

      const p = prefsRef.current;
      stopSpeaking();
      const genId = speechGenRef.current;
      setAudioBlockedNotice('');
      setSpeakingMessageId(messageId);
      isSpeakingRef.current = true;
      speechStartedAtMsRef.current = performance.now();
      setIsSpeaking(true);

      if (sarvamActiveRef.current) {
        try {
          const pitchOffset = Number(((Number(p.speechPitch ?? 1.0)) - 1.0).toFixed(2));
          const resolvedKnown = detectedLangRef.current || p.recognitionLang || 'en-IN';
          const useAutoLid = Boolean(p.autoDetectLanguage) && (!resolvedKnown || resolvedKnown === 'auto');
          const res = await api.synthesizeVoiceSpeech({
            text: textToRead,
            language_code: useAutoLid ? 'auto' : resolvedKnown,
            speaker: p.sarvamSpeaker === 'auto' ? null : p.sarvamSpeaker,
            auto_detect_language: Boolean(p.autoDetectLanguage),
            pace: Number(p.speechRate || 1.0),
            pitch: Math.max(-0.5, Math.min(0.5, pitchOffset)),
            loudness: 1.0,
            output_format: 'wav',
          });
          if (speechGenRef.current !== genId) return;
          if (res.language_code) {
            detectedLangRef.current = res.language_code;
            setDetectedLanguage(res.language_code);
          }
          if (res.compatibility_note) setCompatibilityNotice(res.compatibility_note);

          recordFirstAudioMetric();

          const binary = atob(res.audio_base64);
          const bytes = new Uint8Array(binary.length);
          for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
          const blob = new Blob([bytes], { type: res.mime_type || 'audio/wav' });
          const audioUrl = URL.createObjectURL(blob);

          const audio = new Audio(audioUrl);
          audio.volume = p.muted ? 0 : Math.max(0, Math.min(1, Number(p.speechVolume ?? 1.0)));
          simpleAudioRef.current = audio;

          const cleanupUrl = () => {
            try {
              URL.revokeObjectURL(audioUrl);
            } catch {
              // ignore
            }
          };

          audio.onended = () => {
            cleanupUrl();
            if (speechGenRef.current !== genId) return;
            simpleAudioRef.current = null;
            finishPlaybackCleanly(genId);
          };
          audio.onerror = () => {
            cleanupUrl();
            simpleAudioRef.current = null;
            isSpeakingRef.current = false;
            setIsSpeaking(false);
            setSpeakingMessageId(null);
            setVoiceError('Audio playback failed. Click Replay or Retry to try again.');
          };
          await audio.play();
          return;
        } catch (err) {
          if (err?.name === 'NotAllowedError') {
            setAudioBlockedNotice('Browser blocked automatic audio playback. Click Replay or tap Audio On to hear AURA.');
            finishPlaybackCleanly(genId);
            return;
          }
          isSpeakingRef.current = false;
          setIsSpeaking(false);
          setSpeakingMessageId(null);
          const msg = err?.message || 'Sarvam Text-to-Speech failed.';
          setVoiceError(msg);
          onNotifyRef.current?.(msg, 'error');
          return;
        }
      }

      if (!browserSynthesisSupported) {
        finishPlaybackCleanly(genId);
        return;
      }

      const utt = new window.SpeechSynthesisUtterance(textToRead);
      utt.rate = Math.min(1.6, Math.max(0.6, Number(p.speechRate || 1.0)));
      utt.pitch = Math.min(1.6, Math.max(0.6, Number(p.speechPitch || 1.0)));
      utt.volume = p.muted ? 0 : Math.max(0, Math.min(1, Number(p.speechVolume ?? 1.0)));
      utt.lang = detectedLangRef.current || p.recognitionLang || 'en-IN';
      if (p.selectedVoiceURI) {
        const chosen = availableVoices.find((v) => v.voiceURI === p.selectedVoiceURI);
        if (chosen) utt.voice = chosen;
      }
      const finishBrowserSpeech = () => {
        if (browserTtsTimerRef.current) {
          clearTimeout(browserTtsTimerRef.current);
          browserTtsTimerRef.current = null;
        }
        if (speechGenRef.current !== genId) return;
        finishPlaybackCleanly(genId);
      };
      utt.onend = finishBrowserSpeech;
      utt.onerror = finishBrowserSpeech;
      browserTtsTimerRef.current = setTimeout(
        finishBrowserSpeech,
        Math.min(45000, Math.max(7000, textToRead.length * 140))
      );
      window.speechSynthesis.speak(utt);
      window.speechSynthesis.resume?.();
    },
    [availableVoices, browserSynthesisSupported, finishPlaybackCleanly, recordFirstAudioMetric, scheduleAutoResumeListening, stopSpeaking]
  );

  const finishStreamingSpeech = useCallback(
    (finalMessage) => {
      if (!voiceModeActiveRef.current) return;
      const content = finalMessage?.content || '';
      const speakableSummary = buildVoiceSummaryText(content, 1600) || cleanTextForSpeech(content);
      if (!speakableSummary || finalMessage?.error || !prefsRef.current.voiceEnabled || prefsRef.current.muted) {
        stopSpeaking();
        scheduleAutoResumeListening();
        return;
      }

      if (!sarvamActiveRef.current) {
        speakText(speakableSummary, { messageId: finalMessage?.id });
        return;
      }

      ttsBufferedSpeechTextRef.current = speakableSummary;
      const ws = ttsWsRef.current;
      if (
        ttsWsFailedRef.current ||
        (!ttsConnectingRef.current &&
          (!ws || (ws.readyState !== WebSocket.OPEN && ws.readyState !== WebSocket.CONNECTING)))
      ) {
        logVoicePerf('tts_fallback_rest', { reason: ttsWsFailedRef.current ? 'ws_failed' : 'ws_closed' });
        speakText(speakableSummary, { messageId: finalMessage?.id });
        return;
      }

      if (ttsTotalSentCharsRef.current < 1600) {
        const { readyChunks } = extractSpeakableSentenceChunks(ttsTokenBufferRef.current, { flushAll: true });
        ttsTokenBufferRef.current = '';
        for (const chunk of readyChunks) {
          if (ttsTotalSentCharsRef.current >= 1600) break;
          const sent = sendTtsFrame({ type: 'text', data: { text: chunk } });
          if (sent) {
            ttsSentAnyTextRef.current = true;
            ttsTotalSentCharsRef.current += chunk.length;
          }
        }
      } else {
        ttsTokenBufferRef.current = '';
      }

      if (!ttsSentAnyTextRef.current) {
        speakText(speakableSummary, { messageId: finalMessage?.id });
        return;
      }

      setSpeakingMessageId(finalMessage?.id || null);
      setIsSynthesizingSpeech(true);
      ttsFlushSentRef.current = true;
      const flushedGenId = speechGenRef.current;
      if (ttsWatchdogRef.current) clearTimeout(ttsWatchdogRef.current);
      ttsWatchdogRef.current = setTimeout(() => {
        if (speechGenRef.current !== flushedGenId) return;
        if (ttsAudioChunksReceivedRef.current === 0 && !isSpeakingRef.current) {
          logVoicePerf('tts_fallback_rest', { reason: 'ws_flush_timeout' });
          speakText(speakableSummary, { messageId: finalMessage?.id });
          return;
        }
        ttsStreamFinalRef.current = true;
        maybeCompleteAudioPlayback(flushedGenId);
      }, 10000);
      sendTtsFrame({ type: 'flush' });
    },
    [maybeCompleteAudioPlayback, scheduleAutoResumeListening, sendTtsFrame, speakText, stopSpeaking]
  );

  const handleAssistantFinished = useCallback(
    (finalAssistantMessage) => {
      finishStreamingSpeech(finalAssistantMessage);
    },
    [finishStreamingSpeech]
  );

  const handleTurnError = useCallback(
    (msg) => {
      stopSpeaking();
      setIsTranscribing(false);
      sttAwaitingFinalRef.current = false;
      setVoiceError(msg || 'Assistant could not complete your voice request.');
    },
    [stopSpeaking]
  );

  const previewVoice = useCallback(
    async ({ speaker, languageCode, pace = 1.0, pitch = 0.0, volume = 1.0 }) => {
      if (previewAudioRef.current) {
        previewAudioRef.current.pause();
        previewAudioRef.current = null;
        setIsPreviewPlaying(false);
      }
      const phrase = PREVIEW_GREETINGS[languageCode] || PREVIEW_GREETINGS['en-IN'];
      const res = await api.synthesizeVoiceSpeech({
        text: phrase,
        language_code: languageCode || 'en-IN',
        speaker: speaker === 'auto' ? null : speaker,
        auto_detect_language: false,
        pace,
        pitch,
        loudness: 1.0,
        output_format: 'wav',
      });
      if (res.compatibility_note) {
        setCompatibilityNotice(res.compatibility_note);
      } else {
        setCompatibilityNotice('');
      }
      const audio = new Audio(`data:${res.mime_type || 'audio/wav'};base64,${res.audio_base64}`);
      audio.volume = Math.max(0, Math.min(1, Number(volume ?? 1.0)));
      previewAudioRef.current = audio;
      setIsPreviewPlaying(true);
      audio.onended = () => {
        previewAudioRef.current = null;
        setIsPreviewPlaying(false);
      };
      audio.onerror = () => {
        previewAudioRef.current = null;
        setIsPreviewPlaying(false);
      };
      await audio.play();
      return res;
    },
    []
  );

  const startVoiceMode = useCallback(
    ({ autoListen = true } = {}) => {
      voiceModeActiveRef.current = true;
      isMicMutedRef.current = false;
      setVoiceModeActive(true);
      setIsMicMuted(false);
      setVoiceModePaused(false);
      setVoiceError('');
      setAudioBlockedNotice('');
      setCompatibilityNotice('');
      setDetectedLanguage(prefsRef.current.recognitionLang || 'en-IN');
      detectedLangRef.current = prefsRef.current.recognitionLang || 'en-IN';
      ensurePlaybackCtx();

      if (autoListen && prefsRef.current.autoListen !== false) {
        startContinuousMicCapture();
      } else {
        setVoiceModePaused(true);
      }
    },
    [ensurePlaybackCtx, startContinuousMicCapture]
  );

  const stopVoiceMode = useCallback(() => {
    voiceModeActiveRef.current = false;
    isMicMutedRef.current = false;
    setVoiceModeActive(false);
    setVoiceModePaused(false);
    setIsMicMuted(false);
    setVoiceError('');
    setAudioBlockedNotice('');
    setIsTranscribing(false);
    stopSpeaking();
    stopMicPipeline();
    if (previewAudioRef.current) {
      previewAudioRef.current.pause();
      previewAudioRef.current = null;
      setIsPreviewPlaying(false);
    }
  }, [stopMicPipeline, stopSpeaking]);

  const toggleMicMute = useCallback(() => {
    const nextMuted = !isMicMutedRef.current;
    isMicMutedRef.current = nextMuted;
    setIsMicMuted(nextMuted);

    if (nextMuted) {
      listeningLoopRef.current = false;
      speechActiveRef.current = false;
      closeSttWs();
      setIsListening(false);
      setMicLevel(0);
      setVoiceModePaused(true);
    } else if (voiceModeActiveRef.current) {
      setVoiceModePaused(false);
      setVoiceError('');
      if (!isSpeakingRef.current && !isStreamingRef.current) {
        startContinuousMicCapture();
      }
    }
  }, [closeSttWs, startContinuousMicCapture]);

  const finishRecordingTurn = useCallback(() => {
    if (speechActiveRef.current || utterancePcmRef.current.length > 0 || preRollRef.current.length > 0 || sttTranscriptRef.current.trim()) {
      finalizeSttUtterance({ force: true });
    }
  }, [finalizeSttUtterance]);

  const resumeListening = useCallback(() => {
    if (!voiceModeActiveRef.current) return;
    isMicMutedRef.current = false;
    setIsMicMuted(false);
    setVoiceError('');
    startContinuousMicCapture();
  }, [startContinuousMicCapture]);

  const retryListening = useCallback(() => {
    setVoiceError('');
    setAudioBlockedNotice('');
    isMicMutedRef.current = false;
    setIsMicMuted(false);
    startContinuousMicCapture();
  }, [startContinuousMicCapture]);

  const pauseListening = useCallback(() => {
    listeningLoopRef.current = false;
    setIsListening(false);
    setVoiceModePaused(true);
  }, []);

  const stopListening = useCallback(() => {
    stopMicPipeline();
  }, [stopMicPipeline]);

  const interruptAndListen = useCallback(() => {
    stopSpeaking();
    onInterruptAssistantRef.current?.();
    if (voiceModeActiveRef.current && !isMicMutedRef.current) {
      if (prefsRef.current.autoListen === false) {
        setVoiceModePaused(true);
      } else {
        setTimeout(() => {
          if (voiceModeActiveRef.current && !isMicMutedRef.current && !isSpeakingRef.current) {
            startContinuousMicCapture();
          }
        }, 80);
      }
    }
  }, [startContinuousMicCapture, stopSpeaking]);

  useEffect(() => {
    return () => {
      voiceModeActiveRef.current = false;
      stopSpeaking();
      stopMicPipeline();
      if (playbackCtxRef.current && playbackCtxRef.current.state !== 'closed') {
        playbackCtxRef.current.close().catch(() => {});
      }
    };
  }, [stopMicPipeline, stopSpeaking]);

  const voiceState = resolveVoiceState({
    voiceModeActive,
    voiceModePaused,
    isMicMuted,
    isListening,
    isStreaming: isStreaming || isTranscribing || isSynthesizingSpeech,
    isSpeaking,
    voiceError,
  });

  const orbState = voiceState === 'paused' || voiceState === 'error' ? 'idle' : voiceState;

  return {
    recognitionSupported,
    synthesisSupported,
    sarvamActive,
    isListening,
    isTranscribing,
    isSpeaking,
    isPreviewPlaying,
    speakingMessageId,
    voiceModeActive,
    voiceModePaused,
    isMicMuted,
    interimTranscript,
    voiceError,
    audioBlockedNotice,
    micLevel,
    voiceMetrics,
    detectedLanguage,
    compatibilityNotice,
    availableVoices,
    voiceState,
    orbState,
    isVoiceModeActive: () => voiceModeActiveRef.current,
    clearVoiceError,
    unlockAudioPlayback,
    startVoiceMode,
    stopVoiceMode,
    startListeningTurn: startContinuousMicCapture,
    resumeListening,
    pauseListening,
    stopListening,
    finishRecordingTurn,
    retryListening,
    toggleMicMute,
    startStreamingSpeech,
    feedStreamingSpeech,
    finishStreamingSpeech,
    speakText,
    previewVoice,
    stopSpeaking,
    interruptAndListen,
    handleAssistantFinished,
    handleTurnError,
  };
}
