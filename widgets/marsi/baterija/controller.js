// Kartica Baterija (Marsigroup): moč baterije, smer (polnjenje/praznjenje/mirovanje) in SOC.
// Videz kot kartica "Baterija" v domzale_kpi_cards (dashboard Intersocks - obracun).
//   P_HEE_kW  moč baterije: + praznjenje, − polnjenje
//   HEE_SOC   napolnjenost [%]

var POWER_KEY = 'P_HEE_kW';
var SOC_KEY = 'HEE_SOC';
var IDLE_KW = 0.5;
var STALE_MS = 5 * 60 * 1000;   // starejši podatek je označen kot zastarel

function $el(id) { return self.ctx.$container[0].querySelector('#' + id); }

function latest(key) {
    var list = self.ctx.data || [];
    for (var i = 0; i < list.length; i++) {
        var d = list[i];
        if (d.dataKey && d.dataKey.name === key && d.data && d.data.length) {
            var p = d.data[d.data.length - 1], v = Number(p[1]);
            return p[1] === null || p[1] === '' || isNaN(v) ? null : { ts: p[0], value: v };
        }
    }
    return null;
}

function kw(v) {
    var a = Math.abs(v);
    return (a >= 100 ? a.toFixed(0) : a.toFixed(1)).replace('.', ',') + ' kW';
}

self.onInit = function () { self.onDataUpdated(); };

self.onDataUpdated = function () {
    var p = latest(POWER_KEY), s = latest(SOC_KEY);
    var b = p ? p.value : null, soc = s ? s.value : null;
    $el('batValue').textContent = b === null ? '--' : kw(b);
    var dir = b === null ? '' : Math.abs(b) < IDLE_KW ? 'mirovanje' : b > 0 ? 'praznjenje' : 'polnjenje';
    var stale = p && Date.now() - p.ts > STALE_MS;
    var sub = $el('batSub');
    sub.textContent = (dir ? dir + ' · ' : '') + (soc === null ? 'SOC --' : 'SOC ' + soc.toFixed(0) + ' %') + (stale ? ' · zastarelo' : '');
    sub.classList.toggle('warn', !!stale);
    $el('batSocFill').style.width = (soc === null ? 0 : Math.max(0, Math.min(100, soc))) + '%';
};

self.onResize = function () {};
self.onDestroy = function () {};
