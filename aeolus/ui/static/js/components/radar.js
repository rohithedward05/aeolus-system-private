// AMBASTION // AEOLUS Radar & Signal Lab Component
// Prominently badged as ILLUSTRATIVE until PhantomSky engine in R2 is merged.

import { getSky } from '../api.js';

let radarSatellites = [];

export async function updateSkyRadar() {
  try {
    const data = await getSky();
    radarSatellites = data.satellites || [];
    const summaryEl = document.getElementById('radar-summary');
    if (summaryEl) {
      const gpsCount = radarSatellites.filter(s => s.system === 'GPS').length;
      const navicCount = radarSatellites.filter(s => s.system === 'NavIC').length;
      summaryEl.innerText = `Simulated: ${radarSatellites.length} Sats (${gpsCount} GPS, ${navicCount} NavIC)`;
    }
    drawRadar();
    renderSatTable();
  } catch (err) {}
}

export function drawRadar() {
  const canvas = document.getElementById('radarCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const w = canvas.width, h = canvas.height;
  const cx = w / 2, cy = h / 2, r = w * 0.42;

  ctx.clearRect(0, 0, w, h);

  // Radar circles
  ctx.strokeStyle = '#22324f';
  ctx.lineWidth = 1;
  for (let i = 1; i <= 3; i++) {
    ctx.beginPath();
    ctx.arc(cx, cy, (r / 3) * i, 0, Math.PI * 2);
    ctx.stroke();
  }

  // Crosshairs
  ctx.beginPath();
  ctx.moveTo(cx - r, cy); ctx.lineTo(cx + r, cy);
  ctx.moveTo(cx, cy - r); ctx.lineTo(cx, cy + r);
  ctx.stroke();

  // Cardinal labels
  ctx.fillStyle = '#64748b';
  ctx.font = '10px monospace';
  ctx.textAlign = 'center';
  ctx.fillText('N (0°)', cx, cy - r - 8);
  ctx.fillText('S (180°)', cx, cy + r + 16);
  ctx.fillText('E (90°)', cx + r + 18, cy + 4);
  ctx.fillText('W (270°)', cx - r - 18, cy + 4);

  // Plot Sats
  radarSatellites.forEach(sat => {
    const radAz = (sat.azimuth - 90) * (Math.PI / 180);
    const dist = r * (1 - sat.elevation / 90);
    const sx = cx + dist * Math.cos(radAz);
    const sy = cy + dist * Math.sin(radAz);

    ctx.fillStyle = sat.system === 'GPS' ? '#06b6d4' : '#f59e0b';
    ctx.beginPath();
    ctx.arc(sx, sy, sat.system === 'NavIC' ? 6 : 4, 0, Math.PI * 2);
    ctx.fill();

    ctx.fillStyle = '#f8fafc';
    ctx.font = '9px monospace';
    ctx.fillText(sat.id.split('-').pop(), sx + 8, sy + 3);
  });
}

function renderSatTable() {
  const tbody = document.getElementById('sat-table-body');
  if (!tbody) return;
  tbody.innerHTML = radarSatellites.map(sat => `
    <tr>
      <td style="color: ${sat.system === 'GPS' ? 'var(--cyan)' : 'var(--gold)'}; font-weight: bold;">${sat.id}</td>
      <td>${sat.system} (${sat.type})</td>
      <td>${sat.azimuth}°</td>
      <td>${sat.elevation}°</td>
      <td>${sat.doppler_hz > 0 ? '+' : ''}${sat.doppler_hz}</td>
      <td>${sat.power_dbw} dBW</td>
      <td>${sat.cn0}</td>
    </tr>
  `).join('');
}

export function drawSignalLab() {
  // 1. PSD
  const psd = document.getElementById('psdCanvas');
  if (psd) {
    const ctx = psd.getContext('2d');
    const w = psd.width, h = psd.height;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = '#22324f';
    for (let y = 40; y < h; y += 40) {
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
    }
    // GPS L1 Sinc squared main lobe
    ctx.strokeStyle = '#06b6d4';
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (let x = 0; x < w; x++) {
      const f = (x - w / 2) / 25;
      const sinc = f === 0 ? 1 : Math.sin(Math.PI * f) / (Math.PI * f);
      const p = sinc * sinc;
      const y = h - 30 - p * 220;
      if (x === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.fillStyle = '#06b6d4';
    ctx.font = '10px monospace';
    ctx.fillText('GPS L1 C/A (1575.42 MHz) Main Lobe (2.046 MHz null-to-null)', 20, 25);
  }

  // 2. Correlator Peak SQM
  const cor = document.getElementById('correlatorCanvas');
  if (cor) {
    const ctx = cor.getContext('2d');
    const w = cor.width, h = cor.height;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = '#22324f';
    ctx.beginPath(); ctx.moveTo(0, h - 30); ctx.lineTo(w, h - 30); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(w / 2, 20); ctx.lineTo(w / 2, h); ctx.stroke();

    ctx.strokeStyle = '#10b981';
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(w / 2 - 120, h - 30);
    ctx.lineTo(w / 2, 40);
    ctx.lineTo(w / 2 + 120, h - 30);
    ctx.stroke();

    const pts = [
      { name: 'Early (-0.5 chip)', x: w / 2 - 60, y: h - 30 - 105, c: '#06b6d4' },
      { name: 'Prompt (0.0 chip)', x: w / 2, y: 40, c: '#f59e0b' },
      { name: 'Late (+0.5 chip)', x: w / 2 + 60, y: h - 30 - 105, c: '#06b6d4' }
    ];
    pts.forEach(p => {
      ctx.fillStyle = p.c;
      ctx.beginPath(); ctx.arc(p.x, p.y, 5, 0, Math.PI * 2); ctx.fill();
      ctx.fillText(p.name, p.x - 25, p.y - 12);
    });
  }
}
