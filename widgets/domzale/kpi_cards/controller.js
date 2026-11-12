// 4 kartice Domžale: omrežje (P3), sonce, baterija + SOC, stanje EnergyManagerja.
// Aliasi kot pri toku energije: "P3", "P3 rezerva", "Sonce", "Baterija", "EnergyManager".

var STALE_MS = 60 * 1000;
var NARROW_PX = 560;
var SOLAR_RATED_KW = 399.6;   // 4 x SolarEdge 99,9 kW

var STATE_NAMES = {
  CHARGE_FROM_PV: 'Polnjenje iz sonca',
  CHARGE_FROM_GRID: 'Polnjenje iz omrežja',
  DISCHARGE_TO_GRID: 'Praznjenje v omrežje',
  DISCHARGE_TO_LOAD: 'Praznjenje za porabo',
  ZERO_EXPORT: 'Brez oddaje (zero export)',
  IDLE: 'Mirovanje'
};

function $el(id) {
  return self.ctx.$container[0].querySelector('#' + id);
}

function latest(aliasName, keyName) {
  var list = self.ctx.data || [];
  for (var i = 0; i < list.length; i++) {
    var d = list[i];
    if (d.datasource && d.datasource.aliasName === aliasName && d.dataKey && d.dataKey.name === keyName) {
      if (!d.data || !d.data.length) return null;
      var p = d.data[d.data.length - 1];
      if (p[1] === null || p[1] === '') return null;
      return { ts: p[0], value: p[1] };
    }
  }
  return null;
}

function num(p) {
  var v = p ? Number(p.value) : NaN;
  return isNaN(v) ? null : v;
}

function fresh(p) {
  return p && Date.now() - p.ts < STALE_MS;
}

function kw(v) {
  var a = Math.abs(v);
  return (a >= 100 ? a.toFixed(0) : a.toFixed(1)).replace('.', ',') + ' kW';
}

function setText(id, text, cls) {
  var el = $el(id);
  if (!el) return;
  el.textContent = text;
  el.classList.remove('warn', 'ok');
  if (cls) el.classList.add(cls);
}

function fitToWidget() {
  var w = self.ctx.width || self.ctx.$container[0].clientWidth;
  $el('kpiGrid').classList.toggle('narrow', w < NARROW_PX);
}

self.onInit = function () {
  fitToWidget();
  self.onDataUpdated();
};

self.onResize = function () {
  fitToWidget();
};

self.onDataUpdated = function () {
  // Omrežje: glavni DLMS, če zastari -> El Net
  var main = latest('P3', 'power_active_total[kW]');
  var backup = latest('P3 rezerva', 'power_active_total[kW]');
  var useBackup = !fresh(main) && fresh(backup);
  var gp = useBackup ? backup : main;
  var g = num(gp);
  if (g === null) {
    setText('kGrid', '--');
    setText('kGridSub', 'ni podatka', 'warn');
  } else {
    setText('kGrid', kw(g));
    var sub = Math.abs(g) < 0.5 ? 'brez pretoka' : g > 0 ? 'odjem iz omrežja' : 'oddaja v omrežje';
    if (useBackup) setText('kGridSub', sub + ' · rezervni števec', 'warn');
    else if (!fresh(gp)) setText('kGridSub', sub + ' · zastarelo', 'warn');
    else setText('kGridSub', sub);
  }

  // Sonce: moč + delež nazivne moči
  var s = num(latest('Sonce', 'active_power_total[kW]'));
  // agregat javi nazivno moč samo razsmernikov, ki so v komunikaciji -> primerjamo s fiksno 4 x 99,9 kW
  var rated = num(latest('Sonce', 'inverters_rated_power[kW]'));
  var faults = num(latest('Sonce', 'devices_in_comm_fault_state[]'));
  setText('kSolar', s === null ? '--' : kw(s));
  if (rated !== null && rated < SOLAR_RATED_KW - 1) {
    setText('kSolarSub', 'brez povezave: ' + Math.round((SOLAR_RATED_KW - rated) / 99.9) + ' od 4 razsmernikov', 'warn');
  } else if (faults) {
    setText('kSolarSub', 'napaka komunikacije: ' + faults + ' razsmernik(ov)', 'warn');
  } else {
    setText('kSolarSub', s === null ? '' : Math.round(100 * s / SOLAR_RATED_KW) + ' % od 400 kW');
  }

  // Baterija: moč, smer, SOC
  var b = num(latest('Baterija', 'active_power_total[kW]'));
  var soc = num(latest('Baterija', 'SOC[%]'));
  setText('kBat', b === null ? '--' : kw(b));
  var dir = b === null ? '' : Math.abs(b) < 0.5 ? 'mirovanje' : b > 0 ? 'praznjenje' : 'polnjenje';
  setText('kBatSub', (dir ? dir + ' · ' : '') + (soc === null ? 'SOC --' : 'SOC ' + soc.toFixed(0) + ' %'));
  var fill = $el('kSocFill');
  if (fill) fill.style.width = (soc === null ? 0 : Math.max(0, Math.min(100, soc))) + '%';

  // EnergyManager: stanje, cena, napake
  var st = latest('EnergyManager', 'effective_state') || latest('EnergyManager', 'state');
  var running = latest('EnergyManager', 'running');
  var err = num(latest('EnergyManager', 'error'));
  var price = num(latest('EnergyManager', 'current_price[EUR_MWh]'));
  var stateText = st ? (STATE_NAMES[st.value] || String(st.value)) : '--';
  var stopped = running && String(running.value) === 'false';
  setText('kEm', stopped ? 'Ustavljen' : stateText, stopped ? 'warn' : null);
  var parts = [];
  if (price !== null) parts.push(price.toFixed(0) + ' EUR/MWh');
  if (err) parts.push('napaka ' + err);
  else if (st && !fresh(st)) parts.push('zastarelo');
  else if (st) parts.push('brez napak');
  setText('kEmSub', parts.join(' · '), err || (st && !fresh(st)) ? 'warn' : null);
};

self.onDestroy = function () {
};
