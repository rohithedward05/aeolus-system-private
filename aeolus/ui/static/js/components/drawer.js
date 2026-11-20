// AMBASTION // AEOLUS Ticket Drawer Component
// Deep inspection of tickets: requirements, oracle tests, patch diffs, ledger timeline, debugger triage.

import { getTicketDetail } from '../api.js';
import { showToast } from './toast.js';

export async function openTicketDrawer(ticketId) {
  const backdrop = document.getElementById('drawer-backdrop');
  const drawer = document.getElementById('ticket-drawer');
  const titleEl = document.getElementById('drawer-title');
  const bodyEl = document.getElementById('drawer-body');

  if (!drawer || !backdrop) return;

  titleEl.innerHTML = `<span style="color: var(--gold);">${ticketId}</span> Loading details...`;
  bodyEl.innerHTML = `<div style="text-align: center; padding: 40px; color: var(--text-dim);">Fetching cryptographic records and audit artifacts...</div>`;
  
  backdrop.classList.add('active');
  drawer.classList.add('active');

  try {
    const data = await getTicketDetail(ticketId);
    renderDrawerContent(data);
  } catch (err) {
    bodyEl.innerHTML = `<div class="alert-banner danger">Failed to load ticket details: ${err.message}</div>`;
    showToast('Error', 'Could not retrieve ticket details', 'error');
  }
}

export function closeTicketDrawer() {
  const backdrop = document.getElementById('drawer-backdrop');
  const drawer = document.getElementById('ticket-drawer');
  if (backdrop) backdrop.classList.remove('active');
  if (drawer) drawer.classList.remove('active');
}

function renderDrawerContent(data) {
  const titleEl = document.getElementById('drawer-title');
  const bodyEl = document.getElementById('drawer-body');
  const t = data.ticket;

  titleEl.innerHTML = `
    <div style="display: flex; align-items: center; gap: 10px;">
      <span style="color: var(--gold); font-family: var(--font-mono); font-weight: 800;">${t.id}</span>
      <span class="badge" style="font-size: 10px;">${(data.status || 'PENDING').toUpperCase()}</span>
      <span class="badge" style="font-size: 10px; color: var(--cyan);">${t.release}</span>
    </div>
  `;

  // Status badge color
  const statusColor = data.status === 'merged' ? 'var(--emerald)' : data.status === 'parked' ? 'var(--crimson)' : 'var(--gold)';

  bodyEl.innerHTML = `
    <div>
      <h3 style="font-size: 15px; font-weight: 700; color: var(--text-main); margin-bottom: 6px;">${t.title}</h3>
      <div style="font-size: 12px; color: var(--text-muted); display: flex; gap: 14px; flex-wrap: wrap;">
        <span><strong>Area:</strong> ${t.area}</span>
        <span><strong>Estimate:</strong> ${t.estimate_h || 0}h</span>
        <span><strong>Attempts:</strong> ${data.attempts || 0} / 3</span>
        <span><strong>Tokens:</strong> ${(data.tokens || 0).toLocaleString()}</span>
      </div>
    </div>

    <!-- Debugger Diagnosis if parked -->
    ${data.debugger_diagnosis ? `
      <div class="alert-banner danger" style="flex-direction: column; gap: 6px;">
        <div style="font-weight: 800; font-size: 12px; text-transform: uppercase;">🚨 Triage Diagnosis [${data.debugger_diagnosis.kind}]</div>
        <div style="font-weight: 600;">${data.debugger_diagnosis.title}</div>
        <div style="font-family: var(--font-mono); font-size: 11px; background: rgba(0,0,0,0.3); padding: 8px; border-radius: 4px; word-break: break-all;">
          ${data.debugger_diagnosis.detail}
        </div>
        <div style="color: var(--emerald); font-size: 11px;">💡 <strong>Recommendation:</strong> ${data.debugger_diagnosis.recommendation}</div>
      </div>
    ` : ''}

    <!-- Dependencies & Modules -->
    <div class="panel" style="padding: 14px; margin-bottom: 0;">
      <div style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase; margin-bottom: 8px;">Architecture Boundaries & Modules</div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px;">
        ${(t.modules || []).map(m => `<span class="badge" style="font-size: 10px; color: var(--cyan);">${m}</span>`).join('') || '<span style="color: var(--text-dim); font-size: 11px;">None specified</span>'}
      </div>
      <div style="font-size: 11px; color: var(--text-muted);">
        <strong>Dependencies:</strong> ${(t.deps || []).map(d => `<span class="badge" style="font-size: 9px; cursor: pointer;" onclick="window.openDrawer('${d}')">${d}</span>`).join(' ') || 'Root ticket (None)'}
      </div>
    </div>

    <!-- Associated Oracle Tests -->
    <div class="panel" style="padding: 14px; margin-bottom: 0;">
      <div style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase; margin-bottom: 8px;">Oracle Test Fixtures & KATs</div>
      ${(data.oracle_tests && data.oracle_tests.length > 0) ? `
        <div style="display: flex; flex-direction: column; gap: 4px;">
          ${data.oracle_tests.map(o => `
            <div style="font-family: var(--font-mono); font-size: 11px; color: var(--emerald); background: var(--bg-card-sub); padding: 6px 10px; border-radius: 4px; border: 1px solid var(--border);">
              ✓ ${o}
            </div>
          `).join('')}
        </div>
      ` : `
        <div style="font-size: 11px; color: var(--text-dim);">Exit tags: ${(t.exit_tags || []).join(', ') || 'Standard unit suite'}</div>
      `}
    </div>

    <!-- Ledger Audit Trail -->
    <div class="panel" style="padding: 14px; margin-bottom: 0;">
      <div style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase; margin-bottom: 8px;">Ledger Audit Timeline</div>
      <div style="display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow-y: auto;">
        ${(data.ledger_events && data.ledger_events.length > 0) ? data.ledger_events.map(ev => `
          <div style="font-family: var(--font-mono); font-size: 10px; padding: 6px 10px; background: var(--bg-card-sub); border-radius: 4px; border-left: 2px solid var(--gold);">
            <div style="display: flex; justify-content: space-between; color: var(--text-dim);">
              <span style="font-weight: 700; color: var(--gold);">${ev.actor.toUpperCase()}</span>
              <span>Seq #${ev.seq}</span>
            </div>
            <div style="color: var(--text-main); margin-top: 2px;"><strong>[${ev.kind}]</strong> ${JSON.stringify(ev.data || {})}</div>
          </div>
        `).join('') : '<div style="color: var(--text-dim); font-size: 11px;">No ledger entries yet for this ticket.</div>'}
      </div>
    </div>
  `;
}

export function initDrawerListeners() {
  const backdrop = document.getElementById('drawer-backdrop');
  const closeBtn = document.getElementById('drawer-close-btn');

  if (backdrop) backdrop.onclick = closeTicketDrawer;
  if (closeBtn) closeBtn.onclick = closeTicketDrawer;

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeTicketDrawer();
  });

  window.openDrawer = openTicketDrawer;
}
