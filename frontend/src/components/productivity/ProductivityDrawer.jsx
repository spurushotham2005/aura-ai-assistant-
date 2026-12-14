import React, { useState } from 'react';
import { Check, CheckSquare, Plus, Trash2, X } from 'lucide-react';

export function ProductivityDrawer({ items, onCreate, onToggleDone, onDelete, onClose }) {
  const [title, setTitle] = useState('');
  const [priority, setPriority] = useState('medium');
  const [kind, setKind] = useState('task');

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!title.trim()) return;
    await onCreate({ title: title.trim(), priority, kind });
    setTitle('');
  };

  return (
    <aside className="aura-drawer glass-panel-elevated">
      <div className="drawer-header">
        <div className="drawer-title">
          <CheckSquare size={17} color="#f472b6" />
          <span>Productivity</span>
        </div>
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Close drawer">
          <X size={16} />
        </button>
      </div>

      <p className="drawer-subtitle">
        Tasks, reminders, and notes — updated automatically when you ask AURA Productivity to
        capture items.
      </p>

      <form className="prod-form" onSubmit={handleSubmit}>
        <input
          type="text"
          className="glass-input"
          placeholder="Add a task, reminder, or note..."
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
        <div className="prod-form-row">
          <select
            className="glass-input prod-select"
            value={kind}
            onChange={(e) => setKind(e.target.value)}
          >
            <option value="task">Task</option>
            <option value="reminder">Reminder</option>
            <option value="note">Note</option>
          </select>
          <select
            className="glass-input prod-select"
            value={priority}
            onChange={(e) => setPriority(e.target.value)}
          >
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>
          <button type="submit" className="glass-pill glass-pill--active" disabled={!title.trim()}>
            <Plus size={14} />
            <span>Add</span>
          </button>
        </div>
      </form>

      <div className="drawer-list">
        {items.length === 0 ? (
          <div className="sidebar-empty">No tasks or notes yet.</div>
        ) : (
          items.map((item) => {
            const isDone = item.status === 'done';
            return (
              <div key={item.id} className={`glass-card prod-item ${isDone ? 'prod-item--done' : ''}`}>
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
                >
                  <Trash2 size={12} />
                </button>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
