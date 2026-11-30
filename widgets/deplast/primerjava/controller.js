// Primerjava plan / dejansko (Deplast) – časovni widget z lastnim oknom (zgodovina, npr. zadnjih 7 dni).
// TB pošlje surove točke (agregacija NONE); widget jih sam povpreči na 15-min intervale (poravnane na uro),
// tako da se plan (15 min) in meritve (vsako minuto) ujemajo po intervalih.
//   plan (zadnji izračun pred intervalom, črtkano)   dejansko (polna črta)
//   forecast_battery[kW]  (+ polnjenje)              −P_HEE_kW  (P_HEE_kW je + praznjenje)
//   forecasted_soc[%]                                HEE_SOC
//   forecast_consumption[kW] (+ lower/upper pas)     P_objekt_kW
//   forecast_grid[kW]     (+ odjem, − oddaja)        P_prag_kW
//   forecast_solar[kW]                               P_SE_kW (zdaj ne deluje -> opomba "ni meritve")
// plan_da_*: plan, zapisan enkrat dan prej (prvi izračun za jutri po 13:00) -> druga črtkana črta "Plan dan prej".

var SLOT = 15 * 60 * 1000;
var DAY = 24 * 3600 * 1000;
var COLORS = { plan: '#2F5D8A', planDa: '#8E6FC4', real: '#E07B39', band: 'rgba(47, 93, 138, .12)',
               grid: '#e3e8ef', zero: '#b8c4d2' };
var CHARTS = [
    { id: 'bat', title: 'Baterija [kW]', hint: '+ polnjenje, − praznjenje', unit: 'kW',
      plan: 'forecast_battery[kW]', planDa: 'plan_da_battery[kW]', real: 'P_HEE_kW', realSign: -1 },
    { id: 'soc', title: 'Napolnjenost baterije [%]', unit: '%', min: 0, max: 100,
      plan: 'forecasted_soc[%]', planDa: 'plan_da_soc[%]', real: 'HEE_SOC' },
    { id: 'load', title: 'Poraba objekta [kW]', unit: 'kW', plan: 'forecast_consumption[kW]',
      planDa: 'plan_da_consumption[kW]', real: 'P_objekt_kW',
      band: ['forecast_consumption_lower[kW]', 'forecast_consumption_upper[kW]'] },
    { id: 'grid', title: 'Omrežje [kW]', hint: '+ odjem, − oddaja', unit: 'kW',
      plan: 'forecast_grid[kW]', planDa: 'plan_da_grid[kW]', real: 'P_prag_kW' },
    { id: 'sun', title: 'Sonce [kW]', unit: 'kW', plan: 'forecast_solar[kW]', planDa: 'plan_da_solar[kW]',
      real: 'P_SE_kW', zeroNote: 'ni meritve (P_SE_kW je ves čas 0)' }
];
var NS = 'http://www.w3.org/2000/svg';
var S = { slots: null, range: null, tableSource: 'plan' };

function $q(sel) { return self.ctx.$container[0].querySelector(sel); }
function el(t, a, p) { var e = document.createElementNS(NS, t); for (var k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; }
function fmt(v, d) {
    if (v === null || v === undefined || isNaN(v)) return '–';
    return Number(v).toLocaleString('sl-SI', { minimumFractionDigits: d, maximumFractionDigits: d });
}
function pad(n) { return (n < 10 ? '0' : '') + n; }
function dayLabel(ms) { var d = new Date(ms); return pad(d.getDate()) + '. ' + pad(d.getMonth() + 1) + '.'; }
function timeLabel(ms) { var d = new Date(ms); return dayLabel(ms) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()); }
function localDayStart(ms) { var d = new Date(ms); d.setHours(0, 0, 0, 0); return d.getTime(); }

// {ključ: {začetek 15-min intervala: povprečje}} iz surovih točk
function buildSlots() {
    var sums = {}, list = self.ctx.data || [];
    for (var i = 0; i < list.length; i++) {
        var d = list[i], name = d.dataKey && d.dataKey.name;
        if (!name) continue;
        var acc = sums[name] || (sums[name] = {});
        (d.data || []).forEach(function (p) {
            if (p[1] === null || p[1] === '' || p[1] === undefined) return;
            var v = Number(p[1]);
            if (isNaN(v)) return;
            var s = Math.floor(p[0] / SLOT) * SLOT;   // Ljubljana je cel urni zamik od UTC -> poravnano na lokalne četrt ure
            var a = acc[s] || (acc[s] = [0, 0]);
            a[0] += v; a[1]++;
        });
    }
    var out = {};
    Object.keys(sums).forEach(function (k) {
        var o = out[k] = {};
        Object.keys(sums[k]).forEach(function (s) { o[s] = sums[k][s][0] / sums[k][s][1]; });
    });
    return out;
}

function rawCount(name) {
    var list = self.ctx.data || [];
    for (var i = 0; i < list.length; i++) if (list[i].dataKey && list[i].dataKey.name === name) return (list[i].data || []).length;
    return 0;
}

function timeRange() {
    var sub = self.ctx.defaultSubscription, tw = sub && sub.subscriptionTimewindow;
    var now = Date.now(), from, to;
    if (tw && tw.fixedWindow) { from = tw.fixedWindow.startTimeMs; to = tw.fixedWindow.endTimeMs; }
    else if (tw && tw.realtimeWindowMs) { to = now; from = now - tw.realtimeWindowMs; }
    else if (tw && tw.minTime) { from = tw.minTime; to = tw.maxTime || now; }
    if (!from || !to) { to = now; from = now - 7 * DAY; }
    return { from: Math.floor(from / SLOT) * SLOT, to: Math.ceil(to / SLOT) * SLOT };
}

function series(name, sign) {
    var m = S.slots[name] || {};
    if (!sign || sign === 1) return m;
    var o = {};
    Object.keys(m).forEach(function (k) { o[k] = m[k] * sign; });
    return o;
}

function hasData(m, r) {
    for (var k in m) if (+k >= r.from && +k < r.to) return true;
    return false;
}

function linePath(m, r, xOf, yOf) {
    var d = '', prev = null;
    for (var s = r.from; s < r.to; s += SLOT) {
        var v = m[s];
        if (v === undefined) { prev = null; continue; }
        var x = xOf(s + SLOT / 2), y = yOf(v);
        d += (prev === null ? 'M' : 'L') + x.toFixed(1) + ' ' + y.toFixed(1);
        prev = s;
    }
    return d;
}

function bandPath(lo, hi, r, xOf, yOf) {
    var d = '', top = [], bot = [];
    function flush() {
        if (top.length) {
            d += 'M' + top.join('L') + 'L' + bot.reverse().join('L') + 'Z';
        }
        top = []; bot = [];
    }
    for (var s = r.from; s < r.to; s += SLOT) {
        if (lo[s] === undefined || hi[s] === undefined) { flush(); continue; }
        var x = xOf(s + SLOT / 2).toFixed(1);
        top.push(x + ' ' + yOf(hi[s]).toFixed(1));
        bot.push(x + ' ' + yOf(lo[s]).toFixed(1));
    }
    flush();
    return d;
}

function legendItem(color, dash, label, fill) {
    var sw = fill ? '<rect x="0" y="0" width="22" height="8" fill="' + fill + '"/>'
        : '<line x1="0" y1="4" x2="22" y2="4" stroke="' + color + '" stroke-width="2"' + (dash ? ' stroke-dasharray="' + dash + '"' : '') + '/>';
    return '<span><svg viewBox="0 0 22 8">' + sw + '</svg>' + label + '</span>';
}

function drawChart(c, host, r) {
    var plan = series(c.plan), planDa = series(c.planDa), real = series(c.real, c.realSign);
    var lo = c.band ? series(c.band[0]) : null, hi = c.band ? series(c.band[1]) : null;
    var showDa = hasData(planDa, r), showBand = lo && hasData(lo, r) && hasData(hi, r);
    var realAllZero = true, realAny = false;
    for (var k in real) if (+k >= r.from && +k < r.to) { realAny = true; if (Math.abs(real[k]) > 0.01) { realAllZero = false; break; } }
    var note = '', realHidden = !!(c.zeroNote && (!realAny || realAllZero));
    if (realHidden) { note = c.zeroNote; real = {}; }
    else if (!realAny) note = 'ni meritev v izbranem obdobju';
    if (!hasData(plan, r) && !showDa) note += (note ? ' · ' : '') + 'ni plana v izbranem obdobju';

    var box = document.createElement('div');
    box.className = 'pd-chart';
    var legend = legendItem(COLORS.plan, '5 3', 'Plan') + (showDa ? legendItem(COLORS.planDa, '2 2', 'Plan dan prej') : '')
        + (showBand ? legendItem(null, null, 'Pas napovedi', COLORS.band) : '') + (realHidden ? '' : legendItem(COLORS.real, null, 'Dejansko'));
    box.innerHTML = '<div class="pd-head"><span class="pd-title">' + c.title + '</span>' + (c.hint ? '<span class="pd-legend">' + c.hint + '</span>' : '')
        + '<span class="pd-legend">' + legend + '</span>' + (note ? '<span class="pd-note">' + note + '</span>' : '') + '</div>';
    var svg = el('svg', { 'class': 'pd-svg' }, box);
    host.appendChild(box);

    var W = Math.round(svg.getBoundingClientRect().width), H = Math.round(svg.getBoundingClientRect().height) || 190;
    if (!W) { W = 600; S.retry = true; }   // widget še ni izrisan (širina 0) -> ponovni izris v render()
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    var padL = 40, padR = 8, padT = 6, padB = 18, cw = W - padL - padR, ch = H - padT - padB;

    // meje osi y iz vseh vidnih serij
    var vmin = c.min !== undefined ? c.min : Infinity, vmax = c.max !== undefined ? c.max : -Infinity;
    [plan, showDa ? planDa : null, real, showBand ? lo : null, showBand ? hi : null].forEach(function (m) {
        if (!m || c.min !== undefined) return;
        for (var k in m) if (+k >= r.from && +k < r.to) { vmin = Math.min(vmin, m[k]); vmax = Math.max(vmax, m[k]); }
    });
    if (!isFinite(vmin) || !isFinite(vmax)) { vmin = 0; vmax = 1; }
    if (c.min === undefined) { vmin = Math.min(vmin, 0); vmax = Math.max(vmax, 0); }
    if (vmax - vmin < 1e-6) vmax = vmin + 1;
    var span = vmax - vmin;
    if (c.min === undefined) { vmax += span * 0.05; if (vmin < 0) vmin -= span * 0.05; }

    function xOf(t) { return padL + (t - r.from) / (r.to - r.from) * cw; }
    function yOf(v) { return padT + ch * (1 - (v - vmin) / (vmax - vmin)); }

    // mreža: 4 vodoravne črte + navpične na polnoč
    for (var i = 0; i <= 4; i++) {
        var v = vmin + (vmax - vmin) * i / 4, y = yOf(v);
        el('line', { x1: padL, x2: padL + cw, y1: y, y2: y, stroke: COLORS.grid }, svg);
        el('text', { x: padL - 4, y: y + 3, 'text-anchor': 'end' }, svg).textContent = fmt(v, Math.abs(vmax - vmin) < 10 ? 1 : 0);
    }
    if (vmin < 0 && vmax > 0) el('line', { x1: padL, x2: padL + cw, y1: yOf(0), y2: yOf(0), stroke: COLORS.zero }, svg);
    var days = Math.round((r.to - r.from) / DAY), step = days > 21 ? 7 : (days > 10 ? 2 : 1);
    var n = 0;
    for (var d0 = localDayStart(r.from); d0 < r.to; d0 = localDayStart(d0 + DAY + 3 * 3600000), n++) {
        if (d0 < r.from) continue;
        var x = xOf(d0);
        el('line', { x1: x, x2: x, y1: padT, y2: padT + ch, stroke: COLORS.grid }, svg);
        if (n % step === 0 && x < padL + cw - 30) el('text', { x: x + 2, y: H - 4 }, svg).textContent = dayLabel(d0);
    }
    if (days <= 1) {   // en dan: oznake ur
        [6, 12, 18].forEach(function (h) {
            var t = localDayStart(r.from) + h * 3600000;
            if (t > r.from && t < r.to) el('text', { x: xOf(t), y: H - 4, 'text-anchor': 'middle' }, svg).textContent = pad(h) + ':00';
        });
    }

    if (showBand) el('path', { d: bandPath(lo, hi, r, xOf, yOf), fill: COLORS.band, stroke: 'none' }, svg);
    el('path', { d: linePath(real, r, xOf, yOf), fill: 'none', stroke: COLORS.real, 'stroke-width': 1.4, 'stroke-linejoin': 'round' }, svg);
    if (showDa) el('path', { d: linePath(planDa, r, xOf, yOf), fill: 'none', stroke: COLORS.planDa, 'stroke-width': 1.5, 'stroke-dasharray': '2 2' }, svg);
    el('path', { d: linePath(plan, r, xOf, yOf), fill: 'none', stroke: COLORS.plan, 'stroke-width': 1.6, 'stroke-dasharray': '5 3' }, svg);

    // namig ob premiku miške
    var cursor = el('line', { x1: 0, x2: 0, y1: padT, y2: padT + ch, stroke: '#7a8a9b', 'stroke-width': 1, visibility: 'hidden' }, svg);
    var tip = $q('#pdTip'), root = $q('#pdRoot');
    svg.addEventListener('mousemove', function (ev) {
        var rect = svg.getBoundingClientRect(), px = (ev.clientX - rect.left) * W / rect.width;
        if (px < padL || px > padL + cw) { hide(); return; }
        var t = r.from + (px - padL) / cw * (r.to - r.from), s = Math.floor(t / SLOT) * SLOT;
        var cx = xOf(s + SLOT / 2);
        cursor.setAttribute('x1', cx); cursor.setAttribute('x2', cx); cursor.setAttribute('visibility', 'visible');
        var u = ' ' + c.unit, lines = [timeLabel(s) + '–' + timeLabel(s + SLOT).slice(-5),
            'Plan: ' + fmt(plan[s], 1) + u];
        if (showDa) lines.push('Plan dan prej: ' + fmt(planDa[s], 1) + u);
        if (showBand) lines.push('Pas: ' + fmt(lo[s], 1) + ' – ' + fmt(hi[s], 1) + u);
        if (!realHidden) lines.push('Dejansko: ' + fmt(real[s], 1) + u);
        tip.innerHTML = lines.join('<br>');
        tip.style.display = 'block';
        var rr = root.getBoundingClientRect(), left = ev.clientX - rr.left + 12;
        if (left + tip.offsetWidth > rr.width - 4) left = ev.clientX - rr.left - tip.offsetWidth - 12;
        tip.style.left = left + 'px';
        tip.style.top = (ev.clientY - rr.top + root.scrollTop - 10) + 'px';
    });
    function hide() { cursor.setAttribute('visibility', 'hidden'); tip.style.display = 'none'; }
    svg.addEventListener('mouseleave', hide);
}

// Dnevna tabela: energija [kWh] = Σ moč × 0,25 h po intervalih, kjer sta plan in meritev.
function dayStats(d0, d1, src) {
    var key = function (c) { return src === 'da' ? c.planDa : c.plan; };
    var bp = series(key(CHARTS[0])), br = series('P_HEE_kW', -1);
    var sp = series(key(CHARTS[1])), sr = series('HEE_SOC');
    var lp = series(key(CHARTS[2])), lr = series('P_objekt_kW');
    var gp = series(key(CHARTS[3])), gr = series('P_prag_kW');
    var o = { n: 0, chP: 0, chR: 0, disP: 0, disR: 0, batAe: 0, batN: 0, loadP: 0, loadR: 0, loadAe: 0, loadN: 0,
              gridP: 0, gridR: 0, gridAe: 0, gridN: 0, socAe: 0, socN: 0 };
    for (var s = d0; s < d1; s += SLOT) {
        var any = false;
        if (bp[s] !== undefined && br[s] !== undefined) {
            o.chP += Math.max(bp[s], 0) / 4; o.chR += Math.max(br[s], 0) / 4;
            o.disP += Math.max(-bp[s], 0) / 4; o.disR += Math.max(-br[s], 0) / 4;
            o.batAe += Math.abs(bp[s] - br[s]); o.batN++; any = true;
        }
        if (lp[s] !== undefined && lr[s] !== undefined) {
            o.loadP += lp[s] / 4; o.loadR += lr[s] / 4; o.loadAe += Math.abs(lp[s] - lr[s]); o.loadN++; any = true;
        }
        if (gp[s] !== undefined && gr[s] !== undefined) {
            o.gridP += Math.max(gp[s], 0) / 4; o.gridR += Math.max(gr[s], 0) / 4;
            o.gridAe += Math.abs(gp[s] - gr[s]); o.gridN++; any = true;
        }
        // forecasted_soc ima ts = konec intervala -> primerjaj z meritvijo prejšnjega intervala
        if (sp[s] !== undefined && sr[s - SLOT] !== undefined) { o.socAe += Math.abs(sp[s] - sr[s - SLOT]); o.socN++; }
        if (any) o.n++;
    }
    return o;
}

function sumStats(list) {
    var t = {};
    list.forEach(function (o) { for (var k in o) t[k] = (t[k] || 0) + o[k]; });
    return t;
}

function devCell(p, r) {
    if (!p || Math.abs(p) < 0.5) return '<td>–</td>';
    var d = (r - p) / Math.abs(p) * 100;
    return '<td class="' + (Math.abs(d) > 20 ? 'neg' : '') + '">' + (d > 0 ? '+' : '') + fmt(d, 0) + ' %</td>';
}

function drawTable(r) {
    var tbl = $q('#pdTable'), rows = [], days = [];
    var hasDa = CHARTS.some(function (c) { return hasData(series(c.planDa), r); });
    if (!hasDa) S.tableSource = 'plan';
    for (var d0 = localDayStart(r.from); d0 < r.to; d0 = localDayStart(d0 + DAY + 3 * 3600000)) {
        var d1 = localDayStart(d0 + DAY + 3 * 3600000);
        var o = dayStats(Math.max(d0, r.from), Math.min(d1, r.to), S.tableSource);
        if (o.n) { o.label = dayLabel(d0); days.push(o); }
    }
    var head = '<tr><th class="l" rowspan="2">Dan</th><th rowspan="2">Intervali</th>'
        + '<th class="grp" colspan="3">Polnjenje baterije [kWh]</th><th class="grp" colspan="3">Praznjenje baterije [kWh]</th>'
        + '<th class="grp">Baterija</th><th class="grp" colspan="4">Poraba objekta [kWh]</th>'
        + '<th class="grp" colspan="4">Odjem iz omrežja [kWh]</th><th class="grp">SOC</th></tr>'
        + '<tr><th class="grp">plan</th><th>dejansko</th><th>odst.</th><th class="grp">plan</th><th>dejansko</th><th>odst.</th>'
        + '<th class="grp">MAE [kW]</th><th class="grp">plan</th><th>dejansko</th><th>odst.</th><th>MAE [kW]</th>'
        + '<th class="grp">plan</th><th>dejansko</th><th>odst.</th><th>MAE [kW]</th><th class="grp">MAE [%]</th></tr>';
    function row(o, cls) {
        return '<tr' + (cls ? ' class="' + cls + '"' : '') + '><td class="l">' + o.label + '</td><td>' + o.n + '</td>'
            + '<td class="b">' + fmt(o.chP, 0) + '</td><td>' + fmt(o.chR, 0) + '</td>' + devCell(o.chP, o.chR)
            + '<td class="b">' + fmt(o.disP, 0) + '</td><td>' + fmt(o.disR, 0) + '</td>' + devCell(o.disP, o.disR)
            + '<td class="b">' + (o.batN ? fmt(o.batAe / o.batN, 1) : '–') + '</td>'
            + '<td class="b">' + fmt(o.loadP, 0) + '</td><td>' + fmt(o.loadR, 0) + '</td>' + devCell(o.loadP, o.loadR)
            + '<td>' + (o.loadN ? fmt(o.loadAe / o.loadN, 1) : '–') + '</td>'
            + '<td class="b">' + fmt(o.gridP, 0) + '</td><td>' + fmt(o.gridR, 0) + '</td>' + devCell(o.gridP, o.gridR)
            + '<td>' + (o.gridN ? fmt(o.gridAe / o.gridN, 1) : '–') + '</td>'
            + '<td class="b">' + (o.socN ? fmt(o.socAe / o.socN, 1) : '–') + '</td></tr>';
    }
    days.forEach(function (o) { rows.push(row(o)); });
    if (days.length > 1) { var t = sumStats(days); t.label = 'Skupaj'; rows.push(row(t, 'sum')); }
    if (!days.length) rows.push('<tr><td class="l" colspan="17">Ni intervalov s planom in meritvijo.</td></tr>');
    tbl.innerHTML = '<thead>' + head + '</thead><tbody>' + rows.join('') + '</tbody>';

    var title = tbl.parentNode.previousElementSibling;
    title.innerHTML = 'Po dnevih (samo 15-min intervali, kjer sta plan in meritev)'
        + (hasDa ? ' · plan: <a href="#" data-src="plan">zadnji</a> / <a href="#" data-src="da">dan prej</a>' : '');
    Array.prototype.forEach.call(title.querySelectorAll('a'), function (a) {
        a.style.fontWeight = a.getAttribute('data-src') === S.tableSource ? '700' : '400';
        a.onclick = function (ev) { ev.preventDefault(); S.tableSource = a.getAttribute('data-src'); drawTable(S.range); };
    });
}

function render() {
    if (!self.ctx || !self.ctx.$container) return;
    S.slots = buildSlots();
    S.range = timeRange();
    var r = S.range, host = $q('#pdCharts');
    host.innerHTML = '';
    var info = 'Obdobje ' + timeLabel(r.from) + ' – ' + timeLabel(r.to) + ' · povprečja na 15 min · plan = zadnji izračun pred intervalom (črtkano), dejansko = meritve (polna črta).';
    var limit = (self.ctx.defaultSubscription && self.ctx.defaultSubscription.timeWindowConfig
        && self.ctx.defaultSubscription.timeWindowConfig.aggregation && self.ctx.defaultSubscription.timeWindowConfig.aggregation.limit) || 50000;
    if (rawCount('P_prag_kW') >= limit) info += ' <b>Obdobje je predolgo – najstarejše meritve manjkajo (skrajšaj obdobje).</b>';
    $q('#pdInfo').innerHTML = info;
    S.retry = false;
    CHARTS.forEach(function (c) { drawChart(c, host, r); });
    drawTable(r);
    if (S.retry && (S.retries = (S.retries || 0) + 1) < 20) setTimeout(render, 200);
}

var S_timer = null;
self.onInit = function () { render(); };
self.onDataUpdated = function () {
    // več posodobitev zapored (vsak ključ posebej) -> en izris
    if (S_timer) clearTimeout(S_timer);
    S_timer = setTimeout(render, 150);
};
self.onResize = function () { render(); };
self.onDestroy = function () { if (S_timer) clearTimeout(S_timer); };
