// html front (Marsigroup) – kopija html_front_copy s ključi naprave Marsigroup, brez avta.
// Hiša je v sredini, ostala vozlišča (baterija, sonce, omrežje) okoli nje.
//   P_HEE_kW     baterija: + praznjenje (proti hiši), − polnjenje
//   P_SE_kW      sončna elektrarna
//   P_prag_kW    omrežje na pragu: + odjem (proti hiši), − oddaja
//   P_objekt_kW  poraba objekta (izmerjena, ne izračunana)
var HOUSE_KEY = 'P_objekt_kW';
var nodesConfig = [
  { id: 'battery', label: 'Baterija', img: '/api/images/public/tNTV4cILZn7U50SgYFbH5LAbnT7Bgjn4', enabled: true, alwaysShow: true, dataKey: 'P_HEE_kW' },
  { id: 'solar', label: 'Sončni paneli', img: '/api/images/public/YupXiFBu5qfIdPhvq2R7H0hDc9hl32LR', enabled: true, dataKey: 'P_SE_kW' },
  { id: 'grid', label: 'Omrežje', img: '/api/images/public/IuCyv5mBKPC0dyZdce6eq3lnKdVkN9Qc', enabled: true, dataKey: 'P_prag_kW' }
];

var HOUSE = { x: 400, y: 290 };   // Marsigroup: hiša nekoliko nižje, da je slika navpično uravnotežena
var RX = 260;
var RY = 165;

// Marsigroup: omrežje levo in baterija desno v višini hiše, sonce nad hišo (simetrično)
var FIXED_POSITIONS = {
  solar: { x: 400, y: 80 },
  grid: { x: 130, y: 290 },
  battery: { x: 670, y: 290 }
};

var lastActiveKey = null; // za zaznavo sprememb nabora vozlišč

function $el(id) {
  return self.ctx.$container[0].querySelector('#' + id);
}

function hasKey(name) {
  var data = self.ctx.data || [];
  return data.some(function (d) {
    return d.dataKey && d.dataKey.name === name;
  });
}

function getAvailableNodes() {
  return nodesConfig.filter(function (node) {
    if (!node.enabled) return false;
    if (node.alwaysShow) return true;
    return !!node.dataKey && hasKey(node.dataKey);
  });
}

function layoutNodes(active) {
  var container = $el('hubWidget');
  var svg = $el('linesSvg');

  container.querySelectorAll('.node:not(#node-house)').forEach(function (n) { n.remove(); });
  svg.querySelectorAll('path').forEach(function (p) { p.remove(); });

  var count = active.length;

  var allFixed = active.every(function (n) {
    return FIXED_POSITIONS.hasOwnProperty(n.id);
  });
  var useFixed = allFixed && count >= 3;

  active.forEach(function (node, i) {
    var x, y;

    if (useFixed) {
      x = FIXED_POSITIONS[node.id].x;
      y = FIXED_POSITIONS[node.id].y;
    } else if (count === 1) {
      x = FIXED_POSITIONS[node.id] ? FIXED_POSITIONS[node.id].x : HOUSE.x + RX;
      y = HOUSE.y;
    } else if (count === 2) {
      x = HOUSE.x + (i === 0 ? -RX : RX);
      y = HOUSE.y;
    } else {
      var angle = (-135 + i * (360 / count)) * Math.PI / 180;
      x = HOUSE.x + RX * Math.cos(angle);
      y = HOUSE.y + RY * Math.sin(angle);
    }

    var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('id', 'conn-' + node.id);
    path.setAttribute('class', 'connection idle');
    path.setAttribute('d', 'M ' + HOUSE.x + ' ' + HOUSE.y + ' L ' + x + ' ' + y);
    svg.appendChild(path);

    var div = document.createElement('div');
    div.className = 'node';
    div.id = 'node-' + node.id;
    div.title = node.label;
    div.style.left = (x / 8) + '%';
    div.style.top = (y / 5) + '%';
    div.innerHTML =
      '<div class="circle"><img src="' + node.img + '" alt="' + node.id + '" /></div>' +
      '<div class="value-label zero">' + (node.dataKey && hasKey(node.dataKey) ? '-- kW' : '') + '</div>';
    container.appendChild(div);
  });
}

function ensureLayout() {
  var active = getAvailableNodes();
  var key = active.map(function (n) { return n.id; }).sort().join(',');

  if (key !== lastActiveKey) {
    layoutNodes(active);
    lastActiveKey = key;
  }

  return active;
}

// Največji 8:5 pravokotnik, ki gre v widget; flex v .hub-wrap ga centrira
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
  hub.style.fontSize = Math.max(10, hubW * 0.017) + 'px';
}

self.onInit = function () {
  fitToWidget();
  ensureLayout();
  self.onDataUpdated();
};

self.onResize = function () {
  fitToWidget();
};

self.onDataUpdated = function () {
  function getLatestValue(dataKeyName) {
    var ds = (self.ctx.data || []).find(function (d) {
      return d.dataKey && d.dataKey.name === dataKeyName;
    });
    if (!ds || !ds.data || !ds.data.length) return null;
    return Number(ds.data[ds.data.length - 1][1]);
  }

  function applyState(nodeId, value) {
    var el = $el('conn-' + nodeId);
    var nodeDiv = $el('node-' + nodeId);
    var labelEl = nodeDiv ? nodeDiv.querySelector('.value-label') : null;

    if (value === null || isNaN(value)) return;

    if (el) {
      el.classList.remove('idle', 'flow-in', 'flow-out');
      if (value < 0) el.classList.add('flow-out');
      else if (value > 0) el.classList.add('flow-in');
      else el.classList.add('idle');
    }

    if (labelEl) {
      labelEl.classList.remove('positive', 'negative', 'zero');
      labelEl.classList.add(value < 0 ? 'negative' : value > 0 ? 'positive' : 'zero');
      labelEl.textContent = value.toFixed(1) + ' kW';
    }
  }

  ensureLayout(); // ne bo na novo izrisal, če se nabor vozlišč ni spremenil

  nodesConfig.forEach(function (node) {
    applyState(node.id, getLatestValue(node.dataKey));
  });
  applyState('house', getLatestValue(HOUSE_KEY));
};

self.onDestroy = function () {
};
