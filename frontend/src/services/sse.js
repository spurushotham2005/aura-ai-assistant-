import { buildApiUrl, getCsrfToken } from './api';

/**
 * POST + ReadableStream Server-Sent Events (SSE) consumer with AbortController,
 * HTTP-only session cookies (credentials: 'include'), and CSRF protection.
 */

async function streamSseEndpoint(url, payload, { signal, onEvent }) {
  const headers = { 'Content-Type': 'application/json' };
  const csrf = getCsrfToken();
  if (csrf) {
    headers['X-CSRF-Token'] = csrf;
  }

  const response = await fetch(buildApiUrl(url), {
    method: 'POST',
    credentials: 'include',
    headers,
    body: JSON.stringify(payload),
    signal,
  });

  if (!response.ok || !response.body) {
    let message = `Streaming connection failed (${response.status})`;
    let code = '';
    let details = {};
    try {
      const errJson = await response.json();
      message = errJson?.error?.message || errJson?.detail || message;
      code = errJson?.error?.code || '';
      details = errJson?.error?.details || {};
    } catch {
      // ignore non-json error bodies
    }
    const err = new Error(message);
    err.status = response.status;
    err.code = code;
    err.details = details;
    throw err;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  const dispatchFrame = (rawFrame) => {
    if (!rawFrame.trim()) return;
    let eventName = 'message';
    const dataLines = [];

    for (const line of rawFrame.split(/\r?\n/)) {
      if (line.startsWith('event:')) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim());
      }
    }

    if (dataLines.length === 0) return;
    const rawData = dataLines.join('\n');
    try {
      const parsed = JSON.parse(rawData);
      onEvent(eventName, parsed);
    } catch {
      onEvent(eventName, { raw: rawData });
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() ?? '';

    for (const frame of frames) {
      dispatchFrame(frame);
    }
  }

  if (buffer.trim()) {
    dispatchFrame(buffer);
  }
}

export function streamAuraChat(payload, options) {
  return streamSseEndpoint('/api/chat/stream', payload, options);
}

export function streamGuestChat(payload, options) {
  return streamSseEndpoint('/api/guest/chat/stream', payload, options);
}

export function streamAuraResearch(payload, options) {
  return streamSseEndpoint('/api/research/run', payload, options);
}
