// AMBASTION // AEOLUS Resilient Server-Sent Events (SSE) Client
// Tracks Last-Event-ID, handles exponential backoff, and updates connection state UI.

import { getSessionToken } from './api.js';

class SSEClient {
  constructor() {
    this.evtSource = null;
    this.lastEventId = 0;
    this.retryDelay = 1000;
    this.maxRetryDelay = 16000;
    this.listeners = new Map();
    this.state = 'disconnected'; // 'connected' | 'reconnecting' | 'disconnected'
  }

  on(eventName, callback) {
    if (!this.listeners.has(eventName)) {
      this.listeners.set(eventName, new Set());
    }
    this.listeners.get(eventName).add(callback);
  }

  emit(eventName, data) {
    const set = this.listeners.get(eventName);
    if (set) {
      set.forEach(cb => {
        try { cb(data); } catch (e) { console.error('SSE listener error:', e); }
      });
    }
  }

  updateConnectionUI(state) {
    this.state = state;
    const dot = document.getElementById('conn-status-dot');
    const label = document.getElementById('conn-status-text');
    if (!dot || !label) return;

    dot.classList.remove('amber', 'red', 'pulsing');
    if (state === 'connected') {
      label.innerText = 'AG-UI STREAM ACTIVE';
    } else if (state === 'reconnecting') {
      dot.classList.add('amber', 'pulsing');
      label.innerText = 'RECONNECTING...';
    } else {
      dot.classList.add('red');
      label.innerText = 'DISCONNECTED';
    }
  }

  connect() {
    if (this.evtSource) {
      this.evtSource.close();
    }

    const token = getSessionToken();
    let url = `/api/events?token=${encodeURIComponent(token)}`;
    if (this.lastEventId > 0) {
      url += `&last_id=${this.lastEventId}`;
    }

    this.evtSource = new EventSource(url);

    this.evtSource.onopen = () => {
      this.retryDelay = 1000;
      this.updateConnectionUI('connected');
      this.emit('connected', { lastEventId: this.lastEventId });
    };

    this.evtSource.onmessage = (e) => {
      if (e.lastEventId) {
        this.lastEventId = parseInt(e.lastEventId, 10);
      }
      try {
        const data = JSON.parse(e.data);
        this.emit('message', data);
      } catch (err) {}
    };

    const registeredEvents = [
      'connected', 'queue_updated', 'run_started', 'run_finished',
      'run_error', 'run_stopped', 'run_paused', 'run_resumed',
      'ticket_started', 'ticket_closed', 'ledger_entry', 'playbook_updated'
    ];

    registeredEvents.forEach(evtName => {
      this.evtSource.addEventListener(evtName, (e) => {
        if (e.lastEventId) {
          this.lastEventId = parseInt(e.lastEventId, 10);
        }
        try {
          const data = JSON.parse(e.data);
          this.emit(evtName, data);
        } catch (err) {
          this.emit(evtName, e.data);
        }
      });
    });

    this.evtSource.onerror = () => {
      this.updateConnectionUI('reconnecting');
      this.evtSource.close();
      this.evtSource = null;

      // Exponential backoff
      setTimeout(() => {
        this.connect();
      }, this.retryDelay);
      this.retryDelay = Math.min(this.retryDelay * 2, this.maxRetryDelay);
    };
  }
}

export const sseClient = new SSEClient();
