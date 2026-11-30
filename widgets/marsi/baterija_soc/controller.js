// Napolnjenost baterije čez dan (Marsigroup) – stolpci po 30 min kot "Battery level" na telefonu.
// Časovni widget: TB pošilja povprečja na 30 min za današnji dan (okno widgeta CURRENT_DAY, AVG 30 min).
//   HEE_SOC            izmerjena napolnjenost [%]           -> sivi stolpci, zeleni ko se baterija polni
//   P_HEE_kW           moč baterije (+ praznjenje, − polnjenje) -> določa "polnjenje"
//   forecasted_soc[%]  napoved napolnjenosti za naprej       -> svetlo sivi stolpci (ocenjeno)

var SLOT_MS = 30 * 60 * 1000;
var CHARGE_KW = 0.5;                       // povprečje pod −0,5 kW = polnjenje
var COLORS = { level: '#E8A3A3',  // rahlo rdeča (David 2026-11-25)
              estimate: '#d5dadf', charging: '#1F9A5E', grid: '#e3e8ef', now: '#2F5D8A' };
var NS = 'http://www.w3.org/2000/svg';

function $el(id) { return self.ctx.$container[0].querySelector('#' + id); }
function el(t, a, p) { var e = document.createElementNS(NS, t); for (var k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; }

// {indeks 30-min reže od polnoči: povprečje}
function series(key, dayStart) {
    var out = {}, list = self.ctx.data || [];
    for (var i = 0; i < list.length; i++) {
        var d = list[i];
        if (!d.dataKey || d.dataKey.name !== key) continue;
        (d.data || []).forEach(function (p) {
            var v = Number(p[1]);
            if (p[1] === null || p[1] === '' || isNaN(v)) return;
            var slot = Math.floor((p[0] - dayStart) / SLOT_MS);
            if (slot >= 0 && slot < 48) out[slot] = v;
        });
    }
    return out;
}

function draw() {
    var svg = $el('bsocSvg');
    var W = svg.clientWidth || 300, H = svg.clientHeight || 150;
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    var day = new Date(); day.setHours(0, 0, 0, 0);
    var dayStart = day.getTime(), nowSlot = Math.floor((Date.now() - dayStart) / SLOT_MS);
    var soc = series('HEE_SOC', dayStart), power = series('P_HEE_kW', dayStart), fc = series('forecasted_soc[%]', dayStart);

    var padL = 4, padR = 34, padT = 6, padB = 18;
    var cw = W - padL - padR, ch = H - padT - padB, slotW = cw / 48, barW = Math.max(1.5, slotW * 0.62);
    function y(v) { return padT + ch * (1 - Math.max(0, Math.min(100, v)) / 100); }
    // mreža 0 % in 100 % (črtkano) + oznake na desni
    [100, 0].forEach(function (v) {
        el('line', { x1: padL, x2: padL + cw, y1: y(v), y2: y(v), stroke: COLORS.grid, 'stroke-dasharray': v ? '3 3' : '0' }, svg);
        el('text', { x: W - 2, y: y(v) + 4, 'text-anchor': 'end' }, svg).textContent = v === 100 ? '100' : '0 %';
    });
    // stolpci
    for (var s = 0; s < 48; s++) {
        var measured = s <= nowSlot ? soc[s] : undefined;
        var value = measured !== undefined ? measured : (s >= nowSlot ? fc[s] : undefined);
        if (value === undefined) continue;
        var color = measured === undefined ? COLORS.estimate
            : (power[s] !== undefined && power[s] < -CHARGE_KW ? COLORS.charging : COLORS.level);
        var x = padL + s * slotW + (slotW - barW) / 2, top = y(value), h = Math.max(1, padT + ch - top);
        el('rect', { x: x, y: top, width: barW, height: h, rx: Math.min(2, barW / 2), fill: color }, svg);
    }
    // oznaka "zdaj"
    if (nowSlot >= 0 && nowSlot < 48) {
        var nx = padL + (Date.now() - dayStart) / (48 * SLOT_MS) * cw;
        el('line', { x1: nx, x2: nx, y1: padT, y2: padT + ch, stroke: COLORS.now, 'stroke-width': 1, 'stroke-opacity': .5 }, svg);
    }
    // časovne oznake
    [0, 6, 12, 18].forEach(function (hr) {
        var x = padL + hr * 2 * slotW;
        el('text', { x: x, y: H - 3, 'text-anchor': 'start' }, svg).textContent = (hr < 10 ? '0' : '') + hr + ':00';
    });
}

self.onInit = function () {
    draw();
    S_timer = setInterval(draw, 60000);   // premik oznake "zdaj" tudi brez novih podatkov
};
var S_timer = null;
self.onDataUpdated = function () { draw(); };
self.onResize = function () { draw(); };
self.onDestroy = function () { if (S_timer) clearInterval(S_timer); };
