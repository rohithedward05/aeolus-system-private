// AMBASTION // AEOLUS Release Candidate & Integrity Component
// Formatted candidate.json viewer, exit test status with failure reasons, evidence completeness, offline signing instructions, and verify button.

import { getReleaseDetail, verifySystem } from '../api.js';
import { showToast } from './toast.js';

export function renderReleases(data) {
  if (!data) return;
  const rels = data.releases || [];
  const container = document.getElementById('releases-list-container');
  if (!container) return;

  if (rels.length === 0) {
    container.innerHTML = `
      <div style="text-align: center; padding: 48px 24px; color: var(--text-dim); font-size: 13px;">
        No releases defined in roadmap.
      </div>
    `;
    return;
  }

  const closedMap = data.closed_tickets || {};

  container.innerHTML = rels.map(r => {
    const pct = r.total > 0 ? Math.round((r.merged / r.total) * 100) : 0;
    const isReady = r.ready;

    return `
      <div class="panel" style="margin-bottom: 16px;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
          <div>
            <span style="font-size: 16px; font-weight: 800; color: var(--gold);">${r.id}: ${r.name}</span>
            <span style="font-size: 12px; color: var(--text-dim); margin-left: 12px;">${r.merged} / ${r.total} tickets merged</span>
          </div>
          <div style="display: flex; gap: 8px; align-items: center;">
            <span class="badge">
              <span class="dot ${isReady ? '' : 'amber'}"></span>
              ${isReady ? 'CANDIDATE READY' : 'IN PROGRESS'}
            </span>
            <button class="btn btn-secondary" onclick="window.viewReleaseCandidate('${r.id}')" style="font-size: 11px; padding: 4px 10px;">
              🔍 Inspect Candidate
            </button>
          </div>
        </div>

        <!-- Progress Bar -->
        <div style="background: var(--bg-card-sub); height: 6px; border-radius: 3px; overflow: hidden; margin-bottom: 12px;">
          <div style="background: linear-gradient(90deg, var(--gold), var(--emerald)); width: ${pct}%; height: 100%; transition: width 0.3s ease;"></div>
        </div>

        <!-- Exit Tests List -->
        <div style="margin-bottom: 12px;">
          <div style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase; margin-bottom: 6px;">Exit Gate Tests:</div>
          <div style="display: flex; gap: 8px; flex-wrap: wrap;">
            ${(r.exit_tests || []).map(ex => `
              <span class="badge" style="font-size: 10px;">
                ${ex.tag || ex.id || ex.type} (${ex.type})
              </span>
            `).join('') || '<span style="color: var(--text-dim); font-size: 11px;">Standard full test suite</span>'}
          </div>
        </div>

        <!-- Tickets Chips -->
        <div style="display: flex; flex-wrap: wrap; gap: 6px;">
          ${(data.tickets || []).filter(t => t.release === r.id).map(t => {
            const closed = closedMap[t.id];
            const st = closed ? closed.status : 'pending';
            const col = st === 'merged' ? 'var(--emerald)' : st === 'parked' ? 'var(--crimson)' : 'var(--text-dim)';
            return `
              <span style="font-family: var(--font-mono); font-size: 10px; padding: 3px 8px; border-radius: 3px; background: var(--bg-card); color: ${col}; border: 1px solid var(--border); cursor: pointer;"
                    onclick="window.openDrawer('${t.id}')">
                ${t.id} (${st})
              </span>
            `;
          }).join('')}
        </div>
      </div>
    `;
  }).join('');
}

export async function viewReleaseCandidate(relId) {
  const viewer = document.getElementById('candidate-json-viewer');
  const detailsBox = document.getElementById('candidate-details-box');
  if (!viewer || !detailsBox) return;

  viewer.style.display = 'block';
  detailsBox.innerHTML = 'Loading release candidate artifacts...';

  try {
    const data = await getReleaseDetail(relId);
    detailsBox.innerHTML = `
      <div style="margin-bottom: 14px;">
        <h4 style="color: var(--gold); font-size: 14px; margin-bottom: 4px;">Release ${relId} Candidate Inspection</h4>
        <div class="alert-banner warning">
          <span>🔒</span>
          <div>
            <strong>${data.signing_instructions.notice}</strong><br>
            ${data.signing_instructions.policy}<br>
            <code style="display: block; margin-top: 6px; padding: 6px; background: rgba(0,0,0,0.4); border-radius: 4px;">
              ${data.signing_instructions.command}
            </code>
          </div>
        </div>
      </div>

      <pre style="background: var(--bg-card-sub); padding: 14px; border-radius: 6px; border: 1px solid var(--border); max-height: 400px; overflow-y: auto; color: #cbd5e1; font-family: var(--font-mono); font-size: 11px;">${JSON.stringify(data.candidate, null, 2) || '// Candidate not yet cut'}</pre>
    `;
    viewer.scrollIntoView({ behavior: 'smooth' });
  } catch (err) {
    showToast('Candidate Error', err.message, 'error');
  }
}

export function initReleaseControls() {
  window.viewReleaseCandidate = viewReleaseCandidate;

  const verifyBtn = document.getElementById('btn-verify-integrity');
  if (verifyBtn) {
    verifyBtn.onclick = async () => {
      verifyBtn.disabled = true;
      verifyBtn.innerText = 'Verifying Cryptographic Ledger & Oracle...';
      try {
        const out = await verifySystem();
        const lOk = out.ledger && out.ledger.ok;
        const oOk = out.oracle && out.oracle.ok;

        if (lOk && oOk) {
          showToast('Integrity Intact', `Ledger: ${out.ledger.records} seq verified. Oracle: ${out.oracle.files} fixtures valid.`, 'success');
        } else {
          showToast('Integrity Warning', `Ledger: ${lOk ? 'OK' : 'Tampered'} | Oracle: ${oOk ? 'OK' : 'Modified'}`, 'error');
        }
      } catch (err) {
        showToast('Verification Failed', err.message, 'error');
      } finally {
        verifyBtn.disabled = false;
        verifyBtn.innerText = '🔒 Verify Ledger & Oracle';
      }
    };
  }
}
