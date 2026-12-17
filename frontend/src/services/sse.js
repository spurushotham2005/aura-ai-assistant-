import { buildApiUrl, getCsrfToken } from './api';

/**
 * POST + ReadableStream Server-Sent Events (SSE) consumer with AbortController,
 * idle/connect timeouts, friendly network/HTTP error handling, HTTP-only session
 * cookies (credentials: 'include'), and CSRF protection.
 * Never retries POST requests automatically to avoid duplicate AI calls or token charges.
 */

const DEFAULT_CONNECT_TIMEOUT_MS = 45000;
const DEFAULT_IDLE_TIMEOUT_MS = 60000;
const GATEWAY_STATUSES = new Set([502, 503, 504]);

function createStreamError(message, { status = 0, code = '', details = {} } = {}) {
  const err = new Error(message);
  err.status = status;
  err.code = code;
  err.details = details;
  return err;
}

function isHtmlBody(text = '') {
  const sample = String(text || '').trim().slice(0, 240).toLowerCase();
  return sample.startsWith('<!doctype') || sample.startsWith('<html') || sample.includes('<body');
}

async function streamSseEndpoint(
  url,
  payload,
  {
    signal,
    onEvent,
    connectTimeoutMs = DEFAULT_CONNECT_TIMEOUT_MS,
    idleTimeoutMs = DEFAULT_IDLE_TIMEOUT_MS,
  } = {}
) {
  const headers = { 'Content-Type': 'application/json' };
  const csrf = getCsrfToken();
  if (csrf) {
    headers['X-CSRF-Token'] = csrf;
  }

  const controller = new AbortController();
  let timedOut = false;
  let receivedAnyData = false;
  let timer = null;

  const clearTimer = () => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const armTimer = (ms) => {
    clearTimer();
    if (ms > 0) {
      timer = setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, ms);
    }
  };

  const onExternalAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      controller.abort();
    } else {
      signal.addEventListener('abort', onExternalAbort, { once: true });
    }
  }

  try {
    armTimer(connectTimeoutMs);
    let response;
    try {
      response = await fetch(buildApiUrl(url), {
        method: 'POST',
        credentials: 'include',
        headers,
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
    } catch (err) {
      if (timedOut) {
        throw createStreamError(
          'The AURA server took too long to start responding (it may be waking up). Please try again in a few seconds.',
          { status: 504, code: 'REQUEST_TIMEOUT' }
        );
      }
      if (err?.name === 'AbortError') {
        throw err;
      }
      throw createStreamError(
        'Unable to reach the AURA server right now. Check your connection and try again.',
        { status: 0, code: 'NETWORK_ERROR' }
      );
    }

    if (!response.ok || !response.body) {
      let message = '';
      let code = '';
      let details = {};
      const contentType = (response.headers?.get?.('content-type') || '').toLowerCase();
      try {
        if (contentType.includes('application/json')) {
          const errJson = await response.json();
          message = errJson?.error?.message || errJson?.detail || '';
          code = errJson?.error?.code || '';
          details = errJson?.error?.details || {};
        } else {
          const rawText = await response.text();
          if (rawText && !isHtmlBody(rawText)) {
            message = rawText.trim().slice(0, 260);
          }
        }
      } catch {
        // ignore unreadable error bodies
      }
      if (!message && GATEWAY_STATUSES.has(response.status)) {
        message = `The AURA server is temporarily unavailable or waking up (HTTP ${response.status}). Please try again in a few seconds.`;
        code = code || 'SERVER_UNAVAILABLE';
      } else if (!message) {
        message = `Streaming connection failed (HTTP ${response.status || 502}).`;
      }
      throw createStreamError(message, {
        status: response.status,
        code,
        details,
      });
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
        onEvent?.(eventName, parsed);
      } catch {
        onEvent?.(eventName, { raw: rawData });
      }
    };

    try {
      armTimer(idleTimeoutMs);
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        receivedAnyData = true;
        armTimer(idleTimeoutMs);
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() ?? '';

        for (const frame of frames) {
          dispatchFrame(frame);
        }
      }
    } catch (err) {
      if (timedOut) {
        throw createStreamError(
          receivedAnyData
            ? 'The AI response stream timed out before finishing. Please try again.'
            : 'The AURA server took too long to respond. Please try again in a few seconds.',
          { status: 504, code: 'REQUEST_TIMEOUT' }
        );
      }
      if (err?.name === 'AbortError') {
        throw err;
      }
      throw createStreamError(
        receivedAnyData
          ? 'The connection dropped while receiving the response. Please try again.'
          : 'Unable to reach the AURA server right now. Check your connection and try again.',
        { status: 0, code: receivedAnyData ? 'STREAM_INTERRUPTED' : 'NETWORK_ERROR' }
      );
    } finally {
      try {
        reader.releaseLock?.();
      } catch {
        // ignore release error
      }
    }

    if (buffer.trim()) {
      dispatchFrame(buffer);
    }
  } finally {
    clearTimer();
    if (signal) {
      signal.removeEventListener('abort', onExternalAbort);
    }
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
