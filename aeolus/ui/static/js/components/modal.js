// AMBASTION // AEOLUS Accessible Modal System
// Manages confirmation dialogs for risky operations (Run, Stop, Rollback, Reject).

let activeResolve = null;

export function showConfirm(title, message, confirmText = 'Confirm', isDanger = false) {
  return new Promise((resolve) => {
    activeResolve = resolve;
    const backdrop = document.getElementById('confirm-modal-backdrop');
    const titleEl = document.getElementById('confirm-modal-title');
    const msgEl = document.getElementById('confirm-modal-message');
    const confirmBtn = document.getElementById('confirm-modal-ok');

    if (!backdrop || !titleEl || !msgEl || !confirmBtn) {
      resolve(window.confirm(`${title}\n\n${message}`));
      return;
    }

    titleEl.innerText = title;
    msgEl.innerText = message;
    confirmBtn.innerText = confirmText;
    confirmBtn.className = isDanger ? 'btn btn-reject' : 'btn btn-primary';

    backdrop.classList.add('active');
    confirmBtn.focus();
  });
}

export function initModalListeners() {
  const backdrop = document.getElementById('confirm-modal-backdrop');
  const cancelBtn = document.getElementById('confirm-modal-cancel');
  const confirmBtn = document.getElementById('confirm-modal-ok');

  if (cancelBtn) {
    cancelBtn.onclick = () => {
      if (backdrop) backdrop.classList.remove('active');
      if (activeResolve) { activeResolve(false); activeResolve = null; }
    };
  }

  if (confirmBtn) {
    confirmBtn.onclick = () => {
      if (backdrop) backdrop.classList.remove('active');
      if (activeResolve) { activeResolve(true); activeResolve = null; }
    };
  }

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && backdrop && backdrop.classList.contains('active')) {
      backdrop.classList.remove('active');
      if (activeResolve) { activeResolve(false); activeResolve = null; }
    }
  });
}
