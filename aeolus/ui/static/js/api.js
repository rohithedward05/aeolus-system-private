// AMBASTION // AEOLUS UI API Client
// Handles session token injection, payload serialization, and robust error handling.

export function getSessionToken() {
  const meta = document.querySelector('meta[name="aeolus-token"]');
  return meta ? meta.getAttribute('content') || '' : '';
}

export async function apiFetch(path, options = {}) {
  const token = getSessionToken();
  const headers = Object.assign(
    {
      'Accept': 'application/json',
      'X-Aeolus-Token': token,
    },
    options.headers || {}
  );

  if (options.body && typeof options.body === 'object' && !(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(options.body);
  }

  const response = await fetch(path, Object.assign({}, options, { headers }));
  
  let data;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      data = await response.json();
    } catch (e) {
      data = { error: 'Failed to parse JSON response' };
    }
  } else {
    data = { text: await response.text() };
  }

  if (!response.ok) {
    const errorMsg = (data && data.error) ? data.error : `HTTP ${response.status} ${response.statusText}`;
    const err = new Error(errorMsg);
    err.status = response.status;
    err.data = data;
    throw err;
  }

  return data;
}

export async function getStatus() {
  return apiFetch('/api/status');
}

export async function getTicketDetail(ticketId) {
  return apiFetch(`/api/ticket/${ticketId}`);
}

export async function getEvidence(reqId) {
  const q = reqId ? `?req=${encodeURIComponent(reqId)}` : '';
  return apiFetch(`/api/evidence${q}`);
}

export async function getPlaybooks() {
  return apiFetch('/api/playbooks');
}

export async function rollbackPlaybook(role, targetVersion) {
  return apiFetch('/api/playbooks/rollback', {
    method: 'POST',
    body: { role, target_version: targetVersion }
  });
}

export async function getReleaseDetail(releaseId) {
  return apiFetch(`/api/release/${releaseId}`);
}

export async function getSettings() {
  return apiFetch('/api/settings');
}

export async function getLedger(params = {}) {
  const qs = new URLSearchParams(params).toString();
  return apiFetch(`/api/ledger${qs ? '?' + qs : ''}`);
}

export async function getSky() {
  return apiFetch('/api/sky');
}

export async function launchRun(release, parallel) {
  return apiFetch('/api/run', {
    method: 'POST',
    body: { release, parallel }
  });
}

export async function stopRun() {
  return apiFetch('/api/stop', { method: 'POST', body: {} });
}

export async function pauseRun() {
  return apiFetch('/api/pause', { method: 'POST', body: {} });
}

export async function resumeRun() {
  return apiFetch('/api/resume', { method: 'POST', body: {} });
}

export async function resolveAction(id, approve, note = '', resume = false) {
  return apiFetch('/api/action', {
    method: 'POST',
    body: { id, approve, note, resume }
  });
}

export async function verifySystem() {
  return apiFetch('/api/verify', { method: 'POST', body: {} });
}
