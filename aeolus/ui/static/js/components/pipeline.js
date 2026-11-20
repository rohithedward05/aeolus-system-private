// AMBASTION // AEOLUS Live Pipeline Kanban Component
// Renders stages: Spec > Architect > Build > Check > Review > Perf > Merge with attempt counters and failure badges.

import { launchRun, stopRun, pauseRun, resumeRun } from '../api.js';
import { showToast } from './toast.js';
import { showConfirm } from './modal.js';
import { openTicketDrawer } from './drawer.js';

function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function renderPipelineBoard(data) {
  if (!data) return;

  // Handle No Specifications banner
  const noSpecsBanner = document.getElementById('pipeline-no-specs-banner');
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

  const tickets = data.tickets || [];
  const closedMap = data.closed_tickets || {};
  const pipeline = data.pipeline || {};
  const isRunning = pipeline.status === 'running';
  const isPaused = pipeline.status === 'paused';
  const activeTicketId = pipeline.ticket;
  const activeStage = pipeline.stage;

  // Update Run Controls Button States
  const runBtn = document.getElementById('pipeline-btn-run');
  const stopBtn = document.getElementById('pipeline-btn-stop');
  const pauseBtn = document.getElementById('pipeline-btn-pause');
  const runErrorBanner = document.getElementById('pipeline-run-error-banner');
  const llmHealth = data.llm_health || { healthy: true };

  if (runBtn) {
    if (!llmHealth.healthy) {
      runBtn.disabled = true;
      runBtn.title = llmHealth.reason;
      runBtn.innerHTML = `⚠️ Launch Blocked (No API Key)`;
      runBtn.style.opacity = '0.5';
      runBtn.style.cursor = 'not-allowed';

      if (runErrorBanner) {
        runErrorBanner.style.display = 'block';
        runErrorBanner.innerHTML = `<strong>⚠️ Cannot Launch Pipeline:</strong> ${llmHealth.reason}`;
      }
    } else if (isRunning) {
      runBtn.disabled = true;
      runBtn.title = `Running ${pipeline.release || 'Pipeline'}`;
      runBtn.innerHTML = `⏳ Running ${pipeline.release || 'Pipeline'}...`;
      runBtn.style.opacity = '0.7';
      runBtn.style.cursor = 'default';
      if (runErrorBanner) runErrorBanner.style.display = 'none';
    } else {
      runBtn.disabled = false;
      runBtn.title = 'Launch autonomous multi-agent pipeline';
      runBtn.innerHTML = `⚡ Launch Pipeline`;
      runBtn.style.opacity = '1';
      runBtn.style.cursor = 'pointer';
      if (runErrorBanner) runErrorBanner.style.display = 'none';
    }
  }

  if (stopBtn) stopBtn.disabled = !isRunning && !isPaused;
  if (pauseBtn) {
    pauseBtn.disabled = !isRunning && !isPaused;
    pauseBtn.innerText = isPaused ? '▶ Resume' : '⏸ Pause';
  }

  // Filter tickets by selected release filter
  const filterSelect = document.getElementById('pipeline-release-filter');
  const selectedRelease = filterSelect ? filterSelect.value : 'all';
  const filteredTickets = selectedRelease === 'all'
    ? tickets
    : tickets.filter(t => t.release === selectedRelease);

  // Group tickets into stages
  // Stages: spec, architect, build, check, review, perf, merge
  const stageColumns = {
    spec: [],
    architect: [],
    build: [],
    check: [],
    review: [],
    perf: [],
    merge: []
  };

  filteredTickets.forEach(t => {
    const closed = closedMap[t.id] || {};
    const st = closed.status;

    if (st === 'merged') {
      const attempts = (closed.attempts !== undefined && closed.attempts !== null) ? closed.attempts : 1;
      stageColumns.merge.push({ ticket: t, status: 'merged', attempts: attempts });
    } else if (t.id === activeTicketId && isRunning) {
      // Map active stage
      let mappedStage = 'build';
      if (activeStage === 'spec_analyst' || activeStage === 'spec') mappedStage = 'spec';
      else if (activeStage === 'architect') mappedStage = 'architect';
      else if (activeStage === 'builder') mappedStage = 'build';
      else if (activeStage === 'checker' || activeStage === 'guardian') mappedStage = 'check';
      else if (activeStage === 'reviewer') mappedStage = 'review';
      else if (activeStage === 'performance') mappedStage = 'perf';

      stageColumns[mappedStage].push({
        ticket: t,
        status: 'running',
        attempts: (closed.attempts || 0) + 1,
        active: true
      });
    } else if (st === 'parked') {
      // Parked tickets placed in their failed stage
      const qItem = (data.queue || []).find(q => q.ticket === t.id);
      const kind = qItem ? qItem.kind : (closed.note ? closed.note.split(':')[0].trim() : '');
      const reason = qItem ? qItem.title : (closed.note || 'Parked by pipeline');

      let parkedStage = 'check';
      if (['spec_missing', 'spec_gap', 'table_unverified', 'symbols_unverified', 'oracle_spot_check'].includes(kind)) {
        parkedStage = 'spec';
      } else if (['decided_change', 'arch_gap'].includes(kind)) {
        parkedStage = 'architect';
      } else if (['build', 'builder', 'compiler_error', 'lint_error', 'spend'].includes(kind)) {
        parkedStage = 'build';
      } else if (['oracle_disagreement', 'checker', 'guardian', 'test_fail'].includes(kind)) {
        parkedStage = 'check';
      } else if (['reviewer', 'license', 'legal', 'redline'].includes(kind)) {
        parkedStage = 'review';
      } else if (['perf', 'performance'].includes(kind)) {
        parkedStage = 'perf';
      } else if (reason.toLowerCase().includes('spec')) {
        parkedStage = 'spec';
      } else if (reason.toLowerCase().includes('architect')) {
        parkedStage = 'architect';
      }

      const attempts = (closed.attempts !== undefined && closed.attempts !== null) ? closed.attempts : (t.attempts || 0);

      stageColumns[parkedStage].push({
        ticket: t,
        status: 'parked',
        attempts: attempts,
        reason: reason,
        kind: kind
      });
    } else {
      // Unstarted tickets default to spec queue
      const attempts = (closed.attempts !== undefined && closed.attempts !== null) ? closed.attempts : (t.attempts || 0);
      stageColumns.spec.push({ ticket: t, status: 'pending', attempts: attempts });
    }
  });

  // Render each column body
  Object.keys(stageColumns).forEach(stage => {
    const colBody = document.getElementById(`col-body-${stage}`);
    const colCount = document.getElementById(`col-count-${stage}`);
    if (!colBody) return;

    const list = stageColumns[stage];
    if (colCount) colCount.innerText = list.length;

    if (list.length === 0) {
      colBody.innerHTML = `<div style="text-align: center; color: var(--text-dim); font-size: 11px; padding: 20px 0;">No active tickets</div>`;
      return;
    }

    colBody.innerHTML = list.map(item => {
      const t = item.ticket;
      let cardClass = '';
      if (item.status === 'merged') cardClass = 'merged';
      else if (item.status === 'parked') cardClass = 'parked';
      else if (item.active) cardClass = 'running';

      const isParked = item.status === 'parked';
      const reasonHtml = (isParked && item.reason)
        ? `<div class="ticket-parked-reason" title="${escapeHtml(item.reason)}">⚠️ ${escapeHtml(item.reason)}</div>`
        : '';

      const statusBadge = isParked
        ? `<span class="badge-mini" style="background: rgba(239, 68, 68, 0.2); color: var(--crimson); border: 1px solid var(--crimson); font-weight: 700;">PARKED</span>`
        : `<span class="badge-mini" style="color: ${item.status === 'merged' ? 'var(--emerald)' : 'var(--text-dim)'};">${item.status.toUpperCase()}</span>`;

      return `
        <div class="ticket-card ${cardClass}" onclick="window.openDrawer('${t.id}')">
          <div class="ticket-card-header">
            <span class="ticket-id">${escapeHtml(t.id)}</span>
            <span class="badge-mini">${escapeHtml(t.release || '')}</span>
          </div>
          <div class="ticket-title">${escapeHtml(t.title || '')}</div>
          <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 4px;">
            ${statusBadge}
            <span class="badge-mini">Att: ${item.attempts}/3</span>
          </div>
          ${reasonHtml}
        </div>
      `;
    }).join('');
  });
}

export function initPipelineControls() {
  const runBtn = document.getElementById('pipeline-btn-run');
  const stopBtn = document.getElementById('pipeline-btn-stop');
  const pauseBtn = document.getElementById('pipeline-btn-pause');
  const releaseSelect = document.getElementById('pipeline-select-release');
  const parallelSlider = document.getElementById('pipeline-slider-parallel');
  const parallelVal = document.getElementById('pipeline-parallel-val');

  if (parallelSlider && parallelVal) {
    parallelSlider.oninput = () => { parallelVal.innerText = parallelSlider.value; };
  }

  if (runBtn) {
    runBtn.onclick = async () => {
      const release = releaseSelect ? releaseSelect.value : 'R0';
      const parallel = parallelSlider ? parseInt(parallelSlider.value, 10) : 3;

      const confirmed = await showConfirm(
        `Launch ${release} Pipeline Run`,
        `Are you sure you want to dispatch ${release} autonomous build with parallel worker cap ${parallel}?`,
        '⚡ Dispatch Build'
      );
      if (!confirmed) return;

      try {
        runBtn.disabled = true;
        runBtn.innerHTML = `⏳ Dispatching ${release}...`;
        await launchRun(release, parallel);
        showToast('Pipeline Run Dispatched', `Autonomous build execution started for ${release}`, 'info');
      } catch (err) {
        runBtn.disabled = false;
        runBtn.innerHTML = `⚡ Launch Pipeline`;
        showToast('Run Error', err.message, 'error');
        const errBanner = document.getElementById('pipeline-run-error-banner');
        if (errBanner) {
          errBanner.style.display = 'block';
          errBanner.innerHTML = `<strong>⚠️ Cannot Launch Pipeline:</strong> ${err.message}`;
        }
      }
    };
  }

  if (stopBtn) {
    stopBtn.onclick = async () => {
      const confirmed = await showConfirm(
        'Stop Autonomous Pipeline',
        'Are you sure you want to halt the running pipeline? Current ticket attempts will be safely wound down.',
        '⏹ Halt Execution',
        true
      );
      if (!confirmed) return;

      try {
        await stopRun();
        showToast('Stop Signal Sent', 'Pipeline halt requested. Workers stopping gracefully.', 'warning');
      } catch (err) {
        showToast('Error', err.message, 'error');
      }
    };
  }

  if (pauseBtn) {
    pauseBtn.onclick = async () => {
      try {
        if (pauseBtn.innerText.includes('Resume')) {
          await resumeRun();
          showToast('Pipeline Resumed', 'Continuing ticket progression', 'info');
        } else {
          await pauseRun();
          showToast('Pipeline Paused', 'Suspended active stage progression', 'warning');
        }
      } catch (err) {
        showToast('Error', err.message, 'error');
      }
    };
  }

  const filterSelect = document.getElementById('pipeline-release-filter');
  if (filterSelect) {
    filterSelect.onchange = () => {
      if (window.lastStatusData) renderPipelineBoard(window.lastStatusData);
    };
  }
}
