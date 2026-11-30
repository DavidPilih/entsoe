// Alarmiranje – alarmi naprav iz aliasa v Datasources (npr. skupina naprav). Osvežuje se vsakih 30 s.
var REFRESH_MS = 30000;
var DAYS = 30;
var PAGE = 30;
var TYPE_NAMES = {
    'active_power_total[kW]': 'Moč', 'max_cell_voltage[V]': 'Napetost celic', 'min_cell_voltage[V]': 'Napetost celic',
    'error': 'Napaka', 'client_connected[]': 'Povezava', 'bms_status_name[]': 'BMS status', 'operating_status[]': 'Status naprave'
};
var TYPE_ICONS = {
    'Moč': 'zap', 'Napetost celic': 'battery', 'Napaka': 'octagon', 'Povezava': 'wifi', 'BMS status': 'cpu', 'Status naprave': 'sliders'
};
var ICONS = {
    zap: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    battery: '<rect x="2" y="7" width="16" height="10" rx="2"/><line x1="22" y1="11" x2="22" y2="13"/><line x1="6" y1="11" x2="6" y2="13"/><line x1="10" y1="11" x2="10" y2="13"/>',
    octagon: '<polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>',
    wifi: '<path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M1.42 9a16 16 0 0 1 21.16 0"/><path d="M8.53 16.11a6 6 0 0 1 6.95 0"/><line x1="12" y1="20" x2="12.01" y2="20"/>',
    cpu: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/><line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/><line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="14" x2="23" y2="14"/><line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="14" x2="4" y2="14"/>',
    sliders: '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>',
    alert: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    checkCircle: '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>',
    search: '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
    check: '<polyline points="20 6 9 17 4 12"/>'
};
function icon(name, size) {
    return '<svg class="alw-svgi" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + (ICONS[name] || ICONS.alert) + '</svg>';
}

var S = { filter: 'active', q: '', recent: [], active: [], shown: PAGE, timer: null, ro: null, sure: null };
var $r;

self.onInit = function () {
    $r = self.ctx.$container[0].querySelector('.alw');
    $r.querySelectorAll('.alw-tabs button').forEach(function (b) {
        b.addEventListener('click', function () {
            $r.querySelectorAll('.alw-tabs button').forEach(function (x) { x.classList.toggle('on', x === b); });
            S.filter = b.getAttribute('data-f'); S.shown = PAGE; renderFeed();
        });
    });
    $r.querySelector('.alw-search').addEventListener('input', function (e) { S.q = e.target.value.toLowerCase(); S.shown = PAGE; renderFeed(); });
    $r.querySelector('.alw-feed').addEventListener('click', onFeedClick);
    if (window.ResizeObserver) {
        S.ro = new ResizeObserver(function () { $r.classList.toggle('narrow', $r.clientWidth < 900); renderTrend(); });
        S.ro.observe($r);
    }
    load();
    S.timer = setInterval(load, REFRESH_MS);
};
self.onDataUpdated = function () {
    var sig = Object.keys(entityIds() || {}).sort().join(',');
    if (sig !== S.sig) load();
};

// ID-ji entitet, ki jih vrne alias v datasources (null = alias še ni razrešen / ni nastavljen); vrednost = tip entitete
function entityIds() {
    var m = {}, n = 0;
    var list = (self.ctx.datasources || []).concat((self.ctx.data || []).map(function (d) { return d && d.datasource; }));
    list.forEach(function (ds) { if (ds && ds.entityId && !m[ds.entityId]) { m[ds.entityId] = ds.entityType || 'DEVICE'; n++; } });
    return n ? m : null;
}
function hasDatasource() {
    var cfg = self.ctx.widgetConfig && self.ctx.widgetConfig.datasources;
    return !!(cfg && cfg.length && cfg.some(function (d) { return d.entityAliasId || d.deviceId; }));
}
function showInfo(msg) {
    S.recent = []; S.active = [];
    $r.querySelector('.alw-st-title').textContent = msg;
    $r.querySelector('.alw-st-sub').textContent = '';
    $r.querySelector('.alw-feed').innerHTML = '<div class="alw-empty">' + msg + '</div>';
}
self.onResize = function () { renderTrend(); };
self.onDestroy = function () { clearInterval(S.timer); if (S.ro) S.ro.disconnect(); };

// ---------- podatki ----------
function api(method, url) {
    return fetch(url, { method: method, headers: { 'X-Authorization': 'Bearer ' + localStorage.getItem('jwt_token') } })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.status === 200 ? r.json().catch(function () { return {}; }) : {}; });
}
function fetchPages(base, maxPages) {
    var out = [];
    function next(p) {
        return api('GET', base + '&pageSize=500&page=' + p).then(function (res) {
            out = out.concat(res.data || []);
            return res.hasNext && p + 1 < maxPages ? next(p + 1) : out;
        });
    }
    return next(0);
}
function load() {
    var ids = entityIds();
    if (!hasDatasource()) { showInfo('V nastavitvah widgeta (Datasources) izberi alias s skupino naprav.'); return; }
    if (!ids) { if (!S.loadedOnce) $r.querySelector('.alw-st-title').textContent = 'Nalagam …'; return; }
    S.sig = Object.keys(ids).sort().join(',');
    S.count = Object.keys(ids).length;
    var since = Date.now() - DAYS * 86400000;
    // Najprej vsi alarmi uporabnika (/api/v2/alarms, en klic za celo skupino naprav). Customer user, ki mu je
    // naprava tenanta samo deljena (share skupine z vlogo Read), tu dobi 403 – zato takrat beremo alarme
    // po napravah (/api/v2/alarm/{tip}/{id}), za kar zadošča pravica Read na sami napravi.
    var query = S.perEntity ? fetchPerEntity(ids, since) : Promise.all([
        fetchPages('/api/v2/alarms?sortProperty=createdTime&sortOrder=DESC&startTime=' + since, 8),
        fetchPages('/api/v2/alarms?sortProperty=createdTime&sortOrder=DESC&statusList=ACTIVE', 4)
    ]).catch(function (e) {
        if (e.message !== '403') throw e;
        S.perEntity = true;
        return fetchPerEntity(ids, since);
    });
    query.then(function (res) {
        var mine = function (a) { return ids[a.originator && a.originator.id]; };
        S.recent = res[0].filter(mine).map(norm); S.active = res[1].filter(mine).map(norm);
        S.loadedOnce = true;
        renderAll();
    }).catch(function (e) { $r.querySelector('.alw-feed').innerHTML = '<div class="alw-empty">Napaka pri branju alarmov (' + e.message + ')</div>'; });
}
// [nedavni, aktivni] alarmi po posameznih entitetah (za deljene naprave brez generične pravice Alarm)
function fetchPerEntity(ids, since) {
    var keys = Object.keys(ids);
    function all(params, pages) {
        return Promise.all(keys.map(function (id) {
            return fetchPages('/api/v2/alarm/' + ids[id] + '/' + id + '?sortProperty=createdTime&sortOrder=DESC&' + params, pages);
        })).then(function (lists) { return [].concat.apply([], lists); });
    }
    return Promise.all([all('startTime=' + since, 8), all('statusList=ACTIVE', 4)]);
}
function norm(a) {
    var msg = (a.details && a.details.alarm_msg) || a.type;
    var m = /^\s*(CRIT|WARN|INFO)\s*:\s*/i.exec(msg);
    var lvl = m ? m[1].toUpperCase() : (a.severity === 'CRITICAL' || a.severity === 'MAJOR' ? 'CRIT' : 'WARN');
    var cat = TYPE_NAMES[a.type] || prettyType(a.type);
    return {
        id: a.id.id, dev: a.originatorDisplayName || a.originatorLabel || a.originatorName, lvl: lvl,
        msg: m ? msg.slice(m[0].length) : msg, cat: cat, start: a.startTs || a.createdTime,
        end: a.cleared ? (a.clearTs || a.endTs) : null, cleared: a.cleared, ack: a.acknowledged, ackTs: a.ackTs
    };
}
function prettyType(t) { t = String(t || '').replace(/\[.*\]$/, '').replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); }

// ---------- izris ----------
function renderAll() { renderHero(); renderTrend(); renderSide(); renderFeed(); }

function renderHero() {
    var act = S.active, crit = act.filter(function (a) { return a.lvl === 'CRIT'; }).length;
    var unack = S.recent.filter(function (a) { return !a.ack; }).length;
    var d1 = S.recent.filter(function (a) { return a.start > Date.now() - 86400000; });
    var st = act.length === 0 ? { c: 'var(--ok)', b: 'var(--okbg)', t: 'Sistem deluje normalno', s: S.count + ' ' + plural(S.count, 'naprava', 'napravi', 'naprave', 'naprav') + ' · ' + lastText() }
        : crit ? { c: 'var(--crit)', b: 'var(--critbg)', t: act.length + ' ' + plural(act.length, 'aktiven alarm', 'aktivna alarma', 'aktivni alarmi', 'aktivnih alarmov'), s: 'Prizadete naprave: ' + uniq(act.map(function (a) { return a.dev; })).join(', ') }
            : { c: 'var(--warn)', b: 'var(--warnbg)', t: act.length + ' ' + plural(act.length, 'aktivno opozorilo', 'aktivni opozorili', 'aktivna opozorila', 'aktivnih opozoril'), s: 'Prizadete naprave: ' + uniq(act.map(function (a) { return a.dev; })).join(', ') };
    $r.style.setProperty('--sc', st.c); $r.style.setProperty('--sbg', st.b);
    $r.classList.toggle('is-alarm', act.length > 0 && crit > 0);
    $r.querySelector('.alw-st-title').textContent = st.t;
    $r.querySelector('.alw-st-sub').textContent = st.s;

    kpi('active', act.length, split(act), act.length > 0);
    kpi('unack', unack, 'od ' + S.recent.length + ' v zadnjih 30 dneh', unack > 0 && false);
    kpi('d1', d1.length, split(d1), false);
    kpi('d30', S.recent.length, split(S.recent), false);

    var tab = $r.querySelector('[data-f="active"]');
    tab.innerHTML = 'Aktivni' + (act.length ? '<span class="cnt">' + act.length + '</span>' : '');
}
function lastText() {
    var last = S.recent[0];
    return last ? 'Zadnji alarm: ' + last.dev + ', ' + ago(last.start) : 'V zadnjih 30 dneh ni bilo alarmov';
}
function kpi(k, v, sub, hot) {
    var el = $r.querySelector('.alw-kpi[data-k="' + k + '"]');
    el.classList.toggle('hot', !!hot);
    el.innerHTML = '<div class="alw-kv">' + v + '</div><div class="alw-kl">' + el.querySelector('.alw-kl').textContent + '</div><div class="alw-ks">' + sub + '</div>';
}
function split(list) {
    var c = list.filter(function (a) { return a.lvl === 'CRIT'; }).length;
    var n = list.length - c;
    return '<b class="c">' + c + '</b> ' + plural(c, 'kritičen', 'kritična', 'kritični', 'kritičnih') + ' · <b class="w">' + n + '</b> ' + plural(n, 'opozorilo', 'opozorili', 'opozorila', 'opozoril');
}

function renderTrend() {
    if (!$r) return;
    var box = $r.querySelector('.alw-chart'), svg = box.querySelector('svg'), tip = box.querySelector('.alw-tip');
    var W = box.clientWidth, H = box.clientHeight;
    if (W < 120 || H < 60) return;
    var days = [], t0 = startOfDay(Date.now()) - (DAYS - 1) * 86400000;
    for (var i = 0; i < DAYS; i++) days.push({ t: t0 + i * 86400000, c: 0, w: 0 });
    S.recent.forEach(function (a) {
        var i = Math.floor((startOfDay(a.start) - t0) / 86400000 + 0.5);
        if (i >= 0 && i < DAYS) days[i][a.lvl === 'CRIT' ? 'c' : 'w']++;
    });
    var max = Math.max(1, Math.max.apply(null, days.map(function (d) { return d.c + d.w; })));
    var step = max <= 5 ? 1 : max <= 10 ? 2 : max <= 25 ? 5 : 10, yMax = Math.ceil(max / step) * step;
    var pl = 26, pb = 18, pt = 6, cw = W - pl - 4, ch = H - pb - pt, slot = cw / DAYS, bw = Math.max(3, slot * 0.62);
    var y = function (v) { return pt + ch - v / yMax * ch; };
    var o = [];
    for (var v = 0; v <= yMax; v += step) {
        o.push('<line x1="' + pl + '" x2="' + W + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="' + (v ? '#f0f1f4' : '#d9dce2') + '"/>');
        o.push('<text x="' + (pl - 6) + '" y="' + (y(v) + 3) + '" text-anchor="end">' + v + '</text>');
    }
    days.forEach(function (d, i) {
        var x = pl + i * slot + (slot - bw) / 2, hw = d.w / yMax * ch, hc = d.c / yMax * ch, r = Math.min(4, bw / 2);
        o.push('<g class="col" data-i="' + i + '"><rect x="' + (pl + i * slot) + '" y="' + pt + '" width="' + slot + '" height="' + ch + '" fill="transparent"/>');
        if (d.c) o.push('<rect x="' + x + '" y="' + y(d.c) + '" width="' + bw + '" height="' + hc + '" rx="' + (d.w ? 0 : r) + '" fill="var(--crit)"/>');
        if (d.w) o.push('<rect x="' + x + '" y="' + y(d.c + d.w) + '" width="' + bw + '" height="' + hw + '" rx="' + r + '" fill="var(--warn)"/>');
        if (d.c && d.w) o.push('<rect x="' + x + '" y="' + (y(d.c + d.w) + hw - r) + '" width="' + bw + '" height="' + r + '" fill="var(--warn)"/>');
        o.push('</g>');
        var dt = new Date(d.t);
        if (i % (slot < 22 ? 5 : 2) === (DAYS - 1) % (slot < 22 ? 5 : 2))
            o.push('<text x="' + (pl + i * slot + slot / 2) + '" y="' + (H - 4) + '" text-anchor="middle">' + dt.getDate() + '.' + (dt.getMonth() + 1) + '.</text>');
    });
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    svg.innerHTML = o.join('');
    svg.querySelectorAll('.col').forEach(function (g) {
        g.addEventListener('mouseenter', function () {
            var d = days[+g.getAttribute('data-i')], dt = new Date(d.t);
            tip.innerHTML = '<b>' + dt.getDate() + '. ' + (dt.getMonth() + 1) + '.</b> &nbsp;' + (d.c + d.w ? '<span style="color:#ff8a8d">' + d.c + ' krit.</span> · <span style="color:#ffc861">' + d.w + ' opoz.</span>' : 'brez alarmov');
            tip.style.left = (pl + (+g.getAttribute('data-i') + 0.5) * slot) + 'px';
            tip.style.top = y(d.c + d.w) + 'px'; tip.style.display = 'block';
        });
        g.addEventListener('mouseleave', function () { tip.style.display = 'none'; });
    });
}

function renderSide() {
    var by = {};
    S.recent.forEach(function (a) { var o = by[a.dev] = by[a.dev] || { c: 0, w: 0 }; o[a.lvl === 'CRIT' ? 'c' : 'w']++; });
    var top = Object.keys(by).map(function (k) { return { k: k, c: by[k].c, w: by[k].w, n: by[k].c + by[k].w }; })
        .sort(function (a, b) { return b.n - a.n; }).slice(0, 6);
    var max = top.length ? top[0].n : 1;
    $r.querySelector('.alw-top').innerHTML = top.length ? top.map(function (d) {
        return '<div class="alw-row"><span class="nm" title="' + esc(d.k) + '">' + esc(d.k) + '</span><span class="tr">' +
            '<span style="width:' + (d.c / max * 100) + '%;background:var(--crit)"></span><span style="width:' + (d.w / max * 100) + '%;background:var(--warn)"></span></span><span class="n">' + d.n + '</span></div>';
    }).join('') : '<div class="alw-mut">Ni podatkov</div>';
    var types = {};
    S.recent.forEach(function (a) { types[a.cat] = (types[a.cat] || 0) + 1; });
    $r.querySelector('.alw-types').innerHTML = '<div class="alw-chips">' + Object.keys(types).sort(function (a, b) { return types[b] - types[a]; })
        .map(function (k) { return '<span class="alw-chip">' + icon(TYPE_ICONS[k] || 'alert', 13) + esc(k) + '<b>' + types[k] + '</b></span>'; }).join('') + '</div>';
}

function renderFeed() {
    var list = S.filter === 'active' ? S.active : S.filter === 'unack' ? S.recent.filter(function (a) { return !a.ack; }).concat(S.active.filter(function (a) { return !a.ack && !S.recent.some(function (r) { return r.id === a.id; }); })) : S.recent;
    if (S.q) list = list.filter(function (a) { return (a.dev + ' ' + a.msg + ' ' + a.cat).toLowerCase().indexOf(S.q) >= 0; });
    var feed = $r.querySelector('.alw-feed');
    if (!list.length) {
        feed.innerHTML = '<div class="alw-empty"><div class="big" style="color:' + (S.filter === 'active' && !S.q ? 'var(--ok)' : 'var(--mut)') + '">' + icon(S.filter === 'active' && !S.q ? 'checkCircle' : 'search', 36) + '</div>' +
            (S.filter === 'active' && !S.q ? 'Ni aktivnih alarmov – vse naprave delujejo.' : 'Ni zadetkov.') + '</div>';
        return;
    }
    var html = list.slice(0, S.shown).map(function (a) {
        var crit = a.lvl === 'CRIT', col = crit ? 'var(--crit)' : 'var(--warn)', bg = crit ? 'var(--critbg)' : 'var(--warnbg)';
        var state = a.cleared ? { t: 'Odpravljen', c: 'var(--ok)', b: 'var(--okbg)' } : { t: 'Aktiven', c: col, b: bg };
        var dur = a.cleared ? 'trajal ' + duration((a.end || a.start) - a.start) : 'traja ' + duration(Date.now() - a.start);
        var acts = '';
        if (!a.ack) acts += '<button class="alw-btn" data-act="ack" data-id="' + a.id + '">' + icon('check', 13) + 'Potrdi</button>';
        if (!a.cleared) acts += '<button class="alw-btn' + (S.sure === a.id ? ' sure' : '') + '" data-act="clear" data-id="' + a.id + '">' + (S.sure === a.id ? 'Res počisti?' : 'Počisti') + '</button>';
        return '<div class="alw-item' + (a.cleared ? ' cleared' : '') + '">' +
            '<div class="alw-bar" style="background:' + col + '"></div>' +
            '<div class="alw-ico" style="background:' + bg + ';color:' + col + '">' + icon(TYPE_ICONS[a.cat] || 'alert', 18) + '</div>' +
            '<div class="alw-main"><div class="alw-l1"><span class="alw-dev">' + esc(a.dev) + '</span>' +
            '<span class="alw-pill" style="background:' + bg + ';color:' + col + '">' + (crit ? 'Kritično' : 'Opozorilo') + '</span>' +
            '<span class="alw-pill" style="background:' + state.b + ';color:' + state.c + '">' + state.t + '</span>' +
            (a.ack ? '<span class="alw-pill" style="background:#eef0f3;color:#6c727c">Potrjen</span>' : '') + '</div>' +
            '<div class="alw-msg" title="' + esc(a.msg) + '">' + esc(a.cat) + ' · ' + esc(a.msg) + '</div>' +
            '<div class="alw-meta">' + fmtTime(a.start) + ' · ' + ago(a.start) + ' · ' + dur + '</div></div>' +
            '<div class="alw-act">' + acts + '</div></div>';
    }).join('');
    if (list.length > S.shown) html += '<button class="alw-btn alw-more" data-act="more">Prikaži več (' + (list.length - S.shown) + ')</button>';
    feed.innerHTML = html;
}

function onFeedClick(e) {
    var b = e.target.closest('button'); if (!b) return;
    var act = b.getAttribute('data-act'), id = b.getAttribute('data-id');
    if (act === 'more') { S.shown += PAGE; renderFeed(); return; }
    if (act === 'clear' && S.sure !== id) { S.sure = id; renderFeed(); setTimeout(function () { if (S.sure === id) { S.sure = null; renderFeed(); } }, 4000); return; }
    S.sure = null; b.disabled = true; b.textContent = '…';
    api('POST', '/api/alarm/' + id + '/' + act).then(load, function () { b.textContent = 'Napaka'; });
}

// ---------- pomožne ----------
function startOfDay(t) { var d = new Date(t); d.setHours(0, 0, 0, 0); return d.getTime(); }
function pad(n) { return (n < 10 ? '0' : '') + n; }
function fmtTime(t) { var d = new Date(t); return d.getDate() + '. ' + (d.getMonth() + 1) + '. ' + d.getFullYear() + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()); }
function ago(t) {
    var s = Math.max(0, (Date.now() - t) / 1000);
    if (s < 60) return 'pravkar';
    if (s < 3600) return 'pred ' + Math.floor(s / 60) + ' min';
    if (s < 86400) return 'pred ' + Math.floor(s / 3600) + ' h';
    var d = Math.floor(s / 86400); return 'pred ' + d + ' ' + (d === 1 ? 'dnevom' : 'dnevi');
}
function duration(ms) {
    var m = Math.max(0, Math.round(ms / 60000));
    if (m < 1) return '< 1 min';
    if (m < 60) return m + ' min';
    var h = Math.floor(m / 60); if (h < 48) return h + ' h ' + (m % 60) + ' min';
    return Math.floor(h / 24) + ' dni ' + (h % 24) + ' h';
}
function plural(n, one, two, few, many) { var m = n % 100; return m === 1 ? one : m === 2 ? two : (m === 3 || m === 4) ? few : many; }
function uniq(a) { return a.filter(function (x, i) { return a.indexOf(x) === i; }); }
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
