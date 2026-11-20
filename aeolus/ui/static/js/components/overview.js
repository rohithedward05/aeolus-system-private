// AMBASTION // AEOLUS Overview Dashboard Component
// Visualizes release progress, interactive dependency graph, cost accounting, LLM health, and dynamic agents.

import { openTicketDrawer } from './drawer.js';

export function renderOverview(data) {
  if (!data) return;

  // 1. Metrics Cards
  const totalTickets = (data.tickets || []).length || 28;
  const closedMap = data.closed_tickets || {};
  const mergedCount = Object.values(closedMap).filter(t => t.status === 'merged').length;
  const parkedCount = Object.values(closedMap).filter(t => t.status === 'parked').length;

  const progEl = document.getElementById('metric-progress');
  if (progEl) progEl.innerText = `${mergedCount} / ${totalTickets}`;

  const queue = data.queue || [];
  const queueEl = document.getElementById('metric-queue');
  if (queueEl) {
    queueEl.innerText = `${queue.length} Parked`;
    queueEl.style.color = queue.length > 0 ? 'var(--crimson)' : 'var(--emerald)';
  }

  // Cost Accounting Meter
  const cost = data.cost || {};
  const runUsd = cost.run_usd || 0.0;
  const maxRunUsd = cost.max_run_usd || 25.0;
  const dayUsd = cost.day_usd || 0.0;
  const maxDayUsd = cost.max_day_usd || 100.0;

  const costEl = document.getElementById('metric-cost');
  if (costEl) {
    if (cost.cost_unknown) {
      costEl.innerText = `cost unknown / $${maxRunUsd.toFixed(2)}`;
    } else {
      costEl.innerText = `$${runUsd.toFixed(2)} / $${maxRunUsd.toFixed(2)}`;
    }
  }

  const dayCostEl = document.getElementById('metric-day-cost');
  if (dayCostEl) {
    if (cost.cost_unknown) {
      dayCostEl.innerText = `Day: cost unknown / $${maxDayUsd.toFixed(2)}`;
    } else {
      dayCostEl.innerText = `Day: $${dayUsd.toFixed(2)} / $${maxDayUsd.toFixed(2)}`;
    }
  }

  // Header badges
  const modelEl = document.getElementById('header-model');
  if (modelEl) modelEl.innerText = (data.model || 'DEMO').toUpperCase();

  const gpsTimeEl = document.getElementById('header-gps-time');
  if (gpsTimeEl && data.time) gpsTimeEl.innerText = `GPS: WK ${data.time.gps_week}`;

  // Kill switch badge
  const killSwitchBadge = document.getElementById('header-killswitch');
  if (killSwitchBadge) {
    if (cost.kill_switch_active) {
      killSwitchBadge.style.display = 'inline-flex';
      killSwitchBadge.className = 'badge';
      killSwitchBadge.style.borderColor = 'var(--crimson)';
      killSwitchBadge.style.color = 'var(--crimson)';
      killSwitchBadge.innerHTML = '<span class="dot red pulsing"></span> KILL SWITCH ACTIVE';
    } else {
      killSwitchBadge.style.display = 'none';
    }
  }

  // Watchdog alert banner
  const watchdogContainer = document.getElementById('watchdog-alert-container');
  if (watchdogContainer) {
    const alerts = (data.watchdog && data.watchdog.alerts) || [];
    if (alerts.length > 0) {
      watchdogContainer.innerHTML = alerts.map(a => `
        <div class="alert-banner warning">
          <span style="font-size: 16px;">⏱</span>
          <div><strong>Watchdog Guard:</strong> ${a}</div>
        </div>
      `).join('');
    } else {
      watchdogContainer.innerHTML = '';
    }
  }

  // 2. Multi-Agent Matrix with REAL States
  const agentBox = document.getElementById('agent-matrix');
  if (agentBox && data.agents) {
    agentBox.innerHTML = data.agents.map(a => {
      let statusClass = 'idle';
      if (a.status.startsWith('working')) statusClass = 'working';
      else if (a.status === 'blocked') statusClass = 'blocked';
      else if (a.status === 'watching') statusClass = 'watching';
      else if (a.status === 'orchestrating' || a.status === 'active') statusClass = 'working';

      return `
        <div class="agent-card">
          <div class="agent-card-header">
            <span class="agent-name">${a.title}</span>
            <span class="agent-status ${statusClass}">${a.status.toUpperCase()}</span>
          </div>
          <div style="font-size: 11px; color: var(--text-muted);">${a.duty}</div>
          <div style="font-family: var(--font-mono); font-size: 10px; color: var(--text-dim); background: var(--bg-card-sub); padding: 5px 8px; border-radius: 4px; display: flex; justify-content: space-between;">
            <span>Act: ${a.last_action}</span>
            <span>${(a.tokens_used || 0).toLocaleString()} tok (${(a.cost_unknown || a.cost_usd === null || a.cost_usd === undefined) ? 'cost unknown' : '$' + (a.cost_usd || 0).toFixed(3)})</span>
          </div>
        </div>
      `;
    }).join('');
  }

  // 3. Real Run Cost & Token Accounting Breakdown
  const costContainer = document.getElementById('cost-breakdown-container');
  if (costContainer) {
    const isCostUnknown = Boolean(cost.cost_unknown);
    const runSpendFormatted = isCostUnknown ? 'cost unknown' : `$${runUsd.toFixed(4)}`;
    const daySpendFormatted = isCostUnknown ? 'cost unknown' : `$${dayUsd.toFixed(4)}`;
    const pctCap = maxRunUsd > 0 && !isCostUnknown ? Math.min(100, Math.round((runUsd / maxRunUsd) * 100)) : 0;

    const activeRoles = (data.agents || []).filter(a => (a.tokens_used || 0) > 0);

    costContainer.innerHTML = `
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin-bottom: 16px;">
        <div style="background: var(--bg-card-sub); padding: 12px; border-radius: 6px; border: 1px solid var(--border);">
          <div style="font-size: 11px; color: var(--text-dim); text-transform: uppercase;">Run Tokens Consumed</div>
          <div style="font-size: 18px; font-weight: 800; font-family: var(--font-mono); color: var(--gold); margin-top: 4px;">
            ${(cost.run_tokens || 0).toLocaleString()}
          </div>
        </div>
        <div style="background: var(--bg-card-sub); padding: 12px; border-radius: 6px; border: 1px solid var(--border);">
          <div style="font-size: 11px; color: var(--text-dim); text-transform: uppercase;">Run Spend (Cap: $${maxRunUsd.toFixed(2)})</div>
          <div style="font-size: 18px; font-weight: 800; font-family: var(--font-mono); color: ${isCostUnknown ? 'var(--text-dim)' : 'var(--emerald)'}; margin-top: 4px;">
            ${runSpendFormatted}
          </div>
        </div>
        <div style="background: var(--bg-card-sub); padding: 12px; border-radius: 6px; border: 1px solid var(--border);">
          <div style="font-size: 11px; color: var(--text-dim); text-transform: uppercase;">Day Spend (Cap: $${maxDayUsd.toFixed(2)})</div>
          <div style="font-size: 18px; font-weight: 800; font-family: var(--font-mono); color: ${isCostUnknown ? 'var(--text-dim)' : 'var(--text-main)'}; margin-top: 4px;">
            ${daySpendFormatted}
          </div>
        </div>
      </div>

      <!-- Budget Cap Progress Bar -->
      <div style="margin-bottom: 16px;">
        <div style="display: flex; justify-content: space-between; font-size: 11px; color: var(--text-dim); margin-bottom: 4px;">
          <span>Run Budget Utilization: ${isCostUnknown ? 'Unknown rate' : `${pctCap}%`}</span>
          <span>Max Allowed: $${maxRunUsd.toFixed(2)}</span>
        </div>
        <div style="background: var(--bg-card-sub); height: 6px; border-radius: 3px; overflow: hidden;">
          <div style="background: ${pctCap > 80 ? 'var(--crimson)' : 'var(--gold)'}; width: ${isCostUnknown ? 0 : pctCap}%; height: 100%;"></div>
        </div>
      </div>

      <!-- Role-by-Role Spend Table -->
      <div style="overflow-x: auto;">
        <table style="width: 100%; border-collapse: collapse; font-size: 11px;">
          <thead>
            <tr style="border-bottom: 1px solid var(--border); text-align: left; color: var(--text-dim);">
              <th style="padding: 6px 8px;">Role</th>
              <th style="padding: 6px 8px;">Tokens</th>
              <th style="padding: 6px 8px;">Spend (USD)</th>
              <th style="padding: 6px 8px;">Status</th>
            </tr>
          </thead>
          <tbody>
            ${activeRoles.length > 0 ? activeRoles.map(r => `
              <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                <td style="padding: 6px 8px; font-weight: 700;">${r.title}</td>
                <td style="padding: 6px 8px; font-family: var(--font-mono);">${(r.tokens_used || 0).toLocaleString()}</td>
                <td style="padding: 6px 8px; font-family: var(--font-mono); color: ${r.cost_unknown || r.cost_usd === null ? 'var(--text-dim)' : 'var(--emerald)'};">
                  ${r.cost_unknown || r.cost_usd === null ? 'cost unknown' : '$' + (r.cost_usd || 0).toFixed(4)}
                </td>
                <td style="padding: 6px 8px;"><span class="badge-mini">${r.status.toUpperCase()}</span></td>
              </tr>
            `).join('') : `
              <tr>
                <td colspan="4" style="text-align: center; color: var(--text-dim); padding: 12px 0;">
                  No token usage recorded yet in current session.
                </td>
              </tr>
            `}
          </tbody>
        </table>
      </div>
    `;
  }

  // 4. Ticket Dependency Graph
  drawDependencyGraph(data);
}

// State for graph interaction
let graphState = {
  hoveredId: null,
  focusedId: null,
  isCanvasFocused: false,
  nodeMap: new Map(),
  listenersAttached: false,
  lastData: null
};

function drawDependencyGraph(data) {
  const canvas = document.getElementById('depGraphCanvas');
  if (!canvas) return;
  const tooltip = document.getElementById('dep-graph-tooltip');
  graphState.lastData = data;

  const ctx = canvas.getContext('2d');
  const w = canvas.width, h = canvas.height;

  const tickets = data.tickets || [];
  const closedMap = data.closed_tickets || {};
  if (tickets.length === 0) {
    ctx.clearRect(0, 0, w, h);
    return;
  }

  // Layout tickets in release tiers
  const tiers = ['R0', 'R1', 'R2', 'R3', 'R4', 'R5'];
  const nodeMap = new Map();

  const tierWidth = (w - 80) / tiers.length;
  tiers.forEach((tier, tierIdx) => {
    const tierTickets = tickets.filter(t => t.release === tier);
    const startX = 50 + tierIdx * tierWidth;

    tierTickets.forEach((t, tIdx) => {
      const ySpacing = (h - 60) / (tierTickets.length + 1);
      const startY = 40 + (tIdx + 1) * ySpacing;
      nodeMap.set(t.id, { x: startX + 30, y: startY, ticket: t, tier });
    });
  });
  graphState.nodeMap = nodeMap;

  if (!graphState.focusedId || !nodeMap.has(graphState.focusedId)) {
    const firstId = nodeMap.keys().next().value;
    if (firstId) graphState.focusedId = firstId;
  }

  function render() {
    ctx.clearRect(0, 0, w, h);

    // Draw release tier labels
    tiers.forEach((tier, tierIdx) => {
      const startX = 50 + tierIdx * tierWidth;
      ctx.fillStyle = 'var(--text-dim)';
      ctx.font = '11px monospace';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'alphabetic';
      ctx.fillText(tier, startX + 10, 20);
    });

    // Draw Dependency Arrows
    ctx.lineWidth = 1.5;
    tickets.forEach(t => {
      const target = nodeMap.get(t.id);
      if (!target) return;
      (t.deps || []).forEach(depId => {
        const source = nodeMap.get(depId);
        if (!source) return;
        const isHighlighted = (t.id === graphState.hoveredId || depId === graphState.hoveredId ||
                               (graphState.isCanvasFocused && (t.id === graphState.focusedId || depId === graphState.focusedId)));
        ctx.strokeStyle = isHighlighted ? 'var(--gold)' : '#22324f';
        ctx.lineWidth = isHighlighted ? 2.5 : 1.5;
        ctx.beginPath();
        ctx.moveTo(source.x + 20, source.y);
        ctx.lineTo(target.x - 20, target.y);
        ctx.stroke();
      });
    });

    // Draw Ticket Nodes
    nodeMap.forEach((node, tid) => {
      const closed = closedMap[tid] || {};
      const st = closed.status || 'pending';
      const isHovered = (tid === graphState.hoveredId);
      const isFocused = (tid === graphState.focusedId && graphState.isCanvasFocused);

      let fillColor = '#141f36';
      let borderColor = '#39527f';
      let textColor = '#f8fafc';

      if (st === 'merged') {
        fillColor = '#064e3b';
        borderColor = '#10b981';
        textColor = '#10b981';
      } else if (st === 'parked') {
        fillColor = '#7f1d1d';
        borderColor = '#ef4444';
        textColor = '#ef4444';
      } else if (st === 'running') {
        fillColor = '#155e75';
        borderColor = '#06b6d4';
        textColor = '#06b6d4';
      }

      ctx.save();
      // Hover highlight
      if (isHovered) {
        ctx.shadowColor = borderColor;
        ctx.shadowBlur = 14;
        ctx.lineWidth = 3;
      } else {
        ctx.lineWidth = 2;
      }

      ctx.fillStyle = fillColor;
      ctx.strokeStyle = borderColor;
      ctx.beginPath();
      ctx.roundRect(node.x - 30, node.y - 14, 60, 28, 4);
      ctx.fill();
      ctx.stroke();
      ctx.restore();

      // Keyboard focus ring
      if (isFocused) {
        ctx.save();
        ctx.strokeStyle = 'var(--gold)';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.roundRect(node.x - 34, node.y - 18, 68, 36, 6);
        ctx.stroke();
        ctx.restore();
      }

      ctx.fillStyle = textColor;
      ctx.font = 'bold 9px monospace';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(tid, node.x, node.y);
    });

    // Update Tooltip
    const activeId = graphState.hoveredId || (graphState.isCanvasFocused ? graphState.focusedId : null);
    if (activeId && tooltip && nodeMap.has(activeId)) {
      const activeNode = nodeMap.get(activeId);
      const closed = closedMap[activeId] || {};
      const st = closed.status || 'pending';
      const rect = canvas.getBoundingClientRect();
      const scaleX = rect.width / canvas.width;
      const scaleY = rect.height / canvas.height;

      const posX = activeNode.x * scaleX;
      const posY = (activeNode.y - 24) * scaleY;

      let stColor = 'var(--text-dim)';
      let stBg = 'rgba(100, 116, 139, 0.2)';
      if (st === 'merged') { stColor = 'var(--emerald)'; stBg = 'rgba(16, 185, 129, 0.2)'; }
      else if (st === 'parked') { stColor = 'var(--crimson)'; stBg = 'rgba(239, 68, 68, 0.2)'; }
      else if (st === 'running') { stColor = 'var(--cyan)'; stBg = 'rgba(6, 182, 212, 0.2)'; }

      tooltip.innerHTML = `
        <div class="tt-header">
          <span class="tt-id">${activeId}</span>
          <span class="tt-status" style="background: ${stBg}; color: ${stColor}; border: 1px solid ${stColor};">${st}</span>
        </div>
        <div class="tt-title">${activeNode.ticket.title || activeId}</div>
      `;
      tooltip.style.left = `${Math.min(rect.width - 200, Math.max(10, posX - 60))}px`;
      tooltip.style.top = `${Math.max(10, posY - 45)}px`;
      tooltip.style.display = 'block';
      tooltip.setAttribute('aria-hidden', 'false');
    } else if (tooltip) {
      tooltip.style.display = 'none';
      tooltip.setAttribute('aria-hidden', 'true');
    }
  }

  // Initial draw
  render();

  // Attach event handlers only once
  if (!graphState.listenersAttached) {
    graphState.listenersAttached = true;
    canvas.setAttribute('tabindex', '0');
    canvas.setAttribute('role', 'region');
    canvas.setAttribute('aria-label', 'Ticket Dependency Graph. Use Arrow keys or Tab to navigate tickets, and Enter to inspect ticket detail.');

    function getMouseNode(e) {
      const rect = canvas.getBoundingClientRect();
      const scaleX = canvas.width / rect.width;
      const scaleY = canvas.height / rect.height;
      const clickX = (e.clientX - rect.left) * scaleX;
      const clickY = (e.clientY - rect.top) * scaleY;

      let matchedTid = null;
      graphState.nodeMap.forEach((node, tid) => {
        if (Math.abs(clickX - node.x) <= 30 && Math.abs(clickY - node.y) <= 14) {
          matchedTid = tid;
        }
      });
      return matchedTid;
    }

    canvas.addEventListener('mousemove', (e) => {
      const tid = getMouseNode(e);
      if (tid) {
        canvas.style.cursor = 'pointer';
        if (graphState.hoveredId !== tid) {
          graphState.hoveredId = tid;
          render();
        }
      } else {
        canvas.style.cursor = 'default';
        if (graphState.hoveredId !== null) {
          graphState.hoveredId = null;
          render();
        }
      }
    });

    canvas.addEventListener('mouseleave', () => {
      canvas.style.cursor = 'default';
      if (graphState.hoveredId !== null) {
        graphState.hoveredId = null;
        render();
      }
    });

    canvas.addEventListener('click', (e) => {
      const tid = getMouseNode(e);
      if (tid) {
        graphState.focusedId = tid;
        openTicketDrawer(tid);
        render();
      }
    });

    canvas.addEventListener('focus', () => {
      graphState.isCanvasFocused = true;
      render();
    });

    canvas.addEventListener('blur', () => {
      graphState.isCanvasFocused = false;
      render();
    });

    canvas.addEventListener('keydown', (e) => {
      const nodeIds = Array.from(graphState.nodeMap.keys());
      if (nodeIds.length === 0) return;
      let idx = nodeIds.indexOf(graphState.focusedId);
      if (idx === -1) idx = 0;

      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
        e.preventDefault();
        idx = (idx + 1) % nodeIds.length;
        graphState.focusedId = nodeIds[idx];
        render();
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
        e.preventDefault();
        idx = (idx - 1 + nodeIds.length) % nodeIds.length;
        graphState.focusedId = nodeIds[idx];
        render();
      } else if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        if (graphState.focusedId) {
          openTicketDrawer(graphState.focusedId);
        }
      }
    });
  }
}
