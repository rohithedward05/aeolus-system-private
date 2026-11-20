// AMBASTION // AEOLUS Control Center Main Application Entry Point
// Orchestrates hash routing, SSE live stream, theme toggling, and dashboard views.

import { getStatus } from './api.js';
import { sseClient } from './sse.js';
import { showToast } from './components/toast.js';
import { initModalListeners } from './components/modal.js';
import { initDrawerListeners } from './components/drawer.js';
import { renderOverview } from './components/overview.js';
import { renderPipelineBoard, initPipelineControls } from './components/pipeline.js';
import { renderInbox, initInboxControls } from './components/inbox.js';
import { renderReleases, initReleaseControls } from './components/releases.js';
import { initEvidenceComponent } from './components/evidence.js';
import { loadPlaybooksView } from './components/playbooks.js';
import { loadSettingsView } from './components/settings.js';
import { updateSkyRadar, drawRadar, drawSignalLab } from './components/radar.js';

let lastStatusData = null;
window.lastStatusData = null;

// Hash Router
const TABS = ['overview', 'pipeline', 'inbox', 'releases', 'evidence', 'playbooks', 'settings', 'terminal', 'radar'];

export function switchTab(tabId) {
  if (!TABS.includes(tabId)) tabId = 'overview';
  window.location.hash = tabId;

  document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.nav-tab').forEach(el => el.classList.remove('active'));

  const targetTab = document.getElementById(`tab-${tabId}`);
  const targetNav = document.getElementById(`nav-tab-${tabId}`);

  if (targetTab) targetTab.classList.add('active');
  if (targetNav) targetNav.classList.add('active');

  // Trigger tab-specific refresh
  if (tabId === 'playbooks') loadPlaybooksView();
  else if (tabId === 'settings') loadSettingsView();
  else if (tabId === 'radar') {
    drawRadar();
    drawSignalLab();
  }
}

// Global Terminal Logging
export function appendTerminalLog(tag, msg) {
  const term = document.getElementById('terminal-log');
  if (!term) return;

  const time = new Date().toISOString().substring(11, 19);
  const line = document.createElement('div');
  line.className = 'log-line';
  line.innerHTML = `
    <span class="log-time">[${time}]</span>
    <span class="log-tag">[${tag}]</span>
    <span style="color: var(--text-main); word-break: break-all;">${msg}</span>
  `;
  term.appendChild(line);
  term.scrollTop = term.scrollHeight;
}

// Refresh status from backend
export async function refreshAll() {
  try {
    const data = await getStatus();
    lastStatusData = data;
    window.lastStatusData = data;

    renderOverview(data);
    renderPipelineBoard(data);
    renderInbox(data);
    renderReleases(data);
  } catch (err) {
    console.warn('Status refresh error:', err);
  }
}

// Theme Toggle
function initTheme() {
  const savedTheme = localStorage.getItem('aeolus-theme') || 'dark';
  document.documentElement.setAttribute('data-theme', savedTheme);

  const toggleBtn = document.getElementById('theme-toggle-btn');
  if (toggleBtn) {
    toggleBtn.innerText = savedTheme === 'dark' ? '☀️' : '🌙';
    toggleBtn.onclick = () => {
      const current = document.documentElement.getAttribute('data-theme');
      const next = current === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('aeolus-theme', next);
      toggleBtn.innerText = next === 'dark' ? '☀️' : '🌙';
      if (window.location.hash.includes('radar')) drawRadar();
    };
  }
}

// Initialize Application
window.addEventListener('DOMContentLoaded', () => {
  initTheme();
  initModalListeners();
  initDrawerListeners();
  initPipelineControls();
  initInboxControls();
  initReleaseControls();
  initEvidenceComponent();

  // Navigation tab click handlers
  TABS.forEach(tabId => {
    const nav = document.getElementById(`nav-tab-${tabId}`);
    if (nav) {
      nav.onclick = (e) => {
        e.preventDefault();
        switchTab(tabId);
      };
    }
  });

  // Handle hash change
  window.addEventListener('hashchange', () => {
    const hash = window.location.hash.replace('#', '');
    switchTab(hash);
  });

  // Terminal clear button
  const clearTermBtn = document.getElementById('btn-clear-terminal');
  if (clearTermBtn) {
    clearTermBtn.onclick = () => {
      const term = document.getElementById('terminal-log');
      if (term) term.innerHTML = '';
    };
  }

  // Connect SSE Live Stream
  sseClient.connect();
  sseClient.on('message', (data) => {
    appendTerminalLog('AG-UI', JSON.stringify(data));
  });
  sseClient.on('connected', (data) => {
    appendTerminalLog('STREAM', `AG-UI Event stream connected (Seq: ${data.lastEventId})`);
  });
  sseClient.on('run_started', (data) => {
    appendTerminalLog('RUN', `Pipeline started for ${data.release}`);
    showToast('Pipeline Started', `Dispatched ${data.release}`, 'info');
    refreshAll();
  });
  sseClient.on('run_finished', (data) => {
    appendTerminalLog('RUN', `Pipeline finished for ${data.release}`);
    showToast('Run Finished', `Cycle complete for ${data.release}`, 'success');
    refreshAll();
  });
  sseClient.on('run_stopped', (data) => {
    appendTerminalLog('HALT', data.msg || 'Pipeline stopped');
    showToast('Run Halted', 'Pipeline execution stopped', 'warning');
    refreshAll();
  });
  sseClient.on('run_paused', (data) => {
    appendTerminalLog('PAUSE', data.msg || 'Pipeline paused');
    refreshAll();
  });
  sseClient.on('run_resumed', (data) => {
    appendTerminalLog('RESUME', data.msg || 'Pipeline resumed');
    refreshAll();
  });
  sseClient.on('queue_updated', () => {
    refreshAll();
  });
  sseClient.on('ledger_entry', (rec) => {
    appendTerminalLog(rec.actor.toUpperCase(), `[${rec.kind}] ${rec.ticket ? '(' + rec.ticket + ') ' : ''}${JSON.stringify(rec.data || {})}`);
    refreshAll();
  });

  // Initial load
  const initialTab = window.location.hash.replace('#', '') || 'overview';
  switchTab(initialTab);
  refreshAll();
  updateSkyRadar();

  // Periodic polling fallback
  setInterval(refreshAll, 4000);
  setInterval(updateSkyRadar, 3000);
});
