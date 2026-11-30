// Izometrična hiša (Marsigroup) – predlog "B · Izometrična hiša" iz energija-dashboard/hisa.html
// na pravih podatkih naprave Marsigroup (brez avta, ker ga Marsigroup nima). Ključi kot pri html frontu:
//   P_SE_kW     sonce (proizvodnja)
//   P_objekt_kW poraba objekta
//   P_HEE_kW    baterija: + praznjenje, − polnjenje (v sceni je batt > 0 polnjenje, zato obrnemo predznak)
//   P_prag_kW   omrežje na pragu: + odjem, − oddaja
//   HEE_SOC     napolnjenost baterije [%]
// Čas dneva (nebo, okna, sonce/luna) se izračuna iz ure in proizvodnje sonca.

var KEYS = { sun: 'P_SE_kW', house: 'P_objekt_kW', batt: 'P_HEE_kW', grid: 'P_prag_kW', soc: 'HEE_SOC' };
var ON_KW = 0.5;              // pod to mejo pretok ne teče (Marsigroup ima moči ~100 kW)
var SPEED_REF_KW = 200;       // pri tej moči se pikice premikajo najhitreje
var NARROW_PX = 560;

var S = { raf: null, last: 0, flows: [], o: null };

function $el(id) { return self.ctx.$container[0].querySelector('#' + id); }

function latest(key) {
    var list = self.ctx.data || [];
    for (var i = 0; i < list.length; i++) {
        var d = list[i];
        if (d.dataKey && d.dataKey.name === key && d.data && d.data.length) {
            var v = Number(d.data[d.data.length - 1][1]);
            return isFinite(v) ? v : null;
        }
    }
    return null;
}

var NS = 'http://www.w3.org/2000/svg';
function el(t, a, p) { var e = document.createElementNS(NS, t); for (var k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; }
function fmt(v) {
    var a = Math.abs(v);
    return a.toLocaleString('sl-SI', { minimumFractionDigits: a >= 100 ? 0 : 1, maximumFractionDigits: a >= 100 ? 0 : 1 });
}
function ON(v) { return v !== null && Math.abs(v) > ON_KW; }
var COL = { sun: 'var(--sun)', batt: 'var(--batt)', grid: 'var(--grid)' };

// ---------- pikice po poti, hitrost narašča z močjo ----------
function particles(path, layer) { var f = { path: path, g: el('g', {}, layer), dots: [], kw: 0, rev: false, t: 0 }; S.flows.push(f); return f; }
function setP(f, kw, rev, color) {
    f.kw = Math.abs(kw || 0); f.rev = rev;
    var on = ON(kw), L = f.path.getTotalLength(), n = on ? Math.max(2, Math.round(L / 28)) : 0;
    while (f.dots.length < n) f.dots.push(el('circle', { r: 1.9, fill: '#fff', 'fill-opacity': .95 }, f.g));
    while (f.dots.length > n) f.dots.pop().remove();
    f.path.style.stroke = on ? color : 'var(--hair)';
    f.path.style.strokeWidth = on ? 3 : 1.4;
}
function tick(now) {
    var dt = Math.min(.05, (now - S.last) / 1000); S.last = now;
    S.flows.forEach(function (f) {
        if (!f.dots.length) return;
        var L = f.path.getTotalLength();
        f.t = (f.t + (9 + 36 * Math.min(1, f.kw / SPEED_REF_KW)) * dt) % L;
        f.dots.forEach(function (d, i) {
            var p = (f.t + i * L / f.dots.length) % L; if (f.rev) p = L - p;
            var pt = f.path.getPointAtLength(p), edge = Math.min(p, L - p);
            d.setAttribute('opacity', Math.min(1, edge / 10)); d.setAttribute('cx', pt.x); d.setAttribute('cy', pt.y);
        });
    });
    S.raf = requestAnimationFrame(tick);
}

function label(svg, x, y, anchor, chip) {
    var g = el('g', {}, svg), bg = chip ? el('rect', { rx: 9, fill: 'var(--paper)', 'fill-opacity': .88 }, g) : null;
    var v = el('text', { x: x, y: y, class: 'v', 'text-anchor': anchor }, g), l = el('text', { x: x, y: y + 16, class: 'l', 'text-anchor': anchor }, g);
    return { v: v, l: l, bg: bg };
}
function setL(o, kw, txt) {
    o.v.innerHTML = kw === null ? '–' : fmt(kw) + '<tspan class="u" dx="2">kW</tspan>';
    o.l.textContent = txt;
    if (o.bg) {
        var a = o.v.getBBox(), b = o.l.getBBox(), x = Math.min(a.x, b.x) - 8, y = a.y - 4;
        o.bg.setAttribute('x', x); o.bg.setAttribute('y', y);
        o.bg.setAttribute('width', Math.max(a.x + a.width, b.x + b.width) - x + 8); o.bg.setAttribute('height', b.y + b.height - y + 4);
    }
}

// ---------- izometrična scena (iz predloga B, brez avta) ----------
function build(svg) {
    var SZ = 22, OX = 176, OY = 96;
    function P(x, y, z) { z = z || 0; return [OX + (x - y) * SZ * 0.866, OY + (x + y) * SZ * 0.5 - z * SZ]; }
    function pts(a) { return a.map(function (p) { return P(p[0], p[1], p[2]).map(function (v) { return v.toFixed(1); }).join(','); }).join(' '); }
    function poly(a, fill, extra) { return el('polygon', Object.assign({ points: pts(a), fill: fill }, extra || {}), svg); }
    function box(x0, x1, y0, y1, z0, z1, top, left, right) {
        poly([[x0, y1, z0], [x1, y1, z0], [x1, y1, z1], [x0, y1, z1]], left);
        poly([[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]], right);
        poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], top);
    }
    var o = {};
    o.sky = el('rect', { x: 0, y: 0, width: 390, height: 340, rx: 18, class: 'sky', fill: 'var(--sky-day)' }, svg);
    o.sun = el('circle', { cx: 344, cy: 40, r: 14, fill: 'var(--sun)' }, svg);
    o.moon = el('path', { d: 'M351 30 A13 13 0 1 0 358 52 A10 10 0 1 1 351 30 Z', fill: 'var(--faint)' }, svg);
    var TX = 10, TY = 8, D = .35;
    poly([[0, 0, 0], [TX, 0, 0], [TX, TY, 0], [0, TY, 0]], 'var(--g-top)');
    poly([[0, TY, 0], [TX, TY, 0], [TX, TY, -D], [0, TY, -D]], 'var(--s-l)');
    poly([[TX, 0, 0], [TX, TY, 0], [TX, TY, -D], [TX, 0, -D]], 'var(--s-r)');
    poly([[3.6, 5.2, 0], [4.3, 5.2, 0], [4.3, TY, 0], [3.6, TY, 0]], 'var(--hair)'); // pot do vrat
    // drevo zadaj
    var tp = P(9.3, 7.2, 0);   // drevo spredaj desno (zadaj je baterija)
    el('rect', { x: tp[0] - 2, y: tp[1] - 22, width: 4, height: 22, fill: 'var(--s-l)' }, svg);
    el('circle', { cx: tp[0], cy: tp[1] - 32, r: 16, fill: 'var(--tree)' }, svg);
    el('path', { d: 'M' + tp[0] + ' ' + (tp[1] - 48) + ' a16 16 0 0 1 0 32 a11 16 0 0 0 0 -32', fill: 'var(--tree-d)' }, svg);
    // hiša
    var x0 = 1.5, x1 = 6.5, y0 = 1.2, y1 = 5.2, h = 2.85, rz = 4.55, yr = 3.2, ov = .28, gx = .62;
    poly([[x0, y1, 0], [x1 + .45, y1, 0], [x1 + .45, y0 + .3, 0], [x1, y0, 0]], '#000', { 'fill-opacity': .12 });
    poly([[x0, y1, 0], [x1, y1, 0], [x1, y1, h], [x0, y1, h]], 'var(--w-l)');
    poly([[x1, y0, 0], [x1, y1, 0], [x1, y1, h], [x1, yr, rz], [x1, y0, h]], 'var(--w-r)');
    poly([[x0 - gx, y1 + ov, h - .18], [x1 + gx, y1 + ov, h - .18], [x1 + gx, yr, rz], [x0 - gx, yr, rz]], 'var(--r-top)');
    poly([[x0 - gx, y1 + ov, h - .18], [x1 + gx, y1 + ov, h - .18], [x1 + gx, y1 + ov, h - .38], [x0 - gx, y1 + ov, h - .38]], 'var(--r-side)');
    poly([[x1 + gx, y1 + ov, h - .18], [x1 + gx, yr, rz], [x1 + gx, yr, rz - .2], [x1 + gx, y1 + ov, h - .38]], 'var(--r-side)');
    poly([[x1 + gx, yr, rz], [x1 + gx, y0 - ov, h - .18], [x1 + gx, y0 - ov, h - .38], [x1 + gx, yr, rz - .2]], 'var(--r-side)');
    o.pv = [];
    function slope(x, t) { return [x, y1 + ov - (y1 + ov - yr) * t, (h - .18) + (rz - (h - .18)) * t + .02]; }
    for (var r = 0; r < 2; r++) for (var c = 0; c < 4; c++) {
        var ta = .1 + r * .43, tb = ta + .37, xa = x0 + .2 + c * 1.17, xb = xa + 1.05;
        o.pv.push(poly([slope(xa, ta), slope(xb, ta), slope(xb, tb), slope(xa, tb)], 'var(--pv-on)', { stroke: 'var(--pv-line)', 'stroke-width': .8 }));
    }
    o.win = [];
    function wl(xa, xb, za, zb) { o.win.push(poly([[xa, y1, za], [xb, y1, za], [xb, y1, zb], [xa, y1, zb]], 'var(--win)', { class: 'win' })); }
    wl(1.9, 2.8, 1.0, 1.8); wl(5.2, 6.1, 1.0, 1.8);
    poly([[3.6, y1, 0], [4.3, y1, 0], [4.3, y1, 1.7], [3.6, y1, 1.7]], 'var(--door)');
    o.win.push(poly([[x1, 1.6, 1.0], [x1, 2.4, 1.0], [x1, 2.4, 1.8], [x1, 1.6, 1.8]], 'var(--win)', { class: 'win' }));
    var wires = el('g', {}, svg), parts = el('g', {}, svg);
    // velika baterija (omara HEE) desno od hiše, na mestu avta iz predloga B
    var bx0 = 7.4, bx1 = 9.6, by0 = 1.0, by1 = 3.9, bh = 2.5;
    poly([[bx0, by1, 0], [bx1 + .35, by1, 0], [bx1 + .35, by0 + .25, 0], [bx1, by0, 0]], '#000', { 'fill-opacity': .13 });
    box(bx0, bx1, by0, by1, 0, bh, 'var(--hair)', 'var(--w-l)', 'var(--w-r)');
    // vrata omare na desni strani
    [1.95, 2.95].forEach(function (yy) { var a1 = P(bx1, yy, .1), a2 = P(bx1, yy, bh - .1); el('line', { x1: a1[0], y1: a1[1], x2: a2[0], y2: a2[1], stroke: '#C4C9CE', 'stroke-width': 1 }, svg); });
    // rešetka zgoraj
    [7.8, 8.3, 8.8, 9.3].forEach(function (xx) { var a1 = P(xx, by0 + .2, bh), a2 = P(xx, by1 - .2, bh); el('line', { x1: a1[0], y1: a1[1], x2: a2[0], y2: a2[1], stroke: '#C4C9CE', 'stroke-width': 1 }, svg); });
    // merilnik napolnjenosti na sprednji strani
    poly([[bx0 + .25, by1, .3], [bx1 - .25, by1, .3], [bx1 - .25, by1, bh - .3], [bx0 + .25, by1, bh - .3]], '#EEF1F3', { stroke: '#C4C9CE', 'stroke-width': 1 });
    o.soc = poly([[bx0 + .3, by1, .35], [bx1 - .3, by1, .35], [bx1 - .3, by1, 1], [bx0 + .3, by1, 1]], 'var(--batt)');
    o.socSet = function (v) {
        var z = .35 + (bh - .7) * Math.max(0, Math.min(100, v || 0)) / 100;
        o.soc.setAttribute('points', pts([[bx0 + .3, by1, .35], [bx1 - .3, by1, .35], [bx1 - .3, by1, z], [bx0 + .3, by1, z]]));
    };
    // ikona strele na merilniku
    var bc = P((bx0 + bx1) / 2, by1, bh - .55);
    el('path', { d: 'M' + (bc[0] + 2) + ' ' + (bc[1] - 7) + ' l-6 8 h5 l-2 7 l7 -9 h-5 z', fill: '#fff', 'fill-opacity': .9 }, svg);
    // drog
    var a = P(.35, 7.5, 0), t = P(.35, 7.5, 5.2);
    el('line', { x1: a[0], y1: a[1], x2: t[0], y2: t[1], stroke: 'var(--s-l)', 'stroke-width': 3.4, 'stroke-linecap': 'round' }, svg);
    var c1 = P(.35, 6.9, 4.85), c2 = P(.35, 8.1, 4.85);
    el('line', { x1: c1[0], y1: c1[1], x2: c2[0], y2: c2[1], stroke: 'var(--s-l)', 'stroke-width': 2.4, 'stroke-linecap': 'round' }, svg);
    svg.appendChild(wires); svg.appendChild(parts);
    var ga = P(.35, 7.5, 4.85), gb = P(x0 + .3, y1, h - .55);
    var W = {
        grid: el('path', { d: 'M' + ga + ' Q ' + ((ga[0] + gb[0]) / 2) + ' ' + (Math.max(ga[1], gb[1]) + 14) + ' ' + gb, class: 'wire' }, wires),
        batt: el('path', { d: 'M' + P(8.5, 3.9, .04) + ' L' + P(8.5, 4.6, .04) + ' L' + P(6.5, 4.6, .04), class: 'wire' }, wires)
    };
    // sonce nima žice (kot v predlogu B): proizvodnjo kažejo obarvani paneli in sonce na nebu
    o.flows = { grid: particles(W.grid, parts), batt: particles(W.batt, parts) };
    var pb = P(9.6, 3.9, 0), ph = P(x1, y0, h), pg = P(.35, 7.5, 5.2);
    o.L = {
        sun: label(svg, 324, 36, 'end'),
        grid: label(svg, pg[0] + 10, pg[1] - 26, 'middle'),
        batt: label(svg, pb[0] + 14, pb[1] + 26, 'middle', true),
        house: label(svg, ph[0] + 24, ph[1] - 4, 'start')
    };
    return o;
}

// ---------- podatki -> scena ----------
function phase(sun) {
    var hr = new Date().getHours();
    if (ON(sun)) return 'day';
    return hr >= 6 && hr < 21 ? 'eve' : 'night';
}
function headline(grid) {
    if (grid === null) return 'Ni podatkov';
    if (grid < -ON_KW) return 'Oddajate <span class="hv">' + fmt(grid) + ' kW</span> v omrežje';
    if (grid > ON_KW) return 'Jemljete <span class="hv">' + fmt(grid) + ' kW</span> iz omrežja';
    return 'Objekt je samozadosten';
}
function subline(sun, batt) {
    var d = new Date(), t = ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2) + ' · ';
    if (ON(sun) && batt > ON_KW) return t + 'Sonce pokriva porabo, višek polni baterijo.';
    if (ON(sun)) return t + 'Sonce pomaga pokrivati porabo.';
    if (batt < -ON_KW) return t + 'Objekt napaja baterija, iz omrežja le ostanek.';
    if (batt > ON_KW) return t + 'Baterija se polni iz omrežja.';
    return t + 'Baterija miruje.';
}

function render() {
    var o = S.o; if (!o) return;
    var sun = latest(KEYS.sun), house = latest(KEYS.house), hee = latest(KEYS.batt), grid = latest(KEYS.grid), soc = latest(KEYS.soc);
    var batt = hee === null ? null : -hee;   // scena: batt > 0 = polnjenje
    var ph = phase(sun);
    o.sky.setAttribute('fill', 'var(--sky-' + ph + ')');
    o.sun.style.display = ON(sun) ? '' : 'none'; o.moon.style.display = ON(sun) ? 'none' : '';
    o.pv.forEach(function (p) { p.setAttribute('fill', ON(sun) ? 'var(--pv-on)' : 'var(--pv-off)'); p.setAttribute('stroke', ON(sun) ? 'var(--pv-line)' : 'var(--faint)'); });
    o.win.forEach(function (w) { w.setAttribute('fill', ph === 'day' ? 'var(--win)' : 'var(--lit)'); w.setAttribute('fill-opacity', ph === 'eve' ? .75 : 1); });
    o.socSet(soc);
    // barva žice: od kod pride energija
    var battIn = ON(sun) ? 'sun' : 'grid';
    setP(o.flows.grid, grid, grid !== null && grid < 0, grid !== null && grid < 0 ? COL[ON(sun) ? 'sun' : 'batt'] : COL.grid);
    setP(o.flows.batt, batt, batt !== null && batt > 0, batt !== null && batt < 0 ? COL.batt : COL[battIn]);
    setL(o.L.sun, sun, ON(sun) ? 'sonce' : 'sonce, noč');
    setL(o.L.batt, batt === null ? null : Math.abs(batt), 'baterija' + (soc === null ? '' : ' ' + Math.round(soc) + ' %'));
    setL(o.L.house, house, 'objekt');
    // omrežje: moč (absolutna) + smer
    setL(o.L.grid, grid === null ? null : Math.abs(grid),
        grid !== null && grid < -ON_KW ? '↑ v omrežje' : grid !== null && grid > ON_KW ? '↓ iz omrežja' : 'omrežje');
    // naslov ("Jemljete … kW iz omrežja") in podnaslov sta odstranjena (David 2026-11-25)
}

self.onInit = function () {
    S.o = build($el('hisoSvg'));
    self.onResize();
    render();
    S.last = performance.now();
    if (!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches)) S.raf = requestAnimationFrame(tick);
};
self.onDataUpdated = function () { render(); };
self.onResize = function () {
    var w = self.ctx.width || self.ctx.$container[0].clientWidth;
    $el('hiso').classList.toggle('narrow', w < NARROW_PX);
};
self.onDestroy = function () { if (S.raf) cancelAnimationFrame(S.raf); S.raf = null; S.flows = []; };
