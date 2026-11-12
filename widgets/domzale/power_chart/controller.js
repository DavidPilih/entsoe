// Graf moči danes: omrežje P3, sonce, baterija, poraba (= P3 - P2), SOC na desni osi.
// Normalen TB časovni widget: podatke pošilja TB sam (subscription) po časovnem oknu widgeta
// "Danes" z agregacijo AVG na 1 min (nastavljeno v konfiguraciji widgeta na dashboardu).
// Widget samo poravna točke na minuto in nariše graf.
// Aliasi: "P3", "P3 rezerva", "P2", "Sonce", "Baterija".

var BUCKET_MS = 60 * 1000;      // mora se ujemati z intervalom agregacije v časovnem oknu
var REDRAW_MS = 3000;           // TB lahko pošilja posodobitve pogosto -> rišemo največ vsake 3 s
var NARROW_PX = 560;

var SERIES = [
  { id: 'grid', label: 'Omrežje P3', color: '#1565c0' },
  { id: 'solar', label: 'Sonce', color: '#f5a800' },
  { id: 'battery', label: 'Baterija (+ praznjenje)', color: '#2e7d32' },
  // poraba je pogosto skoraj enaka P3 -> debelejša in pod ostalimi črtami, da se vidi
  { id: 'load', label: 'Poraba objekta', color: 'rgba(106, 27, 154, 0.55)', width: 5, order: 10 },
  { id: 'soc', label: 'SOC [%]', color: '#2e7d32', dashed: true, right: true }
];

var chart = null;
var redrawTimer = null;

function $el(id) {
  return self.ctx.$container[0].querySelector('#' + id);
}

// Točke enega ključa -> {začetek minute: vrednost}
function series(aliasName, keyName) {
  var list = self.ctx.data || [];
  for (var i = 0; i < list.length; i++) {
    var d = list[i];
    if (d.datasource && d.datasource.aliasName === aliasName && d.dataKey && d.dataKey.name === keyName) {
      var m = {};
      (d.data || []).forEach(function (p) {
        var v = Number(p[1]);
        if (p[1] !== null && p[1] !== '' && !isNaN(v)) m[Math.floor(p[0] / BUCKET_MS) * BUCKET_MS] = v;
      });
      return m;
    }
  }
  return {};
}

function hhmm(ts) {
  var d = new Date(ts);
  return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
}

function isNarrow() {
  return (self.ctx.width || self.ctx.$container[0].clientWidth) < NARROW_PX;
}

function timeRange() {
  var tw = self.ctx.timeWindow || self.ctx.defaultSubscription && self.ctx.defaultSubscription.subscriptionTimewindow;
  var start = new Date();
  start.setHours(0, 0, 0, 0);
  var minTs = tw && tw.minTime ? tw.minTime : start.getTime();
  var maxTs = tw && tw.maxTime ? tw.maxTime : minTs + 24 * 3600 * 1000;
  return { min: minTs, max: maxTs };
}

function render(data) {
  var narrow = isNarrow();
  var range = timeRange();
  if (chart) {
    chart.data.datasets.forEach(function (d, i) { d.data = data[SERIES[i].id] || []; });
    chart.options.scales.x.min = range.min;
    chart.options.scales.x.max = range.max;
    chart.update('none');
    return;
  }
  chart = new Chart($el('pcCanvas').getContext('2d'), {
    type: 'line',
    data: {
      datasets: SERIES.map(function (s) {
        return {
          label: s.label,
          data: data[s.id] || [],
          borderColor: s.color,
          backgroundColor: s.color,
          borderWidth: s.width || (s.dashed ? 1.5 : 2),
          order: s.order || 0,
          borderDash: s.dashed ? [5, 4] : [],
          pointRadius: 0,
          tension: 0,
          spanGaps: 5 * BUCKET_MS,
          yAxisID: s.right ? 'ySoc' : 'y'
        };
      })
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      parsing: false,
      normalized: true,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { position: 'top', labels: { boxWidth: narrow ? 10 : 14, font: { size: narrow ? 10 : 12 } } },
        tooltip: {
          callbacks: {
            title: function (items) { return items.length ? hhmm(items[0].parsed.x) : ''; },
            label: function (c) {
              var unit = c.dataset.yAxisID === 'ySoc' ? ' %' : ' kW';
              return c.dataset.label + ': ' + c.parsed.y.toFixed(1).replace('.', ',') + unit;
            }
          }
        }
      },
      scales: {
        x: {
          type: 'linear',
          min: range.min,
          max: range.max,
          ticks: {
            stepSize: (narrow ? 4 : 2) * 3600 * 1000,
            callback: function (v) { return hhmm(v); },
            maxRotation: 0
          }
        },
        y: { title: { display: !narrow, text: 'kW' } },
        ySoc: {
          position: 'right',
          min: 0,
          max: 100,
          grid: { drawOnChartArea: false },
          title: { display: !narrow, text: 'SOC %' }
        }
      }
    }
  });
}

function redraw() {
  redrawTimer = null;
  if (typeof Chart === 'undefined') return;
  var KEY = 'power_active_total[kW]';
  var p3 = series('P3', KEY), p3b = series('P3 rezerva', KEY), p2 = series('P2', KEY);
  var sol = series('Sonce', 'active_power_total[kW]');
  var bat = series('Baterija', 'active_power_total[kW]');
  var soc = series('Baterija', 'SOC[%]');

  // vse minute, v katerih je kateri koli podatek
  var all = {};
  [p3, p3b, p2, sol, bat, soc].forEach(function (m) { Object.keys(m).forEach(function (t) { all[t] = true; }); });
  var times = Object.keys(all).map(Number).sort(function (a, b) { return a - b; });

  var out = { grid: [], solar: [], battery: [], load: [], soc: [] };
  var usedBackup = false;
  times.forEach(function (t) {
    var g = p3[t];
    if (g === undefined && p3b[t] !== undefined) { g = p3b[t]; usedBackup = true; }
    if (g !== undefined) out.grid.push({ x: t, y: g });
    if (sol[t] !== undefined) out.solar.push({ x: t, y: sol[t] });
    if (bat[t] !== undefined) out.battery.push({ x: t, y: bat[t] });
    if (soc[t] !== undefined) out.soc.push({ x: t, y: soc[t] });
    if (g !== undefined && p2[t] !== undefined) out.load.push({ x: t, y: g - p2[t] });
  });
  $el('pcNote').textContent = '1-min povprečja' + (usedBackup ? ' · delno rezervni števec P3' : '');
  render(out);
}

self.onInit = function () {
  redraw();
};

self.onDataUpdated = function () {
  if (!redrawTimer) redrawTimer = setTimeout(redraw, chart ? REDRAW_MS : 0);
};

self.onResize = function () {
  if (chart) chart.resize();
};

self.onDestroy = function () {
  if (redrawTimer) clearTimeout(redrawTimer);
  if (chart) chart.destroy();
  chart = null;
};
