// Tok energije Domžale: Omrežje (P3) -> Objekt, Sonce, Baterija (+SOC).
// Vir podatkov = aliasi na dashboardu (ime aliasa določa vlogo):
//   "P3"          power_active_total[kW]  glavni števec omrežja (DLMS), + odjem, - oddaja
//   "P3 rezerva"  power_active_total[kW]  rezervni števec (El Net), uporabi se, če glavni zastari
//   "P2"          power_active_total[kW]  priklop sonca + baterij (DLMS)
//   "P2 rezerva"  power_active_total[kW]  rezervni števec P2 (El Net)
//   "Sonce"       active_power_total[kW]  vsota SolarEdge
//   "Baterija"    active_power_total[kW]  vsota baterij (- polnjenje, + praznjenje), SOC[%]
// Poraba objekta = P3 - P2 (oba merita odjem kot +). Če P2 ni, poraba = P3 + sonce + baterija.

var STALE_MS = 60 * 1000;   // starejši podatek štejemo za zastarel -> rezervni števec
var IDLE_KW = 0.5;          // pod to mejo črta miruje

var IMG = {
  house: '/api/images/public/xAy7JC8yRlOviTLfiAhDPQNIGe2acSgM',
  grid: '/api/images/public/IuCyv5mBKPC0dyZdce6eq3lnKdVkN9Qc',
  solar: '/api/images/public/YupXiFBu5qfIdPhvq2R7H0hDc9hl32LR',
  battery: '/api/images/public/tNTV4cILZn7U50SgYFbH5LAbnT7Bgjn4'
};

// Koordinate v sistemu viewBox 800x500
var HOUSE = { x: 400, y: 215 };
var NODES = [
  { id: 'grid', name: 'Omrežje (P3)', x: 110, y: 215, color: '#1565c0' },
  { id: 'solar', name: 'Sonce', x: 690, y: 85, color: '#f5a800' },
  { id: 'battery', name: 'Baterija', x: 690, y: 345, color: '#2e7d32' }
];

function $el(id) {
  return self.ctx.$container[0].querySelector('#' + id);
}

// Zadnja vrednost {ts, value} za alias + ključ (ali null)
function latest(aliasName, keyName) {
  var list = self.ctx.data || [];
  for (var i = 0; i < list.length; i++) {
    var d = list[i];
    if (d.datasource && d.datasource.aliasName === aliasName && d.dataKey && d.dataKey.name === keyName) {
      if (!d.data || !d.data.length) return null;
      var p = d.data[d.data.length - 1];
      var v = Number(p[1]);
      if (p[1] === null || p[1] === '' || isNaN(v)) return null;
      return { ts: p[0], value: v };
    }
  }
  return null;
}

function fresh(p) {
  return p && Date.now() - p.ts < STALE_MS;
}

// Glavni števec, če je svež, sicer rezerva (če je sveža), sicer karkoli imamo
function meter(main, backup) {
  var a = latest(main, 'power_active_total[kW]');
  var b = latest(backup, 'power_active_total[kW]');
  if (fresh(a)) return { value: a.value, backup: false };
  if (fresh(b)) return { value: b.value, backup: true };
  if (a) return { value: a.value, backup: false, stale: true };
  if (b) return { value: b.value, backup: true, stale: true };
  return null;
}

function fmt(v) {
  var a = Math.abs(v);
  return (a >= 100 ? a.toFixed(0) : a.toFixed(1)).replace('.', ',') + ' kW';
}

function buildLayout() {
  var hub = $el('hubWidget');
  var svg = $el('linesSvg');
  NODES.forEach(function (n) {
    var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('id', 'conn-' + n.id);
    path.setAttribute('class', 'connection idle');
    path.setAttribute('style', 'stroke:' + n.color);
    path.setAttribute('d', 'M ' + HOUSE.x + ' ' + HOUSE.y + ' L ' + n.x + ' ' + n.y);
    svg.appendChild(path);
  });
  NODES.concat([{ id: 'house', name: 'Objekt (poraba)', x: HOUSE.x, y: HOUSE.y }]).forEach(function (n) {
    var div = document.createElement('div');
    div.className = 'node' + (n.id === 'house' ? ' house' : '');
    div.id = 'node-' + n.id;
    div.style.left = (n.x / 8) + '%';
    div.style.top = (n.y / 5) + '%';
    div.innerHTML =
      '<div class="circle"><img src="' + IMG[n.id] + '" alt="' + n.id + '"/></div>' +
      '<div class="node-text"><div class="node-name">' + n.name + '</div>' +
      '<div class="node-value">-- kW</div><div class="node-sub"></div></div>';
    hub.appendChild(div);
  });
}

// Največji 8:5 pravokotnik, ki gre v widget
function fitToWidget() {
  var wrap = $el('hubWrap');
  var hub = $el('hubWidget');
  if (!wrap || !hub) return;
  var w = self.ctx.width || wrap.clientWidth;
  var h = self.ctx.height || wrap.clientHeight;
  if (!w || !h) return;
  wrap.style.height = h + 'px';
  var hubW = Math.min(w, h * 8 / 5);
  hub.style.width = hubW + 'px';
  hub.style.height = (hubW * 5 / 8) + 'px';
  hub.style.fontSize = Math.max(10, hubW * 0.024) + 'px';
}

// towardHouse: true = energija teče proti objektu, null = mirovanje
function setNode(id, value, towardHouse, sub, warn) {
  var path = $el('conn-' + id);
  var node = $el('node-' + id);
  if (path) {
    path.classList.remove('idle', 'flow-in', 'flow-out');
    path.classList.add(towardHouse === null ? 'idle' : towardHouse ? 'flow-in' : 'flow-out');
  }
  if (node) {
    node.querySelector('.node-value').textContent = value === null ? '-- kW' : fmt(value);
    var s = node.querySelector('.node-sub');
    s.textContent = sub || '';
    s.classList.toggle('warn', !!warn);
  }
}

function direction(v) {
  if (v === null || Math.abs(v) < IDLE_KW) return null;
  return v > 0;
}

self.onInit = function () {
  buildLayout();
  fitToWidget();
  self.onDataUpdated();
};

self.onResize = function () {
  fitToWidget();
};

self.onDataUpdated = function () {
  var grid = meter('P3', 'P3 rezerva');
  var local = meter('P2', 'P2 rezerva');
  var solar = latest('Sonce', 'active_power_total[kW]');
  var bat = latest('Baterija', 'active_power_total[kW]');
  var soc = latest('Baterija', 'SOC[%]');

  var g = grid ? grid.value : null;
  var gSub = g === null ? 'ni podatka' : Math.abs(g) < IDLE_KW ? '' : g > 0 ? 'odjem' : 'oddaja';
  if (grid && grid.backup) gSub += (gSub ? ' · ' : '') + 'rezervni števec';
  if (grid && grid.stale) gSub += (gSub ? ' · ' : '') + 'zastarelo';
  setNode('grid', g, direction(g), gSub, grid && (grid.backup || grid.stale));

  var s = solar ? solar.value : null;
  setNode('solar', s, direction(s), '', false);

  var b = bat ? bat.value : null;
  var bSub = soc ? 'SOC ' + soc.value.toFixed(0) + ' %' : '';
  if (b !== null && Math.abs(b) >= IDLE_KW) bSub = (b > 0 ? 'praznjenje' : 'polnjenje') + (bSub ? ' · ' + bSub : '');
  setNode('battery', b, direction(b), bSub, false);

  var house = null;
  if (g !== null && local) house = g - local.value;
  else if (g !== null) house = g + (s || 0) + (b || 0);
  setNode('house', house, null, '', false);
};

self.onDestroy = function () {
};
