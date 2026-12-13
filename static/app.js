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

const MONTH_NAMES_SV = [
  'Jan', 'Feb', 'Mar', 'Apr', 'Maj', 'Jun',
  'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dec',
];

const SERVER_DEFAULTS = window.P1_DEFAULTS || {
  mainFuseA: 20,
  energyTaxSek: 0.439,
  gridFeeSek: 0.30,
  supplierMarkupSek: 0.05,
  vatPct: 25,
  fixedMonthlyFeeSek: 0,
};

let settings = loadSettings();
let currentRangeHours = 1;
let chart = null;
let pie = null;
let hChart = null;
let pChart = null;
let tChart = null;
let yChart = null;
let lastHistoryData = null;
let lastTomorrowData = null;
let lastYearlyData = null;
let lastLiveMessage = null;
let overviewYear = new Date().getFullYear();
let visibleSeries = {};
let ws = null;
let wsReconnectDelayMs = 1000;

function loadSettings() {
  const serverMonthly = SERVER_DEFAULTS.fixedMonthlyFeeSek || 0;
  const defaults = {
    includeTax: false,
    energyTaxSek: SERVER_DEFAULTS.energyTaxSek,
    gridFeeSek: SERVER_DEFAULTS.gridFeeSek,
    supplierMarkupSek: SERVER_DEFAULTS.supplierMarkupSek,
    vatPct: SERVER_DEFAULTS.vatPct,
    fixedFeeAmount: serverMonthly,
    fixedFeePeriod: serverMonthly > 0 ? 'month' : 'year',
    fixedFeeVat: serverMonthly > 0 ? 'incl_vat' : 'ex_vat',
    mainFuseA: SERVER_DEFAULTS.mainFuseA,
  };
  try {
    const raw = localStorage.getItem('p1_settings');
    if (!raw) return defaults;
    const parsed = JSON.parse(raw);
    // Backward compatibility with previous fixedMonthlyFeeSek key
    if (parsed.fixedFeeAmount === undefined && parsed.fixedMonthlyFeeSek > 0) {
      parsed.fixedFeeAmount = parsed.fixedMonthlyFeeSek;
      parsed.fixedFeePeriod = 'month';
      parsed.fixedFeeVat = 'incl_vat';
    }
    return { ...defaults, ...parsed };
  } catch {
    return defaults;
  }
}

function persistSettings() {
  localStorage.setItem('p1_settings', JSON.stringify(settings));
}

function computeFixedMonthlyInclVat() {
  const amount = Number(settings.fixedFeeAmount) || 0;
  if (amount <= 0) return 0;
  const monthly = settings.fixedFeePeriod === 'year' ? amount / 12 : amount;
  return settings.fixedFeeVat === 'ex_vat' ? monthly * vatMultiplier() : monthly;
}

function syncSettingsUI() {
  document.getElementById('includeTaxToggle').checked = !!settings.includeTax;
  document.getElementById('cfgEnergyTax').value = settings.energyTaxSek;
  document.getElementById('cfgGridFee').value = settings.gridFeeSek;
  document.getElementById('cfgSupplierMarkup').value = settings.supplierMarkupSek;
  document.getElementById('cfgVatPct').value = settings.vatPct;
  document.getElementById('cfgFixedFeeAmount').value = settings.fixedFeeAmount;
  document.getElementById('cfgFixedFeePeriod').value = settings.fixedFeePeriod;
  document.getElementById('cfgFixedFeeVat').value = settings.fixedFeeVat;
  document.getElementById('cfgMainFuse').value = settings.mainFuseA;
  document.getElementById('fuse-label').innerText = settings.mainFuseA;

  const previewEl = document.getElementById('cfgFixedFeePreview');
  const monthlyIncl = computeFixedMonthlyInclVat();
  previewEl.innerText = monthlyIncl > 0
    ? `= ${monthlyIncl.toFixed(2)} kr/mån inkl. moms`
    : 'Ingen fast avgift inlagd';
}

function toggleSettings() {
  document.getElementById('settings-panel').classList.toggle('hidden');
}

function resetSettings() {
  const serverMonthly = SERVER_DEFAULTS.fixedMonthlyFeeSek || 0;
  settings = {
    includeTax: settings.includeTax,
    energyTaxSek: SERVER_DEFAULTS.energyTaxSek,
    gridFeeSek: SERVER_DEFAULTS.gridFeeSek,
    supplierMarkupSek: SERVER_DEFAULTS.supplierMarkupSek,
    vatPct: SERVER_DEFAULTS.vatPct,
    fixedFeeAmount: serverMonthly,
    fixedFeePeriod: serverMonthly > 0 ? 'month' : 'year',
    fixedFeeVat: serverMonthly > 0 ? 'incl_vat' : 'ex_vat',
    mainFuseA: SERVER_DEFAULTS.mainFuseA,
  };
  persistSettings();
  syncSettingsUI();
  rerenderAllPriceViews();
}

function saveSettingsFromInputs() {
  const parsePos = (id, fallback) => {
    const v = parseFloat(document.getElementById(id).value);
    return Number.isFinite(v) && v >= 0 ? v : fallback;
  };
  settings.energyTaxSek = parsePos('cfgEnergyTax', SERVER_DEFAULTS.energyTaxSek);
  settings.gridFeeSek = parsePos('cfgGridFee', SERVER_DEFAULTS.gridFeeSek);
  settings.supplierMarkupSek = parsePos('cfgSupplierMarkup', SERVER_DEFAULTS.supplierMarkupSek);
  settings.vatPct = parsePos('cfgVatPct', SERVER_DEFAULTS.vatPct);
  settings.fixedFeeAmount = parsePos('cfgFixedFeeAmount', 0);
  settings.fixedFeePeriod = document.getElementById('cfgFixedFeePeriod').value;
  settings.fixedFeeVat = document.getElementById('cfgFixedFeeVat').value;
  settings.mainFuseA = Math.max(6, Math.round(parsePos('cfgMainFuse', SERVER_DEFAULTS.mainFuseA)));
  persistSettings();
  syncSettingsUI();
  rerenderAllPriceViews();
}

function onTaxToggleChange() {
  settings.includeTax = document.getElementById('includeTaxToggle').checked;
  persistSettings();
  rerenderAllPriceViews();
}

function fixedMonthlyFee() {
  if (!settings.includeTax) return 0;
  return computeFixedMonthlyInclVat();
}

function fixedDailyFee(dateStr) {
  const monthly = fixedMonthlyFee();
  if (monthly <= 0) return 0;
  const parts = (dateStr || '').split('-');
  if (parts.length >= 2) {
    const year = parseInt(parts[0], 10);
    const month = parseInt(parts[1], 10);
    if (Number.isFinite(year) && Number.isFinite(month)) {
      const daysInMonth = new Date(year, month, 0).getDate();
      return monthly / daysInMonth;
    }
  }
  return monthly / 30;
}

// --- Exact tax & fee math ---
function extraFeesExVat() {
  return settings.energyTaxSek + settings.gridFeeSek + settings.supplierMarkupSek;
}

function vatMultiplier() {
  return 1 + (settings.vatPct / 100);
}

function effectiveUnitPrice(spotSekKwh) {
  if (typeof spotSekKwh !== 'number' || Number.isNaN(spotSekKwh)) return null;
  if (!settings.includeTax) return spotSekKwh;
  return (spotSekKwh + extraFeesExVat()) * vatMultiplier();
}

function effectiveTotalCost(spotCostSek, totalKwh) {
  if (typeof spotCostSek !== 'number' || Number.isNaN(spotCostSek)) return 0;
  if (!settings.includeTax) return spotCostSek;
  return (spotCostSek + (totalKwh || 0) * extraFeesExVat()) * vatMultiplier();
}

function rerenderAllPriceViews() {
  const suffix = settings.includeTax ? 'inkl. skatt' : 'spot';
  document.getElementById('label-price').innerText = `Pris nu (${suffix})`;
  document.getElementById('hCostLabel').innerText = `Dygn (${suffix})`;
  document.getElementById('monCostLabel').innerText = `Månad (${suffix})`;
  document.getElementById('yearCostLabel').innerText = `År (${suffix})`;

  if (lastLiveMessage) handleLiveMessage(lastLiveMessage, false);
  if (lastHistoryData) renderHistoryData(lastHistoryData);
  if (lastTomorrowData) renderTomorrowData(lastTomorrowData);
  if (lastYearlyData) renderYearlyData(lastYearlyData);
}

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
  [chart, pie, hChart, pChart, tChart, yChart].forEach(applyChartTheme);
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
  const lines = ['\ufeffTid;Effekt_W;Total_Import_kWh;Total_Export_kWh;L1_V;L2_V;L3_V;L1_A;L2_A;L3_A'];
  lastHistoryData.points.forEach((p) => {
    lines.push([
      p.measured_at,
      p.active_power_w ?? '',
      p.total_import_kwh ?? '',
      p.total_export_kwh ?? '',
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

// --- Main Live Chart ---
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

// --- History, Prev-Year Comparison & Cheapest Windows ---
function renderCheapestPills(containerId, windows) {
  const container = document.getElementById(containerId);
  if (!container) return;
  container.innerHTML = '';
  (windows || []).forEach((w) => {
    const eff = effectiveUnitPrice(w.avg_sek_kwh);
    const pill = document.createElement('span');
    pill.className = 'window-pill';
    pill.innerText = `${w.hours}h: ${w.start}–${w.end} (${fmtNum(eff, 2)} kr/kWh)`;
    container.appendChild(pill);
  });
}

const COMPARE_COLORS = ['#f97316', '#06b6d4', '#a855f7', '#ec4899'];

function getComparisonsList(data) {
  if (Array.isArray(data.comparisons)) return data.comparisons;
  const single = data.comparison || data.prev_year;
  return single ? [single] : [];
}

function renderHistoryCharts() {
  if (!lastHistoryData) return;
  const data = lastHistoryData;
  const colors = getChartColors();
  const comps = getComparisonsList(data);

  if (hChart) hChart.destroy();
  const hDatasets = [
    {
      label: `Effekt ${data.date} (W)`,
      data: (data.points || [])
        .map((p) => ({ x: parseToLocalDate(p.measured_at), y: p.active_power_w }))
        .filter((pt) => pt.x !== null),
      borderColor: '#2563eb',
      pointRadius: 0,
      fill: true,
      backgroundColor: 'rgba(37,99,235,0.08)',
    },
  ];

  comps.forEach((comp, idx) => {
    if (!comp.points || !comp.points.length) return;
    const prefix = comp.label && comp.label !== comp.date ? `${comp.label} (${comp.date})` : comp.date;
    hDatasets.push({
      label: `${prefix} (W)`,
      data: comp.points
        .map((p) => ({ x: parseToLocalDate(p.measured_at), y: p.active_power_w }))
        .filter((pt) => pt.x !== null),
      borderColor: COMPARE_COLORS[idx % COMPARE_COLORS.length],
      borderDash: idx === 0 ? [5, 5] : [2, 4],
      borderWidth: 2,
      pointRadius: 0,
      fill: false,
    });
  });

  hChart = new Chart(document.getElementById('hChart'), {
    type: 'line',
    data: { datasets: hDatasets },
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
  const unitPrices = keys.map((k) => effectiveUnitPrice(data.prices[k]));
  const rollData = keys.map((k, idx) => {
    roll += (data.quarterly_kwh[k] || 0) * (unitPrices[idx] || 0);
    return roll;
  });

  pChart = new Chart(document.getElementById('pChart'), {
    data: {
      labels: keys,
      datasets: [
        {
          type: 'bar',
          label: settings.includeTax ? 'Totalpris (kr/kWh)' : 'Spotpris (kr/kWh)',
          data: unitPrices,
          backgroundColor: 'rgba(245, 158, 11, 0.45)',
          yAxisID: 'yP',
        },
        {
          type: 'line',
          label: 'Ack. Kostnad (kr)',
          data: rollData,
          borderColor: '#10b981',
          yAxisID: 'yC',
          pointRadius: 1,
        },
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
}

function renderHistoryData(data) {
  const dailyFixed = fixedDailyFee(data.date);
  const monthlyFixed = fixedMonthlyFee();
  const dayCost = effectiveTotalCost(data.total_cost, data.total_kwh) + (data.total_kwh > 0 ? dailyFixed : 0);
  const monCost = effectiveTotalCost(data.monthly_cost, data.monthly_kwh) + (data.monthly_kwh > 0 ? monthlyFixed : 0);

  document.getElementById('hKwh').innerText = `${fmtNum(data.total_kwh, 2)} kWh`;
  document.getElementById('hCost').innerText = `${fmtNum(dayCost, 2)} kr`;
  document.getElementById('monKwh').innerText = `${fmtNum(data.monthly_kwh, 1)} kWh`;
  document.getElementById('monCost').innerText = `${fmtNum(monCost, 2)} kr`;

  const kwhSubLines = [];
  const costSubLines = [];
  const comps = getComparisonsList(data);
  const statusEl = document.getElementById('compareStatus');
  const mode = document.getElementById('compareMode').value;

  comps.forEach((comp) => {
    const compFixed = comp.total_kwh > 0 ? fixedDailyFee(comp.date) : 0;
    const compCost = effectiveTotalCost(comp.total_cost, comp.total_kwh) + compFixed;
    const diffPct = comp.total_kwh > 0 ? Math.round(((data.total_kwh - comp.total_kwh) / comp.total_kwh) * 100) : null;
    const pctTxt = diffPct !== null ? ` (${diffPct > 0 ? '+' : ''}${diffPct}%)` : '';
    const tag = comp.label || comp.date;
    kwhSubLines.push(`${tag}: ${fmtNum(comp.total_kwh, 2)} kWh${pctTxt}`);
    costSubLines.push(`${tag}: ${fmtNum(compCost, 2)} kr`);
  });

  if (dailyFixed > 0 && data.total_kwh > 0) {
    costSubLines.push(`varav fast: ${fmtNum(dailyFixed, 2)} kr/dag`);
  }

  const reqDates = data.comparison_requested_dates || [];
  if (comps.length === 0 && mode !== 'none' && mode !== 'auto' && reqDates.length > 0) {
    statusEl.innerText = `Ingen data för ${reqDates.join(', ')}`;
    statusEl.classList.remove('hidden');
  } else {
    statusEl.classList.add('hidden');
  }

  if (data.total_export_kwh > 0) {
    kwhSubLines.push(`Export: ${fmtNum(data.total_export_kwh, 2)} kWh`);
  }

  document.getElementById('hKwhSub').innerText = kwhSubLines.join('\n');
  document.getElementById('hCostSub').innerText = costSubLines.join('\n');
  document.getElementById('monKwhSub').innerText =
    data.monthly_export_kwh > 0 ? `Export: ${fmtNum(data.monthly_export_kwh, 1)} kWh` : '';
  document.getElementById('monCostSub').innerText =
    monthlyFixed > 0 && data.monthly_kwh > 0 ? `Inkl. fast: ${fmtNum(monthlyFixed, 0)} kr/mån` : '';

  const cheapestWrap = document.getElementById('day-cheapest-wrap');
  if (data.cheapest_windows && data.cheapest_windows.length > 0) {
    cheapestWrap.classList.remove('hidden');
    renderCheapestPills('day-cheapest-pills', data.cheapest_windows);
  } else {
    cheapestWrap.classList.add('hidden');
  }

  renderHistoryCharts();
}

function getCompareQueryValue() {
  const mode = document.getElementById('compareMode').value;
  if (mode === 'custom') {
    const customDate = document.getElementById('compareDate').value;
    return customDate || 'none';
  }
  return mode;
}

function onCompareModeChange() {
  const mode = document.getElementById('compareMode').value;
  localStorage.setItem('p1_compare_mode_v2', mode);
  const customInput = document.getElementById('compareDate');
  if (mode === 'custom') {
    customInput.classList.remove('hidden');
    if (!customInput.value) {
      const d = parseToLocalDate(`${document.getElementById('hDate').value}T12:00:00Z`) || new Date();
      d.setDate(d.getDate() - 7);
      customInput.value = getLocalDateString(d);
    }
  } else {
    customInput.classList.add('hidden');
  }
  loadHistory();
}

async function loadHistory() {
  try {
    const d = document.getElementById('hDate').value;
    if (!d) return;
    const compareVal = getCompareQueryValue();
    const res = await fetch(`/api/history?date=${encodeURIComponent(d)}&compare=${encodeURIComponent(compareVal)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    lastHistoryData = data;
    renderHistoryData(data);
  } catch (err) {
    console.error('Fel i loadHistory:', err);
  }
}

function onHistoryDateChange() {
  loadHistory();
  const d = document.getElementById('hDate').value;
  if (d && d.length >= 7) {
    loadPeaks(d.slice(0, 7));
  }
}

// --- Tomorrow's Prices ---
function renderTomorrowData(data) {
  document.getElementById('tomorrow-date').innerText = data.date ? `(${data.date})` : '';
  const emptyEl = document.getElementById('tomorrow-empty');
  const contentEl = document.getElementById('tomorrow-content');

  if (!data.available) {
    emptyEl.innerText = 'Morgondagens elpriser är inte publicerade ännu (släpps normalt ca kl. 13:00).';
    emptyEl.classList.remove('hidden');
    contentEl.classList.add('hidden');
    return;
  }

  emptyEl.classList.add('hidden');
  contentEl.classList.remove('hidden');

  const colors = getChartColors();
  const keys = Object.keys(data.prices).sort();
  const vals = keys.map((k) => effectiveUnitPrice(data.prices[k]));

  if (tChart) tChart.destroy();
  tChart = new Chart(document.getElementById('tChart'), {
    type: 'bar',
    data: {
      labels: keys,
      datasets: [{
        label: settings.includeTax ? 'Totalpris imorgon (kr/kWh)' : 'Spotpris imorgon (kr/kWh)',
        data: vals,
        backgroundColor: 'rgba(16, 185, 129, 0.5)',
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      scales: {
        x: { ticks: { color: colors.text, maxTicksLimit: 12 }, grid: { color: colors.grid } },
        y: { ticks: { color: colors.text }, grid: { color: colors.grid } },
      },
      plugins: { legend: { labels: { color: colors.text } } },
    },
  });

  renderCheapestPills('tomorrow-cheapest-pills', data.cheapest_windows);
}

async function loadTomorrowPrices() {
  try {
    const res = await fetch('/api/prices/tomorrow');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    lastTomorrowData = await res.json();
    renderTomorrowData(lastTomorrowData);
  } catch (err) {
    console.error('Fel i loadTomorrowPrices:', err);
  }
}

// --- Peak Hours (Effekttariff) ---
async function loadPeaks(monthStr) {
  try {
    const query = monthStr ? `?month=${encodeURIComponent(monthStr)}` : '';
    const res = await fetch(`/api/peaks${query}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    document.getElementById('peaks-month').innerText = data.month;
    document.getElementById('peaks-avg').innerText = `${fmtNum(data.average_top3_kw, 2)} kW`;
    document.getElementById('peaks-current').innerText =
      typeof data.current_hour_kw === 'number' ? `${fmtNum(data.current_hour_kw, 2)} kW` : '-';

    const warnEl = document.getElementById('peaks-warn');
    const thirdKw = data.top_hours && data.top_hours.length >= 3 ? data.top_hours[2].kw : null;
    if (thirdKw !== null && typeof data.current_hour_kw === 'number' && data.current_hour_kw >= thirdKw * 0.85) {
      warnEl.innerText = data.current_hour_kw >= thirdKw ? '⚠️ Ny topp-3!' : '⚠️ Närmar sig topp-3';
    } else {
      warnEl.innerText = '';
    }

    const listEl = document.getElementById('peaks-list');
    listEl.innerHTML = '';
    if (!data.top_hours || data.top_hours.length === 0) {
      listEl.innerHTML = '<p class="muted-text">Ingen mätdata för vald månad ännu.</p>';
      return;
    }

    data.top_hours.forEach((item, idx) => {
      const row = document.createElement('div');
      row.className = 'peak-item';
      row.innerHTML = `<span><span class="peak-rank">#${idx + 1}</span>${item.label}</span><span class="peak-kw">${fmtNum(item.kw, 2)} kW</span>`;
      listEl.appendChild(row);
    });
  } catch (err) {
    console.error('Fel i loadPeaks:', err);
  }
}

// --- Yearly / Monthly Overview ---
function renderYearlyData(data) {
  document.getElementById('overview-year').innerText = data.year;
  const monthlyFixed = fixedMonthlyFee();
  const months = data.months || [];
  const kwhVals = months.map((m) => m.total_kwh);
  const costVals = months.map((m) => {
    const variable = effectiveTotalCost(m.total_cost, m.total_kwh);
    const fixed = m.total_kwh > 0 ? monthlyFixed : 0;
    return Number((variable + fixed).toFixed(2));
  });
  const yearCost = costVals.reduce((acc, v) => acc + v, 0);

  document.getElementById('yearKwh').innerText = `${fmtNum(data.year_total_kwh, 1)} kWh`;
  document.getElementById('yearCost').innerText = `${fmtNum(yearCost, 2)} kr`;

  const expCard = document.getElementById('yearExportCard');
  if (data.year_total_export_kwh > 0) {
    expCard.classList.remove('hidden');
    document.getElementById('yearExport').innerText = `${fmtNum(data.year_total_export_kwh, 1)} kWh`;
  } else {
    expCard.classList.add('hidden');
  }

  const colors = getChartColors();

  if (yChart) yChart.destroy();
  yChart = new Chart(document.getElementById('yChart'), {
    data: {
      labels: MONTH_NAMES_SV,
      datasets: [
        {
          type: 'bar',
          label: 'Förbrukning (kWh)',
          data: kwhVals,
          backgroundColor: 'rgba(59, 130, 246, 0.5)',
          yAxisID: 'yKwh',
        },
        {
          type: 'line',
          label: settings.includeTax ? 'Kostnad inkl. skatt (kr)' : 'Spotkostnad (kr)',
          data: costVals,
          borderColor: '#d946ef',
          yAxisID: 'yKr',
          tension: 0.2,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      scales: {
        x: { ticks: { color: colors.text }, grid: { color: colors.grid } },
        yKwh: { position: 'left', ticks: { color: colors.text }, grid: { color: colors.grid } },
        yKr: { position: 'right', ticks: { color: colors.text }, grid: { drawOnChartArea: false } },
      },
      plugins: { legend: { labels: { color: colors.text } } },
    },
  });
}

async function loadMonthlyOverview(year) {
  try {
    const res = await fetch(`/api/monthly?year=${encodeURIComponent(year)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    lastYearlyData = await res.json();
    renderYearlyData(lastYearlyData);
  } catch (err) {
    console.error('Fel i loadMonthlyOverview:', err);
  }
}

function changeOverviewYear(delta) {
  overviewYear += delta;
  loadMonthlyOverview(overviewYear);
}

// --- Live WebSocket Updates & Fuse Bars ---
function setWsStatus(state, text) {
  const el = document.getElementById('ws-status');
  if (!el) return;
  el.className = `status-pill status-${state}`;
  el.innerText = text;
}

function updatePhaseBar(barId, labelId, currentA) {
  const val = typeof currentA === 'number' && !Number.isNaN(currentA) ? Math.abs(currentA) : 0;
  const fuse = Math.max(1, settings.mainFuseA || 20);
  const pct = Math.min(100, Math.round((val / fuse) * 100));

  document.getElementById(labelId).innerText = `${fmtNum(currentA, 1)} A (${pct}%)`;
  const bar = document.getElementById(barId);
  bar.style.width = `${pct}%`;
  bar.classList.remove('warn', 'danger');
  if (pct >= 90) {
    bar.classList.add('danger');
  } else if (pct >= 75) {
    bar.classList.add('warn');
  }
}

function updatePhaseImbalance(currents) {
  const valid = currents.filter((c) => typeof c === 'number' && !Number.isNaN(c)).map(Math.abs);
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

function handleLiveMessage(m, pushToCharts = true) {
  lastLiveMessage = m;

  const powerEl = document.getElementById('val-w');
  const powerLabel = document.getElementById('label-w');
  if (typeof m.active_power_w === 'number') {
    const rounded = Math.round(m.active_power_w);
    powerEl.innerText = `${rounded} W`;
    if (rounded < 0) {
      powerEl.classList.add('exporting');
      powerLabel.innerText = 'Effekt (Export ☀️)';
    } else {
      powerEl.classList.remove('exporting');
      powerLabel.innerText = 'Effekt';
    }
  } else {
    powerEl.innerText = '- W';
  }

  document.getElementById('val-a').innerText =
    `${fmtNum(m.active_current_l1_a, 1)} / ${fmtNum(m.active_current_l2_a, 1)} / ${fmtNum(m.active_current_l3_a, 1)} A`;
  document.getElementById('val-v-multi').innerText =
    `${fmtNum(m.voltage_l1_v, 0)} / ${fmtNum(m.voltage_l2_v, 0)} / ${fmtNum(m.voltage_l3_v, 0)} V`;

  const effPrice = effectiveUnitPrice(m.price_sek_kwh);
  document.getElementById('val-price').innerText =
    typeof effPrice === 'number' ? `${effPrice.toFixed(2)} kr` : '- kr';

  const currents = [
    m.active_current_l1_a ?? 0,
    m.active_current_l2_a ?? 0,
    m.active_current_l3_a ?? 0,
  ];
  updatePhaseBar('bar-l1', 'phase-l1', m.active_current_l1_a);
  updatePhaseBar('bar-l2', 'phase-l2', m.active_current_l2_a);
  updatePhaseBar('bar-l3', 'phase-l3', m.active_current_l3_a);
  document.getElementById('total-a').innerText = `Totalt: ${fmtNum(m.total_current_a, 1)} A`;

  updatePhaseImbalance(currents);

  if (pie) {
    pie.data.datasets[0].data = currents.map(Math.abs);
    pie.update('none');
  }

  if (pushToCharts) {
    updateChartsLive(m);
  }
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
      handleLiveMessage(m, true);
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
  syncSettingsUI();

  const todayStr = getLocalDateString();
  document.getElementById('hDate').value = todayStr;
  overviewYear = parseInt(todayStr.slice(0, 4), 10);

  const savedCompare = localStorage.getItem('p1_compare_mode_v2');
  if (savedCompare && savedCompare !== 'custom') {
    const sel = document.getElementById('compareMode');
    if ([...sel.options].some((o) => o.value === savedCompare)) {
      sel.value = savedCompare;
    }
  }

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

  rerenderAllPriceViews();
  initChart(currentRangeHours);
  loadHistory();
  loadTomorrowPrices();
  loadPeaks(todayStr.slice(0, 7));
  loadMonthlyOverview(overviewYear);
  connectWebSocket();
});
