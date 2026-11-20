// AMBASTION // AEOLUS Accessible Toast System
// Displays polite alert notifications without interrupting flow.

export function showToast(title, message, type = 'info', duration = 4500) {
  const container = document.getElementById('toast-container');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  toast.setAttribute('role', 'status');

  const icons = {
    success: '✓',
    error: '✕',
    warning: '⚠',
    info: '⚡'
  };

  toast.innerHTML = `
    <div style="font-weight: 700; font-size: 13px; display: flex; align-items: center; gap: 6px; color: var(--text-main);">
      <span style="font-size: 14px;">${icons[type] || '⚡'}</span>
      <span>${title}</span>
    </div>
    <div style="font-size: 12px; color: var(--text-muted); line-height: 1.4; word-break: break-word;">${message}</div>
  `;

  container.appendChild(toast);
  requestAnimationFrame(() => {
    toast.classList.add('show');
  });

  setTimeout(() => {
    toast.classList.remove('show');
    setTimeout(() => toast.remove(), 250);
  }, duration);
}
