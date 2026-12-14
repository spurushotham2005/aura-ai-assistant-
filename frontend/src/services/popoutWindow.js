/**
 * Pure and DOM helpers for optionally popping AURA Voice Mode into a dedicated
 * child browser window while sharing the single React & Web Speech session.
 */

export function syncHeadStylesToWindow(sourceDoc, targetWin) {
  if (!sourceDoc || !targetWin?.document) return;
  const targetDoc = targetWin.document;
  targetDoc.title = 'AURA AI • Voice Mode';

  const rootAttrs = ['data-glass-intensity', 'data-reduced-motion'];
  for (const attr of rootAttrs) {
    const val = sourceDoc.documentElement.getAttribute(attr);
    if (val !== null) {
      targetDoc.documentElement.setAttribute(attr, val);
    } else {
      targetDoc.documentElement.removeAttribute(attr);
    }
  }
  targetDoc.documentElement.setAttribute('data-ui-theme', 'musicwave');

  targetDoc.head.innerHTML = '';

  const styleNodes = sourceDoc.querySelectorAll('link[rel="stylesheet"], style');
  for (const node of styleNodes) {
    if (node.tagName === 'LINK') {
      const link = targetDoc.createElement('link');
      link.rel = 'stylesheet';
      link.href = node.href;
      targetDoc.head.appendChild(link);
    } else {
      const style = targetDoc.createElement('style');
      style.textContent = node.textContent;
      targetDoc.head.appendChild(style);
    }
  }

  targetDoc.body.style.margin = '0';
  targetDoc.body.style.padding = '0';
  targetDoc.body.style.background = '#0a0a0b';
  targetDoc.body.style.color = '#f8fafc';
  targetDoc.body.style.overflow = 'hidden';
  targetDoc.body.style.height = '100vh';
}

export function openVoicePopoutWindow({ onClose } = {}) {
  if (typeof window === 'undefined' || typeof window.open !== 'function') {
    return { blocked: true, win: null, container: null };
  }

  const features = 'width=540,height=820,menubar=no,toolbar=no,location=no,status=no,resizable=yes';
  const popoutWin = window.open('', 'aura_voice_popout', features);

  if (!popoutWin || popoutWin.closed) {
    return { blocked: true, win: null, container: null };
  }

  try {
    popoutWin.document.open();
    popoutWin.document.write(
      '<!DOCTYPE html><html><head></head><body><div id="aura-voice-popout-root"></div></body></html>'
    );
    popoutWin.document.close();

    syncHeadStylesToWindow(document, popoutWin);

    let container = popoutWin.document.getElementById('aura-voice-popout-root');
    if (!container) {
      container = popoutWin.document.createElement('div');
      container.id = 'aura-voice-popout-root';
      popoutWin.document.body.appendChild(container);
    }
    container.style.height = '100%';
    container.style.width = '100%';

    if (typeof onClose === 'function') {
      popoutWin.addEventListener('beforeunload', () => onClose(), { once: true });
    }

    popoutWin.focus?.();
    return { blocked: false, win: popoutWin, container };
  } catch {
    try {
      popoutWin.close();
    } catch {
      // ignore
    }
    return { blocked: true, win: null, container: null };
  }
}
