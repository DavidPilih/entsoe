// Energy mode (Marsigroup) – kopija energy_mode_copy, ZAKLENJENA na LOCKED_MODE.
// Gumbi so onemogočeni in nič ne zapišejo v TB (zaenkrat Marsiju nič ne pošiljamo).
// Za odklep: LOCKED_MODE = null (potem dela kot original: klik zapiše SHARED atribut).
var LOCKED_MODE = 'manual';
var MODES = [
    { value: 'off', label: 'OFF', hint: 'Izklopljeno', color: '#5f6b7a', bg: '#eef1f4',
      icon: '<path d="M18.36 6.64a9 9 0 1 1-12.73 0"/><line x1="12" y1="2" x2="12" y2="12"/>' },
    { value: 'auto', label: 'AUTO', hint: 'Samodejni urnik', color: '#1565c0', bg: '#e3f0fd',
      icon: '<polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>' },
    { value: 'manual', label: 'MANUAL', hint: 'Ročni urnik', color: '#e65100', bg: '#fff1e3',
      icon: '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>' }
];
var S = { current: null, pending: null, key: 'schedule_mode', targets: [], msgTimer: null };
var $r;

self.onInit = function () {
    $r = self.ctx.$container[0].querySelector('.emw');
    var seg = $r.querySelector('.emw-seg');
    seg.innerHTML = MODES.map(function (m) {
        return '<button type="button" class="emw-btn" data-v="' + m.value + '" style="--c:' + m.color + ';--b:' + m.bg + '" title="' + m.hint + '">' +
            '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + m.icon + '</svg>' +
            '<span>' + m.label + '</span><i class="emw-spin"></i></button>';
    }).join('');
    seg.addEventListener('click', function (e) {
        var b = e.target.closest('.emw-btn');
        if (b && !b.disabled && !LOCKED_MODE) setMode(b.getAttribute('data-v'));
    });
    self.onDataUpdated();
};

self.onDataUpdated = function () {
    if (!$r) return;
    readTargets();
    var v = null;
    (self.ctx.data || []).forEach(function (d) {
        if (v === null && d && d.dataKey && d.dataKey.name === S.key && d.data && d.data.length) {
            var raw = d.data[d.data.length - 1][1];
            if (raw !== undefined && raw !== null && raw !== '') v = String(raw).toLowerCase();
        }
    });
    if (S.pending === null) S.current = LOCKED_MODE || v;
    render();
};

self.onResize = function () { if ($r) $r.classList.toggle('compact', $r.clientHeight < 70 || $r.clientWidth < 300); };
self.onDestroy = function () { clearTimeout(S.msgTimer); };

// Naprave in ime ključa iz Datasources (prvi data key)
function readTargets() {
    var seen = {}, list = [];
    (self.ctx.datasources || []).forEach(function (ds) {
        if (ds && ds.dataKeys && ds.dataKeys.length && ds.dataKeys[0].name) S.key = ds.dataKeys[0].name;
        if (ds && ds.entityId && !seen[ds.entityId]) {
            seen[ds.entityId] = true;
            list.push({ entityType: ds.entityType, id: ds.entityId, name: ds.entityName || ds.name || '' });
        }
    });
    S.targets = list;
}

function setMode(value) {
    if (S.pending !== null || value === S.current) return;
    if (!S.targets.length) { message('V Datasources izberi napravo s ključem ' + S.key + '.', true); return; }
    var previous = S.current;
    S.pending = value;
    render();
    var attrs = [{ key: S.key, value: value }];
    var left = S.targets.length, failed = false;
    S.targets.forEach(function (t) {
        save(t, attrs, function (ok) {
            if (!ok) failed = true;
            if (--left > 0) return;
            S.pending = null;
            if (failed) { S.current = previous; message('Shranjevanje ni uspelo.', true); }
            else { S.current = value; message('Shranjeno: ' + labelOf(value)); }
            render();
        });
    });
}

function save(target, attrs, done) {
    var entityId = { entityType: target.entityType, id: target.id };
    try {
        if (self.ctx.attributeService && self.ctx.attributeService.saveEntityAttributes) {
            self.ctx.attributeService.saveEntityAttributes(entityId, 'SHARED_SCOPE', attrs)
                .subscribe(function () { done(true); }, function () { done(false); });
            return;
        }
    } catch (e) { /* fallback na REST */ }
    var body = {}; attrs.forEach(function (a) { body[a.key] = a.value; });
    self.ctx.http.post('/api/plugins/telemetry/' + target.entityType + '/' + target.id + '/SHARED_SCOPE', body)
        .subscribe(function () { done(true); }, function () { done(false); });
}

function render() {
    var shown = S.pending !== null ? S.pending : S.current;
    var known = MODES.some(function (m) { return m.value === shown; });
    $r.querySelectorAll('.emw-btn').forEach(function (b) {
        var v = b.getAttribute('data-v');
        b.classList.toggle('on', v === shown);
        b.classList.toggle('busy', v === S.pending);
        b.disabled = S.pending !== null || !!LOCKED_MODE;
        b.setAttribute('aria-pressed', v === shown ? 'true' : 'false');
    });
    var st = $r.querySelector('.emw-state');
    if (!st.classList.contains('msg')) {
        st.textContent = LOCKED_MODE ? labelOf(LOCKED_MODE) === 'MANUAL' ? 'Ročni urnik (zaklenjeno)' : labelOf(LOCKED_MODE) + ' (zaklenjeno)'
            : !S.targets.length ? 'Ni naprave v Datasources'
            : known ? MODES.filter(function (m) { return m.value === shown; })[0].hint
            : (S.current ? 'Neznana vrednost: ' + S.current : 'Način ni nastavljen');
    }
}

function message(text, error) {
    var st = $r.querySelector('.emw-state');
    st.textContent = text;
    st.classList.add('msg');
    st.classList.toggle('err', !!error);
    clearTimeout(S.msgTimer);
    S.msgTimer = setTimeout(function () { st.classList.remove('msg', 'err'); render(); }, 2500);
}
function labelOf(v) { var m = MODES.filter(function (x) { return x.value === v; })[0]; return m ? m.label : v; }
