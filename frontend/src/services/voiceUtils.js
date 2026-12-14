/**
 * Pure browser voice helpers for Web Speech recognition and SpeechSynthesis TTS.
 */

export const RECOGNITION_LANGUAGES = [
  { code: 'en-IN', label: 'English (India)', nativeV4: true },
  { code: 'hi-IN', label: 'Hindi (हिन्दी)', nativeV4: true },
  { code: 'gu-IN', label: 'Gujarati (ગુજરાતી)', nativeV4: true },
  { code: 'te-IN', label: 'Telugu (తెలుగు)', nativeV4: true },
  { code: 'ta-IN', label: 'Tamil (தமிழ்)', nativeV4: true },
  { code: 'kn-IN', label: 'Kannada (ಕನ್ನಡ)', nativeV4: true },
  { code: 'mr-IN', label: 'Marathi (मराठी)', nativeV4: true },
  { code: 'bn-IN', label: 'Bengali (বাংলা)', nativeV4: true },
  { code: 'pa-IN', label: 'Punjabi (ਪੰਜਾਬੀ)', nativeV4: true },
  { code: 'ml-IN', label: 'Malayalam (മലയാളം)', nativeV4: false, note: 'Uses Bulbul v3 native speaker on Auto-match' },
  { code: 'od-IN', label: 'Odia (ଓଡ଼ିଆ)', nativeV4: false, note: 'Uses Bulbul v3 native speaker on Auto-match' },
];

export const DEFAULT_SARVAM_VOICES = [
  { id: 'auto', label: 'Auto-match spoken language', language: 'auto', language_label: 'All Languages', model: 'bulbul:v4-flash' },
  { id: 'simran_en_conversation', label: 'Simran · English (Conversational)', language: 'en-IN', language_label: 'English (India)', model: 'bulbul:v4-flash' },
  { id: 'amelia_en_conversational', label: 'Amelia · English (Natural)', language: 'en-IN', language_label: 'English (India)', model: 'bulbul:v4-flash' },
  { id: 'sophia_en_conversational', label: 'Sophia · English (Warm)', language: 'en-IN', language_label: 'English (India)', model: 'bulbul:v4-flash' },
  { id: 'dev_en_conversational', label: 'Dev · English (Clear)', language: 'en-IN', language_label: 'English (India)', model: 'bulbul:v4-flash' },
  { id: 'shubh_en_narration', label: 'Shubh · English (Calm Narration)', language: 'en-IN', language_label: 'English (India)', model: 'bulbul:v4-flash' },
  { id: 'shubh_enhi_companion', label: 'Shubh · Hinglish Companion (EN/HI)', language: 'enhi', language_label: 'English + Hindi', model: 'bulbul:v4-flash' },
  { id: 'ishita_enhi_companion', label: 'Ishita · Hinglish Companion (EN/HI)', language: 'enhi', language_label: 'English + Hindi', model: 'bulbul:v4-flash' },
  { id: 'simran_enhi_companion', label: 'Simran · Hinglish Companion (EN/HI)', language: 'enhi', language_label: 'English + Hindi', model: 'bulbul:v4-flash' },
  { id: 'aayan_hi_conversational', label: 'Aayan · Hindi (Conversational)', language: 'hi-IN', language_label: 'Hindi', model: 'bulbul:v4-flash' },
  { id: 'kavya_hi_conversational', label: 'Kavya · Hindi (Conversational)', language: 'hi-IN', language_label: 'Hindi', model: 'bulbul:v4-flash' },
  { id: 'aditya_hi_conversational', label: 'Aditya · Hindi (Clear)', language: 'hi-IN', language_label: 'Hindi', model: 'bulbul:v4-flash' },
  { id: 'shreya_hi_conversational', label: 'Shreya · Hindi (Expressive)', language: 'hi-IN', language_label: 'Hindi', model: 'bulbul:v4-flash' },
  { id: 'pooja_gu_conversational', label: 'Pooja · Gujarati (Conversational)', language: 'gu-IN', language_label: 'Gujarati', model: 'bulbul:v4-flash' },
  { id: 'bhavik_gu_conversation', label: 'Bhavik · Gujarati (Natural)', language: 'gu-IN', language_label: 'Gujarati', model: 'bulbul:v4-flash' },
  { id: 'kavitha_te_conversation', label: 'Kavitha · Telugu (Conversational)', language: 'te-IN', language_label: 'Telugu', model: 'bulbul:v4-flash' },
  { id: 'tarun_te_narration', label: 'Tarun · Telugu (Calm Narration)', language: 'te-IN', language_label: 'Telugu', model: 'bulbul:v4-flash' },
  { id: 'gokul_ta_narration', label: 'Gokul · Tamil (Expressive)', language: 'ta-IN', language_label: 'Tamil', model: 'bulbul:v4-flash' },
  { id: 'vijay_ta_narration', label: 'Vijay · Tamil (Natural)', language: 'ta-IN', language_label: 'Tamil', model: 'bulbul:v4-flash' },
  { id: 'chaitra_kn_conversation', label: 'Chaitra · Kannada (Conversational)', language: 'kn-IN', language_label: 'Kannada', model: 'bulbul:v4-flash' },
  { id: 'chetan_kn_conversation', label: 'Chetan · Kannada (Natural)', language: 'kn-IN', language_label: 'Kannada', model: 'bulbul:v4-flash' },
  { id: 'ishita_mr_conversational', label: 'Ishita · Marathi (Conversational)', language: 'mr-IN', language_label: 'Marathi', model: 'bulbul:v4-flash' },
  { id: 'nilesh_mr_conversation', label: 'Nilesh · Marathi (Natural)', language: 'mr-IN', language_label: 'Marathi', model: 'bulbul:v4-flash' },
  { id: 'arnab_bn_conversation', label: 'Arnab · Bengali (Conversational)', language: 'bn-IN', language_label: 'Bengali', model: 'bulbul:v4-flash' },
  { id: 'roopa_bn_conversational', label: 'Roopa · Bengali (Warm)', language: 'bn-IN', language_label: 'Bengali', model: 'bulbul:v4-flash' },
  { id: 'anand_pa_conversation', label: 'Anand · Punjabi (Conversational)', language: 'pa-IN', language_label: 'Punjabi', model: 'bulbul:v4-flash' },
  { id: 'harpreet_pa_narration', label: 'Harpreet · Punjabi (Calm Narration)', language: 'pa-IN', language_label: 'Punjabi', model: 'bulbul:v4-flash' },
  { id: 'shubh', label: 'Shubh · Bulbul v3 (Malayalam / Odia)', language: 'ml-IN', language_label: 'Malayalam / Odia (v3)', model: 'bulbul:v3' },
  { id: 'priya', label: 'Priya · Bulbul v3 (Malayalam / Odia)', language: 'od-IN', language_label: 'Odia / Malayalam (v3)', model: 'bulbul:v3' },
];

export const DEFAULT_VOICE_PREFS = {
  voiceEnabled: true,
  autoSpeakResponses: true,
  autoListen: true,
  bargeInEnabled: true,
  silenceTimeoutMs: 750,
  muted: false,
  voiceEngine: 'sarvam',
  sarvamSpeaker: 'auto',
  autoDetectLanguage: true,
  sttMode: 'transcribe',
  selectedVoiceURI: '',
  speechRate: 1.0,
  speechPitch: 1.0,
  speechVolume: 1.0,
  recognitionLang: 'en-IN',
};

export function isMediaRecorderSupported() {
  return (
    typeof window !== 'undefined' &&
    typeof navigator !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    typeof window.MediaRecorder !== 'undefined'
  );
}

export function getSpeechRecognitionConstructor() {
  if (typeof window === 'undefined') return null;
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

export function isSpeechRecognitionSupported() {
  return Boolean(getSpeechRecognitionConstructor());
}

export function isSpeechSynthesisSupported() {
  return (
    typeof window !== 'undefined' &&
    'speechSynthesis' in window &&
    typeof window.SpeechSynthesisUtterance !== 'undefined'
  );
}

/**
 * Strip markdown formatting, code fences, and raw symbols so TTS reads naturally.
 */
export function cleanTextForSpeech(rawText) {
  if (!rawText || typeof rawText !== 'string') return '';

  let cleaned = rawText;

  // Replace fenced code blocks with a polite spoken cue instead of reading symbols aloud.
  cleaned = cleaned.replace(/```[\s\S]*?```/g, ' I have included a code snippet in the chat. ');

  // Strip trailing Markdown References bibliography so TTS doesn't read raw URL lists aloud
  cleaned = cleaned.replace(/\n#{1,4}\s*(?:\d+\.\s*)?References\b[\s\S]*$/i, '');

  // Convert markdown links [label](url) -> label
  cleaned = cleaned.replace(/\[([^\]]+)\]\(([^)]+)\)/g, '$1');

  // Remove inline numeric citation markers like [1], [2], [1][2]
  cleaned = cleaned.replace(/\s*\[\d+\]/g, '');

  // Replace raw bare URLs with domain label only
  cleaned = cleaned.replace(/https?:\/\/(?:www\.)?([^\/\s]+)\S*/gi, '$1');

  // Remove markdown table separator rows
  cleaned = cleaned.replace(/^\s*\|?[\s:\-|]+\|?\s*$/gm, ' ');

  // Replace pipe table delimiters with natural pauses
  cleaned = cleaned.replace(/\|/g, ', ');

  // Strip inline code backticks, headings, bold/italic markers, blockquotes
  cleaned = cleaned
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/(\*\*|__)(.*?)\1/g, '$2')
    .replace(/(\*|_)(.*?)\1/g, '$2')
    .replace(/^\s*>\s?/gm, '')
    .replace(/^\s*[-*+]\s+/gm, '')
    .replace(/【[^】]+】/g, '');

  // Collapse whitespace
  cleaned = cleaned.replace(/\s+/g, ' ').trim();
  return cleaned;
}

/**
 * Produce a concise natural spoken briefing for long multi-source research reports.
 */
export function buildVoiceSummaryText(rawText, maxChars = 680) {
  const cleaned = cleanTextForSpeech(rawText);
  if (!cleaned || cleaned.length <= maxChars) return cleaned;

  const sliced = cleaned.slice(0, maxChars);
  const lastSentenceEnd = Math.max(
    sliced.lastIndexOf('. '),
    sliced.lastIndexOf('! '),
    sliced.lastIndexOf('? ')
  );
  const clipped = lastSentenceEnd > 180 ? sliced.slice(0, lastSentenceEnd + 1) : sliced.trim();
  return `${clipped} Full citations and details are shown on screen.`;
}

/**
 * Split cleaned speech text into natural sentence chunks (~220 chars) so
 * long responses play reliably across browser SpeechSynthesis engines.
 */
export function splitIntoSpeechChunks(text, maxChunkLen = 220) {
  const cleaned = cleanTextForSpeech(text);
  if (!cleaned) return [];

  const sentences = cleaned.match(/[^.!?]+[.!?]*\s*/g) || [cleaned];
  const chunks = [];
  let buf = '';

  for (const rawSentence of sentences) {
    const sentence = rawSentence.trim();
    if (!sentence) continue;

    if (sentence.length > maxChunkLen) {
      if (buf) {
        chunks.push(buf);
        buf = '';
      }
      const words = sentence.split(/\s+/);
      let part = '';
      for (const w of words) {
        const next = part ? `${part} ${w}` : w;
        if (next.length > maxChunkLen && part) {
          chunks.push(part);
          part = w;
        } else {
          part = next;
        }
      }
      if (part) chunks.push(part);
      continue;
    }

    const candidate = buf ? `${buf} ${sentence}` : sentence;
    if (candidate.length <= maxChunkLen) {
      buf = candidate;
    } else {
      chunks.push(buf);
      buf = sentence;
    }
  }

  if (buf) chunks.push(buf);
  return chunks;
}

export function isMessageSpeakable(message) {
  if (!message || message.role !== 'assistant') return false;
  if (message.error) return false;
  return Boolean(cleanTextForSpeech(message.content || ''));
}

/**
 * Derive the current high-level Voice Experience UI state.
 */
export function resolveVoiceState({
  voiceModeActive = false,
  voiceModePaused = false,
  isMicMuted = false,
  isListening = false,
  isStreaming = false,
  isSpeaking = false,
  voiceError = '',
} = {}) {
  if (voiceError) return 'error';
  if (isStreaming) return 'thinking';
  if (isSpeaking) return 'speaking';
  if (isListening) return 'listening';
  if (voiceModeActive && (voiceModePaused || isMicMuted)) return 'paused';
  return 'idle';
}

export function mapRecognitionError(errorCode) {
  switch (errorCode) {
    case 'not-allowed':
    case 'service-not-allowed':
      return 'Microphone permission was denied. Allow microphone access in your browser settings and click Retry, or close Voice Mode to type.';
    case 'audio-capture':
      return 'No microphone was detected on this device. Connect a microphone and click Retry, or close Voice Mode to type.';
    case 'no-speech':
      return 'No speech was detected. Click Retry when you are ready to speak.';
    case 'network':
      return 'Speech recognition encountered a network issue. Click Retry or close Voice Mode to type normally.';
    case 'language-not-supported':
      return 'The selected recognition language is not supported in this browser.';
    case 'aborted':
      return '';
    default:
      return 'Voice recognition encountered an issue. Click Retry or close Voice Mode to type normally.';
  }
}

const MIME_EXT_MAP = {
  'audio/webm': 'webm',
  'video/webm': 'webm',
  'audio/ogg': 'ogg',
  'audio/opus': 'opus',
  'audio/mp4': 'mp4',
  'audio/x-m4a': 'm4a',
  'audio/aac': 'aac',
  'audio/wav': 'wav',
  'audio/x-wav': 'wav',
  'audio/wave': 'wav',
  'audio/mpeg': 'mp3',
  'audio/mp3': 'mp3',
  'audio/flac': 'flac',
  'audio/amr': 'amr',
};

const MIME_ALIAS_MAP = {
  'video/webm': 'audio/webm',
  'audio/x-ogg': 'audio/ogg',
  'application/ogg': 'audio/ogg',
  'audio/m4a': 'audio/x-m4a',
  'audio/mp4a-latm': 'audio/mp4',
  'audio/wave': 'audio/wav',
  'audio/x-wav': 'audio/wav',
  'audio/x-mp3': 'audio/mp3',
  'audio/mpeg3': 'audio/mpeg',
  'audio/x-mpeg': 'audio/mpeg',
};

/**
 * Strip optional codec parameters (e.g. 'audio/webm;codecs=opus' -> 'audio/webm')
 * and return a consistent Blob MIME type + file extension for Sarvam Speech-to-Text.
 */
export function normalizeRecordedAudioMeta(rawMimeType = '', filenamePrefix = 'aura-mic') {
  const baseRaw = String(rawMimeType || '')
    .split(';')[0]
    .trim()
    .toLowerCase();

  const normalizedMime = MIME_ALIAS_MAP[baseRaw] || baseRaw || 'audio/webm';
  const ext = MIME_EXT_MAP[normalizedMime] || (normalizedMime.includes('/') ? normalizedMime.split('/')[1].replace(/[^a-z0-9]/g, '') : '') || 'webm';
  const safeStem = String(filenamePrefix || 'aura-mic').replace(/\.[^.]+$/, '') || 'aura-mic';

  return {
    mimeType: normalizedMime,
    ext,
    filename: `${safeStem}.${ext}`,
  };
}

/**
 * Downsample Float32Array WebAudio frames to 16kHz signed 16-bit PCM bytes for Sarvam Realtime STT.
 */
export function downsampleToInt16PCM(float32Buffer, inputSampleRate, targetSampleRate = 16000) {
  if (!float32Buffer || float32Buffer.length === 0) return new Int16Array(0);
  if (inputSampleRate === targetSampleRate) {
    const out = new Int16Array(float32Buffer.length);
    for (let i = 0; i < float32Buffer.length; i++) {
      const clamped = Math.max(-1, Math.min(1, float32Buffer[i]));
      out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    }
    return out;
  }
  const ratio = inputSampleRate / targetSampleRate;
  const newLength = Math.max(1, Math.round(float32Buffer.length / ratio));
  const result = new Int16Array(newLength);
  let offsetResult = 0;
  let offsetBuffer = 0;
  while (offsetResult < result.length) {
    const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
    let accum = 0;
    let count = 0;
    for (let i = offsetBuffer; i < nextOffsetBuffer && i < float32Buffer.length; i++) {
      accum += float32Buffer[i];
      count++;
    }
    const sample = count > 0 ? accum / count : 0;
    const clamped = Math.max(-1, Math.min(1, sample));
    result[offsetResult] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    offsetResult++;
    offsetBuffer = nextOffsetBuffer;
  }
  return result;
}

/**
 * Extract ready-to-speak sentences/clauses from an incremental AI markdown token buffer.
 */
export function extractSpeakableSentenceChunks(rawBuffer, { flushAll = false } = {}) {
  const input = String(rawBuffer || '');
  if (!input.trim()) {
    return { readyChunks: [], remainder: '' };
  }

  // Strip fenced code blocks completely when complete; hold inside open ``` until closed unless flushing
  let working = input.replace(/```[\s\S]*?```/g, ' I have included a code snippet in the chat. ');
  const openFenceIdx = working.indexOf('```');
  let heldFenceTail = '';
  if (openFenceIdx !== -1 && !flushAll) {
    heldFenceTail = working.slice(openFenceIdx);
    working = working.slice(0, openFenceIdx);
  }

  const readyChunks = [];
  let cursor = 0;
  const boundaryRe = /([.!?।?!\n]+(?:\s+|$)|[,;:]\s+(?=.{40,}))/g;
  let match;
  while ((match = boundaryRe.exec(working)) !== null) {
    const endIdx = match.index + match[0].length;
    const candidate = working.slice(cursor, endIdx);
    // Avoid splitting short abbreviations/decimals like "v1.0" or "Dr." while shipping fast first sentences
    const trimmedCand = candidate.trim();
    const minLen = readyChunks.length === 0 ? 10 : 16;
    if (trimmedCand.length < minLen && !flushAll) continue;
    const cleaned = cleanTextForSpeech(trimmedCand);
    if (cleaned) {
      readyChunks.push(cleaned);
    }
    cursor = endIdx;
  }

  let remainder = working.slice(cursor) + heldFenceTail;
  if (flushAll && remainder.trim()) {
    const cleanedRest = cleanTextForSpeech(remainder);
    if (cleanedRest) {
      readyChunks.push(cleanedRest);
    }
    remainder = '';
  }

  return { readyChunks, remainder };
}

export function getSpeakerDisplayName(speakerId, speakersCatalog = DEFAULT_SARVAM_VOICES) {
  if (!speakerId || speakerId === 'auto') return 'Auto-match';
  const list = Array.isArray(speakersCatalog) && speakersCatalog.length ? speakersCatalog : DEFAULT_SARVAM_VOICES;
  const found = list.find((s) => s.id === speakerId);
  if (found) return found.label.split('·')[0].trim();
  return speakerId.split('_')[0];
}

export function getLanguageDisplayName(langCode, languagesCatalog = RECOGNITION_LANGUAGES) {
  const list = Array.isArray(languagesCatalog) && languagesCatalog.length ? languagesCatalog : RECOGNITION_LANGUAGES;
  const found = list.find((l) => l.code === langCode);
  return found ? found.label : langCode || 'English (India)';
}

export function checkVoiceLanguageCompatibility(
  speakerId,
  languageCode,
  speakersCatalog = DEFAULT_SARVAM_VOICES
) {
  const lang = languageCode || 'en-IN';
  const list = Array.isArray(speakersCatalog) && speakersCatalog.length ? speakersCatalog : DEFAULT_SARVAM_VOICES;

  if (lang === 'ml-IN' || lang === 'od-IN') {
    if (!speakerId || speakerId === 'auto' || speakerId === 'shubh' || speakerId === 'priya') {
      return {
        compatible: true,
        warning: `Bulbul v4 Flash has no dedicated ${lang} persona; AURA automatically uses Sarvam Bulbul v3 (${speakerId === 'priya' ? 'Priya' : 'Shubh'}) for native pronunciation.`,
        suggestedSpeaker: 'auto',
      };
    }
    return {
      compatible: false,
      warning: `Voice '${speakerId}' is not tuned for ${lang}. Switch to "Auto-match" (Bulbul v3) for compatible native pronunciation.`,
      suggestedSpeaker: 'auto',
    };
  }

  if (!speakerId || speakerId === 'auto') {
    return { compatible: true, warning: null, suggestedSpeaker: 'auto' };
  }

  const meta = list.find((s) => s.id === speakerId);
  if (!meta) {
    return {
      compatible: false,
      warning: `Voice '${speakerId}' is unrecognized. Please choose a valid Sarvam voice.`,
      suggestedSpeaker: 'auto',
    };
  }

  if (meta.language === 'enhi' && (lang === 'en-IN' || lang === 'hi-IN')) {
    return { compatible: true, warning: null, suggestedSpeaker: speakerId };
  }
  if (meta.model === 'bulbul:v3') {
    return {
      compatible: true,
      warning: `'${meta.label}' uses Sarvam Bulbul v3. Choose a Bulbul v4 Flash voice or Auto-match for expressive v4 speed.`,
      suggestedSpeaker: 'auto',
    };
  }
  if (meta.language && meta.language !== 'auto' && meta.language !== lang) {
    const langMatch = list.find((s) => s.language === lang && s.model !== 'bulbul:v3');
    return {
      compatible: false,
      warning: `${meta.label} is optimized for ${meta.language_label || meta.language}, while Voice Language is set to ${getLanguageDisplayName(lang)}.`,
      suggestedSpeaker: langMatch?.id || 'auto',
    };
  }

  return { compatible: true, warning: null, suggestedSpeaker: speakerId };
}

/**
 * Pack an array of Int16Array 16kHz mono PCM buffers into a standard RIFF/WAVE Blob for fast REST fallback.
 */
export function encodeInt16PCMToWavBlob(pcmChunks, sampleRate = 16000) {
  const chunks = Array.isArray(pcmChunks) ? pcmChunks : [];
  let totalSamples = 0;
  for (const chunk of chunks) {
    totalSamples += chunk.length || chunk.byteLength / 2 || 0;
  }
  const dataByteLen = totalSamples * 2;
  const buffer = new ArrayBuffer(44 + dataByteLen);
  const view = new DataView(buffer);

  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
  };

  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + dataByteLen, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, 'data');
  view.setUint32(40, dataByteLen, true);

  let offset = 44;
  for (const chunk of chunks) {
    const int16 = chunk instanceof Int16Array ? chunk : new Int16Array(chunk);
    for (let i = 0; i < int16.length; i++) {
      view.setInt16(offset, int16[i], true);
      offset += 2;
    }
  }

  return new Blob([buffer], { type: 'audio/wav' });
}

/**
 * Parse a self-contained PCM RIFF/WAVE chunk synchronously so WebAudio can schedule
 * samples without async decodeAudioData gaps or race conditions.
 */
export function parseWavPcmChunk(arrayBuffer) {
  if (!arrayBuffer || arrayBuffer.byteLength <= 44) return null;
  const view = new DataView(arrayBuffer);
  const riff =
    String.fromCharCode(view.getUint8(0), view.getUint8(1), view.getUint8(2), view.getUint8(3));
  const wave =
    String.fromCharCode(view.getUint8(8), view.getUint8(9), view.getUint8(10), view.getUint8(11));
  if (riff !== 'RIFF' || wave !== 'WAVE') return null;

  let offset = 12;
  let audioFormat = 1;
  let numChannels = 1;
  let sampleRate = 22050;
  let bitsPerSample = 16;
  let foundFmt = false;

  while (offset + 8 <= arrayBuffer.byteLength) {
    const id = String.fromCharCode(
      view.getUint8(offset),
      view.getUint8(offset + 1),
      view.getUint8(offset + 2),
      view.getUint8(offset + 3)
    );
    const size = view.getUint32(offset + 4, true);
    const bodyOffset = offset + 8;

    if (id === 'fmt ' && size >= 16 && bodyOffset + 16 <= arrayBuffer.byteLength) {
      audioFormat = view.getUint16(bodyOffset, true);
      numChannels = Math.max(1, view.getUint16(bodyOffset + 2, true));
      sampleRate = Math.max(8000, view.getUint32(bodyOffset + 4, true));
      bitsPerSample = view.getUint16(bodyOffset + 14, true);
      foundFmt = true;
    } else if (id === 'data') {
      if (!foundFmt || audioFormat !== 1 || bitsPerSample !== 16) {
        return null;
      }
      const availBytes = arrayBuffer.byteLength - bodyOffset;
      const effectiveBytes = size > 0 && size < availBytes ? size : availBytes;
      const alignedSamples = Math.floor(effectiveBytes / 2);
      if (alignedSamples <= 0) return null;
      const pcmInt16 = new Int16Array(alignedSamples);
      for (let i = 0; i < alignedSamples; i++) {
        pcmInt16[i] = view.getInt16(bodyOffset + i * 2, true);
      }
      return {
        sampleRate,
        numChannels,
        bitsPerSample,
        pcmInt16,
      };
    }

    const step = size + (size % 2);
    offset = bodyOffset + step;
    if (step <= 0) break;
  }

  return null;
}
