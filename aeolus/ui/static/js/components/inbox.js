// AMBASTION // AEOLUS Founder Decision Inbox Component
// Decision cards with What/Why/Recommendation/Blocks, Approve & Continue, bulk actions, and keyboard shortcuts.

import { resolveAction } from '../api.js';
import { showToast } from './toast.js';
import { showConfirm } from './modal.js';

function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

let selectedIndex = 0;
let currentItems = [];

export function renderInbox(data) {
  if (!data) return;

  // Handle No Specifications banner
  const noSpecsBanner = document.getElementById('inbox-no-specs-banner');
  if (noSpecsBanner) {
    if (data.has_specs === false) {
      noSpecsBanner.style.display = 'block';
      noSpecsBanner.innerHTML = `
        <div style="background: rgba(245, 158, 11, 0.12); border: 1px solid var(--amber); margin-bottom: 16px; padding: 12px 16px; border-radius: 6px; display: flex; align-items: center; gap: 12px;">
          <span style="font-size: 20px;">⚠️</span>
          <div style="font-size: 13px; color: var(--text-main);">
            <strong style="color: var(--amber);">No specifications loaded.</strong> Run: <code style="background: var(--bg-card-sub); padding: 2px 6px; border-radius: 4px; font-family: var(--font-mono); color: #fff;">aeolus specs add &lt;file.pdf&gt; --name IS-GPS-200N</code>
          </div>
        </div>
      `;
    } else {
      noSpecsBanner.style.display = 'none';
      noSpecsBanner.innerHTML = '';
    }
  }

  const rawQueue = data.queue || [];

  // Filter items
  const filterKind = document.getElementById('inbox-filter-kind')?.value || 'all';
  currentItems = filterKind === 'all'
    ? rawQueue
    : rawQueue.filter(item => item.kind === filterKind);

  const container = document.getElementById('inbox-cards-container');
  const countBadge = document.getElementById('inbox-count-badge');
  if (countBadge) countBadge.innerText = rawQueue.length;

  if (!container) return;

  if (currentItems.length === 0) {
    container.innerHTML = `
      <div style="text-align: center; padding: 48px 24px; color: var(--emerald); font-family: var(--font-mono); font-size: 13px;">
        ✓ All charter red lines verified. No items parked. Agents running autonomously.
      </div>
    `;
    return;
  }

  // Bound selected index
  if (selectedIndex >= currentItems.length) selectedIndex = Math.max(0, currentItems.length - 1);

  container.innerHTML = currentItems.map((item, idx) => {
    const isSelected = idx === selectedIndex;
    let cardClass = '';
    if (item.kind === 'redline') cardClass = 'redline';
    else if (item.kind === 'legal') cardClass = 'legal';
    else if (item.kind === 'spend') cardClass = 'spend';

    return `
      <div class="digest-card ${cardClass}" id="inbox-card-${idx}" style="outline: ${isSelected ? '2px solid var(--gold)' : 'none'}; outline-offset: 2px;">
        <div class="digest-top">
          <div style="display: flex; align-items: center; gap: 8px;">
            <span class="digest-tag ${item.kind === 'redline' ? 'redline' : ''}">[${(item.kind || 'DECISION').toUpperCase()}]</span>
            <span style="font-family: var(--font-mono); font-size: 12px; font-weight: 700; color: var(--text-dim);">${item.ticket || item.id}</span>
          </div>
          <span style="font-size: 11px; color: var(--text-dim);">#${idx + 1} of ${currentItems.length}</span>
        </div>

        <div class="digest-title">${escapeHtml(item.title || '')}</div>

        <div style="display: grid; grid-template-columns: 1fr; gap: 8px; margin: 6px 0;">
          <div class="digest-detail">
            <strong style="color: var(--gold);">What:</strong> ${escapeHtml(item.title || 'Parked Decision Item')}<br>
            <strong style="color: var(--gold);">Why:</strong> ${escapeHtml(item.detail || 'Founder intervention required before proceeding.')}
          </div>
          <div class="digest-recom">
            💡 <strong>Recommendation:</strong> ${escapeHtml(item.recommendation || 'Review carefully against Charter.')}
          </div>
          <div style="font-size: 11px; color: ${(item.blocks && item.blocks.length > 0) ? 'var(--crimson)' : 'var(--text-dim)'};">
            ⛔ <strong>What it blocks:</strong> ${(item.blocks && item.blocks.length > 0) ? escapeHtml(item.blocks.join(', ')) : 'None (Independent)'}
          </div>
          ${(item.default || item.default_action) ? `
            <div style="font-size: 11px; color: var(--text-muted);">
              ⏱ <strong>Default if unhandled:</strong> ${escapeHtml(item.default || item.default_action)}
            </div>
          ` : ''}
        </div>

        <!-- Founder Note Input -->
        <div style="margin-top: 6px;">
          <input type="text" id="note-input-${item.id}" placeholder="Optional founder note or guidance..."
                 style="width: 100%; padding: 6px 10px; background: var(--bg-card-sub); border: 1px solid var(--border); color: #fff; border-radius: 4px; font-size: 12px; font-family: var(--font-sans);">
        </div>

        <!-- Actions -->
        <div class="digest-actions" style="display: flex; gap: 8px; flex-wrap: wrap;">
          <button class="btn btn-emerald" onclick="window.inboxResolve('${item.id}', true, false)">
            ✓ Approve (A)
          </button>
          <button class="btn btn-primary" onclick="window.inboxResolve('${item.id}', true, true)">
            ⚡ Approve & Continue (C)
          </button>
          <button class="btn btn-reject" onclick="window.inboxResolve('${item.id}', false, false)">
            ✕ Reject (R)
          </button>
        </div>
      </div>
    `;
  }).join('');
}

export async function handleResolve(id, approve, resume = false) {
  const noteInput = document.getElementById(`note-input-${id}`);
  const note = noteInput ? noteInput.value.trim() : (approve ? 'Approved by Founder' : 'Rejected by Founder');

  // Confirmation on risky Reject action
  if (!approve) {
    const confirmed = await showConfirm(
      'Reject Parked Decision Item',
      `Are you sure you want to reject item ${id}? This decision will be permanently recorded on the cryptographic ledger and keep dependent tickets blocked.`,
      '✕ Reject Item',
      true
    );
    if (!confirmed) return;
  }

  try {
    const res = await resolveAction(id, approve, note, resume);
    if (res.success) {
      showToast(
        approve ? (resume ? 'Approved & Resumed' : 'Item Approved') : 'Item Rejected',
        `Decision applied to ledger for item ${id}. ${resume ? 'Pipeline dispatched.' : ''}`,
        approve ? 'success' : 'error'
      );
    }
  } catch (err) {
    showToast('Action Failed', err.message, 'error');
  }
}

export function initInboxControls() {
  window.inboxResolve = handleResolve;

  // Filter change
  const filterSelect = document.getElementById('inbox-filter-kind');
  if (filterSelect) {
    filterSelect.onchange = () => {
      selectedIndex = 0;
      if (window.lastStatusData) renderInbox(window.lastStatusData);
    };
  }

  // Bulk Actions
  const bulkApproveBtn = document.getElementById('inbox-btn-bulk-approve');
  if (bulkApproveBtn) {
    bulkApproveBtn.onclick = async () => {
      if (currentItems.length === 0) return;
      const safeItems = currentItems.filter(i => i.kind !== 'redline');
      if (safeItems.length === 0) {
        showToast('Notice', 'No non-redline items to bulk approve.', 'warning');
        return;
      }
      const ok = await showConfirm(
        'Bulk Approve Non-Redline Items',
        `Approve ${safeItems.length} items (spec gaps, spend, human tasks)? Red-line violations require individual review.`,
        'Bulk Approve'
      );
      if (!ok) return;

      for (const item of safeItems) {
        try {
          await resolveAction(item.id, true, 'Bulk approved by Founder');
        } catch (e) {}
      }
      showToast('Bulk Approved', `Processed ${safeItems.length} items`, 'success');
    };
  }

  // Export Digest
  const exportBtn = document.getElementById('inbox-btn-export-digest');
  if (exportBtn) {
    exportBtn.onclick = () => {
      if (currentItems.length === 0) {
        showToast('Notice', 'No parked items to export.', 'info');
        return;
      }
      const markdown = currentItems.map(i => `
### [${(i.kind || 'DECISION').toUpperCase()}] ${i.ticket || i.id}: ${i.title}
- **What:** ${i.title || 'None'}
- **Why / Detail:** ${i.detail || 'None'}
- **Recommendation:** ${i.recommendation || 'None'}
- **What it blocks:** ${(i.blocks || []).join(', ') || 'None'}
- **Default:** ${i.default || i.default_action || 'None'}
      `).join('\n---\n');

      navigator.clipboard.writeText(markdown.trim());
      showToast('Digest Copied', 'Markdown digest copied to clipboard', 'success');
    };
  }

  // Keyboard Navigation: J/K/A/C/R
  window.addEventListener('keydown', (e) => {
    // Ignore if typing in input
    if (['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName)) return;
    const inboxTab = document.getElementById('tab-inbox');
    if (!inboxTab || !inboxTab.classList.contains('active')) return;
    if (currentItems.length === 0) return;

    if (e.key === 'j' || e.key === 'ArrowDown') {
      selectedIndex = Math.min(selectedIndex + 1, currentItems.length - 1);
      updateCardHighlight();
    } else if (e.key === 'k' || e.key === 'ArrowUp') {
      selectedIndex = Math.max(selectedIndex - 1, 0);
      updateCardHighlight();
    } else if (e.key === 'a' || e.key === 'A') {
      const item = currentItems[selectedIndex];
      if (item) handleResolve(item.id, true, false);
    } else if (e.key === 'c' || e.key === 'C') {
      const item = currentItems[selectedIndex];
      if (item) handleResolve(item.id, true, true);
    } else if (e.key === 'r' || e.key === 'R') {
      const item = currentItems[selectedIndex];
      if (item) handleResolve(item.id, false, false);
    }
  });
}

function updateCardHighlight() {
  currentItems.forEach((_, idx) => {
    const card = document.getElementById(`inbox-card-${idx}`);
    if (card) {
      card.style.outline = (idx === selectedIndex) ? '2px solid var(--gold)' : 'none';
      if (idx === selectedIndex) {
        card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    }
  });
}
