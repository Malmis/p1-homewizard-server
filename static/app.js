const timeFmt = new Intl.DateTimeFormat('sv-SE', {
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});
const fullTimeFmt = new Intl.DateTimeFormat('sv-SE', {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});
const localDateFmt = new Intl.DateTimeFormat('sv-SE', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

let currentRangeHours = 1;
let chart = null;
let pie = null;
let hChart = null;
let pChart = null;
let lastHistoryData = null;
let visibleSeries = {};
let ws = null;
let wsReconnectDelayMs = 1000;

function getLocalDateString(dateObj = new Date()) {
  return localDateFmt.format(dateObj);
}

function parseToLocalDate(isoStr) {
  if (!isoStr) return null;
  const normalized = isoStr.endsWith('Z') || /[+-]\d{2}:\d{2}$/.test(isoStr)
    ? isoStr
    : `${isoStr}Z`;
  const d = new Date(normalized);
  return Number.isNaN(d.getTime()) ? null : d;
}

function fmtNum(val, decimals = 1, fallback = '-') {
  if (typeof val !== 'number' || Number.isNaN(val)) return fallback;
  return val.toFixed(decimals);
}

function getChartColors() {
  const isDark = document.body.classList.contains('dark');
  return {
    text: isDark ? '#e4e4e7' : '#333333',
    grid: isDark ? 'rgba(255, 255, 255, 0.1)' : 'rgba(0, 0, 0, 0.08)',
  };
}

function applyChartTheme(targetChart) {
  if (!targetChart) return;
  const colors = getChartColors();
  if (targetChart.options.scales) {
    Object.values(targetChart.options.scales).forEach((scale) => {
      if (!scale) return;
      scale.ticks = { ...(scale.ticks || {}), color: colors.text };
      scale.grid = { ...(scale.grid || {}), color: colors.grid };
      if (scale.title) {
        scale.title.color = colors.text;
      }
    });
  }
  if (targetChart.options.plugins?.legend?.labels) {
    targetChart.options.plugins.legend.labels.color = colors.text;
  }
  targetChart.update('none');
}

function toggleTheme() {
  const isDark = document.body.classList.toggle('dark');
  localStorage.setItem('theme', isDark ? 'dark' : 'light');
  [chart, pie, hChart, pChart].forEach(applyChartTheme);
}

function applySavedTheme() {
  if (localStorage.getItem('theme') === 'dark') {
    document.body.classList.add('dark');
  }
}

function resetMainZoom() {
  if (chart && typeof chart.resetZoom === 'function') {
    chart.resetZoom();
  }
}

function savePNG(id) {
  const canvas = document.getElementById(id);
  if (!canvas) return;
  const link = document.createElement('a');
  link.download = `${id}_${getLocalDateString()}_${new Date().toTimeString().slice(0, 8).replace(/:/g, '-')}.png`;
  link.href = canvas.toDataURL('image/png');
  link.click();
}

function downloadCSV(filename, content) {
  const blob = new Blob([content], { type: 'text/csv;charset=utf-8;' });
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
}

function exportHistoryWattCSV() {
  if (!lastHistoryData || !lastHistoryData.points.length) {
    alert('Ingen data att exportera');
    return;
  }
  const lines = ['\ufeffTid;Effekt_Watt'];
  lastHistoryData.points.forEach((p) => {
    lines.push(`${p.measured_at};${p.active_power_w ?? ''}`);
  });
  downloadCSV(`p1_effekt_${document.getElementById('hDate').value}.csv`, `${lines.join('\n')}\n`);
}

function exportCSV() {
  if (!lastHistoryData || !lastHistoryData.points.length) {
    alert('Ingen data att exportera');
    return;
  }
  const lines = ['\ufeffTid;Effekt_W;Total_kWh;L1_V;L2_V;L3_V;L1_A;L2_A;L3_A'];
  lastHistoryData.points.forEach((p) => {
    lines.push([
      p.measured_at,
      p.active_power_w ?? '',
      p.total_import_kwh ?? '',
      p.voltage_l1_v ?? '',
      p.voltage_l2_v ?? '',
      p.voltage_l3_v ?? '',
      p.active_current_l1_a ?? '',
      p.active_current_l2_a ?? '',
      p.active_current_l3_a ?? '',
    ].join(';'));
  });
  downloadCSV(`p1_full_${document.getElementById('hDate').value}.csv`, `${lines.join('\n')}\n`);
}

async function initChart(hours = 1) {
  currentRangeHours = hours;
  try {
    const res = await fetch(`/api/series?hours=${encodeURIComponent(hours)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    if (chart) {
      chart.data.datasets.forEach((ds, i) => {
        visibleSeries[ds.label] = chart.isDatasetVisible(i);
      });
      chart.destroy();
    }

    const colors = getChartColors();
    const chartData = (data.points || []).map((p) => ({
      x: parseToLocalDate(p.measured_at),
      p,
    })).filter((d) => d.x !== null);

    chart = new Chart(document.getElementById('chart'), {
      type: 'line',
      data: {
        datasets: [
          { label: 'Watt', data: chartData.map((d) => ({ x: d.x, y: d.p.active_power_w })), borderColor: '#2563eb', yAxisID: 'yW', pointRadius: 0, fill: true, backgroundColor: 'rgba(37,99,235,0.1)' },
          { label: 'L1 (A)', data: chartData.map((d) => ({ x: d.x, y: d.p.active_current_l1_a })), borderColor: '#dc2626', yAxisID: 'yA', pointRadius: 0 },
          { label: 'L2 (A)', data: chartData.map((d) => ({ x: d.x, y: d.p.active_current_l2_a })), borderColor: '#16a34a', yAxisID: 'yA', pointRadius: 0 },
          { label: 'L3 (A)', data: chartData.map((d) => ({ x: d.x, y: d.p.active_current_l3_a })), borderColor: '#9333ea', yAxisID: 'yA', pointRadius: 0 },
          { label: 'L1 (V)', data: chartData.map((d) => ({ x: d.x, y: d.p.voltage_l1_v })), borderColor: '#f87171', yAxisID: 'yV', pointRadius: 0, hidden: true },
          { label: 'L2 (V)', data: chartData.map((d) => ({ x: d.x, y: d.p.voltage_l2_v })), borderColor: '#4ade80', yAxisID: 'yV', pointRadius: 0, hidden: true },
          { label: 'L3 (V)', data: chartData.map((d) => ({ x: d.x, y: d.p.voltage_l3_v })), borderColor: '#c084fc', yAxisID: 'yV', pointRadius: 0, hidden: true },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        scales: {
          x: {
            type: 'time',
            ticks: {
              color: colors.text,
              callback: (val) => timeFmt.format(new Date(val)),
              autoSkip: true,
              maxTicksLimit: 12,
            },
            grid: { color: colors.grid },
          },
          yW: {
            position: 'left',
            title: { display: true, text: 'Watt', color: colors.text },
            ticks: { color: colors.text },
            grid: { color: colors.grid },
          },
          yA: {
            position: 'right',
            min: 0,
            title: { display: true, text: 'Ampere', color: colors.text },
            ticks: { color: colors.text },
            grid: { drawOnChartArea: false },
          },
          yV: { position: 'left', min: 200, max: 260, display: false },
        },
        plugins: {
          legend: { labels: { color: colors.text } },
          zoom: {
            pan: { enabled: true },
            zoom: { wheel: { enabled: true }, mode: 'x' },
          },
          tooltip: {
            callbacks: {
              title: (items) => (items.length ? fullTimeFmt.format(new Date(items[0].parsed.x)) : ''),
            },
          },
        },
      },
    });

    chart.data.datasets.forEach((ds, i) => {
      if (visibleSeries[ds.label] !== undefined) {
        chart.setDatasetVisibility(i, visibleSeries[ds.label]);
      }
    });
    chart.update();
  } catch (err) {
    console.error('Fel i initChart:', err);
  }
}

function updateChartsLive(m) {
  const timestamp = parseToLocalDate(m.measured_at);
  if (!timestamp || !chart) return;

  chart.data.datasets[0].data.push({ x: timestamp, y: m.active_power_w });
  chart.data.datasets[1].data.push({ x: timestamp, y: m.active_current_l1_a });
  chart.data.datasets[2].data.push({ x: timestamp, y: m.active_current_l2_a });
  chart.data.datasets[3].data.push({ x: timestamp, y: m.active_current_l3_a });
  chart.data.datasets[4].data.push({ x: timestamp, y: m.voltage_l1_v });
  chart.data.datasets[5].data.push({ x: timestamp, y: m.voltage_l2_v });
  chart.data.datasets[6].data.push({ x: timestamp, y: m.voltage_l3_v });

  const cutoff = new Date(timestamp.getTime() - currentRangeHours * 3600000);
  chart.data.datasets.forEach((ds) => {
    while (ds.data.length > 0 && ds.data[0].x < cutoff) {
      ds.data.shift();
    }
  });
  chart.update('none');

  if (document.getElementById('hDate').value === getLocalDateString() && hChart) {
    hChart.data.datasets[0].data.push({ x: timestamp, y: m.active_power_w });
    hChart.update('none');
  }
}

async function loadHistory() {
  try {
    const d = document.getElementById('hDate').value;
    if (!d) return;
    const res = await fetch(`/api/history?date=${encodeURIComponent(d)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    lastHistoryData = data;

    document.getElementById('hCost').innerText = `${fmtNum(data.total_cost, 2)} kr`;
    document.getElementById('hKwh').innerText = `${fmtNum(data.total_kwh, 2)} kWh`;
    document.getElementById('monKwh').innerText = `${fmtNum(data.monthly_kwh, 1)} kWh`;
    document.getElementById('monCost').innerText = `${fmtNum(data.monthly_cost, 2)} kr`;

    const colors = getChartColors();

    if (hChart) hChart.destroy();
    hChart = new Chart(document.getElementById('hChart'), {
      type: 'line',
      data: {
        datasets: [{
          label: 'Effekt (Watt)',
          data: (data.points || [])
            .map((p) => ({ x: parseToLocalDate(p.measured_at), y: p.active_power_w }))
            .filter((pt) => pt.x !== null),
          borderColor: '#2563eb',
          pointRadius: 0,
          fill: true,
          backgroundColor: 'rgba(37,99,235,0.08)',
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          x: {
            type: 'time',
            ticks: { color: colors.text, callback: (v) => timeFmt.format(new Date(v)) },
            grid: { color: colors.grid },
          },
          y: {
            ticks: { color: colors.text },
            grid: { color: colors.grid },
          },
        },
        plugins: {
          legend: { labels: { color: colors.text } },
          tooltip: {
            callbacks: {
              title: (items) => (items.length ? fullTimeFmt.format(new Date(items[0].parsed.x)) : ''),
            },
          },
        },
      },
    });

    if (pChart) pChart.destroy();
    const keys = Object.keys(data.prices || {}).sort();
    let roll = 0;
    const rollData = keys.map((k) => {
      roll += (data.quarterly_kwh[k] || 0) * data.prices[k];
      return roll;
    });
    pChart = new Chart(document.getElementById('pChart'), {
      data: {
        labels: keys,
        datasets: [
          { type: 'bar', label: 'Spotpris (kr/kWh)', data: keys.map((k) => data.prices[k]), backgroundColor: 'rgba(245, 158, 11, 0.45)', yAxisID: 'yP' },
          { type: 'line', label: 'Ack. Kostnad (kr)', data: rollData, borderColor: '#10b981', yAxisID: 'yC', pointRadius: 1 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          x: { ticks: { color: colors.text }, grid: { color: colors.grid } },
          yP: { position: 'left', ticks: { color: colors.text }, grid: { color: colors.grid } },
          yC: { position: 'right', ticks: { color: colors.text }, grid: { drawOnChartArea: false } },
        },
        plugins: {
          legend: { labels: { color: colors.text } },
        },
      },
    });
  } catch (err) {
    console.error('Fel i loadHistory:', err);
  }
}

function setWsStatus(state, text) {
  const el = document.getElementById('ws-status');
  if (!el) return;
  el.className = `status-pill status-${state}`;
  el.innerText = text;
}

function updatePhaseImbalance(currents) {
  const valid = currents.filter((c) => typeof c === 'number' && !Number.isNaN(c));
  const el = document.getElementById('phase-imbalance');
  if (!el || valid.length === 0) return;

  const imb = Math.max(...valid) - Math.min(...valid);
  el.innerText = `${imb.toFixed(1)} A`;
  el.classList.remove('imbalance-ok', 'imbalance-warn', 'imbalance-danger');

  if (imb > 10) {
    el.classList.add('imbalance-danger');
  } else if (imb >= 5) {
    el.classList.add('imbalance-warn');
  } else {
    el.classList.add('imbalance-ok');
  }
}

function handleLiveMessage(m) {
  document.getElementById('val-w').innerText =
    typeof m.active_power_w === 'number' ? `${Math.round(m.active_power_w)} W` : '- W';
  document.getElementById('val-a').innerText =
    `${fmtNum(m.active_current_l1_a, 1)} / ${fmtNum(m.active_current_l2_a, 1)} / ${fmtNum(m.active_current_l3_a, 1)} A`;
  document.getElementById('val-v-multi').innerText =
    `${fmtNum(m.voltage_l1_v, 0)} / ${fmtNum(m.voltage_l2_v, 0)} / ${fmtNum(m.voltage_l3_v, 0)} V`;
  document.getElementById('val-price').innerText =
    typeof m.price_sek_kwh === 'number' ? `${m.price_sek_kwh.toFixed(2)} kr` : '- kr';

  const currents = [
    m.active_current_l1_a ?? 0,
    m.active_current_l2_a ?? 0,
    m.active_current_l3_a ?? 0,
  ];
  document.getElementById('phase-l1').innerText = `${fmtNum(m.active_current_l1_a, 1)} A`;
  document.getElementById('phase-l2').innerText = `${fmtNum(m.active_current_l2_a, 1)} A`;
  document.getElementById('phase-l3').innerText = `${fmtNum(m.active_current_l3_a, 1)} A`;
  document.getElementById('total-a').innerText = `Totalt: ${fmtNum(m.total_current_a, 1)} A`;

  updatePhaseImbalance(currents);

  if (pie) {
    pie.data.datasets[0].data = currents;
    pie.update('none');
  }

  updateChartsLive(m);
}

function connectWebSocket() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  setWsStatus('connecting', 'Ansluter...');
  ws = new WebSocket(`${proto}://${location.host}/ws`);

  ws.onopen = () => {
    wsReconnectDelayMs = 1000;
    setWsStatus('connected', 'Live');
  };

  ws.onmessage = (event) => {
    try {
      const m = JSON.parse(event.data);
      handleLiveMessage(m);
    } catch (err) {
      console.error('Ogiltigt WebSocket-meddelande:', err);
    }
  };

  ws.onclose = () => {
    setWsStatus('disconnected', 'Återansluter...');
    window.setTimeout(connectWebSocket, wsReconnectDelayMs);
    wsReconnectDelayMs = Math.min(wsReconnectDelayMs * 2, 15000);
  };

  ws.onerror = () => {
    ws.close();
  };
}

function changeRange(hours, btn) {
  document.querySelectorAll('.range-btn').forEach((x) => x.classList.remove('active'));
  if (btn) btn.classList.add('active');
  initChart(hours);
}

window.addEventListener('load', () => {
  applySavedTheme();
  document.getElementById('hDate').value = getLocalDateString();

  const colors = getChartColors();
  pie = new Chart(document.getElementById('pie'), {
    type: 'doughnut',
    data: {
      labels: ['L1', 'L2', 'L3'],
      datasets: [{
        data: [0, 0, 0],
        backgroundColor: ['#dc2626', '#16a34a', '#9333ea'],
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { labels: { color: colors.text } },
      },
    },
  });

  initChart(currentRangeHours);
  loadHistory();
  connectWebSocket();
});
