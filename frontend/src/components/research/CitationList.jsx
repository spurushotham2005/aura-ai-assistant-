import React from 'react';
import { Calendar, ExternalLink, Globe, ShieldCheck } from 'lucide-react';

function isSafeHttpUrl(url) {
  return typeof url === 'string' && /^https?:\/\//i.test(url.trim());
}

export function CitationList({ citations = [], compact = false }) {
  const validCitations = Array.isArray(citations)
    ? citations.filter((c) => c && isSafeHttpUrl(c.url))
    : [];

  if (validCitations.length === 0) return null;

  return (
    <div className={`citation-panel ${compact ? 'citation-panel--compact' : ''}`}>
      <div className="citation-panel-header">
        <Globe size={13} style={{ color: 'var(--accent-cyan)' }} />
        <span>Verified Sources ({validCitations.length})</span>
      </div>

      <div className="citation-grid">
        {validCitations.map((citation, idx) => {
          const reliability = citation.reliability || 'standard';
          const num = citation.index || idx + 1;
          return (
            <a
              key={`${citation.url}-${num}`}
              href={citation.url}
              target="_blank"
              rel="noopener noreferrer"
              className="citation-card glass-card--interactive"
              title={`Open ${citation.title || citation.domain || citation.url} in new tab`}
            >
              <div className="citation-card-top">
                <span className="citation-index">[{num}]</span>
                <span className="citation-domain">{citation.domain || 'Web Source'}</span>
                <span
                  className={`citation-trust-pill ${
                    reliability === 'high'
                      ? 'citation-trust-pill--high'
                      : reliability === 'low'
                      ? 'citation-trust-pill--low'
                      : ''
                  }`}
                >
                  {reliability === 'high' && <ShieldCheck size={10} />}
                  <span>
                    {reliability === 'high'
                      ? 'Official / High Trust'
                      : reliability === 'low'
                      ? 'Community'
                      : 'Web'}
                  </span>
                </span>
                <ExternalLink size={12} className="citation-ext-icon" />
              </div>

              <div className="citation-title">{citation.title || citation.domain || citation.url}</div>

              {!compact && citation.description && (
                <p className="citation-snippet">{citation.description}</p>
              )}

              <div className="citation-meta-row">
                <span className="citation-url-preview">{citation.url}</span>
                {citation.published_date && (
                  <span className="citation-date">
                    <Calendar size={10} />
                    <span>{citation.published_date}</span>
                  </span>
                )}
              </div>
            </a>
          );
        })}
      </div>
    </div>
  );
}
