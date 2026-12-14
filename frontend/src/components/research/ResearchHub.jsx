import React, { useMemo, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeHighlight from 'rehype-highlight';
import {
  ArrowRight,
  Bookmark,
  BookmarkCheck,
  Brain,
  Check,
  Compass,
  Copy,
  GitCompare,
  Globe,
  History,
  Layers,
  Link2,
  MessageSquare,
  MessageSquarePlus,
  Search,
  ShieldAlert,
  Sparkles,
  Square,
  Trash2,
} from 'lucide-react';
import { CitationList } from './CitationList';
import { extractRecentResearchSessions } from '../../services/spatialData';
import { formatRelativeTime } from '../../services/workspacePrefs';

const RESEARCH_MODES = [
  {
    id: 'web_search',
    label: 'Live Web Search',
    icon: Globe,
    description: 'Search live multi-source information with citations.',
  },
  {
    id: 'deep',
    label: 'Deep Research',
    icon: Sparkles,
    description: 'Decompose into sub-questions & produce a 8-section report.',
  },
  {
    id: 'comparison',
    label: 'Compare Topics',
    icon: GitCompare,
    description: 'Structured side-by-side table, trade-offs & sources.',
  },
  {
    id: 'webpage',
    label: 'Summarize Website',
    icon: Link2,
    description: 'Safely extract & summarize any public http(s) URL.',
  },
];

export function ResearchHub({
  researchAgent,
  researchStatus,
  researchReports = [],
  activeReport,
  activeTab = 'web_search',
  onChangeTab,
  isRunning = false,
  statusText = '',
  errorMessage = '',
  conversations = [],
  onRunResearch,
  onStopResearch,
  onSummarizeUrl,
  onSelectReport,
  onToggleSaveReport,
  onDeleteReport,
  onSaveReportToMemory,
  onContinueInChat,
  onSelectConversation,
}) {
  const [queryText, setQueryText] = useState('');
  const [compareA, setCompareA] = useState('');
  const [compareB, setCompareB] = useState('');
  const [compareCriteria, setCompareCriteria] = useState('');
  const [urlInput, setUrlInput] = useState('');
  const [urlQuestion, setUrlQuestion] = useState('');
  const [historyFilter, setHistoryFilter] = useState('');
  const [historyView, setHistoryView] = useState('all'); // 'all' | 'saved'
  const [copiedReport, setCopiedReport] = useState(false);

  const researchSessions = extractRecentResearchSessions(conversations);
  const starterPrompts = useMemo(
    () =>
      researchAgent?.starter_prompts || [
        'Latest developments in open-weight AI models in 2026',
        'Deep research on WebAssembly vs containers for edge computing',
        'Compare FastAPI, Django Ninja, and Litestar with pros and cons',
      ],
    [researchAgent]
  );

  const savedCount = useMemo(
    () => researchReports.filter((r) => Boolean(r.is_saved)).length,
    [researchReports]
  );

  const filteredReports = useMemo(() => {
    const q = historyFilter.trim().toLowerCase();
    return researchReports.filter((r) => {
      if (historyView === 'saved' && !r.is_saved) return false;
      if (!q) return true;
      return (
        (r.title || '').toLowerCase().includes(q) ||
        (r.query || '').toLowerCase().includes(q) ||
        (r.summary || '').toLowerCase().includes(q)
      );
    });
  }, [researchReports, historyFilter, historyView]);

  const handleSubmit = (e) => {
    e.preventDefault();
    if (isRunning) return;

    if (activeTab === 'webpage') {
      const cleanedUrl = urlInput.trim();
      if (!cleanedUrl) return;
      onSummarizeUrl?.({ url: cleanedUrl, question: urlQuestion.trim() });
      return;
    }

    if (activeTab === 'comparison') {
      const a = compareA.trim();
      const b = compareB.trim();
      const extra = compareCriteria.trim();
      const composed =
        a && b
          ? `Compare ${a} vs ${b}${extra ? ` focusing on ${extra}` : ''}`
          : queryText.trim();
      if (!composed) return;
      onRunResearch?.({ query: composed, mode: 'comparison' });
      return;
    }

    const q = queryText.trim();
    if (!q) return;
    onRunResearch?.({ query: q, mode: activeTab });
  };

  const handleCopyMarkdown = async () => {
    if (!activeReport?.report_markdown) return;
    try {
      await navigator.clipboard.writeText(activeReport.report_markdown);
      setCopiedReport(true);
      setTimeout(() => setCopiedReport(false), 1800);
    } catch {
      // clipboard unavailable
    }
  };

  const jinaReady = Boolean(
    researchStatus?.jina_configured || researchStatus?.tavily_configured
  );

  return (
    <section className="workspace-view fade-up">
      <div className="workspace-view-header">
        <div>
          <h2 className="workspace-view-title gradient-title heading-cyan-highlight">
            Research &amp; Live Web Intelligence
          </h2>
          <p className="workspace-view-sub">
            Real-time multi-source Jina AI search, multi-step deep research reports, structured
            comparisons, and SSRF-safe Jina Reader webpage summarization.
          </p>
        </div>

        <div
          className={`research-status-badge ${
            jinaReady ? 'research-status-badge--online' : 'research-status-badge--warn'
          }`}
        >
          <span
            className={`status-dot ${
              jinaReady ? 'status-dot--cyan status-dot--pulse' : 'status-dot--warn'
            }`}
          />
          <span>
            {jinaReady
              ? 'Jina AI Live Search & Reader Connected'
              : 'Live Search Key Missing (Set JINA_API_KEY in .env)'}
          </span>
        </div>
      </div>

      {/* Mode Switcher */}
      <div className="research-mode-tabs" role="tablist" aria-label="Research modes">
        {RESEARCH_MODES.map((m) => {
          const IconComp = m.icon;
          const isActive = activeTab === m.id;
          return (
            <button
              key={m.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              className={`research-mode-tab glass-card--interactive ${
                isActive ? 'research-mode-tab--active' : ''
              }`}
              onClick={() => onChangeTab?.(m.id)}
            >
              <IconComp
                size={15}
                style={{ color: isActive ? 'var(--accent-cyan)' : '#94a3b8' }}
              />
              <div className="research-mode-tab-copy">
                <strong>{m.label}</strong>
                <span>{m.description}</span>
              </div>
            </button>
          );
        })}
      </div>

      {/* Mode Query Workbench */}
      <form className="glass-card research-workbench-card" onSubmit={handleSubmit}>
        {activeTab === 'webpage' ? (
          <div className="research-form-stack">
            <div className="research-input-row">
              <Link2 size={16} style={{ color: 'var(--accent-cyan)' }} />
              <input
                type="url"
                className="research-text-input"
                placeholder="https://example.com/article-to-summarize"
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
                disabled={isRunning}
                aria-label="Website URL to summarize"
              />
            </div>
            <div className="research-input-row">
              <Search size={15} color="#94a3b8" />
              <input
                type="text"
                className="research-text-input"
                placeholder="Optional: Ask a specific question about this page (or leave blank for full summary)"
                value={urlQuestion}
                onChange={(e) => setUrlQuestion(e.target.value)}
                disabled={isRunning}
                aria-label="Question about webpage"
              />
              {isRunning ? (
                <button
                  type="button"
                  className="btn-danger-glass"
                  onClick={onStopResearch}
                >
                  <Square size={13} />
                  <span>Stop</span>
                </button>
              ) : (
                <button
                  type="submit"
                  className="btn-cyan"
                  disabled={!urlInput.trim()}
                >
                  <Globe size={14} />
                  <span>Summarize URL</span>
                </button>
              )}
            </div>
            <div className="research-safety-hint">
              <ShieldAlert size={12} style={{ color: 'var(--accent-cyan)' }} />
              <span>
                Only public http/https URLs are permitted. Private IPs, localhost, redirects to local networks, and login-gated pages are never bypassed.
              </span>
            </div>
          </div>
        ) : activeTab === 'comparison' ? (
          <div className="research-form-stack">
            <div className="research-compare-grid">
              <input
                type="text"
                className="research-text-input research-boxed-input"
                placeholder="Option A (e.g. FastAPI)"
                value={compareA}
                onChange={(e) => setCompareA(e.target.value)}
                disabled={isRunning}
                aria-label="First topic or technology"
              />
              <span className="research-vs-pill">VS</span>
              <input
                type="text"
                className="research-text-input research-boxed-input"
                placeholder="Option B (e.g. Django)"
                value={compareB}
                onChange={(e) => setCompareB(e.target.value)}
                disabled={isRunning}
                aria-label="Second topic or technology"
              />
            </div>
            <div className="research-input-row">
              <GitCompare size={15} color="#a78bfa" />
              <input
                type="text"
                className="research-text-input"
                placeholder="Focus criteria (optional, e.g. latency, ecosystem, enterprise readiness) or full prompt"
                value={compareA || compareB ? compareCriteria : queryText}
                onChange={(e) =>
                  compareA || compareB
                    ? setCompareCriteria(e.target.value)
                    : setQueryText(e.target.value)
                }
                disabled={isRunning}
                aria-label="Comparison focus or prompt"
              />
              {isRunning ? (
                <button type="button" className="btn-danger-glass" onClick={onStopResearch}>
                  <Square size={13} />
                  <span>Stop</span>
                </button>
              ) : (
                <button
                  type="submit"
                  className="btn-cyan"
                  disabled={!(compareA.trim() && compareB.trim()) && !queryText.trim()}
                >
                  <GitCompare size={14} />
                  <span>Compare</span>
                </button>
              )}
            </div>
          </div>
        ) : (
          <div className="research-form-stack">
            <div className="research-input-row">
              <Search size={16} style={{ color: 'var(--accent-cyan)' }} />
              <input
                type="text"
                className="research-text-input"
                placeholder={
                  activeTab === 'deep'
                    ? 'Enter a complex topic for multi-step Deep Research & 8-section structured report...'
                    : 'Search live web intelligence, latest AI developments, product facts, or companies...'
                }
                value={queryText}
                onChange={(e) => setQueryText(e.target.value)}
                disabled={isRunning}
                aria-label="Research query"
              />
              {isRunning ? (
                <button type="button" className="btn-danger-glass" onClick={onStopResearch}>
                  <Square size={13} />
                  <span>Stop</span>
                </button>
              ) : (
                <button type="submit" className="btn-cyan" disabled={!queryText.trim()}>
                  {activeTab === 'deep' ? <Sparkles size={14} /> : <Globe size={14} />}
                  <span>{activeTab === 'deep' ? 'Run Deep Research' : 'Search Web'}</span>
                </button>
              )}
            </div>
          </div>
        )}

        {errorMessage && (
          <div className="drawer-error" style={{ marginTop: 10 }} role="alert">
            {errorMessage}
          </div>
        )}
      </form>

      {/* Active Report Viewer (Streaming or Reopened) */}
      {(isRunning || activeReport) && (
        <article className="glass-panel-elevated research-report-viewer fade-up">
          <div className="research-report-header">
            <div className="research-report-title-block">
              <div className="research-report-badges">
                <span className="category-badge">
                  {(activeReport?.mode || activeTab).replace('_', ' ').toUpperCase()}
                </span>
                {isRunning && (
                  <span className="research-progress-pill" role="status" aria-live="polite">
                    <span className="status-dot status-dot--cyan status-dot--pulse" />
                    <span>{statusText || 'Conducting multi-source research...'}</span>
                  </span>
                )}
              </div>
              <h3 className="research-report-title">
                {activeReport?.title || 'Generating Research Intelligence...'}
              </h3>
            </div>

            {activeReport && !isRunning && (
              <div className="research-report-actions">
                {activeReport.id && (
                  <button
                    type="button"
                    className={`glass-pill ${activeReport.is_saved ? 'glass-pill--active' : ''}`}
                    onClick={() => onToggleSaveReport?.(activeReport)}
                    title={activeReport.is_saved ? 'Remove from Saved Research' : 'Save Research'}
                  >
                    {activeReport.is_saved ? (
                      <BookmarkCheck size={14} style={{ color: 'var(--accent-cyan)' }} />
                    ) : (
                      <Bookmark size={14} />
                    )}
                    <span>{activeReport.is_saved ? 'Saved' : 'Save Research'}</span>
                  </button>
                )}

                {activeReport.id && (
                  <button
                    type="button"
                    className="glass-pill"
                    onClick={() => onSaveReportToMemory?.(activeReport)}
                    title="Save verified summary takeaway into AURA Memory"
                  >
                    <Brain size={14} color="#a78bfa" />
                    <span>Save to Memory</span>
                  </button>
                )}

                <button
                  type="button"
                  className="glass-pill"
                  onClick={handleCopyMarkdown}
                  title="Copy Markdown report"
                >
                  {copiedReport ? (
                    <Check size={14} style={{ color: 'var(--accent-cyan)' }} />
                  ) : (
                    <Copy size={14} />
                  )}
                  <span>{copiedReport ? 'Copied' : 'Copy'}</span>
                </button>

                {onContinueInChat && activeReport.query && (
                  <button
                    type="button"
                    className="glass-pill"
                    onClick={() =>
                      onContinueInChat(
                        `Follow up on research "${activeReport.title}": what should I look into next?`
                      )
                    }
                  >
                    <MessageSquarePlus size={14} />
                    <span>Discuss</span>
                  </button>
                )}
              </div>
            )}
          </div>

          {Array.isArray(activeReport?.sub_questions) && activeReport.sub_questions.length > 0 && (
            <div className="research-subquestions-row">
              <span className="research-subq-label">Investigated Angles:</span>
              {activeReport.sub_questions.map((sq, i) => (
                <span key={i} className="research-subq-chip">
                  {sq}
                </span>
              ))}
            </div>
          )}

          <div className="aura-prose research-markdown-body">
            {activeReport?.report_markdown ? (
              <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]}>
                {activeReport.report_markdown}
              </ReactMarkdown>
            ) : (
              <div className="typing-indicator">
                <div className="typing-dots">
                  <span className="typing-dot" />
                  <span className="typing-dot" />
                  <span className="typing-dot" />
                </div>
                <span>{statusText || 'Searching sources and drafting structured report...'}</span>
              </div>
            )}
          </div>

          <CitationList citations={activeReport?.sources || []} />
        </article>
      )}

      {/* Starter Briefs */}
      <div className="research-section-block">
        <div className="sidebar-section-label">
          <span>Quick Research Briefs</span>
        </div>
        <div className="cards-grid">
          {starterPrompts.map((prompt, idx) => (
            <button
              key={idx}
              type="button"
              className="glass-card glass-card--interactive memory-card"
              style={{ textAlign: 'left', cursor: 'pointer' }}
              onClick={() => {
                setQueryText(prompt);
                onChangeTab?.(/deep research/i.test(prompt) ? 'deep' : 'web_search');
                onRunResearch?.({
                  query: prompt,
                  mode: /deep research/i.test(prompt)
                    ? 'deep'
                    : /\bcompare|vs\b/i.test(prompt)
                    ? 'comparison'
                    : 'web_search',
                });
              }}
            >
              <div className="memory-card-top">
                <span className="category-badge">
                  <Compass size={11} style={{ marginRight: 5, verticalAlign: 'middle' }} />
                  Quick Research
                </span>
                <ArrowRight size={14} style={{ color: 'var(--accent-cyan)' }} />
              </div>
              <p className="memory-content-text">{prompt}</p>
            </button>
          ))}
        </div>
      </div>

      {/* Saved Reports & Search History */}
      <div className="research-section-block">
        <div className="research-history-toolbar">
          <div className="research-history-tabs">
            <button
              type="button"
              className={`glass-pill ${historyView === 'all' ? 'glass-pill--active' : ''}`}
              onClick={() => setHistoryView('all')}
            >
              <History size={13} />
              <span>Search History ({researchReports.length})</span>
            </button>
            <button
              type="button"
              className={`glass-pill ${historyView === 'saved' ? 'glass-pill--active' : ''}`}
              onClick={() => setHistoryView('saved')}
            >
              <BookmarkCheck size={13} />
              <span>Saved Research ({savedCount})</span>
            </button>
          </div>

          <div className="sidebar-search" style={{ minWidth: 220 }}>
            <Search size={13} className="sidebar-search-icon" />
            <input
              type="text"
              className="glass-input sidebar-search-input"
              placeholder="Filter reports..."
              value={historyFilter}
              onChange={(e) => setHistoryFilter(e.target.value)}
              aria-label="Filter research reports"
            />
          </div>
        </div>

        {filteredReports.length === 0 ? (
          <div className="glass-card memory-form-card" style={{ textAlign: 'center', padding: '22px' }}>
            <Layers size={22} style={{ color: 'var(--accent-sky)', margin: '0 auto 6px' }} />
            <div className="settings-label">
              {historyView === 'saved' ? 'No saved research reports yet' : 'No research reports yet'}
            </div>
            <div className="settings-hint">
              Run a Web Search, Deep Research, Comparison, or Website Summary above — reports are archived here automatically.
            </div>
          </div>
        ) : (
          <div className="cards-grid">
            {filteredReports.map((report) => (
              <div
                key={report.id}
                className={`glass-card glass-card--interactive memory-card ${
                  activeReport?.id === report.id ? 'glass-pill--active' : ''
                }`}
              >
                <div className="memory-card-top">
                  <span className="category-badge">
                    {(report.mode || 'web_search').replace('_', ' ')} •{' '}
                    {report.sources?.length || 0} sources
                  </span>

                  <div className="research-card-actions">
                    <button
                      type="button"
                      className="icon-btn icon-btn--xs"
                      onClick={() => onToggleSaveReport?.(report)}
                      title={report.is_saved ? 'Remove bookmark' : 'Save research'}
                    >
                      {report.is_saved ? (
                        <BookmarkCheck size={13} style={{ color: 'var(--accent-cyan)' }} />
                      ) : (
                        <Bookmark size={13} />
                      )}
                    </button>
                    <button
                      type="button"
                      className="icon-btn icon-btn--xs"
                      onClick={() => onDeleteReport?.(report.id)}
                      title="Delete report"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>

                <button
                  type="button"
                  className="research-history-open-btn"
                  onClick={() => onSelectReport?.(report)}
                >
                  <div className="research-history-title">{report.title}</div>
                  {report.summary && (
                    <p className="research-history-summary">{report.summary}</p>
                  )}
                  <div className="research-history-footer">
                    <span>{formatRelativeTime(report.updated_at || report.created_at) || 'Recent'}</span>
                    <span className="research-open-link">
                      Open Report <ArrowRight size={12} />
                    </span>
                  </div>
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Legacy Conversation Research Sessions */}
      {researchSessions.length > 0 && (
        <div className="research-section-block">
          <div className="sidebar-section-label">
            <span>Chat Research Threads ({researchSessions.length})</span>
          </div>
          <div className="cards-grid">
            {researchSessions.slice(0, 4).map((conv) => (
              <button
                key={conv.id}
                type="button"
                className="glass-card glass-card--interactive memory-card"
                style={{ textAlign: 'left', cursor: 'pointer' }}
                onClick={() => onSelectConversation?.(conv.id)}
              >
                <div className="memory-card-top">
                  <span className="category-badge">
                    <MessageSquare size={11} style={{ marginRight: 5, verticalAlign: 'middle' }} />
                    {conv.message_count ?? conv.messages?.length ?? 0} messages
                  </span>
                  <ArrowRight size={14} style={{ color: 'var(--accent-cyan)' }} />
                </div>
                <p className="memory-content-text">{conv.title}</p>
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
