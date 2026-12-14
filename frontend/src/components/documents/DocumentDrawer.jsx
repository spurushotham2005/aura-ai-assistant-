import React, { useRef, useState } from 'react';
import { FileText, Paperclip, Plus, Trash2, X } from 'lucide-react';

function formatBytes(bytes) {
  if (!bytes) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function DocumentDrawer({
  documents,
  attachedIds,
  onUpload,
  onToggleAttach,
  onDelete,
  onOpenLibrary,
  onClose,
  isUploading,
  uploadingFilename,
}) {
  const inputRef = useRef(null);
  const [error, setError] = useState('');

  const handleFile = async (file) => {
    if (!file) return;
    setError('');
    try {
      await onUpload(file);
    } catch (err) {
      setError(err.message || 'Upload failed.');
    }
  };

  return (
    <aside className="aura-drawer glass-panel-elevated">
      <div className="drawer-header">
        <div className="drawer-title">
          <FileText size={17} color="#34d399" />
          <span>Document Vault</span>
        </div>
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Close drawer">
          <X size={16} />
        </button>
      </div>

      <p className="drawer-subtitle">
        Upload PDF, DOCX, TXT, Markdown, CSV, or code files. Attach files to ground the Document
        Analyst.
      </p>

      <input
        ref={inputRef}
        type="file"
        hidden
        accept=".pdf,.docx,.txt,.md,.markdown,.csv,.json,.py,.js,.jsx,.ts,.tsx,.html,.css,.yaml,.yml"
        onChange={(e) => {
          handleFile(e.target.files?.[0]);
          e.target.value = '';
        }}
      />

      <button
        type="button"
        className="new-chat-btn"
        disabled={isUploading}
        onClick={() => inputRef.current?.click()}
      >
        <Plus size={16} />
        <span>{isUploading ? 'Processing document...' : 'Upload Document'}</span>
      </button>

      {onOpenLibrary && (
        <button type="button" className="glass-pill" style={{ justifyContent: 'center' }} onClick={onOpenLibrary}>
          <span>Open Full Document Library</span>
        </button>
      )}

      {isUploading && (
        <div className="doc-processing-banner fade-up" role="status" aria-live="polite">
          <span className="status-dot status-dot--cyan status-dot--pulse" />
          <span>
            Chunking &amp; indexing {uploadingFilename ? `"${uploadingFilename}"` : 'document'} for
            retrieval...
          </span>
        </div>
      )}

      {error && <div className="drawer-error">{error}</div>}

      <div className="drawer-list">
        {documents.length === 0 ? (
          <div className="sidebar-empty">No documents uploaded yet.</div>
        ) : (
          documents.map((doc) => {
            const attached = attachedIds.includes(doc.id);
            return (
              <div key={doc.id} className="glass-card glass-card--interactive drawer-item">
                <div className="drawer-item-top">
                  <div className="drawer-item-name glow-hover-text" title={doc.filename}>
                    {doc.filename}
                  </div>
                  <button
                    type="button"
                    className="icon-btn icon-btn--xs icon-btn--danger"
                    onClick={() => onDelete(doc)}
                    title="Delete document"
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
                <div className="drawer-item-meta">
                  <span>{formatBytes(doc.size_bytes)}</span>
                  <span>{Number(doc.char_count || 0).toLocaleString()} chars</span>
                  {doc.chunk_count > 0 && <span>{doc.chunk_count} chunks</span>}
                </div>
                <button
                  type="button"
                  className={`glass-pill drawer-attach-toggle ${attached ? 'glass-pill--active' : ''}`}
                  onClick={() => onToggleAttach(doc)}
                >
                  <Paperclip size={12} />
                  <span>{attached ? 'Attached to Prompt' : 'Attach to Prompt'}</span>
                </button>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
