// Cene elektrike (Marsigroup) – kopija cene_elektrike_copy s FIKSNO tarifo namesto borznih cen.
// VT med delavniki od FIXED.highFrom do FIXED.highTo, sicer MT (noči, vikendi, prazniki).
// Cene se ne berejo iz TB (brez API klicev), ustvarijo se lokalno po 15 min.
// Omrežnina – časovni bloki ostanejo enaki kot v originalu.
var FIXED = { high: 140, low: 80, highFrom: 6, highTo: 22 };   // €/MWh, ure
var SLOT_MS = 15 * 60 * 1000;
var DAY_MS = 86400000;
var BLOCK_COLORS = { 1: '#c2405f', 2: '#dd8899', 3: '#f9b99b', 4: '#7ddf8a', 5: '#3cbf5c' };
var MONTHS = ['januar', 'februar', 'marec', 'april', 'maj', 'junij', 'julij', 'avgust', 'september', 'oktober', 'november', 'december'];

var S = { unit: 'c', mode: 'h', day: null, hourly: null, slots: null, daily: null, entity: null, timer: null, ro: null };
var $root, $svg, $tip;

self.onInit = function () {
    $root = self.ctx.$container[0].querySelector('.cpw');
    $svg = $root.querySelector('.cpw-svg');
    $tip = $root.querySelector('.cpw-tip');
    S.day = startOfDay(new Date());


    $root.querySelectorAll('.cpw-seg').forEach(function (seg) {
        seg.addEventListener('click', function (e) {
            var b = e.target.closest('button'); if (!b) return;
            seg.querySelectorAll('button').forEach(function (x) { x.classList.toggle('on', x === b); });
            S[seg.getAttribute('data-group')] = b.getAttribute('data-v');
            if (seg.getAttribute('data-group') === 'mode') load(); else render();
        });
    });
    $root.querySelector('.cpw-prev').addEventListener('click', function () { shiftDay(-1); });
    $root.querySelector('.cpw-next').addEventListener('click', function () { shiftDay(1); });

    if (window.ResizeObserver) { S.ro = new ResizeObserver(function () { render(); }); S.ro.observe($root.querySelector('.cpw-chart')); }
    S.timer = setInterval(function () { if (sameDay(S.day, new Date())) render(); }, 60000);

    $root.querySelector('.cpw-title').textContent = 'Cene elektrike – fiksna tarifa';
    load();
};

self.onDataUpdated = function () { };
self.onResize = function () { render(); };
self.onDestroy = function () { if (S.timer) clearInterval(S.timer); if (S.ro) S.ro.disconnect(); };

function shiftDay(n) {
    var nd = addDays(S.day, n);
    if (nd.getTime() > addDays(startOfDay(new Date()), 1).getTime()) return;
    S.day = nd; load();
}

// VT ali MT za trenutek ts
function isHigh(ts) {
    var d = new Date(ts), h = d.getHours();
    return isWorkday(d) && h >= FIXED.highFrom && h < FIXED.highTo;
}
function fixedPrice(ts) { return isHigh(ts) ? FIXED.high : FIXED.low; }

// Cene po 15 min v [startTs, endTs) – izračunane, ne prebrane iz TB
function fetchRange(startTs, endTs, cb) {
    var pts = [];
    for (var t = startTs; t < endTs; t += SLOT_MS) pts.push([t, fixedPrice(t)]);
    cb(pts);
}

function load() {
    var day = S.day;
    // vedno naloži izbrani dan (za kartice), v načinu dnevnih povprečij še zadnjih 30 dni
    fetchRange(day.getTime(), addDays(day, 1).getTime(), function (pts) {
        if (day !== S.day) return;
        S.slots = pts;
        var hours = [];
        for (var h = 0; h < 24; h++) hours.push([]);
        pts.forEach(function (p) { hours[new Date(p[0]).getHours()].push(p[1]); });
        S.hourly = hours.map(function (a) { return a.length ? avg(a) : null; });
        if (S.mode === 'd') {
            var from = addDays(day, -29);
            fetchRange(from.getTime(), addDays(day, 1).getTime(), function (all) {
                if (day !== S.day) return;
                var map = {};
                all.forEach(function (p) { var k = startOfDay(new Date(p[0])).getTime(); (map[k] = map[k] || []).push(p[1]); });
                S.daily = [];
                for (var i = 0; i < 30; i++) { var d = addDays(from, i); var a = map[d.getTime()]; S.daily.push({ d: d, v: a ? avg(a) : null }); }
                render();
            });
        } else render();
    });
}

function conv(v) { return v == null ? null : (S.unit === 'c' ? v / 10 : v); }
function unitLabel() { return S.unit === 'c' ? 'c/kWh' : '€/MWh'; }
function fmt(v) { return v == null ? '–' : conv(v).toFixed(S.unit === 'c' ? 1 : 0).replace('.', ','); }

function render() {
    if (!$root || !S.hourly) return;
    var today = startOfDay(new Date());
    $root.querySelector('.cpw-date').textContent = S.day.getDate() + '. ' + MONTHS[S.day.getMonth()] + ' ' + S.day.getFullYear();
    $root.querySelector('.cpw-next').disabled = S.day.getTime() >= addDays(today, 1).getTime();
    $root.querySelector('.cpw-ylabel').textContent = (S.mode === 'h' ? 'Fiksna tarifa VT ' + FIXED.highFrom + '–' + FIXED.highTo + ' h (delavniki) / MT' : 'Dnevna povprečja (zadnjih 30 dni)') + ' (' + unitLabel() + ')';
    $root.querySelector('.cpw-blocks-wrap').style.display = S.mode === 'h' ? '' : 'none';
    drawChart();
    drawCards();
}

function drawChart() {
    var box = $root.querySelector('.cpw-chart');
    var W = box.clientWidth, H = box.clientHeight;
    var padL = 34, padR = 4, padT = 6, padB = 22;
    var cw = W - padL - padR, ch = H - padT - padB;
    var items, now = Date.now();
    if (S.mode === 'h') {
        items = S.hourly.map(function (v, h) {
            var t0 = S.day.getTime() + h * 3600000;
            return { v: conv(v), raw: v, label: pad(h), tip: pad(h) + ':00–' + pad(h + 1) + ':00', future: t0 + 3600000 <= now ? false : t0 > now ? true : 'now' };
        });
    } else {
        items = (S.daily || []).map(function (o) {
            return { v: conv(o.v), raw: o.v, label: String(o.d.getDate()), tip: o.d.getDate() + '. ' + (o.d.getMonth() + 1) + '.', future: o.d.getTime() > now };
        });
    }
    var vals = items.map(function (i) { return i.v; }).filter(function (v) { return v != null; });
    var empty = $root.querySelector('.cpw-empty');
    if (!vals.length) { $svg.innerHTML = ''; showEmpty('Cene za ta dan še niso objavljene.'); drawBlocks(padL, cw); return; }
    empty.style.display = 'none';

    var maxV = Math.max.apply(null, vals.concat([0])), minV = Math.min.apply(null, vals.concat([0]));
    var step = niceStep((maxV - minV) / 5);
    var yMax = Math.ceil(maxV / step) * step || step, yMin = Math.floor(minV / step) * step;
    var y = function (v) { return padT + ch - (v - yMin) / (yMax - yMin) * ch; };
    var n = items.length, slot = cw / n, bw = Math.max(2, slot * 0.72);
    var out = [];

    // zeleno ozadje: ure v najcenejšem bloku omrežnine
    if (S.mode === 'h') {
        var blocks = dayBlocks(S.day), minB = Math.max.apply(null, blocks);
        blocks.forEach(function (b, h) {
            if (b === minB) out.push('<rect x="' + (padL + h * slot) + '" y="' + padT + '" width="' + slot + '" height="' + ch + '" fill="url(#cpwG)"/>');
        });
    }
    for (var v = yMin; v <= yMax + 1e-9; v += step) {
        out.push('<line x1="' + padL + '" x2="' + (W - padR) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="' + (Math.abs(v) < 1e-9 ? '#bbb' : '#eee') + '"/>');
        out.push('<text x="' + (padL - 6) + '" y="' + (y(v) + 4) + '" text-anchor="end">' + Math.round(v) + '</text>');
    }
    for (var i = 0; i <= n; i++) out.push('<line x1="' + (padL + i * slot) + '" x2="' + (padL + i * slot) + '" y1="' + padT + '" y2="' + (padT + ch) + '" stroke="#eee"/>');
    var labelEvery = slot < 18 ? Math.ceil(18 / slot) : 1;
    items.forEach(function (it, i) {
        var cx = padL + i * slot + slot / 2;
        if (i % labelEvery === 0) out.push('<text x="' + cx + '" y="' + (H - 5) + '" text-anchor="middle">' + it.label + '</text>');
        if (it.v == null) return;
        var top = y(Math.max(it.v, 0)), bot = y(Math.min(it.v, 0));
        var col = it.future === true ? 'var(--orl)' : 'var(--or)';
        out.push('<path class="bar" data-i="' + i + '" d="' + barPath(cx - bw / 2, top, bw, Math.max(bot - top, 1), it.v >= 0) + '" fill="' + col + '"' +
            (it.future === 'now' ? ' stroke="#2F5D8A" stroke-width="1.5"' : '') + '/>');
    });
    $svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    $svg.innerHTML = '<defs><linearGradient id="cpwG" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e9f8ea" stop-opacity=".5"/><stop offset="1" stop-color="#c8efcc" stop-opacity=".8"/></linearGradient></defs>' + out.join('');

    $svg.querySelectorAll('.bar').forEach(function (el) {
        el.addEventListener('mouseenter', function () {
            var it = items[+el.getAttribute('data-i')], r = el.getBBox();
            $tip.innerHTML = it.tip + ' &nbsp;<b>' + fmt(it.raw) + ' ' + unitLabel() + '</b>';
            $tip.style.left = (r.x + r.width / 2) + 'px'; $tip.style.top = r.y + 'px'; $tip.style.display = 'block';
        });
        el.addEventListener('mouseleave', function () { $tip.style.display = 'none'; });
    });
    drawBlocks(padL, cw);
}

function drawBlocks(padL, cw) {
    var wrap = $root.querySelector('.cpw-blocks');
    if (S.mode !== 'h') { wrap.innerHTML = ''; return; }
    var b = dayBlocks(S.day), html = '', start = 0;
    for (var h = 1; h <= 24; h++) {
        if (h === 24 || b[h] !== b[start]) {
            html += '<div class="cpw-blk" style="left:' + (padL + start / 24 * cw) + 'px;width:' + ((h - start) / 24 * cw) + 'px;background:' + BLOCK_COLORS[b[start]] + '">' + b[start] + '</div>';
            start = h;
        }
    }
    wrap.innerHTML = html;
}

function drawCards() {
    var now = new Date(), isToday = sameDay(S.day, now), l1, v1, l3, v3;
    if (isToday) {
        var cur = null;
        (S.slots || []).forEach(function (p) { if (p[0] <= now.getTime()) cur = p[1]; });
        l1 = 'Trenutna cena (' + pad(now.getHours()) + ':' + pad(now.getMinutes()) + ')';
        v1 = cur == null ? '–' : (isHigh(now.getTime()) ? 'VT ' : 'MT ') + fmt(cur) + ' ' + unitLabel();
        l3 = 'Omrežnina (' + pad(now.getHours()) + ':' + pad(now.getMinutes()) + ')';
        v3 = 'Blok ' + dayBlocks(now)[now.getHours()];
    } else {
        var best = null;
        S.hourly.forEach(function (v, h) { if (v != null && (best == null || v < S.hourly[best])) best = h; });
        l1 = 'Najcenejša ura' + (best != null ? ' (' + pad(best) + ':00)' : '');
        v1 = best == null ? '–' : fmt(S.hourly[best]) + ' ' + unitLabel();
        l3 = 'Omrežnina';
        v3 = (isHigherSeason(S.day) ? 'Višja' : 'Nižja') + ' sezona, ' + (isWorkday(S.day) ? 'delovni dan' : 'dela prost dan');
    }
    var all = (S.slots || []).map(function (p) { return p[1]; });
    $root.querySelector('.cpw-l1').textContent = l1; $root.querySelector('.cpw-v1').textContent = v1;
    $root.querySelector('.cpw-l2').textContent = 'Povprečna cena dneva';
    $root.querySelector('.cpw-v2').textContent = all.length ? fmt(avg(all)) + ' ' + unitLabel() : '–';
    $root.querySelector('.cpw-l3').textContent = l3; $root.querySelector('.cpw-v3').textContent = v3;
}

function showEmpty(msg) { var e = $root.querySelector('.cpw-empty'); e.textContent = msg; e.style.display = 'flex'; }

// --- Omrežnina: časovni bloki (SI, od 2024) ---
// Ure: 00–06 & 22–24 nizka, 06–07/14–16/20–22 srednja, 07–14/16–20 visoka.
function dayBlocks(d) {
    var base = isHigherSeason(d) ? (isWorkday(d) ? 1 : 2) : (isWorkday(d) ? 2 : 3);
    var r = [];
    for (var h = 0; h < 24; h++) {
        var lvl = (h < 6 || h >= 22) ? 2 : (h === 6 || (h >= 14 && h < 16) || (h >= 20 && h < 22)) ? 1 : 0;
        r.push(base + lvl);
    }
    return r;
}
function isHigherSeason(d) { var m = d.getMonth(); return m >= 10 || m <= 1; }
function isWorkday(d) {
    var wd = d.getDay();
    if (wd === 0 || wd === 6) return false;
    var md = (d.getMonth() + 1) + '-' + d.getDate();
    if (['1-1', '1-2', '2-8', '4-27', '5-1', '5-2', '6-25', '8-15', '10-31', '11-1', '12-25', '12-26'].indexOf(md) >= 0) return false;
    var em = addDays(easter(d.getFullYear()), 1);
    return !sameDay(em, d);
}
function easter(y) {
    var a = y % 19, b = Math.floor(y / 100), c = y % 100, d = Math.floor(b / 4), e = b % 4, f = Math.floor((b + 8) / 25),
        g = Math.floor((b - f + 1) / 3), h = (19 * a + b - d - g + 15) % 30, i = Math.floor(c / 4), k = c % 4,
        l = (32 + 2 * e + 2 * i - h - k) % 7, m = Math.floor((a + 11 * h + 22 * l) / 451),
        month = Math.floor((h + l - 7 * m + 114) / 31), day = ((h + l - 7 * m + 114) % 31) + 1;
    return new Date(y, month - 1, day);
}

// --- pomožne ---
function barPath(x, y, w, h, up) {
    var r = Math.min(w / 2, h, 10);
    if (up) return 'M' + x + ',' + (y + h) + 'V' + (y + r) + 'Q' + x + ',' + y + ' ' + (x + r) + ',' + y + 'H' + (x + w - r) + 'Q' + (x + w) + ',' + y + ' ' + (x + w) + ',' + (y + r) + 'V' + (y + h) + 'Z';
    return 'M' + x + ',' + y + 'V' + (y + h - r) + 'Q' + x + ',' + (y + h) + ' ' + (x + r) + ',' + (y + h) + 'H' + (x + w - r) + 'Q' + (x + w) + ',' + (y + h) + ' ' + (x + w) + ',' + (y + h - r) + 'V' + y + 'Z';
}
function niceStep(raw) {
    if (!(raw > 0)) return 1;
    var p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / p;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
}
function avg(a) { return a.reduce(function (s, x) { return s + x; }, 0) / a.length; }
function pad(n) { return (n < 10 ? '0' : '') + n; }
function startOfDay(d) { var x = new Date(d); x.setHours(0, 0, 0, 0); return x; }
function addDays(d, n) { var x = new Date(d); x.setDate(x.getDate() + n); x.setHours(0, 0, 0, 0); return x; }
function sameDay(a, b) { return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate(); }
