import React, { useMemo, useRef, useState } from 'react';
import { Eye, FileText, Paperclip, Plus, Search, Trash2, X } from 'lucide-react';

function formatBytes(bytes) {
  if (!bytes) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function DocumentLibrary({
  documents,
  attachedIds,
  onUpload,
  onToggleAttach,
  onInspectDocument,
  inspectedDoc,
  onCloseInspect,
  onDeleteDocument,
  isUploading,
  uploadingFilename,
  isLoadingInspect,
}) {
  const fileRef = useRef(null);
  const [searchQuery, setSearchQuery] = useState('');

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return documents;
    return documents.filter((d) => d.filename.toLowerCase().includes(q));
  }, [documents, searchQuery]);

  return (
    <section className="workspace-view fade-up">
      <div className="workspace-view-header">
        <div>
          <h2 className="workspace-view-title gradient-title heading-cyan-highlight">
            Document Library
          </h2>
          <p className="workspace-view-sub">
            Upload PDF, DOCX, and TXT files. AURA splits large documents into page-indexed chunks
            and retrieves only relevant passages per question.
          </p>
        </div>

        <div className="workspace-toolbar">
          <input
            ref={fileRef}
            type="file"
            hidden
            accept=".pdf,.docx,.txt,.md,.markdown,.csv,.json,.py,.js,.jsx,.ts,.tsx,.html,.css,.yaml,.yml"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) onUpload(f).catch(() => {});
              e.target.value = '';
            }}
          />
          <button
            type="button"
            className="btn-cyan"
            disabled={isUploading}
            onClick={() => fileRef.current?.click()}
          >
            <Plus size={15} />
            <span>{isUploading ? 'Processing document...' : 'Upload PDF / DOCX / TXT'}</span>
          </button>
        </div>
      </div>

      {isUploading && (
        <div className="doc-processing-banner fade-up" role="status" aria-live="polite">
          <span className="status-dot status-dot--cyan status-dot--pulse" />
          <span>
            Extracting text &amp; indexing chunks for{' '}
            {uploadingFilename ? `"${uploadingFilename}"` : 'uploaded file'}...
          </span>
        </div>
      )}

      <div className="workspace-toolbar">
        <div className="sidebar-search" style={{ minWidth: '260px', flex: '0 1 340px' }}>
          <Search size={14} className="sidebar-search-icon" />
          <input
            type="text"
            className="glass-input sidebar-search-input"
            placeholder="Search saved documents..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
        </div>
        <span className="settings-hint">{filtered.length} document(s) stored</span>
      </div>

      {/* Document Preview Reader */}
      {(inspectedDoc || isLoadingInspect) && (
        <div className="glass-panel-elevated doc-preview-panel fade-up">
          <div className="drawer-header">
            <div className="drawer-title">
              <FileText size={16} style={{ color: 'var(--accent-cyan)' }} />
              <span className="heading-cyan-highlight">
                {isLoadingInspect ? 'Loading document...' : inspectedDoc?.filename}
              </span>
            </div>
            <button type="button" className="icon-btn" onClick={onCloseInspect} aria-label="Close reader">
              <X size={15} />
            </button>
          </div>
          {!isLoadingInspect && inspectedDoc && (
            <>
              <div className="drawer-item-meta">
                <span>{formatBytes(inspectedDoc.size_bytes)}</span>
                <span>{Number(inspectedDoc.char_count || 0).toLocaleString()} chars</span>
                <span>{inspectedDoc.chunk_count || 1} indexed chunks</span>
                <span>Uploaded {new Date(inspectedDoc.created_at).toLocaleString()}</span>
              </div>
              {inspectedDoc.summary && (
                <div className="settings-section">
                  <div className="settings-label">Cached Summary</div>
                  <div className="drawer-subtitle" style={{ whiteSpace: 'pre-wrap' }}>
                    {inspectedDoc.summary}
                  </div>
                </div>
              )}
              <pre className="doc-preview-pre">{inspectedDoc.preview_text}</pre>
            </>
          )}
        </div>
      )}

      {/* Documents Grid */}
      {filtered.length === 0 ? (
        <div className="glass-card memory-form-card" style={{ textAlign: 'center', padding: '32px' }}>
          <FileText size={26} style={{ color: 'var(--accent-sky)', margin: '0 auto 8px' }} />
          <div className="settings-label">No documents in your library yet</div>
          <div className="settings-hint">
            Upload PDF, DOCX, or TXT files to inspect sections and ask multi-document questions.
          </div>
        </div>
      ) : (
        <div className="cards-grid">
          {filtered.map((doc) => {
            const attached = attachedIds.includes(doc.id);
            return (
              <div key={doc.id} className="glass-card glass-card--interactive doc-lib-card">
                <div className="drawer-item-top">
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
                    <FileText size={16} style={{ color: 'var(--accent-sky)', flexShrink: 0 }} />
                    <div className="drawer-item-name glow-hover-text" title={doc.filename}>
                      {doc.filename}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="icon-btn icon-btn--xs icon-btn--danger"
                    onClick={() => onDeleteDocument(doc)}
                    title="Delete document"
                    aria-label={`Delete ${doc.filename}`}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>

                <div className="drawer-item-meta">
                  <span>{formatBytes(doc.size_bytes)}</span>
                  <span>{Number(doc.char_count || 0).toLocaleString()} chars</span>
                  {doc.chunk_count > 0 && <span>{doc.chunk_count} chunks</span>}
                </div>

                <div className="drawer-item-meta">
                  <span>Uploaded {new Date(doc.created_at).toLocaleDateString()}</span>
                </div>

                <div style={{ display: 'flex', gap: '8px', marginTop: 'auto' }}>
                  <button
                    type="button"
                    className="glass-pill"
                    style={{ flex: 1, justifyContent: 'center' }}
                    onClick={() => onInspectDocument(doc.id)}
                  >
                    <Eye size={13} />
                    <span>Open</span>
                  </button>
                  <button
                    type="button"
                    className={`glass-pill ${attached ? 'glass-pill--active' : ''}`}
                    style={{ flex: 1, justifyContent: 'center' }}
                    onClick={() => onToggleAttach(doc)}
                  >
                    <Paperclip size={13} />
                    <span>{attached ? 'Attached' : 'Use in Chat'}</span>
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
