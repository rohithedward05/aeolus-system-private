// AMBASTION // AEOLUS Evidence Chain & Ledger Explorer Component
// Searchable requirement list, visual unbroken hash chain, and ledger audit table.

import { getEvidence, getLedger } from '../api.js';
import { showToast } from './toast.js';

let allRequirements = [];

export async function initEvidenceComponent() {
  try {
    const res = await getEvidence();
    allRequirements = res.requirements || [];
    renderRequirementsList(allRequirements);
  } catch (err) {
    console.error('Failed to load requirements:', err);
    const container = document.getElementById('evidence-req-chips');
    if (container) {
      container.innerHTML = `<span style="color: var(--crimson); font-size: 11px;">⚠️ Failed to load requirements: ${err.message}</span>`;
    }
  }

  const searchInput = document.getElementById('evidence-search-input');
  if (searchInput) {
    searchInput.oninput = () => {
      const q = searchInput.value.toLowerCase().trim();
      const filtered = allRequirements.filter(r => r.toLowerCase().includes(q));
      renderRequirementsList(filtered);
    };
  }

  const loadLedgerBtn = document.getElementById('btn-load-ledger');
  if (loadLedgerBtn) {
    loadLedgerBtn.onclick = () => loadLedgerTable();
  }
}

function renderRequirementsList(list) {
  const container = document.getElementById('evidence-req-chips');
  if (!container) return;

  if (list.length === 0) {
    container.innerHTML = '<span style="color: var(--text-dim); font-size: 11px;">No requirements match search</span>';
    return;
  }

  container.innerHTML = list.map(reqId => `
    <span class="badge" style="cursor: pointer; font-size: 11px;" onclick="window.inspectEvidenceChain('${reqId}')">
      ${reqId}
    </span>
  `).join('');
}

export async function inspectEvidenceChain(reqId) {
  const resultBox = document.getElementById('evidence-result-box');
  const chainVis = document.getElementById('evidence-chain-vis');
  const rawBox = document.getElementById('evidence-raw-json');

  if (!resultBox || !chainVis || !rawBox) return;

  resultBox.style.display = 'block';
  chainVis.innerHTML = 'Tracing cryptographic audit trail...';
  rawBox.innerHTML = '';

  try {
    const data = await getEvidence(reqId);
    const chain = data.chain || {};

    if (!chain.found && Object.keys(chain).length <= 2) {
      chainVis.innerHTML = `
        <div class="alert-banner warning">
          Requirement <strong>${reqId}</strong> has not yet been derived by the Spec Analyst or closed in a release.
        </div>
      `;
      return;
    }

    // Render Visual Chain Nodes
    chainVis.innerHTML = `
      <div style="display: flex; gap: 10px; align-items: center; overflow-x: auto; padding: 14px 0;">
        <div class="panel" style="padding: 10px; min-width: 140px; margin: 0; text-align: center;">
          <div style="font-size: 9px; color: var(--text-dim); text-transform: uppercase;">1. Specification</div>
          <div style="font-family: var(--font-mono); font-size: 11px; font-weight: 700; color: var(--gold);">${chain.spec_ref || 'ICD Anchor'}</div>
        </div>
        <div style="color: var(--text-dim); font-weight: 900;">→</div>
        <div class="panel" style="padding: 10px; min-width: 140px; margin: 0; text-align: center;">
          <div style="font-size: 9px; color: var(--text-dim); text-transform: uppercase;">2. Requirement</div>
          <div style="font-family: var(--font-mono); font-size: 11px; font-weight: 700; color: var(--emerald);">${reqId}</div>
        </div>
        <div style="color: var(--text-dim); font-weight: 900;">→</div>
        <div class="panel" style="padding: 10px; min-width: 140px; margin: 0; text-align: center;">
          <div style="font-size: 9px; color: var(--text-dim); text-transform: uppercase;">3. Ticket</div>
          <div style="font-family: var(--font-mono); font-size: 11px; font-weight: 700; color: var(--cyan);">${chain.ticket || 'Ticket'}</div>
        </div>
        <div style="color: var(--text-dim); font-weight: 900;">→</div>
        <div class="panel" style="padding: 10px; min-width: 140px; margin: 0; text-align: center;">
          <div style="font-size: 9px; color: var(--text-dim); text-transform: uppercase;">4. Oracle KAT</div>
          <div style="font-family: var(--font-mono); font-size: 11px; font-weight: 700; color: var(--gold);">${chain.test || 'Oracle Test'}</div>
        </div>
        <div style="color: var(--text-dim); font-weight: 900;">→</div>
        <div class="panel" style="padding: 10px; min-width: 140px; margin: 0; text-align: center;">
          <div style="font-size: 9px; color: var(--text-dim); text-transform: uppercase;">5. Ledger Seq</div>
          <div style="font-family: var(--font-mono); font-size: 11px; font-weight: 700; color: var(--emerald);">Seq #${chain.seq || 'Head'}</div>
        </div>
      </div>
    `;

    rawBox.innerHTML = JSON.stringify(chain, null, 2);
    resultBox.scrollIntoView({ behavior: 'smooth' });
  } catch (err) {
    showToast('Evidence Error', err.message, 'error');
  }
}

export async function loadLedgerTable() {
  const container = document.getElementById('ledger-table-body');
  if (!container) return;
  container.innerHTML = '<tr><td colspan="5" style="text-align: center;">Loading ledger sequence records...</td></tr>';

  try {
    const res = await getLedger({ limit: 50 });
    const records = res.records || [];

    if (records.length === 0) {
      container.innerHTML = '<tr><td colspan="5" style="text-align: center; color: var(--text-dim);">No ledger records found</td></tr>';
      return;
    }

    container.innerHTML = records.reverse().map(r => `
      <tr>
        <td style="color: var(--gold); font-weight: bold;">#${r.seq}</td>
        <td>${r.actor.toUpperCase()}</td>
        <td><span class="badge" style="font-size: 9px;">${r.kind}</span></td>
        <td style="color: var(--cyan);">${r.ticket || '-'}</td>
        <td style="font-size: 10px; color: var(--text-dim);">${(r.hash || '').substring(0, 16)}...</td>
      </tr>
    `).join('');
  } catch (err) {
    showToast('Ledger Error', err.message, 'error');
  }
}

window.inspectEvidenceChain = inspectEvidenceChain;
