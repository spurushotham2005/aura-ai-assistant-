import React, { useMemo, useState } from 'react';
import { Brain, Check, Edit3, Plus, Search, ShieldCheck, Trash2, X } from 'lucide-react';

const CATEGORIES = ['All', 'Preferences', 'Projects', 'Goals', 'General Context'];

export function MemoryDashboard({
  memories,
  memoryEnabled,
  onToggleMemoryEnabled,
  onCreateMemory,
  onUpdateMemory,
  onDeleteMemory,
  onClearMemories,
  isLoading,
}) {
  const [categoryFilter, setCategoryFilter] = useState('All');
  const [searchQuery, setSearchQuery] = useState('');
  const [newCategory, setNewCategory] = useState('Preferences');
  const [newContent, setNewContent] = useState('');
  const [newImportance, setNewImportance] = useState(3);
  const [editingId, setEditingId] = useState(null);
  const [editContent, setEditContent] = useState('');
  const [editCategory, setEditCategory] = useState('Preferences');

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return memories.filter((m) => {
      if (categoryFilter !== 'All' && m.category !== categoryFilter) return false;
      if (q && !m.content.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [memories, categoryFilter, searchQuery]);

  const handleAdd = async (e) => {
    e.preventDefault();
    if (!newContent.trim()) return;
    const ok = await onCreateMemory({
      category: newCategory,
      content: newContent.trim(),
      importance: Number(newImportance),
    });
    if (ok) {
      setNewContent('');
    }
  };

  const startEdit = (mem) => {
    setEditingId(mem.id);
    setEditContent(mem.content);
    setEditCategory(mem.category);
  };

  const saveEdit = async (id) => {
    if (!editContent.trim()) return;
    const ok = await onUpdateMemory(id, {
      content: editContent.trim(),
      category: editCategory,
    });
    if (ok) {
      setEditingId(null);
    }
  };

  return (
    <section className="workspace-view fade-up">
      <div className="workspace-view-header">
        <div>
          <h2 className="workspace-view-title gradient-title heading-cyan-highlight">
            Memory Dashboard
          </h2>
          <p className="workspace-view-sub">
            Manage what AURA remembers across conversations. Passwords, API keys, and sensitive
            secrets are automatically blocked.
          </p>
        </div>

        <div className="workspace-toolbar">
          <div className="glass-pill" style={{ cursor: 'default' }}>
            <ShieldCheck size={14} style={{ color: 'var(--accent-cyan)' }} />
            <span>Memory {memoryEnabled ? 'Enabled' : 'Paused'}</span>
            <button
              type="button"
              role="switch"
              aria-checked={memoryEnabled}
              className={`toggle-switch ${memoryEnabled ? 'toggle-switch--on' : ''}`}
              onClick={() => onToggleMemoryEnabled(!memoryEnabled)}
              title="Enable or disable long-term AI memory"
            >
              <span className="toggle-thumb" />
            </button>
          </div>

          {memories.length > 0 && (
            <button type="button" className="btn-danger-glass" onClick={onClearMemories}>
              <Trash2 size={14} />
              <span>Clear All Memories</span>
            </button>
          )}
        </div>
      </div>

      {/* Add Memory Card */}
      <form className="glass-card memory-form-card" onSubmit={handleAdd}>
        <div className="sidebar-section-label">
          <span>Add New Memory</span>
        </div>
        <div className="memory-form-row">
          <select
            className="glass-input"
            style={{ width: '175px' }}
            value={newCategory}
            onChange={(e) => setNewCategory(e.target.value)}
            aria-label="Memory category"
          >
            {CATEGORIES.filter((c) => c !== 'All').map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>

          <select
            className="glass-input"
            style={{ width: '140px' }}
            value={newImportance}
            onChange={(e) => setNewImportance(Number(e.target.value))}
            aria-label="Memory importance"
          >
            <option value={5}>Priority: High (5)</option>
            <option value={3}>Priority: Normal (3)</option>
            <option value={1}>Priority: Low (1)</option>
          </select>

          <input
            type="text"
            className="glass-input"
            style={{ flex: 1, minWidth: '220px' }}
            placeholder="e.g. I build backend services with Python FastAPI and SQLite..."
            value={newContent}
            onChange={(e) => setNewContent(e.target.value)}
          />

          <button type="submit" className="btn-cyan" disabled={!newContent.trim() || isLoading}>
            <Plus size={15} />
            <span>Save Memory</span>
          </button>
        </div>
      </form>

      {/* Filter & Search Bar */}
      <div className="workspace-toolbar">
        {CATEGORIES.map((cat) => (
          <button
            key={cat}
            type="button"
            className={`glass-pill ${categoryFilter === cat ? 'glass-pill--active' : ''}`}
            onClick={() => setCategoryFilter(cat)}
          >
            <span>{cat}</span>
          </button>
        ))}

        <div className="sidebar-search" style={{ marginLeft: 'auto', minWidth: '220px' }}>
          <Search size={14} className="sidebar-search-icon" />
          <input
            type="text"
            className="glass-input sidebar-search-input"
            placeholder="Search saved memories..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
        </div>
      </div>

      {/* Saved Memories Grid */}
      {isLoading ? (
        <div className="sidebar-empty">Loading saved memories...</div>
      ) : filtered.length === 0 ? (
        <div className="glass-card memory-form-card" style={{ textAlign: 'center', padding: '32px' }}>
          <Brain size={26} style={{ color: 'var(--accent-sky)', margin: '0 auto 8px' }} />
          <div className="settings-label">No saved memories match this view</div>
          <div className="settings-hint">
            Add one above or chat naturally with AURA (for example: &ldquo;Remember that I prefer
            concise Python examples&rdquo;).
          </div>
        </div>
      ) : (
        <div className="cards-grid">
          {filtered.map((mem) => {
            const isEditing = editingId === mem.id;
            return (
              <div
                key={mem.id}
                className={`glass-card glass-card--interactive memory-card ${
                  !mem.is_active ? 'memory-card--muted' : ''
                }`}
              >
                <div className="memory-card-top">
                  <span className="category-badge">{mem.category}</span>
                  <div style={{ display: 'flex', gap: '4px', alignItems: 'center' }}>
                    <button
                      type="button"
                      className={`glass-pill`}
                      style={{ padding: '3px 8px', fontSize: '0.7rem' }}
                      onClick={() => onUpdateMemory(mem.id, { is_active: !mem.is_active })}
                      title={mem.is_active ? 'Pause this memory' : 'Activate this memory'}
                    >
                      {mem.is_active ? 'Active' : 'Paused'}
                    </button>
                    <button
                      type="button"
                      className="icon-btn icon-btn--xs"
                      onClick={() => startEdit(mem)}
                      title="Edit memory"
                      aria-label="Edit memory"
                    >
                      <Edit3 size={12} />
                    </button>
                    <button
                      type="button"
                      className="icon-btn icon-btn--xs icon-btn--danger"
                      onClick={() => onDeleteMemory(mem)}
                      title="Delete memory"
                      aria-label="Delete memory"
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                </div>

                {isEditing ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                    <select
                      className="glass-input"
                      value={editCategory}
                      onChange={(e) => setEditCategory(e.target.value)}
                    >
                      {CATEGORIES.filter((c) => c !== 'All').map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                    <textarea
                      className="glass-input"
                      rows={3}
                      value={editContent}
                      onChange={(e) => setEditContent(e.target.value)}
                    />
                    <div style={{ display: 'flex', gap: '6px', justifyContent: 'flex-end' }}>
                      <button
                        type="button"
                        className="icon-btn icon-btn--xs"
                        onClick={() => setEditingId(null)}
                        aria-label="Cancel edit"
                      >
                        <X size={12} />
                      </button>
                      <button
                        type="button"
                        className="glass-pill glass-pill--active"
                        style={{ padding: '4px 10px', fontSize: '0.75rem' }}
                        onClick={() => saveEdit(mem.id)}
                      >
                        <Check size={12} />
                        <span>Save</span>
                      </button>
                    </div>
                  </div>
                ) : (
                  <p className="memory-content-text">{mem.content}</p>
                )}

                <div className="drawer-item-meta">
                  <span>Importance {mem.importance}/5</span>
                  <span>{new Date(mem.updated_at).toLocaleDateString()}</span>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
