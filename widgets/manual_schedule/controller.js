// Ročni urnik z vnosom besedila "čas: vrednost" – za spreminjanje urnika s telefona.
// Vrednost = setpoint na pragu v kW (želen odjem iz omrežja, 0–186) ali "auto" (avtomatika):
//   186 = mirovanje (idle), 0 = baterija pokrije vso porabo, vmes = odjem omejen na to vrednost
//   (višja poraba -> baterija prazni, nižja -> baterija polni do te vrednosti).
// Pošlje enako kot graf cen ob "Shrani": rule engine naprave, sender "schedule_manual",
// message = [[ts v ms, kW ali null], ...] po 15 min; null = ni ročnega ukaza (velja avtomatika).
// Pošljejo se samo intervali od prve vrstice do 24:00; del dneva pred prvo vrstico ostane avtomatika.
// Ostale omejitve (SOC ...) izvaja strežnik (mqtt-ai.py, BHEE_simon_MQTT.py).
// Naprava = prva entiteta v datasourcu widgeta.

var MAX_KW = 186;               // setpoint 186 kW = mirovanje (idle)
var EXAMPLE = '06:00: 40\n14:00: auto\n22:00: 120';
var STORAGE_KEY = 'manualScheduleText';
var AUTO_WORDS = ['', 'a', 'auto', 'avto', 'avtomatika'];

var S = { day: 0, parsed: null, sending: false };

function $el(id) {
    return self.ctx.$container[0].querySelector('#' + id);
}

function pad(n) { return (n < 10 ? '0' : '') + n; }

function dayStart(offset) {
    var d = new Date();
    d.setHours(0, 0, 0, 0);
    d.setDate(d.getDate() + offset);
    return d;
}

function device() {
    var ds = (self.ctx.datasources || [])[0];
    if (!ds || !ds.entityId) return null;
    return { id: ds.entityId, type: ds.entityType || 'DEVICE', name: ds.entityName || ds.name || '' };
}

function label(minutes) { return pad(Math.floor(minutes / 60)) + ':' + pad(minutes % 60); }

function fmtKw(kw) { return String(kw).replace('.', ',') + ' kW'; }

// Opis bloka: "40 kW", "186 kW (mirovanje)", "0 kW (baterija pokrije vso porabo)", "avtomatika"
function describe(kw) {
    if (kw === null) return 'avtomatika';
    if (kw === MAX_KW) return fmtKw(kw) + ' (mirovanje)';
    if (kw === 0) return fmtKw(kw) + ' (baterija pokrije vso porabo)';
    return fmtKw(kw);
}

function color(kw) {
    if (kw === null) return '#c9d3df';
    if (kw === MAX_KW) return '#9aa5b1';
    return '#2F5D8A';
}

// "06:00: 40", "6:00 40", "06:00=12,5", "6 40", "12:00: auto", "12:00:" -> {minutes, kw (null = auto)}
// prazne vrstice in # komentarji se preskočijo
function parse(text) {
    var rows = [], errors = [];
    text.split(/\r?\n/).forEach(function (line, i) {
        var raw = line.replace(/#.*/, '').trim();
        if (!raw) return;
        var n = 'Vrstica ' + (i + 1) + ': ';
        var m = raw.match(/^(\d{1,2})(?:[:.](\d{2}))?(?:\s*[:=]\s*|\s+|$)(.*)$/);
        if (!m) { errors.push(n + '„' + raw + '“ ni oblike čas: vrednost.'); return; }
        var h = Number(m[1]), min = Number(m[2] || 0), value = m[3].trim().toLowerCase();
        if (h > 23 || min > 59) { errors.push(n + 'neveljaven čas.'); return; }
        if (min % 15) { errors.push(n + 'čas mora biti na 15 min (:00, :15, :30, :45).'); return; }
        var kw;
        if (AUTO_WORDS.indexOf(value) >= 0) kw = null;
        else {
            if (!/^\+?\d+([.,]\d+)?$/.test(value)) { errors.push(n + 'vrednost mora biti število 0–' + MAX_KW + ' ali „auto“.'); return; }
            kw = Number(value.replace(',', '.'));
            if (kw > MAX_KW) { errors.push(n + 'setpoint mora biti med 0 in ' + MAX_KW + ' kW.'); return; }
        }
        rows.push({ minutes: h * 60 + min, kw: kw });
    });
    rows.sort(function (a, b) { return a.minutes - b.minutes; });
    for (var i = 1; i < rows.length; i++) {
        if (rows[i].minutes === rows[i - 1].minutes) errors.push('Čas ' + label(rows[i].minutes) + ' je naveden dvakrat.');
    }
    if (!rows.length && !errors.length) errors.push('Vpiši vsaj eno vrstico.');
    return { rows: rows, errors: errors };
}

// Bloki od vrstice do naslednje (zadnja do 24:00); pred prvo vrstico se nič ne pošlje (avtomatika)
function blocks(rows) {
    return rows.map(function (r, i) {
        return { from: r.minutes, to: i + 1 < rows.length ? rows[i + 1].minutes : 1440, kw: r.kw };
    });
}

// Začetek 15-min intervala (slot 0..95) izbranega dne po lokalnem času (upošteva premik ure)
function slotTs(slot) {
    var t = dayStart(S.day);
    t.setMinutes(slot * 15);
    return t.getTime();
}

// [ts, kW ali null] za intervale, ki jih pokrivajo bloki
function entries(list) {
    var result = [];
    list.forEach(function (b) {
        for (var minutes = b.from; minutes < b.to; minutes += 15) result.push([slotTs(minutes / 15), b.kw]);
    });
    return result;
}

// Počisti: vseh 96 intervalov izbranega dne z null
function clearEntries() {
    var result = [];
    for (var slot = 0; slot < 96; slot++) result.push([slotTs(slot), null]);
    return result;
}

function setStatus(text, cls) {
    var el = $el('mswStatus');
    el.textContent = text;
    el.className = 'msw-status' + (cls ? ' ' + cls : '');
}

function escapeHtml(s) {
    return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
}

function dayText() {
    var d = dayStart(S.day);
    return (S.day ? 'jutri ' : 'danes ') + d.getDate() + '. ' + (d.getMonth() + 1) + '.';
}

function render() {
    var d = dayStart(S.day);
    $el('mswDate').textContent = d.getDate() + '. ' + (d.getMonth() + 1) + '. ' + d.getFullYear();
    $el('mswDay').querySelectorAll('button').forEach(function (b) {
        b.classList.toggle('on', Number(b.getAttribute('data-day')) === S.day);
    });
    var text = $el('mswInput').value;
    var p = parse(text);
    S.parsed = p.errors.length ? null : blocks(p.rows);
    var preview = $el('mswPreview');
    if (!text.trim()) preview.innerHTML = '';
    else if (p.errors.length) preview.innerHTML = p.errors.map(function (e) { return '<div class="msw-err">' + escapeHtml(e) + '</div>'; }).join('');
    else {
        var list = S.parsed.slice();
        if (list[0].from > 0) list.unshift({ from: 0, to: list[0].from, kw: null, untouched: true });
        preview.innerHTML = list.map(function (b) {
            return '<div class="msw-block"><span class="msw-dot" style="background:' + color(b.kw) + '"></span>' +
                label(b.from) + '–' + (b.to === 1440 ? '24:00' : label(b.to)) + ' &nbsp;' + describe(b.kw) +
                (b.untouched ? ' (ni vpisano)' : '') + '</div>';
        }).join('');
    }
    var dev = device();
    $el('mswDevice').textContent = dev ? dev.name : 'ni naprave v datasourcu';
    $el('mswSend').disabled = !S.parsed || !dev || S.sending;
    $el('mswSend').textContent = S.sending ? 'Pošiljam …' : 'Pošlji kot ročni urnik';
    $el('mswClear').disabled = !dev || S.sending;
}

function post(message, okText) {
    var dev = device();
    S.sending = true;
    setStatus('');
    render();
    var payload = { message: message, sender: 'schedule_manual', deviceName: dev.name };
    self.ctx.http.post('/api/rule-engine/' + dev.type + '/' + encodeURIComponent(dev.id) + '/15000', payload)
        .subscribe(function (response) {
            S.sending = false;
            if (response && response.success === true) setStatus(okText + ' (Rule Engine ga je potrdil).', 'ok');
            else setStatus('Ni bilo potrjeno.', 'err');
            render();
        }, function (error) {
            S.sending = false;
            setStatus('Napaka pri pošiljanju (' + (error && error.status) + ').', 'err');
            render();
        });
}

function send() {
    var dev = device();
    if (!S.parsed || !dev || S.sending) return;
    if (!window.confirm('Pošljem ročni urnik za ' + dayText() + ' (' + dev.name + ')? Ročni urnik ima prednost pred avtomatiko.')) return;
    post(entries(S.parsed), 'Urnik za ' + dayText() + ' je poslan');
}

function clearDay() {
    var dev = device();
    if (!dev || S.sending) return;
    if (!window.confirm('Počistim ročni urnik za ' + dayText() + ' (' + dev.name + ')? Ves dan bo veljala avtomatika.')) return;
    post(clearEntries(), 'Ročni urnik za ' + dayText() + ' je počiščen');
}

self.onInit = function () {
    var input = $el('mswInput');
    try { input.value = localStorage.getItem(STORAGE_KEY) || ''; } catch (e) { /* zasebno okno */ }
    input.addEventListener('input', function () {
        try { localStorage.setItem(STORAGE_KEY, input.value); } catch (e) { /* zasebno okno */ }
        setStatus('');
        render();
    });
    $el('mswDay').addEventListener('click', function (e) {
        var b = e.target.closest('button');
        if (!b) return;
        S.day = Number(b.getAttribute('data-day'));
        setStatus('');
        render();
    });
    $el('mswExample').addEventListener('click', function () {
        input.value = EXAMPLE;
        input.dispatchEvent(new Event('input'));
    });
    $el('mswSend').addEventListener('click', send);
    $el('mswClear').addEventListener('click', clearDay);
    render();
};

self.onDataUpdated = function () {
    render();
};

self.onDestroy = function () {
};
