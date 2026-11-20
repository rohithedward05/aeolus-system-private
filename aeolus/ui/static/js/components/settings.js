// AMBASTION // AEOLUS Settings Component
// Backend, models, roles, budgets, and key STATUS only (never values).

import { getSettings } from '../api.js';
import { showToast } from './toast.js';

export async function loadSettingsView() {
  const container = document.getElementById('settings-content-container');
  if (!container) return;

  try {
    const data = await getSettings();
    const budgets = data.budgets || {};
    const keyStatus = data.key_status || {};
    const roles = data.roles || {};

    // Check independence: does checker share model with spec analyst?
    const specModel = roles.spec_analyst || data.model;
    const checkerModel = roles.checker || data.model;
    const isIndependent = specModel !== checkerModel;

    container.innerHTML = `
      <!-- LLM Backend & Model Configuration -->
      <div class="panel">
        <div class="panel-header">
          <div class="panel-title">🧠 LLM Backend & Model Routing</div>
        </div>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px;">
          <div>
            <div style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase;">Active Provider</div>
            <div style="font-size: 16px; font-weight: 800; color: var(--gold);">${(data.backend || 'GEMINI').toUpperCase()}</div>
          </div>
          <div>
            <div style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase;">Primary Model</div>
            <div style="font-family: var(--font-mono); font-size: 13px; color: var(--text-main);">${data.model}</div>
          </div>
          <div>
            <div style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase;">Hard/Complex Model</div>
            <div style="font-family: var(--font-mono); font-size: 13px; color: var(--cyan);">${data.model_hard}</div>
          </div>
        </div>

        <!-- Independence Gate Status -->
        <div style="margin-top: 16px;">
          <div class="alert-banner ${isIndependent ? 'success' : 'warning'}">
            <span>${isIndependent ? '✓' : '⚠'}</span>
            <div>
              <strong>Checker Independence Gate:</strong>
              ${isIndependent
                ? `Active. Spec Analyst uses '${specModel}' while Checker runs on '${checkerModel}'.`
                : `WARNING: Spec Analyst and Checker currently resolve to the same model ('${specModel}'). Ambastion Research Charter recommends distinct providers for independent verification.`}
            </div>
          </div>
        </div>
      </div>

      <!-- API Key Presence Status (Security Redline: Status Only) -->
      <div class="panel">
        <div class="panel-header">
          <div class="panel-title">🔑 Provider Credentials Status</div>
          <span style="font-size: 11px; color: var(--text-dim);">Strict Red-Line: Keys are never displayed or logged</span>
        </div>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px;">
          <div style="background: var(--bg-card-sub); padding: 12px; border-radius: 6px; border: 1px solid var(--border);">
            <div style="font-size: 11px; color: var(--text-dim); margin-bottom: 4px;">GEMINI_API_KEY</div>
            <span class="badge" style="color: ${keyStatus.GEMINI_API_KEY === 'CONFIGURED' ? 'var(--emerald)' : 'var(--crimson)'};">
              <span class="dot ${keyStatus.GEMINI_API_KEY === 'CONFIGURED' ? '' : 'red'}"></span>
              ${keyStatus.GEMINI_API_KEY || 'NOT_SET'}
            </span>
          </div>
          <div style="background: var(--bg-card-sub); padding: 12px; border-radius: 6px; border: 1px solid var(--border);">
            <div style="font-size: 11px; color: var(--text-dim); margin-bottom: 4px;">ANTHROPIC_API_KEY</div>
            <span class="badge" style="color: ${keyStatus.ANTHROPIC_API_KEY === 'CONFIGURED' ? 'var(--emerald)' : 'var(--crimson)'};">
              <span class="dot ${keyStatus.ANTHROPIC_API_KEY === 'CONFIGURED' ? '' : 'red'}"></span>
              ${keyStatus.ANTHROPIC_API_KEY || 'NOT_SET'}
            </span>
          </div>
          <div style="background: var(--bg-card-sub); padding: 12px; border-radius: 6px; border: 1px solid var(--border);">
            <div style="font-size: 11px; color: var(--text-dim); margin-bottom: 4px;">OPENAI_API_KEY</div>
            <span class="badge" style="color: ${keyStatus.OPENAI_API_KEY === 'CONFIGURED' ? 'var(--emerald)' : 'var(--crimson)'};">
              <span class="dot ${keyStatus.OPENAI_API_KEY === 'CONFIGURED' ? '' : 'red'}"></span>
              ${keyStatus.OPENAI_API_KEY || 'NOT_SET'}
            </span>
          </div>
        </div>
      </div>

      <!-- Currency Budget & Limits -->
      <div class="panel">
        <div class="panel-header">
          <div class="panel-title">💰 Currency Budget Caps & Kill Switch</div>
        </div>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px;">
          <div>
            <div style="font-size: 11px; color: var(--text-dim);">Max Run Budget Cap</div>
            <div style="font-size: 18px; font-weight: 800; color: var(--gold);">$${budgets.max_run_usd?.toFixed(2)}</div>
          </div>
          <div>
            <div style="font-size: 11px; color: var(--text-dim);">Max Day Budget Cap</div>
            <div style="font-size: 18px; font-weight: 800; color: var(--gold);">$${budgets.max_day_usd?.toFixed(2)}</div>
          </div>
          <div>
            <div style="font-size: 11px; color: var(--text-dim);">Spent Today (UTC)</div>
            <div style="font-size: 18px; font-weight: 800; color: var(--emerald);">$${budgets.current_day_usd?.toFixed(3)}</div>
          </div>
          <div>
            <div style="font-size: 11px; color: var(--text-dim);">Emergency Kill Switch</div>
            <span class="badge" style="color: ${budgets.kill_switch_active ? 'var(--crimson)' : 'var(--emerald)'};">
              <span class="dot ${budgets.kill_switch_active ? 'red' : ''}"></span>
              ${budgets.kill_switch_active ? 'ACTIVATED' : 'DISARMED'}
            </span>
          </div>
        </div>
      </div>
    `;
  } catch (err) {
    container.innerHTML = `
      <div class="alert-banner warning">
        <span>⚠️</span>
        <div><strong>Failed to load settings:</strong> ${err.message}</div>
      </div>
    `;
    showToast('Settings Error', err.message, 'error');
  }
}
