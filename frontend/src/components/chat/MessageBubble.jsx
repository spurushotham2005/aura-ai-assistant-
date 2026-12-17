import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeHighlight from 'rehype-highlight';
import rehypeSanitize, { defaultSchema } from 'rehype-sanitize';
import {
  Check,
  Copy,
  Download,
  ImageOff,
  Maximize2,
  RefreshCw,
  Square,
  Volume2,
  X,
} from 'lucide-react';
import { AgentIcon } from '../agents/AgentIcon';
import { CitationList } from '../research/CitationList';
import { buildApiUrl } from '../../services/api';
import { AuraImageCompletionBurst, AuraImageGenerationCard } from './AuraImageStage';

const SAFE_MARKDOWN_SCHEMA = {
  ...defaultSchema,
  attributes: {
    ...defaultSchema.attributes,
    code: [...(defaultSchema.attributes?.code || []), ['className', /^language-/, /^hljs/]],
    span: [...(defaultSchema.attributes?.span || []), ['className', /^hljs/]],
    pre: [...(defaultSchema.attributes?.pre || []), ['className', /^hljs/]],
  },
};

const LANG_DISPLAY_NAMES = {
  js: 'JavaScript',
  javascript: 'JavaScript',
  jsx: 'React JSX',
  ts: 'TypeScript',
  typescript: 'TypeScript',
  tsx: 'React TSX',
  py: 'Python',
  python: 'Python',
  java: 'Java',
  html: 'HTML',
  xml: 'XML',
  css: 'CSS',
  scss: 'SCSS',
  sql: 'SQL',
  json: 'JSON',
  yaml: 'YAML',
  yml: 'YAML',
  bash: 'Bash',
  sh: 'Shell',
  zsh: 'Shell',
  powershell: 'PowerShell',
  ps1: 'PowerShell',
  c: 'C',
  cpp: 'C++',
  'c++': 'C++',
  csharp: 'C#',
  cs: 'C#',
  go: 'Go',
  golang: 'Go',
  rust: 'Rust',
  rs: 'Rust',
  php: 'PHP',
  ruby: 'Ruby',
  rb: 'Ruby',
  swift: 'Swift',
  kotlin: 'Kotlin',
  kt: 'Kotlin',
  md: 'Markdown',
  markdown: 'Markdown',
  plaintext: 'Text',
  text: 'Text',
};

function formatLanguageLabel(rawClassName = '') {
  const match = /language-([^\s]+)/i.exec(rawClassName || '');
  if (!match) return 'Code';
  const key = match[1].toLowerCase();
  if (LANG_DISPLAY_NAMES[key]) return LANG_DISPLAY_NAMES[key];
  return key.charAt(0).toUpperCase() + key.slice(1);
}

const PROVIDER_DISPLAY_LABELS = {
  groq: 'Groq',
  sarvam: 'Sarvam AI',
  pollinations: 'Pollinations AI',
};

function formatProviderLabel(rawProvider = '') {
  const key = String(rawProvider || '').trim().toLowerCase();
  if (!key || key === 'auto') return '';
  if (PROVIDER_DISPLAY_LABELS[key]) return PROVIDER_DISPLAY_LABELS[key];
  return key.charAt(0).toUpperCase() + key.slice(1);
}

function formatLatencyLabel(latencyMs) {
  const ms = Number(latencyMs);
  if (!Number.isFinite(ms) || ms <= 0) return '';
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`;
}

function getDistinctModelChain(modelsUsed) {
  if (!Array.isArray(modelsUsed) || modelsUsed.length === 0) return [];
  const chain = [];
  for (const item of modelsUsed) {
    const modelName = typeof item === 'string' ? item.trim() : String(item?.model || '').trim();
    if (!modelName) continue;
    if (chain[chain.length - 1] !== modelName) {
      chain.push(modelName);
    }
  }
  return chain;
}

function extractNodeText(node) {
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(extractNodeText).join('');
  if (node && typeof node === 'object' && node.props?.children !== undefined) {
    return extractNodeText(node.props.children);
  }
  return '';
}

async function writeClipboardText(text) {
  if (!text) return false;
  if (navigator?.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return true;
  }
  const helper = document.createElement('textarea');
  helper.value = text;
  helper.style.position = 'fixed';
  helper.style.opacity = '0';
  document.body.appendChild(helper);
  helper.select();
  const ok = document.execCommand('copy');
  document.body.removeChild(helper);
  return ok;
}

function getScopedSelectionOrText(containerEl, fallbackText) {
  try {
    const sel = window.getSelection?.();
    const selected = sel ? sel.toString().trim() : '';
    if (selected && containerEl) {
      const anchorInBox = sel.anchorNode && containerEl.contains(sel.anchorNode);
      const focusInBox = sel.focusNode && containerEl.contains(sel.focusNode);
      if (anchorInBox && focusInBox) {
        return selected;
      }
    }
  } catch {
    // ignore selection fallback errors
  }
  return fallbackText || '';
}

function PreCodeBlock({ children, ...preProps }) {
  const [copied, setCopied] = useState(false);

  const childArray = React.Children.toArray(children);
  const codeChild = childArray.find((ch) => React.isValidElement(ch));
  const codeClassName = codeChild?.props?.className || '';
  const languageLabel = formatLanguageLabel(codeClassName);
  const rawCode = extractNodeText(children).replace(/\n$/, '');

  const handleCopy = async () => {
    try {
      await writeClipboardText(rawCode);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // clipboard unavailable
    }
  };

  return (
    <div className="code-block-shell">
      <div className="code-block-header">
        <span className="code-block-lang">{languageLabel}</span>
        <button
          type="button"
          className={`copy-code-btn copy-code-btn--visible ${copied ? 'copy-code-btn--copied' : ''}`}
          onClick={handleCopy}
          aria-label={`Copy ${languageLabel} code`}
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
          <span>{copied ? 'Copied!' : 'Copy Code'}</span>
        </button>
      </div>
      <pre {...preProps}>{children}</pre>
    </div>
  );
}

function InlineCode({ className, children, ...props }) {
  return (
    <code className={className} {...props}>
      {children}
    </code>
  );
}

function SafeExternalLink({ href, children, ...props }) {
  const safeHref =
    typeof href === 'string' && /^(https?:\/\/|mailto:|\/)/i.test(href.trim()) ? href : '#';
  return (
    <a href={safeHref} target="_blank" rel="noopener noreferrer" {...props}>
      {children}
    </a>
  );
}

const CALLOUT_PREFIX_RE =
  /^(important|note|warning|key takeaway|takeaway|definition|conclusion|summary|essential|tip|remember)\b\s*[:\-–]?/i;

function isImportantLeadElement(children) {
  const arr = React.Children.toArray(children);
  if (!arr.length) return false;
  const first = arr[0];
  if (React.isValidElement(first) && first.type === 'strong') {
    const labelText = extractNodeText(first.props?.children || '').trim();
    return CALLOUT_PREFIX_RE.test(labelText);
  }
  if (typeof first === 'string') {
    return CALLOUT_PREFIX_RE.test(first.trim());
  }
  return false;
}

function SmartParagraph({ children, ...props }) {
  const isCallout = isImportantLeadElement(children);
  if (!isCallout) {
    return <p {...props}>{children}</p>;
  }
  const arr = React.Children.toArray(children);
  const first = arr[0];
  if (React.isValidElement(first) && first.type === 'strong') {
    const rest = arr.slice(1);
    return (
      <p className="aura-blue-inline-callout" {...props}>
        <strong className="aura-blue-callout-tag">{first.props?.children}</strong>
        {rest}
      </p>
    );
  }
  return (
    <p className="aura-blue-inline-callout" {...props}>
      {children}
    </p>
  );
}

function SmartBlockquote({ children, ...props }) {
  return (
    <blockquote className="aura-blue-callout" {...props}>
      {children}
    </blockquote>
  );
}

function FullscreenImageModal({ image, onClose }) {
  useEffect(() => {
    if (!image) return undefined;
    const handleEsc = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [image, onClose]);

  if (!image) return null;

  return createPortal(
    <div
      className="aura-lightbox-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Full-screen image preview"
      onClick={onClose}
    >
      <div className="aura-lightbox-card glass-panel-elevated" onClick={(e) => e.stopPropagation()}>
        <div className="aura-lightbox-head">
          <div className="aura-lightbox-meta">
            <strong>{image.title || 'Image Preview'}</strong>
            {image.dims && <span className="aura-generated-image-dims">{image.dims}</span>}
          </div>
          <div className="aura-lightbox-actions">
            {image.downloadHref && (
              <a
                className="aura-image-download-btn"
                href={image.downloadHref}
                download={image.filename || 'aura-image.png'}
              >
                <Download size={13} />
                <span>Download</span>
              </a>
            )}
            <button
              type="button"
              className="icon-btn"
              onClick={onClose}
              aria-label="Close full-screen preview"
            >
              <X size={16} />
            </button>
          </div>
        </div>
        <div className="aura-lightbox-body">
          <img src={image.src} alt={image.title || 'Full-screen preview'} />
        </div>
      </div>
    </div>,
    document.body
  );
}

export function MessageBubble({
  message,
  agentMap,
  isStreaming,
  isSpeakingThis,
  synthesisSupported,
  voiceEnabled,
  onSpeakMessage,
  onStopSpeaking,
  onStopGenerating,
  onRegenerateImage,
}) {
  const [copiedMsg, setCopiedMsg] = useState(false);
  const [copiedImage, setCopiedImage] = useState('');
  const [lightboxImage, setLightboxImage] = useState(null);
  const [failedImages, setFailedImages] = useState({});
  const bubbleRef = useRef(null);
  const copyImgTimerRef = useRef(null);
  const isUser = message.role === 'user';
  const agent = message.agent_id ? agentMap[message.agent_id] : null;
  const latencyMs = message.metadata?.latency_ms;
  const latencyLabel = !isStreaming ? formatLatencyLabel(latencyMs) : '';
  const actualAgentName =
    message.metadata?.agent_name ||
    agent?.name ||
    (message.agent_id === 'guest' ? 'AURA Guest Chat' : '');
  const actualProvider = formatProviderLabel(message.metadata?.provider || message.provider || '');
  const actualModel = String(message.model || '').trim();
  const modelChain = getDistinctModelChain(message.metadata?.models_used);
  const switchedModels = modelChain.length > 1;
  const fallbackUsed = Boolean(message.metadata?.fallback_used);
  const executionStatus = message.error ? 'Error' : isStreaming ? 'Thinking' : 'Completed';
  const showMetaStrip = Boolean(
    actualAgentName || actualProvider || actualModel || latencyLabel || isStreaming || message.error
  );

  const resolveMediaUrl = (rawUrl = '') => {
    const clean = String(rawUrl || '').trim();
    if (!clean) return '';
    if (clean.startsWith('http') || clean.startsWith('blob:') || clean.startsWith('data:')) {
      return clean;
    }
    return buildApiUrl(clean);
  };

  useEffect(
    () => () => {
      if (copyImgTimerRef.current) clearTimeout(copyImgTimerRef.current);
    },
    []
  );

  const copyGeneratedImage = async (imgSrc) => {
    try {
      let copiedKind = 'link';
      if (
        typeof navigator !== 'undefined' &&
        navigator.clipboard?.write &&
        typeof ClipboardItem !== 'undefined'
      ) {
        try {
          const resp = await fetch(imgSrc, { credentials: 'include' });
          if (resp.ok) {
            const rawBlob = await resp.blob();
            let pngBlob = rawBlob;
            if (rawBlob.type !== 'image/png' && typeof document !== 'undefined') {
              const objUrl = URL.createObjectURL(rawBlob);
              try {
                const img = await new Promise((resolve, reject) => {
                  const el = new Image();
                  el.onload = () => resolve(el);
                  el.onerror = reject;
                  el.src = objUrl;
                });
                const canvas = document.createElement('canvas');
                canvas.width = img.naturalWidth || img.width;
                canvas.height = img.naturalHeight || img.height;
                const ctx = canvas.getContext('2d');
                ctx?.drawImage(img, 0, 0);
                const converted = await new Promise((resolve) =>
                  canvas.toBlob((b) => resolve(b), 'image/png')
                );
                if (converted) pngBlob = converted;
              } finally {
                URL.revokeObjectURL(objUrl);
              }
            }
            if (pngBlob.type === 'image/png') {
              await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngBlob })]);
              copiedKind = 'image';
            }
          }
        } catch {
          copiedKind = 'link';
        }
      }
      if (copiedKind === 'link') {
        const absoluteUrl =
          typeof window !== 'undefined' && imgSrc.startsWith('/')
            ? `${window.location.origin}${imgSrc}`
            : imgSrc;
        await writeClipboardText(absoluteUrl);
      }
      setCopiedImage(copiedKind);
      if (copyImgTimerRef.current) clearTimeout(copyImgTimerRef.current);
      copyImgTimerRef.current = setTimeout(() => setCopiedImage(''), 2000);
    } catch {
      // ignore clipboard errors
    }
  };

  const copyMessage = async () => {
    try {
      const target = getScopedSelectionOrText(bubbleRef.current, message.content || '');
      if (!target) return;
      await writeClipboardText(target);
      setCopiedMsg(true);
      setTimeout(() => setCopiedMsg(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  if (isUser) {
    const userAttachments = Array.isArray(message.metadata?.attachments)
      ? message.metadata.attachments
      : [];
    return (
      <div className="msg-row msg-row--user fade-up">
        <div ref={bubbleRef} className="msg-bubble msg-bubble--user">
          <div className="msg-user-header">
            <span className="msg-user-label">You</span>
            <div className={`msg-hover-actions ${copiedMsg ? 'msg-hover-actions--visible' : ''}`}>
              <button
                type="button"
                className={`msg-copy-pill ${copiedMsg ? 'msg-copy-pill--copied' : ''}`}
                onClick={copyMessage}
                title="Copy message"
                aria-label="Copy message"
              >
                {copiedMsg ? <Check size={12} /> : <Copy size={12} />}
                <span>{copiedMsg ? 'Copied!' : 'Copy'}</span>
              </button>
            </div>
          </div>

          {userAttachments.length > 0 && (
            <div className="user-attachments-grid">
              {userAttachments.map((att, idx) => {
                const rawUrl = att.previewUrl || att.url || (att.id ? `/api/documents/${att.id}/file` : '');
                const src = resolveMediaUrl(rawUrl);
                if (!src) return null;
                const attKey = `att:${att.id || idx}`;
                if (failedImages[attKey]) {
                  return (
                    <div key={att.id || idx} className="aura-image-unavailable aura-image-unavailable--thumb" role="status">
                      <ImageOff size={15} />
                      <span>Image unavailable</span>
                    </div>
                  );
                }
                return (
                  <button
                    key={att.id || idx}
                    type="button"
                    className="user-attachment-thumb-btn"
                    onClick={() =>
                      setLightboxImage({
                        src,
                        title: att.filename || 'Attached image',
                        downloadHref: src,
                        filename: att.filename || 'image.png',
                      })
                    }
                    title={`View ${att.filename || 'image'}`}
                  >
                    <img
                      src={src}
                      alt={att.filename || 'Attached image'}
                      onError={() =>
                        setFailedImages((prev) => ({ ...prev, [attKey]: true }))
                      }
                    />
                  </button>
                );
              })}
            </div>
          )}

          {message.content && <div className="msg-user-text">{message.content}</div>}
        </div>
        <FullscreenImageModal image={lightboxImage} onClose={() => setLightboxImage(null)} />
      </div>
    );
  }

  const generatedImage = message.metadata?.generated_image || null;
  const justCompletedImage = Boolean(message._auraImageJustCompleted && generatedImage);
  const isImageInProgress = Boolean(
    message.metadata?.type === 'image_generation' && !generatedImage && !message.error
  );
  const rawProgress = Number(message.metadata?.image_progress ?? 8);
  const displayProgress = Math.max(2, Math.min(99, Math.round(rawProgress)));
  const imageEstimated = message.metadata?.image_estimated !== false;
  const canInteract = Boolean(!isStreaming && message.content && !message.error);

  return (
    <div className="msg-row msg-row--assistant fade-up">
      <div ref={bubbleRef} className="msg-bubble msg-bubble--assistant glass-card">
        <div className="msg-assistant-header">
          <div className="msg-agent-badge">
            <AgentIcon
              icon={agent?.icon || 'core'}
              size={14}
              color={agent?.accent_color || 'var(--accent-sky)'}
            />
            <span>AURA</span>
          </div>

          {canInteract && (
            <div className={`msg-hover-actions ${copiedMsg ? 'msg-hover-actions--visible' : ''}`}>
              {synthesisSupported && voiceEnabled && (
                isSpeakingThis ? (
                  <button
                    type="button"
                    className="icon-btn icon-btn--xs icon-btn--pinned"
                    onClick={onStopSpeaking}
                    title="Stop speaking"
                    aria-label="Stop speaking"
                  >
                    <Square size={11} />
                  </button>
                ) : (
                  <button
                    type="button"
                    className="icon-btn icon-btn--xs"
                    onClick={() => onSpeakMessage?.(message)}
                    title="Read response aloud"
                    aria-label="Read response aloud"
                  >
                    <Volume2 size={13} />
                  </button>
                )
              )}

              <button
                type="button"
                className={`msg-copy-pill ${copiedMsg ? 'msg-copy-pill--copied' : ''}`}
                onClick={copyMessage}
                title="Copy response (or highlighted selection)"
                aria-label="Copy response"
              >
                {copiedMsg ? <Check size={12} /> : <Copy size={12} />}
                <span>{copiedMsg ? 'Copied!' : 'Copy Response'}</span>
              </button>
            </div>
          )}
        </div>

        <div className="aura-prose">
          {message.error ? (
            <div className="drawer-error">{message.error}</div>
          ) : isImageInProgress ? (
            <AuraImageGenerationCard
              progress={displayProgress}
              estimated={imageEstimated}
              statusText={message.statusText || ''}
              dimensions={message.metadata?.dimensions || ''}
              onCancel={onStopGenerating}
            />
          ) : (
            <>
              {message.content ? (
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  rehypePlugins={[
                    [rehypeHighlight, { detect: true, ignoreMissing: true }],
                    [rehypeSanitize, SAFE_MARKDOWN_SCHEMA],
                  ]}
                  components={{
                    pre: PreCodeBlock,
                    code: InlineCode,
                    a: SafeExternalLink,
                    p: SmartParagraph,
                    blockquote: SmartBlockquote,
                  }}
                >
                  {message.content}
                </ReactMarkdown>
              ) : (
                <div className="typing-indicator" role="status" aria-live="polite">
                  <div className="typing-dots" aria-hidden="true">
                    <span className="typing-dot" />
                    <span className="typing-dot" />
                    <span className="typing-dot" />
                  </div>
                  <span>{message.statusText || 'AURA is thinking...'}</span>
                </div>
              )}

              {generatedImage && (() => {
                const imgSrc = resolveMediaUrl(generatedImage.url || '');
                const downloadHref = resolveMediaUrl(
                  generatedImage.download_url || `${generatedImage.url || ''}?download=true`
                );
                const ext =
                  generatedImage.mime_type === 'image/png'
                    ? 'png'
                    : generatedImage.mime_type === 'image/webp'
                    ? 'webp'
                    : 'jpg';
                const filename = `aura-image-${String(generatedImage.id || 'artwork').slice(0, 8)}.${ext}`;
                const dims =
                  generatedImage.width && generatedImage.height
                    ? `${generatedImage.width}×${generatedImage.height}`
                    : '';
                const imgKey = `gen:${generatedImage.id || imgSrc}`;
                const isUnavailable = !imgSrc || Boolean(failedImages[imgKey]);
                return (
                  <figure
                    className={`aura-generated-image-card ${
                      justCompletedImage && !isUnavailable ? 'aura-generated-image-card--revealed' : ''
                    }`}
                  >
                    {isUnavailable ? (
                      <div className="aura-image-unavailable" role="status">
                        <ImageOff size={22} />
                        <div className="aura-image-unavailable-copy">
                          <strong>Image unavailable or expired</strong>
                          <span>
                            This image could not be retrieved from storage. You can regenerate it from the prompt below.
                          </span>
                        </div>
                        {onRegenerateImage && generatedImage.prompt && (
                          <button
                            type="button"
                            className="aura-image-action-btn"
                            disabled={isStreaming}
                            onClick={() => onRegenerateImage(generatedImage.prompt)}
                          >
                            <RefreshCw size={13} />
                            <span>Regenerate</span>
                          </button>
                        )}
                      </div>
                    ) : (
                      <div
                        className="aura-generated-image-frame aura-generated-image-frame--interactive"
                        onClick={() =>
                          setLightboxImage({
                            src: imgSrc,
                            title: generatedImage.prompt || 'Generated Artwork',
                            dims,
                            downloadHref,
                            filename,
                          })
                        }
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            setLightboxImage({
                              src: imgSrc,
                              title: generatedImage.prompt || 'Generated Artwork',
                              dims,
                              downloadHref,
                              filename,
                            });
                          }
                        }}
                        title="Click to view full screen"
                      >
                        <img
                          src={imgSrc}
                          alt={generatedImage.prompt || 'Generated artwork'}
                          loading="lazy"
                          onError={() =>
                            setFailedImages((prev) => ({ ...prev, [imgKey]: true }))
                          }
                        />
                        <AuraImageCompletionBurst active={justCompletedImage} />
                      </div>
                    )}
                    {!isUnavailable && (
                      <figcaption className="aura-generated-image-footer">
                        <div className="aura-generated-image-info">
                          {justCompletedImage && (
                            <span className="aura-img-success-badge" role="status">
                              <Check size={12} />
                              <span>Image generated successfully</span>
                            </span>
                          )}
                          {dims && <span className="aura-generated-image-dims">{dims}</span>}
                        </div>
                        <div className="aura-generated-image-actions">
                          <button
                            type="button"
                            className="aura-image-action-btn"
                            onClick={() =>
                              setLightboxImage({
                                src: imgSrc,
                                title: generatedImage.prompt || 'Generated Artwork',
                                dims,
                                downloadHref,
                                filename,
                              })
                            }
                            aria-label="View full screen"
                            title="Full Screen"
                          >
                            <Maximize2 size={13} />
                            <span>Full Screen</span>
                          </button>
                          <button
                            type="button"
                            className="aura-image-action-btn"
                            onClick={() => copyGeneratedImage(imgSrc)}
                            aria-label="Copy generated image"
                            title="Copy image (or link fallback)"
                          >
                            {copiedImage ? <Check size={13} /> : <Copy size={13} />}
                            <span>
                              {copiedImage === 'image'
                                ? 'Copied!'
                                : copiedImage === 'link'
                                ? 'Link Copied'
                                : 'Copy'}
                            </span>
                          </button>
                          {onRegenerateImage && generatedImage.prompt && (
                            <button
                              type="button"
                              className="aura-image-action-btn"
                              disabled={isStreaming}
                              onClick={() => onRegenerateImage(generatedImage.prompt)}
                              aria-label="Regenerate image"
                              title="Regenerate image"
                            >
                              <RefreshCw size={13} />
                              <span>Regenerate</span>
                            </button>
                          )}
                          <a
                            className="aura-image-download-btn"
                            href={downloadHref}
                            download={filename}
                            aria-label="Download generated image"
                          >
                            <Download size={13} />
                            <span>Download</span>
                          </a>
                        </div>
                      </figcaption>
                    )}
                  </figure>
                );
              })()}
            </>
          )}
          {isStreaming && message.content && !message.error && !isImageInProgress && (
            <span className="streaming-pulse" />
          )}
        </div>

        {Array.isArray(message?.metadata?.citations) && message.metadata.citations.length > 0 && (
          <CitationList citations={message.metadata.citations} compact />
        )}

        {showMetaStrip ? (
          <div className="msg-footer-meta msg-meta-strip" aria-label="Execution details">
            {actualAgentName && (
              <span className="msg-meta-item">
                <span className="msg-meta-key">Agent</span>
                <span className="msg-meta-val">{actualAgentName}</span>
              </span>
            )}
            {actualProvider && (
              <span className="msg-meta-item">
                <span className="msg-meta-key">Provider</span>
                <span className="msg-meta-val">{actualProvider}</span>
              </span>
            )}
            {actualModel && (
              <span className="msg-meta-item">
                <span className="msg-meta-key">Model</span>
                <span className="msg-meta-val msg-meta-model">{actualModel}</span>
              </span>
            )}
            {switchedModels && (
              <span className="msg-meta-item msg-meta-item--switch" title="Models used during execution">
                <span className="msg-meta-key">Switched</span>
                <span className="msg-meta-val msg-meta-model">{modelChain.join(' → ')}</span>
              </span>
            )}
            {!switchedModels && fallbackUsed && (
              <span className="msg-meta-item msg-meta-item--switch">
                <span className="msg-meta-val">Fallback</span>
              </span>
            )}
            <span
              className={`msg-meta-status ${
                message.error
                  ? 'msg-meta-status--error'
                  : isStreaming
                  ? 'msg-meta-status--active'
                  : 'msg-meta-status--done'
              }`}
            >
              {executionStatus}
            </span>
            {latencyLabel && (
              <span className="msg-meta-item msg-meta-time">
                <span className="msg-meta-val">{latencyLabel}</span>
              </span>
            )}
          </div>
        ) : null}
      </div>

      <FullscreenImageModal image={lightboxImage} onClose={() => setLightboxImage(null)} />
    </div>
  );
}
