// Obračun Domžale: prevzeta / oddana energija za izbrano obdobje.
// Energija = razlika števca energije [kWh] (zadnja - prva vrednost v obdobju), ne seštevek moči,
// zato je rezultat pravilen tudi, če kak podatek manjka.
// Konica = največja 15-min povprečna moč (razlika števca v 15 min x 4).
// Aliasi: "P3", "P3 rezerva", "P2", "Sonce G1".."G4", "Baterija U1".."U4" (datasource služi le za ID naprave).
// Sonce in baterije seštejemo po posameznih napravah: števec agregata (SolarEdgeAgg) pade, ko kakšen
// razsmernik izpade iz komunikacije, zato razlika agregata ni zanesljiva.

var SOLAR_ALIASES = ['Sonce G1', 'Sonce G2', 'Sonce G3', 'Sonce G4'];
var BATTERY_ALIASES = ['Baterija U1', 'Baterija U2', 'Baterija U3', 'Baterija U4'];

var BUCKET_MS = 15 * 60 * 1000;
// TB dovoli največ 700 intervalov na poizvedbo -> po 6 dni (576 x 15 min)
var CHUNK_MS = 6 * 24 * 3600 * 1000;
var DAY_MS = 24 * 3600 * 1000;
var NARROW_PX = 560;

var METERS = {
  P3: {
    alias: 'P3', name: 'P3 – glavni števec (DLMS)',
    imp: 'import_active_energy_total[kWh]', exp: 'export_active_energy_total[kWh]',
    impT: ['import_active_energy_t1[kWh]', 'import_active_energy_t2[kWh]'],
    expT: ['export_active_energy_t1[kWh]', 'export_active_energy_t2[kWh]']
  },
  P3r: {
    alias: 'P3 rezerva', name: 'P3 – rezervni števec (El Net)',
    imp: 'import_active_energy_total[kWh]', exp: 'export_active_energy_total[kWh]'
  },
  P2: {
    alias: 'P2', name: 'P2 – sonce + baterije (DLMS)',
    imp: 'import_active_energy_total[kWh]', exp: 'export_active_energy_total[kWh]',
    impT: ['import_active_energy_t1[kWh]', 'import_active_energy_t2[kWh]'],
    expT: ['export_active_energy_t1[kWh]', 'export_active_energy_t2[kWh]']
  }
};

var MONTHS = ['jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'avg', 'sep', 'okt', 'nov', 'dec'];

var state = { type: 'month', start: null, end: null, meter: 'P3', demo: false };
var chart = null;
var loadSeq = 0;
var lastResult = null;

function $el(id) {
  return self.ctx.$container[0].querySelector('#' + id);
}

function entityOf(aliasName) {
  var list = self.ctx.datasources || [];
  for (var i = 0; i < list.length; i++) {
    if (list[i].aliasName === aliasName && list[i].entityId) return list[i];
  }
  return null;
}

function httpGet(url) {
  return new Promise(function (resolve, reject) {
    self.ctx.http.get(url).subscribe(resolve, reject);
  });
}

function tsUrl(ds, keys, startTs, endTs, extra) {
  return '/api/plugins/telemetry/' + ds.entityType + '/' + ds.entityId + '/values/timeseries' +
    '?keys=' + encodeURIComponent(keys.join(',')) + '&startTs=' + startTs + '&endTs=' + endTs + extra;
}

// ---------- branje podatkov ----------

// Prva in zadnja vrednost vsakega ključa v [startTs, endTs) -> {key: {first:{ts,v}, last:{ts,v}}}
function firstLast(aliasName, keys, startTs, endTs) {
  var ds = entityOf(aliasName);
  if (!ds || !keys.length) return Promise.resolve({});
  var q = function (order) {
    return httpGet(tsUrl(ds, keys, startTs, endTs - 1, '&limit=1&agg=NONE&orderBy=' + order + '&useStrictDataTypes=true'));
  };
  return Promise.all([q('ASC'), q('DESC')]).then(function (r) {
    var out = {};
    keys.forEach(function (k) {
      var a = (r[0][k] || [])[0], b = (r[1][k] || [])[0];
      if (a && b) out[k] = { first: { ts: a.ts, v: Number(a.value) }, last: { ts: b.ts, v: Number(b.value) } };
    });
    return out;
  });
}

// Vsota razlik ključa po več napravah -> {key: kWh ali null}
function sumDeltas(aliases, keys, startTs, endTs) {
  return Promise.all(aliases.map(function (a) { return firstLast(a, keys, startTs, endTs); })).then(function (list) {
    var out = {};
    keys.forEach(function (k) {
      out[k] = null;
      list.forEach(function (fl) {
        var d = delta(fl, k);
        if (d !== null) out[k] = (out[k] || 0) + d;
      });
    });
    return out;
  });
}

// MAX števca na 15-min interval -> {key: {začetekIntervala: vrednost}}
function bucketMax(aliasName, keys, startTs, endTs) {
  var ds = entityOf(aliasName);
  if (!ds) return Promise.resolve({});
  var calls = [];
  for (var s = startTs; s < endTs; s += CHUNK_MS) {
    var e = Math.min(endTs, s + CHUNK_MS);
    calls.push(httpGet(tsUrl(ds, keys, s, e, '&interval=' + BUCKET_MS + '&agg=MAX&limit=50000&useStrictDataTypes=true'))
      .then(function (s0) {
        return function (res) { return { s: s0, res: res }; };
      }(s)));
  }
  return Promise.all(calls).then(function (parts) {
    var out = {};
    keys.forEach(function (k) { out[k] = {}; });
    parts.forEach(function (p) {
      keys.forEach(function (k) {
        (p.res[k] || []).forEach(function (pt) {
          var b = p.s + Math.floor((pt.ts - p.s) / BUCKET_MS) * BUCKET_MS;
          out[k][b] = Number(pt.value);
        });
      });
    });
    return out;
  });
}

// Iz MAX po intervalih -> energija po intervalih + konica.
// Konico štejemo samo, ko je prejšnji interval neposredno pred tem (sicer bi luknja napihnila vrednost).
function intervalEnergy(maxByBucket, first) {
  var keys = Object.keys(maxByBucket).map(Number).sort(function (a, b) { return a - b; });
  var prev = first ? first.v : null;
  var prevB = first ? Math.floor(first.ts / BUCKET_MS) * BUCKET_MS - BUCKET_MS : null;
  var energy = {}, peak = null;
  keys.forEach(function (b) {
    var v = maxByBucket[b];
    if (prev === null) { prev = v; prevB = b; return; }
    var d = Math.max(0, v - prev);
    energy[b] = d;
    if (b - prevB === BUCKET_MS && (!peak || d * 4 > peak.kw)) peak = { kw: d * 4, ts: b };
    prev = v;
    prevB = b;
  });
  return { energy: energy, peak: peak };
}

// ---------- demo: simulirani podatki ----------
// Samo za predogled izgleda (gumb "Demo"): izmišljen profil porabe, sonca in baterije na 15 min.
// Vrne iste oblike kot pravo branje: [firstLast števca, MAX po intervalih, sonce, baterije].

function rnd(ts, salt) {
  var x = Math.sin(ts / BUCKET_MS * 12.9898 + salt * 78.233) * 43758.5453;
  return x - Math.floor(x);
}

var DEMO_SUN = [0.25, 0.35, 0.5, 0.65, 0.75, 0.8, 0.8, 0.7, 0.55, 0.4, 0.25, 0.2];  // delež 400 kW po mesecih

function simulate(m, startTs, endTs) {
  var keys = [m.imp, m.exp].concat(m.impT || [], m.expT || []);
  var c = {};
  keys.forEach(function (k) { c[k] = 1000 + Math.round(rnd(k.length, 1) * 5000); });
  var fl = {}, bm = {};
  keys.forEach(function (k) { fl[k] = { first: { ts: startTs, v: c[k] } }; });
  bm[m.imp] = {};
  bm[m.exp] = {};
  var solarKwh = 0, batIn = 0, batOut = 0;
  for (var b = startTs; b < endTs; b += BUCKET_MS) {
    var d = new Date(b);
    var h = d.getHours() + d.getMinutes() / 60;
    var weekend = d.getDay() === 0 || d.getDay() === 6;
    var day = h >= 6 && h < 22;
    var load = weekend ? 110 + 40 * rnd(b, 2) : day ? 280 + 70 * Math.sin((h - 6) / 16 * Math.PI) + 50 * (rnd(b, 2) - 0.5) : 140 + 20 * rnd(b, 2);
    var cloud = 0.4 + 0.6 * rnd(Math.floor(b / DAY_MS), 3);
    var solar = h > 6 && h < 19 ? 400 * DEMO_SUN[d.getMonth()] * cloud * Math.sin((h - 6) / 13 * Math.PI) : 0;
    // polnjenje iz viška sonca ali ponoči iz omrežja (MT); praznjenje zvečer, ob vikendih v omrežje
    var charge = Math.min(100, Math.max(0, solar - load * 0.8)) || (h >= 1 && h < 4 ? 100 : 0);
    var discharge = h >= 17 && h < 20 ? (weekend ? 250 : 100) : 0;
    var p2 = -solar + charge - discharge + 2;            // priklop sonca + baterij (+ odjem)
    var net = m.alias === 'P2' ? p2 : load + p2;          // P3 = poraba + P2
    var imp = Math.max(net, 0) / 4, exp = Math.max(-net, 0) / 4;
    var vt = !weekend && day;
    c[m.imp] += imp;
    c[m.exp] += exp;
    if (m.impT) {
      c[m.impT[vt ? 0 : 1]] += imp;
      c[m.expT[vt ? 0 : 1]] += exp;
    }
    bm[m.imp][b] = c[m.imp];
    bm[m.exp][b] = c[m.exp];
    solarKwh += solar / 4;
    batIn += charge / 4;
    batOut += discharge / 4;
  }
  keys.forEach(function (k) { fl[k].last = { ts: endTs, v: c[k] }; });
  return [fl, bm, { 'exported_active_energy[kWh]': solarKwh },
    { 'imported_activ_energy[kWh]': batIn, 'exported_activ_energy[kWh]': batOut }];
}

// ---------- obdobja ----------

function startOfDay(d) {
  var x = new Date(d);
  x.setHours(0, 0, 0, 0);
  return x;
}

function addMonths(d, n) {
  var x = new Date(d);
  x.setMonth(x.getMonth() + n);
  return x;
}

function addDays(d, n) {
  var x = new Date(d);
  x.setDate(x.getDate() + n);
  return x;
}

function setPeriod(type) {
  var today = startOfDay(new Date());
  state.type = type;
  if (type === 'today') { state.start = today; state.end = addDays(today, 1); }
  else if (type === 'yesterday') { state.start = addDays(today, -1); state.end = today; }
  else if (type === 'week') { state.start = addDays(today, -((today.getDay() + 6) % 7)); state.end = addDays(state.start, 7); }
  else if (type === 'month') { state.start = new Date(today.getFullYear(), today.getMonth(), 1); state.end = addMonths(state.start, 1); }
  else if (type === 'lastmonth') { state.end = new Date(today.getFullYear(), today.getMonth(), 1); state.start = addMonths(state.end, -1); }
  else if (type === 'year') { state.start = new Date(today.getFullYear(), 0, 1); state.end = new Date(today.getFullYear() + 1, 0, 1); }
}

function shift(dir) {
  var t = state.type;
  if (t === 'today' || t === 'yesterday') { state.start = addDays(state.start, dir); state.end = addDays(state.end, dir); }
  else if (t === 'week') { state.start = addDays(state.start, 7 * dir); state.end = addDays(state.end, 7 * dir); }
  else if (t === 'month' || t === 'lastmonth') { state.start = addMonths(state.start, dir); state.end = addMonths(state.start, 1); }
  else if (t === 'year') { state.start = new Date(state.start.getFullYear() + dir, 0, 1); state.end = new Date(state.start.getFullYear() + 1, 0, 1); }
  else {
    var days = Math.round((state.end - state.start) / DAY_MS);
    state.start = addDays(state.start, days * dir);
    state.end = addDays(state.end, days * dir);
  }
}

function dmy(d) {
  return d.getDate() + '. ' + (d.getMonth() + 1) + '. ' + d.getFullYear();
}

function isoDate(d) {
  return d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2) + '-' + ('0' + d.getDate()).slice(-2);
}

function rangeText() {
  var last = addDays(state.end, -1);
  if (state.end - state.start <= DAY_MS + 3600 * 1000) return dmy(state.start);
  if (state.start.getDate() === 1 && state.end.getDate() === 1) {
    var months = (state.end.getFullYear() - state.start.getFullYear()) * 12 + state.end.getMonth() - state.start.getMonth();
    if (months === 1) return MONTHS[state.start.getMonth()] + ' ' + state.start.getFullYear();
    if (months === 12 && state.start.getMonth() === 0) return 'leto ' + state.start.getFullYear();
  }
  return dmy(state.start) + ' – ' + dmy(last);
}

// Skupine za stolpce: ure (do 2 dni), dnevi (do ~3 mesece), sicer meseci
function groupOf(ts) {
  var span = state.end - state.start;
  var d = new Date(ts);
  if (span <= 2 * DAY_MS + 3600 * 1000) {
    var h = new Date(d); h.setMinutes(0, 0, 0);
    return { key: h.getTime(), label: (span > DAY_MS + 3600 * 1000 ? d.getDate() + '. ' : '') + ('0' + d.getHours()).slice(-2) + 'h' };
  }
  if (span <= 93 * DAY_MS) {
    var day = startOfDay(d);
    return { key: day.getTime(), label: d.getDate() + '. ' + (d.getMonth() + 1) + '.' };
  }
  var m = new Date(d.getFullYear(), d.getMonth(), 1);
  return { key: m.getTime(), label: MONTHS[d.getMonth()] + ' ' + d.getFullYear() };
}

// ---------- prikaz ----------

function kwh(v) {
  if (v === null || v === undefined || isNaN(v)) return '--';
  return v.toLocaleString('sl-SI', { maximumFractionDigits: v >= 100 ? 0 : 1 }) + ' kWh';
}

function delta(fl, key) {
  var x = fl[key];
  return x ? Math.max(0, x.last.v - x.first.v) : null;
}

function dateTime(ts) {
  var d = new Date(ts);
  return d.getDate() + '. ' + (d.getMonth() + 1) + '. ' + ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
}

// 15-min interval, ki se začne ob ts: "4. 11. 09:00–09:15"
function interval(ts) {
  var e = new Date(ts + BUCKET_MS);
  return dateTime(ts) + '–' + ('0' + e.getHours()).slice(-2) + ':' + ('0' + e.getMinutes()).slice(-2);
}

function setText(id, t) {
  var el = $el(id);
  if (el) el.textContent = t;
}

function updateControls() {
  $el('obPeriods').querySelectorAll('button').forEach(function (b) {
    b.classList.toggle('active', b.getAttribute('data-p') === state.type);
  });
  $el('obCustom').classList.toggle('show', state.type === 'custom');
  setText('obRange', rangeText());
  $el('obNext').disabled = state.end.getTime() > Date.now();
  $el('obFrom').value = isoDate(state.start);
  $el('obTo').value = isoDate(addDays(state.end, -1));
}

function renderChart(groups) {
  var labels = groups.map(function (g) { return g.label; });
  var imp = groups.map(function (g) { return +g.imp.toFixed(2); });
  var exp = groups.map(function (g) { return -(+g.exp.toFixed(2)); });
  if (chart) {
    chart.data.labels = labels;
    chart.data.datasets[0].data = imp;
    chart.data.datasets[1].data = exp;
    chart.update('none');
    return;
  }
  if (typeof Chart === 'undefined') return;
  chart = new Chart($el('obCanvas').getContext('2d'), {
    type: 'bar',
    data: {
      labels: labels,
      datasets: [
        { label: 'Prevzeto [kWh]', data: imp, backgroundColor: '#c62828', maxBarThickness: 48 },
        { label: 'Oddano [kWh]', data: exp, backgroundColor: '#2e7d32', maxBarThickness: 48 }
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      plugins: {
        legend: { position: 'top' },
        tooltip: {
          callbacks: {
            label: function (c) { return c.dataset.label + ': ' + kwh(Math.abs(c.parsed.y)); }
          }
        }
      },
      scales: {
        x: { stacked: true, ticks: { maxRotation: 0, autoSkip: true } },
        y: {
          stacked: true,
          title: { display: true, text: 'kWh' },
          ticks: { callback: function (v) { return Math.abs(v).toLocaleString('sl-SI'); } }
        }
      }
    }
  });
}

function clearResult(note) {
  ['obImp', 'obExp', 'obNet', 'obPeak'].forEach(function (id) { setText(id, '--'); });
  ['obImpT', 'obExpT', 'obNetS', 'obPeakS', 'obExtra'].forEach(function (id) { setText(id, ''); });
  setText('obNote', note || '');
  renderChart([]);
  lastResult = null;
}

// Predpomnilnik rezultatov: preklop nazaj na že ogledano obdobje/števec je takojšen.
// Tekoče obdobje (konec še ni minil) velja CACHE_LIVE_MS, pretekla obdobja do osvežitve strani.
var CACHE_LIVE_MS = 60 * 1000;
var cache = {};

function cachedFetch(key, live, make) {
  var c = cache[key];
  if (c && (!live || Date.now() - c.at < CACHE_LIVE_MS)) return c.p;
  var p = make();
  cache[key] = { at: Date.now(), p: p };
  p.catch(function () { delete cache[key]; });   // napake ne hranimo
  return p;
}

function load() {
  updateControls();
  var seq = ++loadSeq;
  var m = METERS[state.meter];
  var startTs = state.start.getTime();
  // demo prikaže celo obdobje (tudi prihodnji del), pravi podatki samo do zdaj
  var endTs = state.demo ? state.end.getTime() : Math.min(state.end.getTime(), Date.now());
  if (endTs <= startTs) { clearResult('Izbrano obdobje je v prihodnosti.'); return; }
  setText('obNote', 'Nalagam ...');

  // Dva koraka: najprej glavni števec (kartice + stolpci), šele nato sonce in baterije
  // (16 klicev za G1–G4 in U1–U4), da TB najprej odgovori na tisto, kar uporabnik čaka.
  var live = state.end.getTime() > Date.now();
  var periodKey = startTs + '|' + state.end.getTime();
  var sim = state.demo ? simulate(m, startTs, endTs) : null;
  var flKeys = [m.imp, m.exp].concat(m.impT || [], m.expT || []);
  var mainP = sim ? Promise.resolve(sim) : cachedFetch('main|' + state.meter + '|' + periodKey, live, function () {
    return Promise.all([firstLast(m.alias, flKeys, startTs, endTs), bucketMax(m.alias, [m.imp, m.exp], startTs, endTs)]);
  });
  mainP.then(function (r) {
    if (seq !== loadSeq) return;  // medtem je uporabnik izbral drugo obdobje
    var fl = r[0], bm = r[1];
    if (!fl[m.imp] && !fl[m.exp]) { clearResult('Za izbrano obdobje ni podatkov števca ' + m.name + '.'); return; }

    var imp = delta(fl, m.imp), exp = delta(fl, m.exp);
    var ie = intervalEnergy(bm[m.imp] || {}, fl[m.imp] && fl[m.imp].first);
    var ee = intervalEnergy(bm[m.exp] || {}, fl[m.exp] && fl[m.exp].first);

    setText('obImp', kwh(imp));
    setText('obExp', kwh(exp));
    setText('obNet', imp !== null && exp !== null ? kwh(imp - exp) : '--');
    setText('obNetS', imp !== null && exp !== null ? (imp >= exp ? 'več prevzeto' : 'več oddano') : '');
    if (m.impT) {
      // T1 = VT, T2 = MT (slovenski števci)
      setText('obImpT', 'VT ' + kwh(delta(fl, m.impT[0])) + ' · MT ' + kwh(delta(fl, m.impT[1])));
      setText('obExpT', 'VT ' + kwh(delta(fl, m.expT[0])) + ' · MT ' + kwh(delta(fl, m.expT[1])));
    } else {
      setText('obImpT', 'ta števec nima tarif VT/MT');
      setText('obExpT', '');
    }
    setText('obPeak', ie.peak ? ie.peak.kw.toFixed(0) + ' kW' : '--');
    setText('obPeakS', (ie.peak ? 'odjem ' + interval(ie.peak.ts) : '') +
      (ee.peak && ee.peak.kw >= 1 ? ' · oddaja ' + ee.peak.kw.toFixed(0) + ' kW' : ''));

    // stolpci po skupinah
    var groups = {}, order = [];
    function add(map, field) {
      Object.keys(map).forEach(function (b) {
        var g = groupOf(Number(b));
        if (!groups[g.key]) { groups[g.key] = { key: g.key, label: g.label, imp: 0, exp: 0 }; order.push(g.key); }
        groups[g.key][field] += map[b];
      });
    }
    add(ie.energy, 'imp');
    add(ee.energy, 'exp');
    order.sort(function (a, b) { return a - b; });
    var list = order.map(function (k) { return groups[k]; });
    renderChart(list);

    var firstTs = Math.min(fl[m.imp] ? fl[m.imp].first.ts : Infinity, fl[m.exp] ? fl[m.exp].first.ts : Infinity);
    var lastTs = Math.max(fl[m.imp] ? fl[m.imp].last.ts : 0, fl[m.exp] ? fl[m.exp].last.ts : 0);
    var notes = [];
    if (firstTs - startTs > 30 * 60 * 1000) notes.push('Podatki so na voljo šele od ' + dateTime(firstTs) + '.');
    if (endTs - lastTs > 30 * 60 * 1000) notes.push('Zadnji podatek: ' + dateTime(lastTs) + '.');
    if (state.demo) notes = ['DEMO – simulirani podatki, samo za predogled izgleda (ne za obračun).'];
    setText('obNote', notes.join(' '));

    lastResult = { meter: m, imp: imp, exp: exp, fl: fl, peakImp: ie.peak, peakExp: ee.peak, groups: list, extra: [] };

    // 2. korak: sonce in baterije (neodvisno od izbranega števca, zato skupen predpomnilnik)
    setText('obExtra', 'V istem obdobju: nalagam sonce in baterije …');
    var extraP = sim ? Promise.resolve([sim[2], sim[3]]) : cachedFetch('extra|' + periodKey, live, function () {
      return Promise.all([
        sumDeltas(SOLAR_ALIASES, ['exported_active_energy[kWh]'], startTs, endTs),
        sumDeltas(BATTERY_ALIASES, ['imported_activ_energy[kWh]', 'exported_activ_energy[kWh]'], startTs, endTs)
      ]);
    });
    var result = lastResult;
    extraP.then(function (x) {
      if (seq !== loadSeq) return;
      var sol = x[0], bat = x[1], extra = [];
      var s = sol['exported_active_energy[kWh]'];
      if (s !== null) extra.push('Sonce proizvedlo ' + kwh(s));
      var bi = bat['imported_activ_energy[kWh]'], be = bat['exported_activ_energy[kWh]'];
      if (bi !== null) extra.push('baterije polnjenje ' + kwh(bi) + ', praznjenje ' + kwh(be));
      setText('obExtra', extra.length ? 'V istem obdobju: ' + extra.join(' · ') : '');
      result.extra = extra;
    }).catch(function () {
      if (seq === loadSeq) setText('obExtra', '');
    });
  }).catch(function () {
    if (seq === loadSeq) clearResult('Napaka pri branju podatkov.');
  });
}

// ---------- CSV ----------

function csvNum(v) {
  return v === null || v === undefined || isNaN(v) ? '' : v.toFixed(2).replace('.', ',');
}

function exportCsv() {
  var r = lastResult;
  if (!r) return;
  var rows = [
    ['Obračun', r.meter.name],
    ['Obdobje', rangeText()],
    [],
    ['Obdobje', 'Prevzeto [kWh]', 'Oddano [kWh]', 'Neto [kWh]']
  ];
  r.groups.forEach(function (g) {
    var d = new Date(g.key);
    rows.push([isoDate(d) + (state.end - state.start <= 2 * DAY_MS + 3600 * 1000 ? ' ' + ('0' + d.getHours()).slice(-2) + ':00' : ''),
      csvNum(g.imp), csvNum(g.exp), csvNum(g.imp - g.exp)]);
  });
  rows.push([]);
  rows.push(['Skupaj (iz števca)', csvNum(r.imp), csvNum(r.exp), csvNum(r.imp !== null && r.exp !== null ? r.imp - r.exp : null)]);
  if (r.meter.impT) {
    rows.push(['VT (T1)', csvNum(delta(r.fl, r.meter.impT[0])), csvNum(delta(r.fl, r.meter.expT[0]))]);
    rows.push(['MT (T2)', csvNum(delta(r.fl, r.meter.impT[1])), csvNum(delta(r.fl, r.meter.expT[1]))]);
  }
  if (r.peakImp) rows.push(['Konica odjema [kW]', csvNum(r.peakImp.kw), dateTime(r.peakImp.ts)]);
  if (r.peakExp) rows.push(['Konica oddaje [kW]', csvNum(r.peakExp.kw), dateTime(r.peakExp.ts)]);
  var text = '﻿' + rows.map(function (row) { return row.join(';'); }).join('\r\n');
  var blob = new Blob([text], { type: 'text/csv;charset=utf-8' });
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = (state.demo ? 'DEMO_' : '') + 'obracun_' + r.meter.alias.replace(' ', '_') + '_' + isoDate(state.start) + '_' + isoDate(addDays(state.end, -1)) + '.csv';
  document.body.appendChild(a);
  a.click();
  setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

// ---------- življenjski cikel ----------

function fitToWidget() {
  var w = self.ctx.width || self.ctx.$container[0].clientWidth;
  $el('obWrap').classList.toggle('narrow', w < NARROW_PX);
  if (chart) chart.resize();
}

self.onInit = function () {
  var sel = $el('obMeter');
  Object.keys(METERS).forEach(function (k) {
    if (!entityOf(METERS[k].alias)) return;
    var o = document.createElement('option');
    o.value = k;
    o.textContent = METERS[k].name;
    sel.appendChild(o);
  });
  sel.value = state.meter;
  sel.addEventListener('change', function () { state.meter = sel.value; load(); });

  $el('obPeriods').addEventListener('click', function (e) {
    var p = e.target.getAttribute && e.target.getAttribute('data-p');
    if (!p) return;
    if (p === 'custom') { state.type = 'custom'; updateControls(); return; }
    setPeriod(p);
    load();
  });
  $el('obPrev').addEventListener('click', function () { shift(-1); load(); });
  $el('obNext').addEventListener('click', function () { shift(1); load(); });
  $el('obApply').addEventListener('click', function () {
    var f = $el('obFrom').value, t = $el('obTo').value;
    if (!f || !t) return;
    var a = f.split('-'), b = t.split('-');
    var s = new Date(+a[0], +a[1] - 1, +a[2]);
    var e = addDays(new Date(+b[0], +b[1] - 1, +b[2]), 1);
    if (e <= s) return;
    state.type = 'custom';
    state.start = s;
    state.end = e;
    load();
  });
  $el('obCsv').addEventListener('click', exportCsv);
  $el('obDemo').addEventListener('click', function () {
    state.demo = !state.demo;
    $el('obDemo').classList.toggle('active', state.demo);
    $el('obWrap').classList.toggle('demo-on', state.demo);
    load();
  });

  fitToWidget();
  setPeriod('month');
  load();
};

self.onResize = function () {
  fitToWidget();
};

self.onDataUpdated = function () {
};

self.onDestroy = function () {
  if (chart) chart.destroy();
  chart = null;
};
