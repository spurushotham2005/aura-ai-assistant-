import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  ChevronDown,
  FileText,
  Mic,
  Paperclip,
  RefreshCw,
  Send,
  SpellCheck,
  Square,
  X,
} from 'lucide-react';
import {
  analyzeSpellingAndGrammar,
  initSpellChecker,
  onSpellCheckerReady,
} from '../../services/spellChecker';

const PROVIDER_LABELS = {
  auto: 'Smart Router',
  groq: 'Groq',
  sarvam: 'Sarvam AI',
  pollinations: 'Pollinations AI',
};

const DEFAULT_SPEED_MODES = [
  {
    id: 'aura-auto',
    label: 'AURA AUTO',
    description: 'Automatically chooses the best model.',
  },
  {
    id: 'high',
    label: 'HIGH',
    description: 'Maximum intelligence and advanced reasoning.',
  },
  {
    id: 'medium',
    label: 'MEDIUM',
    description: 'Balanced speed and intelligence.',
  },
  {
    id: 'low',
    label: 'LOW',
    description: 'Fast responses and low latency.',
  },
];

function formatModelLabel(rawModelId, explicitLabel) {
  if (explicitLabel) return explicitLabel;
  if (!rawModelId) return '';
  const tail = String(rawModelId).split('/').pop() || String(rawModelId);
  const prettyMap = {
    'gpt-oss-120b': 'GPT-OSS 120B',
    'gpt-oss-20b': 'GPT-OSS 20B',
    'qwen3.8-27b': 'Qwen 3.8 27B',
    'allam-2-7b': 'ALLaM 2 7B',
    'sarvam-105b': 'Sarvam 105B',
    'sarvam-105b-conversations': 'Sarvam 105B Conv',
    'gpt-5.4-nano': 'GPT-5.4 Nano',
    'gpt-6.2-sol': 'GPT-6.2 Sol',
    'mistral-large-4': 'Mistral Large 4',
  };
  return prettyMap[tail.toLowerCase()] || tail;
}

const SUPPORTED_EXT_RE =
  /\.(pdf|docx|txt|md|markdown|csv|json|py|js|jsx|ts|tsx|html|css|yaml|yml|png|jpg|jpeg|webp)$/i;
const IMAGE_EXT_RE = /\.(png|jpg|jpeg|webp)$/i;

export function ComposerDock({
  input,
  onInputChange,
  onSend,
  onStop,
  isStreaming,
  attachedDocs,
  onAttachFile,
  onReplaceAttachedDoc,
  onRemoveAttachedDoc,
  isUploading,
  uploadingFilename,
  onOpenVoiceMode,
  recognitionSupported = true,
  composerInputRef,
  highlightPulse = false,
  chatInputHeight = 54,
  agents = [],
  selectedAgent = 'auto',
  onSelectAgent,
  isGuest = false,
  onGuestRestrictedAgent,
  speedModes = [],
  selectedSpeedMode = 'aura-auto',
  onSelectSpeedMode,
  routedModelMeta = null,
}) {
  const fileInputRef = useRef(null);
  const replaceInputRef = useRef(null);
  const replaceTargetIdRef = useRef(null);
  const localTextareaRef = useRef(null);
  const mirrorRef = useRef(null);
  const sendPulseTimerRef = useRef(null);
  const modelWrapRef = useRef(null);
  const agentWrapRef = useRef(null);
  const popoverRef = useRef(null);

  const [isSendingAnim, setIsSendingAnim] = useState(false);
  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const [agentMenuOpen, setAgentMenuOpen] = useState(false);
  const [dictReadyTick, setDictReadyTick] = useState(0);
  const [ignoredWords, setIgnoredWords] = useState(() => new Set());
  const [activePopover, setActivePopover] = useState(null);

  const textareaRef = composerInputRef || localTextareaRef;

  useEffect(() => {
    initSpellChecker();
    return onSpellCheckerReady(() => setDictReadyTick((t) => t + 1));
  }, []);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    const nextHeight = Math.min(Math.max(el.scrollHeight, 26), 156);
    el.style.height = `${nextHeight}px`;
    if (mirrorRef.current) {
      mirrorRef.current.style.height = `${nextHeight}px`;
      mirrorRef.current.scrollTop = el.scrollTop;
    }
  }, [input, textareaRef]);

  useEffect(() => {
    return () => {
      if (sendPulseTimerRef.current) clearTimeout(sendPulseTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!modelMenuOpen && !agentMenuOpen && !activePopover) return undefined;
    const handlePointerDown = (e) => {
      if (modelMenuOpen && modelWrapRef.current && !modelWrapRef.current.contains(e.target)) {
        setModelMenuOpen(false);
      }
      if (agentMenuOpen && agentWrapRef.current && !agentWrapRef.current.contains(e.target)) {
        setAgentMenuOpen(false);
      }
      if (
        activePopover &&
        popoverRef.current &&
        !popoverRef.current.contains(e.target) &&
        !textareaRef.current?.contains(e.target)
      ) {
        setActivePopover(null);
      }
    };
    const handleEsc = (e) => {
      if (e.key === 'Escape') {
        setModelMenuOpen(false);
        setAgentMenuOpen(false);
        setActivePopover(null);
      }
    };
    document.addEventListener('pointerdown', handlePointerDown);
    window.addEventListener('keydown', handleEsc);
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown);
      window.removeEventListener('keydown', handleEsc);
    };
  }, [modelMenuOpen, agentMenuOpen, activePopover, textareaRef]);

  const spellIssues = useMemo(
    () => analyzeSpellingAndGrammar(input, ignoredWords),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [input, ignoredWords, dictReadyTick]
  );

  useEffect(() => {
    if (!activePopover) return;
    const stillValid = spellIssues.find(
      (iss) =>
        iss.start === activePopover.issue.start &&
        iss.end === activePopover.issue.end &&
        iss.word === activePopover.issue.word
    );
    if (!stillValid) {
      setActivePopover(null);
    }
  }, [spellIssues, activePopover]);

  const speedOptions = useMemo(() => {
    const incomingMap = new Map(
      (Array.isArray(speedModes) ? speedModes : [])
        .filter((item) => item && item.id)
        .map((item) => [item.id, item])
    );
    return DEFAULT_SPEED_MODES.map((base) => {
      const live = incomingMap.get(base.id);
      return {
        ...base,
        recommendedModel: live?.recommended_model || null,
      };
    });
  }, [speedModes]);

  const normalizedMode = speedOptions.some((o) => o.id === selectedSpeedMode)
    ? selectedSpeedMode
    : 'aura-auto';

  const activeSpeedOption = useMemo(
    () => speedOptions.find((o) => o.id === normalizedMode) || speedOptions[0],
    [speedOptions, normalizedMode]
  );

  const agentOptions = useMemo(() => {
    const base = [{ id: 'auto', name: 'Auto Agent', description: 'Automatically routes to the best specialist.' }];
    for (const item of Array.isArray(agents) ? agents : []) {
      if (item?.id) {
        base.push({
          id: item.id,
          name: item.name || item.id,
          description: item.tagline || item.description || '',
          guestRestricted: item.id === 'research' || item.id === 'document',
        });
      }
    }
    return base;
  }, [agents]);

  const activeAgentOption = useMemo(
    () => agentOptions.find((a) => a.id === selectedAgent) || agentOptions[0],
    [agentOptions, selectedAgent]
  );

  const subtleActiveModelText = useMemo(() => {
    const matchesCurrentMode =
      routedModelMeta?.model &&
      (!routedModelMeta?.speed_mode || routedModelMeta.speed_mode === normalizedMode);
    if (matchesCurrentMode) {
      const name = formatModelLabel(routedModelMeta.model);
      const prov = PROVIDER_LABELS[routedModelMeta.provider] || routedModelMeta.provider || '';
      return prov ? `${name} · ${prov}` : name;
    }
    const rec = activeSpeedOption?.recommendedModel;
    if (rec?.id || rec?.label) {
      const name = formatModelLabel(rec.id, rec.label);
      const prov = rec.provider_name || PROVIDER_LABELS[rec.provider] || rec.provider || '';
      return prov ? `${name} · ${prov}` : name;
    }
    return '';
  }, [routedModelMeta, normalizedMode, activeSpeedOption]);

  const syncMirrorScroll = () => {
    if (mirrorRef.current && textareaRef.current) {
      mirrorRef.current.scrollTop = textareaRef.current.scrollTop;
    }
  };

  const openPopoverForIssue = (issue, markElement) => {
    const wrapEl = mirrorRef.current?.parentElement;
    if (!wrapEl) return;
    const wrapRect = wrapEl.getBoundingClientRect();
    let left = 12;
    let top = -8;
    if (markElement) {
      const mRect = markElement.getBoundingClientRect();
      left = Math.max(0, Math.min(mRect.left - wrapRect.left, Math.max(20, wrapRect.width - 230)));
      top = mRect.top - wrapRect.top - 8;
    }
    setActivePopover({ issue, left, top });
  };

  const findIssueAtClientPoint = (clientX, clientY) => {
    if (typeof document.elementsFromPoint !== 'function') return null;
    const els = document.elementsFromPoint(clientX, clientY);
    const markEl = els.find((el) => el.dataset && el.dataset.spellIdx !== undefined);
    if (!markEl) return null;
    const idx = Number(markEl.dataset.spellIdx);
    const issue = spellIssues[idx];
    return issue ? { issue, markEl } : null;
  };

  const handleTextareaClick = (e) => {
    if (spellIssues.length === 0) {
      setActivePopover(null);
      return;
    }
    const pointHit = findIssueAtClientPoint(e.clientX, e.clientY);
    if (pointHit) {
      openPopoverForIssue(pointHit.issue, pointHit.markEl);
      return;
    }
    const pos = e.currentTarget.selectionStart ?? -1;
    const idx = spellIssues.findIndex((iss) => pos >= iss.start && pos <= iss.end);
    if (idx >= 0) {
      const markEl = mirrorRef.current?.querySelector(`[data-spell-idx="${idx}"]`);
      openPopoverForIssue(spellIssues[idx], markEl);
    } else {
      setActivePopover(null);
    }
  };

  const handleTextareaContextMenu = (e) => {
    if (spellIssues.length === 0) return;
    const pointHit = findIssueAtClientPoint(e.clientX, e.clientY);
    if (pointHit) {
      e.preventDefault();
      openPopoverForIssue(pointHit.issue, pointHit.markEl);
      return;
    }
    const pos = e.currentTarget.selectionStart ?? -1;
    const idx = spellIssues.findIndex((iss) => pos >= iss.start && pos <= iss.end);
    if (idx >= 0) {
      e.preventDefault();
      const markEl = mirrorRef.current?.querySelector(`[data-spell-idx="${idx}"]`);
      openPopoverForIssue(spellIssues[idx], markEl);
    }
  };

  const applySuggestion = (issue, replacement) => {
    const before = input.slice(0, issue.start);
    const after = input.slice(issue.end);
    const nextText = `${before}${replacement}${after}`;
    onInputChange(nextText);
    setActivePopover(null);
    requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      const nextCaret = before.length + replacement.length;
      el.setSelectionRange(nextCaret, nextCaret);
    });
  };

  const ignoreIssue = (issue) => {
    setIgnoredWords((prev) => {
      const next = new Set(prev);
      next.add(issue.word.toLowerCase());
      return next;
    });
    setActivePopover(null);
  };

  const mirrorSegments = useMemo(() => {
    if (!input) return [];
    if (spellIssues.length === 0) return [{ text: input, issueIndex: -1 }];
    const out = [];
    let cursor = 0;
    spellIssues.forEach((iss, idx) => {
      if (iss.start > cursor) {
        out.push({ text: input.slice(cursor, iss.start), issueIndex: -1 });
      }
      out.push({ text: input.slice(iss.start, iss.end), issueIndex: idx, issue: iss });
      cursor = iss.end;
    });
    if (cursor < input.length) {
      out.push({ text: input.slice(cursor), issueIndex: -1 });
    }
    return out;
  }, [input, spellIssues]);

  const triggerSend = () => {
    const hasContent = Boolean(input.trim()) || attachedDocs.length > 0;
    if (isStreaming || !hasContent) return;
    setActivePopover(null);
    setIsSendingAnim(true);
    if (sendPulseTimerRef.current) clearTimeout(sendPulseTimerRef.current);
    sendPulseTimerRef.current = setTimeout(() => setIsSendingAnim(false), 320);
    onSend();
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      triggerSend();
    }
  };

  const handleFilesSelected = (fileList) => {
    const files = Array.from(fileList || []).filter((f) => SUPPORTED_EXT_RE.test(f.name || ''));
    files.forEach((file) => onAttachFile?.(file));
  };

  const handlePaste = (e) => {
    const items = Array.from(e.clipboardData?.files || []);
    const imgs = items.filter(
      (f) => String(f.type || '').startsWith('image/') || IMAGE_EXT_RE.test(f.name || '')
    );
    if (imgs.length > 0) {
      e.preventDefault();
      imgs.forEach((imgFile) => onAttachFile?.(imgFile));
    }
  };

  const canSend = Boolean(input.trim()) || attachedDocs.length > 0;

  return (
    <div className="composer-dock-wrap">
      {isUploading && (
        <div className="composer-toast doc-processing-toast fade-up" role="status" aria-live="polite">
          <span className="status-dot status-dot--cyan status-dot--pulse" />
          <span>Preparing {uploadingFilename ? `"${uploadingFilename}"` : 'attachment'}...</span>
        </div>
      )}

      {attachedDocs.length > 0 && (
        <div className="attached-docs-row">
          {attachedDocs.map((doc) => {
            const isImg =
              String(doc.mime_type || '').startsWith('image/') || IMAGE_EXT_RE.test(doc.filename || '');
            const apiBase = (import.meta.env.VITE_API_BASE || '').trim().replace(/\/+$/, '');
            const thumbSrc = doc.previewUrl || (doc.id ? `${apiBase}/api/documents/${doc.id}/file` : '');
            if (isImg) {
              return (
                <div key={doc.id} className="attached-image-card">
                  {thumbSrc ? (
                    <img
                      src={thumbSrc}
                      alt={doc.filename || 'Attached image preview'}
                      className="attached-image-thumb"
                    />
                  ) : (
                    <span className="attached-image-fallback">{doc.filename}</span>
                  )}
                  <div className="attached-image-actions">
                    <button
                      type="button"
                      className="attached-image-action-btn"
                      onClick={() => {
                        replaceTargetIdRef.current = doc.id;
                        replaceInputRef.current?.click();
                      }}
                      title={`Replace ${doc.filename}`}
                      aria-label={`Replace ${doc.filename}`}
                    >
                      <RefreshCw size={11} />
                    </button>
                    <button
                      type="button"
                      className="attached-image-action-btn attached-image-action-btn--remove"
                      onClick={() => onRemoveAttachedDoc(doc.id)}
                      title={`Remove ${doc.filename}`}
                      aria-label={`Remove ${doc.filename}`}
                    >
                      <X size={11} />
                    </button>
                  </div>
                  <span className="attached-image-name" title={doc.filename}>
                    {doc.filename}
                  </span>
                </div>
              );
            }
            return (
              <span key={doc.id} className="attached-doc-chip">
                <FileText size={12} />
                <span>
                  {doc.filename}
                  {doc.chunk_count > 1 ? ` (${doc.chunk_count} chunks)` : ''}
                </span>
                <button
                  type="button"
                  className="icon-btn icon-btn--xs"
                  onClick={() => onRemoveAttachedDoc(doc.id)}
                  aria-label={`Detach ${doc.filename}`}
                >
                  <X size={11} />
                </button>
              </span>
            );
          })}
        </div>
      )}

      <div
        className={`composer-shell composer-shell--studio composer-shell--unified ${
          highlightPulse ? 'composer-shell--highlight' : ''
        }`}
        style={{ minHeight: `${Math.max(chatInputHeight, 68)}px` }}
      >
        <input
          ref={fileInputRef}
          type="file"
          hidden
          multiple
          accept=".pdf,.docx,.txt,.md,.markdown,.csv,.json,.py,.js,.jsx,.ts,.tsx,.html,.css,.yaml,.yml,.png,.jpg,.jpeg,.webp"
          onChange={(e) => {
            handleFilesSelected(e.target.files);
            e.target.value = '';
          }}
        />
        <input
          ref={replaceInputRef}
          type="file"
          hidden
          accept=".png,.jpg,.jpeg,.webp"
          onChange={(e) => {
            const file = e.target.files?.[0];
            const targetId = replaceTargetIdRef.current;
            if (file && targetId && onReplaceAttachedDoc) {
              onReplaceAttachedDoc(targetId, file);
            }
            replaceTargetIdRef.current = null;
            e.target.value = '';
          }}
        />

        {/* Real-time Spellchecker Mirror + Controlled Textarea */}
        <div className="composer-spell-wrap">
          {activePopover && (
            <div
              ref={popoverRef}
              className="spell-popover glass-panel-elevated fade-up"
              style={{
                left: `${activePopover.left}px`,
                top: `${activePopover.top}px`,
              }}
              role="dialog"
              aria-label="Spelling and grammar suggestions"
            >
              <div className="spell-popover-head">
                <span
                  className={`spell-popover-badge ${
                    activePopover.issue.kind === 'grammar' ? 'spell-popover-badge--grammar' : ''
                  }`}
                >
                  <SpellCheck size={11} />
                  <span>{activePopover.issue.kind === 'grammar' ? 'Grammar' : 'Spelling'}</span>
                </span>
                <span className="spell-popover-reason">{activePopover.issue.reason}</span>
              </div>
              <div className="spell-popover-suggestions">
                {activePopover.issue.suggestions.length > 0 ? (
                  activePopover.issue.suggestions.map((sug) => (
                    <button
                      key={sug}
                      type="button"
                      className="spell-suggestion-btn"
                      onClick={() => applySuggestion(activePopover.issue, sug)}
                    >
                      {sug}
                    </button>
                  ))
                ) : (
                  <span className="spell-no-suggestions">No automatic suggestions found</span>
                )}
              </div>
              <div className="spell-popover-foot">
                <button
                  type="button"
                  className="spell-ignore-btn"
                  onClick={() => ignoreIssue(activePopover.issue)}
                >
                  Ignore
                </button>
              </div>
            </div>
          )}

          <div ref={mirrorRef} className="composer-spell-mirror" aria-hidden="true">
            {mirrorSegments.map((seg, i) =>
              seg.issueIndex >= 0 ? (
                <mark
                  key={`${seg.issueIndex}-${seg.issue.start}`}
                  data-spell-idx={seg.issueIndex}
                  className={`spell-error-mark ${
                    seg.issue.kind === 'grammar' ? 'spell-error-mark--grammar' : ''
                  }`}
                >
                  {seg.text}
                </mark>
              ) : (
                <React.Fragment key={i}>{seg.text}</React.Fragment>
              )
            )}
            {input.endsWith('\n') ? ' ' : null}
          </div>

          <textarea
            ref={textareaRef}
            className="composer-textarea composer-textarea--spell"
            rows={1}
            spellCheck={false}
            placeholder="Message AURA, attach image(s)/files, or describe an image to generate..."
            value={input}
            onChange={(e) => onInputChange(e.target.value)}
            onScroll={syncMirrorScroll}
            onClick={handleTextareaClick}
            onContextMenu={handleTextareaContextMenu}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            aria-label="Message AURA"
          />
        </div>

        {/* Bottom Composer Control Bar: Speed-Based Model Selector + Active Model Hint + Tools/Send */}
        <div className="composer-controls-bar">
          <div className="composer-speed-wrap">
            <div ref={modelWrapRef} className="unified-model-selector">
              <button
                type="button"
                className={`unified-model-trigger ${modelMenuOpen ? 'unified-model-trigger--open' : ''}`}
                onClick={() => {
                  setAgentMenuOpen(false);
                  setModelMenuOpen((v) => !v);
                }}
                aria-haspopup="listbox"
                aria-expanded={modelMenuOpen}
                title={`${activeSpeedOption.label} — ${activeSpeedOption.description}`}
              >
                <span className="unified-model-trigger-name">{activeSpeedOption.label}</span>
                <ChevronDown size={13} />
              </button>

              {modelMenuOpen && (
                <div
                  className="unified-model-dropdown speed-mode-dropdown glass-panel-elevated fade-up"
                  role="listbox"
                  aria-label="Speed-Based Model Selection"
                >
                  <div className="unified-model-list">
                    {speedOptions.map((opt) => {
                      const isSelected = opt.id === normalizedMode;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          role="option"
                          aria-selected={isSelected}
                          className={`unified-model-option speed-mode-option ${
                            isSelected ? 'unified-model-option--active speed-mode-option--active' : ''
                          }`}
                          onClick={() => {
                            onSelectSpeedMode?.(opt.id);
                            setModelMenuOpen(false);
                          }}
                        >
                          <span className="unified-model-option-label">{opt.label}</span>
                          <span className="unified-model-option-desc">{opt.description}</span>
                          {isSelected && <Check size={14} className="unified-model-check" />}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            {onSelectAgent && agentOptions.length > 1 && (
              <div ref={agentWrapRef} className="unified-model-selector composer-agent-selector">
                <button
                  type="button"
                  className={`unified-model-trigger composer-agent-trigger ${
                    agentMenuOpen ? 'unified-model-trigger--open' : ''
                  }`}
                  onClick={() => {
                    setModelMenuOpen(false);
                    setAgentMenuOpen((v) => !v);
                  }}
                  aria-haspopup="listbox"
                  aria-expanded={agentMenuOpen}
                  title={`Active AI Agent: ${activeAgentOption.name}`}
                >
                  <span className="unified-model-trigger-name">{activeAgentOption.name}</span>
                  <ChevronDown size={13} />
                </button>

                {agentMenuOpen && (
                  <div
                    className="unified-model-dropdown speed-mode-dropdown glass-panel-elevated fade-up"
                    role="listbox"
                    aria-label="AI Agent Selection"
                  >
                    <div className="unified-model-list">
                      {agentOptions.map((agent) => {
                        const isSelected = agent.id === (selectedAgent || 'auto');
                        const lockedForGuest = isGuest && agent.guestRestricted;
                        return (
                          <button
                            key={agent.id}
                            type="button"
                            role="option"
                            aria-selected={isSelected}
                            className={`unified-model-option speed-mode-option ${
                              isSelected ? 'unified-model-option--active speed-mode-option--active' : ''
                            }`}
                            onClick={() => {
                              setAgentMenuOpen(false);
                              if (lockedForGuest) {
                                onGuestRestrictedAgent?.(
                                  agent.id === 'document' ? 'documents' : agent.id
                                );
                                return;
                              }
                              onSelectAgent(agent.id);
                            }}
                          >
                            <span className="unified-model-option-label">
                              {agent.name}
                              {lockedForGuest ? ' (Sign in)' : ''}
                            </span>
                            {agent.description && (
                              <span className="unified-model-option-desc">{agent.description}</span>
                            )}
                            {isSelected && <Check size={14} className="unified-model-check" />}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}

            {subtleActiveModelText && (
              <span
                className="composer-active-model-hint"
                title={`Active model engine: ${subtleActiveModelText}`}
              >
                {subtleActiveModelText}
              </span>
            )}
          </div>

          <div className="composer-right-actions">
            <button
              type="button"
              className="composer-circle-tool"
              title="Attach image(s) or documents (PNG, JPG, WEBP, PDF, DOCX, Code)"
              aria-label="Attach image or file"
              disabled={isUploading || isStreaming}
              onClick={() => fileInputRef.current?.click()}
            >
              <Paperclip size={15} />
            </button>

            <button
              type="button"
              className="composer-circle-tool"
              title={recognitionSupported ? 'Open AURA Voice Mode' : 'Open Voice Mode'}
              aria-label="Open Voice Mode"
              onClick={() => onOpenVoiceMode?.()}
            >
              <Mic size={15} />
            </button>

            {isStreaming ? (
              <button
                type="button"
                className="send-btn send-btn--stop"
                onClick={onStop}
                title="Stop generating"
                aria-label="Stop generating"
              >
                <Square size={13} />
              </button>
            ) : (
              <button
                type="button"
                className={`composer-arrow-send aura-arrow-send ${
                  isSendingAnim ? 'aura-arrow-send--sending' : ''
                }`}
                disabled={!canSend}
                onClick={triggerSend}
                title="Send message"
                aria-label="Send message"
              >
                <Send size={16} strokeWidth={2.2} className="aura-arrow-send-icon" />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
