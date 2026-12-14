import React, { useMemo, useState } from 'react';
import { Check, CheckSquare, Plus, Trash2 } from 'lucide-react';

export function ProductivityWorkspace({ items, onCreate, onToggleDone, onDelete }) {
  const [title, setTitle] = useState('');
  const [priority, setPriority] = useState('medium');
  const [kind, setKind] = useState('task');
  const [statusFilter, setStatusFilter] = useState('all');

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!title.trim()) return;
    await onCreate({ title: title.trim(), priority, kind });
    setTitle('');
  };

  const filtered = useMemo(() => {
    if (statusFilter === 'pending') return items.filter((i) => i.status !== 'done');
    if (statusFilter === 'done') return items.filter((i) => i.status === 'done');
    return items;
  }, [items, statusFilter]);

  const pendingCount = useMemo(() => items.filter((i) => i.status !== 'done').length, [items]);

  return (
    <section className="workspace-view fade-up">
      <div className="workspace-view-header">
        <div>
          <h2 className="workspace-view-title gradient-title heading-cyan-highlight">
            Tasks &amp; Productivity
          </h2>
          <p className="workspace-view-sub">
            Organize action items, reminders, and notes — synced automatically when you collaborate
            with AURA&apos;s Productivity Agent.
          </p>
        </div>

        <div className="workspace-toolbar">
          <div className="segmented-control">
            {[
              { id: 'all', label: `All (${items.length})` },
              { id: 'pending', label: `Open (${pendingCount})` },
              { id: 'done', label: `Completed (${items.length - pendingCount})` },
            ].map((tab) => (
              <button
                key={tab.id}
                type="button"
                className={`segmented-btn ${statusFilter === tab.id ? 'segmented-btn--active' : ''}`}
                onClick={() => setStatusFilter(tab.id)}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <form className="glass-card memory-form-card" onSubmit={handleSubmit}>
        <div className="sidebar-section-label">
          <span>New Task, Reminder, or Note</span>
        </div>
        <div className="memory-form-row">
          <select
            className="glass-input"
            style={{ width: '130px' }}
            value={kind}
            onChange={(e) => setKind(e.target.value)}
            aria-label="Item type"
          >
            <option value="task">Task</option>
            <option value="reminder">Reminder</option>
            <option value="note">Note</option>
          </select>

          <select
            className="glass-input"
            style={{ width: '130px' }}
            value={priority}
            onChange={(e) => setPriority(e.target.value)}
            aria-label="Priority"
          >
            <option value="high">High Priority</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>

          <input
            type="text"
            className="glass-input"
            style={{ flex: 1, minWidth: '220px' }}
            placeholder="Add a task, milestone, or reminder..."
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />

          <button type="submit" className="btn-cyan" disabled={!title.trim()}>
            <Plus size={15} />
            <span>Add Item</span>
          </button>
        </div>
      </form>

      {filtered.length === 0 ? (
        <div className="glass-card memory-form-card" style={{ textAlign: 'center', padding: '32px' }}>
          <CheckSquare size={26} style={{ color: 'var(--accent-sky)', margin: '0 auto 8px' }} />
          <div className="settings-label">No items in this view</div>
          <div className="settings-hint">
            Add tasks above or ask AURA Productivity in chat to organize your schedule.
          </div>
        </div>
      ) : (
        <div className="cards-grid">
          {filtered.map((item) => {
            const isDone = item.status === 'done';
            return (
              <div
                key={item.id}
                className={`glass-card prod-item ${isDone ? 'prod-item--done' : ''}`}
              >
                <button
                  type="button"
                  className={`prod-check ${isDone ? 'prod-check--done' : ''}`}
                  onClick={() => onToggleDone(item)}
                  aria-label="Toggle complete"
                >
                  {isDone && <Check size={12} />}
                </button>
                <div className="prod-item-body">
                  <div className="prod-item-title">{item.title}</div>
                  {item.details && <div className="prod-item-details">{item.details}</div>}
                  <div className="prod-item-tags">
                    <span className="prod-tag">{item.kind}</span>
                    <span className={`prod-tag prod-tag--${item.priority}`}>{item.priority}</span>
                  </div>
                </div>
                <button
                  type="button"
                  className="icon-btn icon-btn--xs icon-btn--danger"
                  onClick={() => onDelete(item.id)}
                  title="Delete item"
                  aria-label="Delete item"
                >
                  <Trash2 size={12} />
                </button>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
