import React from 'react';
import { AlertTriangle, X } from 'lucide-react';

export function ConfirmDialog({
  isOpen,
  title,
  message,
  confirmLabel = 'Confirm',
  onConfirm,
  onCancel,
}) {
  if (!isOpen) return null;

  return (
    <div
      className="modal-backdrop"
      onClick={onCancel}
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div className="confirm-modal glass-panel-elevated" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-header">
          <div className="drawer-title">
            <AlertTriangle size={17} color="#fb7185" />
            <span className="heading-cyan-highlight">{title}</span>
          </div>
          <button type="button" className="icon-btn" onClick={onCancel} aria-label="Cancel">
            <X size={16} />
          </button>
        </div>

        <p className="drawer-subtitle">{message}</p>

        <div className="confirm-actions">
          <button type="button" className="glass-pill" onClick={onCancel}>
            Cancel
          </button>
          <button type="button" className="btn-danger-glass" onClick={onConfirm}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
