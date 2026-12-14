import React from 'react';
import { AlertCircle, CheckCircle2, X } from 'lucide-react';

export function ToastContainer({ toasts, onDismiss }) {
  if (!toasts || toasts.length === 0) return null;

  return (
    <div className="toast-stack" aria-live="polite">
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className={`toast-item ${toast.type === 'error' ? 'toast-item--error' : ''}`}
          role="status"
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            {toast.type === 'error' ? (
              <AlertCircle size={15} style={{ color: 'var(--danger)' }} />
            ) : (
              <CheckCircle2 size={15} style={{ color: 'var(--accent-cyan)' }} />
            )}
            <span>{toast.message}</span>
          </div>
          <button
            type="button"
            className="icon-btn icon-btn--xs"
            onClick={() => onDismiss(toast.id)}
            aria-label="Dismiss notification"
          >
            <X size={12} />
          </button>
        </div>
      ))}
    </div>
  );
}
