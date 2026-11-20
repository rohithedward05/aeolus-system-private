// AMBASTION // AEOLUS Playbooks & Autonomous Self-Improvement Component
// Version history, learned heuristics diff, replay-gate benchmark results, and rollback controls.

import { getPlaybooks, rollbackPlaybook } from '../api.js';
import { showToast } from './toast.js';
import { showConfirm } from './modal.js';

export async function loadPlaybooksView() {
  const container = document.getElementById('playbooks-cards-container');
  if (!container) return;
  container.innerHTML = '<div style="color: var(--text-dim); font-size: 12px; padding: 20px;">Fetching agent playbooks and version history...</div>';

  try {
    const data = await getPlaybooks();
    const pb = data.playbooks || {};

    const roles = Object.keys(pb);
    if (roles.length === 0) {
      container.innerHTML = '<div style="color: var(--text-dim);">No playbooks found.</div>';
      return;
    }

    container.innerHTML = roles.map(role => {
      const info = pb[role];
      const rules = info.rules || [];
      const history = info.history || [];
      const v = info.version || 0;

      return `
        <div class="panel" style="margin-bottom: 16px;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
            <div>
              <span style="font-size: 15px; font-weight: 800; color: var(--gold); text-transform: uppercase;">
                ${role}
              </span>
              <span class="badge" style="margin-left: 10px;">
                <span class="dot ${v > 0 ? '' : 'amber'}"></span> Version V${v}
              </span>
              <span style="font-size: 11px; color: var(--text-dim); margin-left: 8px;">
                (${rules.length} learned heuristics)
              </span>
            </div>

            ${v > 0 ? `
              <button class="btn btn-secondary" onclick="window.triggerRollback('${role}', ${v - 1})" style="font-size: 11px; padding: 4px 10px;">
                ↩ Rollback to V${v - 1}
              </button>
            ` : ''}
          </div>

          <!-- Learned Rules List -->
          <div style="margin-bottom: 14px;">
            ${rules.length === 0 ? `
              <div style="font-size: 11px; color: var(--text-dim); background: var(--bg-card-sub); padding: 10px; border-radius: 4px;">
                Baseline charter active. No learned rules promoted yet by Replay-Bench.
              </div>
            ` : `
              <div style="display: flex; flex-direction: column; gap: 6px;">
                ${rules.map(r => `
                  <div style="background: var(--bg-card-sub); border: 1px solid var(--border); border-radius: 4px; padding: 8px 12px; font-family: var(--font-mono); font-size: 11px;">
                    <div style="display: flex; justify-content: space-between; margin-bottom: 4px;">
                      <span style="color: var(--gold); font-weight: bold;">[${r.tag}]</span>
                      <span style="color: var(--text-dim); font-size: 10px;">Added in V${r.added_v}</span>
                    </div>
                    <div style="color: var(--text-main);">${r.text}</div>
                  </div>
                `).join('')}
              </div>
            `}
          </div>

          <!-- Replay-Benchmark Gate Info -->
          <div style="font-size: 11px; color: var(--text-muted); display: flex; justify-content: space-between; background: var(--bg-card); padding: 8px 12px; border-radius: 4px; border: 1px solid var(--border);">
            <span>🛡 <strong>Replay Benchmark:</strong> Gated against historical regression suite</span>
            <span>Version Actions: ${history.length}</span>
          </div>
        </div>
      `;
    }).join('');
  } catch (err) {
    container.innerHTML = `
      <div class="alert-banner warning">
        <span>⚠️</span>
        <div><strong>Failed to load playbooks:</strong> ${err.message}</div>
      </div>
    `;
    showToast('Playbooks Error', err.message, 'error');
  }
}

export async function triggerRollback(role, targetVersion) {
  const confirmed = await showConfirm(
    `Rollback Playbook: ${role.toUpperCase()}`,
    `Are you sure you want to revert ${role} heuristics to V${targetVersion}?`,
    'Confirm Rollback',
    true
  );
  if (!confirmed) return;

  try {
    const res = await rollbackPlaybook(role, targetVersion);
    if (res.success) {
      showToast('Rollback Successful', `${role} reverted to V${res.version}`, 'success');
      loadPlaybooksView();
    }
  } catch (err) {
    showToast('Rollback Failed', err.message, 'error');
  }
}

window.triggerRollback = triggerRollback;
