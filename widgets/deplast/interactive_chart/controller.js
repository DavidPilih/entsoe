// Prosojnost podatkov desno od modre črte: 0 = nevidno, 1 = polno vidno.
var FUTURE_DATA_OPACITY = 0.55;
var SOC_INTERVAL_MS = 15 * 60 * 1000;
var MIN_ZOOM_MS = 15 * 60 * 1000;
var MAX_ZOOM_MS = 7 * 24 * 60 * 60 * 1000;
// Telefon (widget ožji od PHONE_WIDTH_PX): privzeto okno zadnje 3 ure + 1 ura vnaprej,
// ker je cel dan (96 četrturnih blokov po ~3 px) na ozkem zaslonu nepregleden.
var PHONE_WIDTH_PX = 560;
var PHONE_PAST_MS = 3 * 60 * 60 * 1000;
var PHONE_AHEAD_MS = 1 * 60 * 60 * 1000;

var CONSUMPTION_FORECAST_COLOR = '#15956b';
var CONSUMPTION_RANGE_COLOR = 'rgba(21, 149, 107, 0.20)';
var FORECAST_SOC_KEY = 'forecasted_soc[%]';
var FORECAST_CONSUMPTION_KEY = 'forecast_consumption[kW]';
var FORECAST_CONSUMPTION_LOWER_KEY = 'forecast_consumption_lower[kW]';
var FORECAST_CONSUMPTION_UPPER_KEY = 'forecast_consumption_upper[kW]';

// Urnik ima tri tipe na enem traku:
//   polnjenje  – polnjenje s polno močjo (+1)
//   praznjenje – praznjenje samo do porabe objekta (poraba − sonce), brez izvoza
//   omrezje    – praznjenje s polno močjo; višek nad porabo gre v omrežje (−1)
var SCHEDULE_TYPES = ['polnjenje', 'praznjenje', 'omrezje'];
var TYPE_COLORS = { polnjenje: '#2e7d32', praznjenje: '#ef6c00', omrezje: '#c62828' };
var TYPE_ICONS = { polnjenje: '🟢', praznjenje: '🟠', omrezje: '🔴' };
var TYPE_NAMES = { polnjenje: 'Polnjenje', praznjenje: 'Praznjenje (poraba)', omrezje: 'Praznjenje v omrežje' };
var EXPORT_TOLERANCE_KW = 0.5;

// Vrednost 15-minutnega intervala, ki vsebuje t; starejša od maxAge ne velja.
function slotValue(values, t, maxAge) {
    var points = validTelemetryPoints(values);
    maxAge = maxAge || SOC_INTERVAL_MS;
    var low = 0, high = points.length - 1, found = -1;
    while (low <= high) {
        var middle = (low + high) >> 1;
        if (points[middle][0] <= t) { found = middle; low = middle + 1; } else high = middle - 1;
    }
    return found >= 0 && t - points[found][0] < maxAge ? points[found][1] : null;
}

// ========== ENERGIJSKI TOKOVI (kopija za Marsigroup) ==========
var FLOW_TOLERANCE_KW = 0.5;
var FLOW_COLORS = {
    polni: '#2e7d32', prazni: '#ef6c00',
    prejem: '#c62828', oddaja: '#1565c0',
    lastna: '#7b1fa2'
};
// Stanje 15-minutnega intervala iz napovedi: baterija (+ polni / − prazni), omrežje
// (prejem / oddaja) in lastna raba = delež porabe, ki ga pokrijeta sonce in baterija.
function energyFlowAt(model, t) {
    model = model || {};
    var battery = slotValue(model.battery, t);
    var imported = slotValue(model.gridImport, t), exported = slotValue(model.gridExport, t);
    var grid = slotValue(model.grid, t);
    if (imported === null && grid !== null) imported = Math.max(0, grid);
    if (exported === null && grid !== null) exported = Math.max(0, -grid);
    var load = slotValue(model.load, t), solar = slotValue(model.solar, t);
    if (battery === null && imported === null && exported === null) return null;
    var share = null;
    if (load !== null && load > FLOW_TOLERANCE_KW && imported !== null)
        share = Math.max(0, Math.min(1, (load - imported) / load));
    return {
        battery: battery, imported: imported, exported: exported, load: load, solar: solar,
        batteryState: battery === null ? null : (battery > FLOW_TOLERANCE_KW ? 'polni' :
            (battery < -FLOW_TOLERANCE_KW ? 'prazni' : null)),
        gridState: exported !== null && exported > FLOW_TOLERANCE_KW ? 'oddaja' :
            (imported !== null && imported > FLOW_TOLERANCE_KW ? 'prejem' : null),
        selfShare: share
    };
}

// Neto poraba objekta (poraba − sonce) v kW, s predznakom: negativna = višek sonca.
// Če napovedi sonca ni, jo izpeljemo iz napovedi omrežja: omrežje − samodejni urnik × moč.
function netLoadAt(model, t) {
    model = model || {};
    var load = slotValue(model.load, t), solar = slotValue(model.solar, t);
    if (load !== null && solar !== null) return load - solar;
    var grid = slotValue(model.grid, t), auto = slotValue(model.original, t), power = valueAtOrBefore(model.power, t);
    if (grid !== null && power > 0) return grid - (auto || 0) * power;
    return load !== null ? Math.max(0, load) : null;
}

// Delež moči (−1 … 1) za tip intervala ob času t.
function actionForType(type, t, model) {
    if (type === 'polnjenje') return 1;
    if (type === 'omrezje') return -1;
    if (type !== 'praznjenje') return 0;
    var power = valueAtOrBefore(model && model.power, t), net = netLoadAt(model, t);
    if (!(power > 0) || net === null) return 0;
    // Baterija pokrije samo neto porabo; višek sonca je ne potrebuje.
    return -Math.min(1, Math.max(0, net) / power);
}

// Tip vrednosti urnika: pozitivno = polnjenje; negativno z izvozom = omrežje, sicer praznjenje.
function classifyAction(value, t, model) {
    value = Number(value);
    if (!isFinite(value) || Math.abs(value) < 1e-6) return null;
    if (value > 0) return 'polnjenje';
    var power = valueAtOrBefore(model && model.power, t), net = netLoadAt(model, t);
    if (power > 0 && net !== null) {
        var tolerance = Math.max(EXPORT_TOLERANCE_KW, power * 0.02);
        return -value * power > Math.max(0, net) + tolerance ? 'omrezje' : 'praznjenje';
    }
    return value <= -0.999 ? 'omrezje' : 'praznjenje';
}

// Vrednost urnika za interval ob času t. Če je tip enak samodejnemu urniku,
// ohranimo izračunano vrednost algoritma (npr. delno polnjenje iz sonca).
function scheduleValueAt(t, active, original, model) {
    if (!active) return 0;
    var previous = slotValue(original, t);
    if (previous !== null && classifyAction(previous, t, model) === active.type) return previous;
    return actionForType(active.type, t, model);
}

function intervalAt(intervals, t) {
    return (intervals || []).find(function (iv) {
        var from = iv.xMin !== undefined ? iv.xMin : iv.from, to = iv.xMax !== undefined ? iv.xMax : iv.to;
        return from <= t && t < to;
    }) || null;
}

// Dobiček = prihodek izvoza baterije v omrežje − strošek energije iz omrežja za polnjenje.
// Cena je v EUR/MWh. Baterija je omejena s SOC (če sta znana začetni SOC in kapaciteta).
function calculateProfit(from, to, intervals, model) {
    model = model || {};
    var result = { revenue: 0, cost: 0, total: 0, covered: 0, exportedKwh: 0, chargedKwh: 0, missing: { power: 0, forecast: 0, price: 0 } };
    if (!(to > from)) return result;
    var capacity = valueAtOrBefore(model.capacity, from);
    var energy = capacity > 0 && isFinite(model.socStart) ? capacity * model.socStart / 100 : null;
    for (var t = Math.floor(from / SOC_INTERVAL_MS) * SOC_INTERVAL_MS; t < to; t += SOC_INTERVAL_MS) {
        var start = Math.max(from, t), span = Math.min(to, t + SOC_INTERVAL_MS) - start;
        if (span <= 0) continue;
        var hours = span / 3600000;
        var power = valueAtOrBefore(model.power, t), net = netLoadAt(model, t);
        var price = slotValue(model.price, t, 3600000);
        if (!(power > 0)) result.missing.power++;
        if (net === null) result.missing.forecast++;
        if (price === null) result.missing.price++;
        if (!(power > 0) || net === null || price === null) continue;
        var battery = scheduleValueAt(t, intervalAt(intervals, t), model.original, model) * power;
        if (energy !== null) {
            var low = capacity * valueOr(model.minSoc, t, 0) / 100, high = capacity * valueOr(model.maxSoc, t, 100) / 100;
            var next = energy + battery * hours;
            if (next > high) battery = Math.max(0, (high - energy) / hours);
            else if (next < low) battery = Math.min(0, (low - energy) / hours);
            energy += battery * hours;
        }
        var grid = net + battery;
        var exported = battery < 0 ? Math.min(-battery, Math.max(0, -grid)) : 0;
        var imported = battery > 0 ? Math.min(battery, Math.max(0, grid)) : 0;
        result.revenue += exported * hours * price / 1000;
        result.cost += imported * hours * price / 1000;
        result.exportedKwh += exported * hours;
        result.chargedKwh += imported * hours;
        result.covered += span;
    }
    result.total = result.revenue - result.cost;
    return result;
}

function valueOr(values, t, fallback) {
    var v = valueAtOrBefore(values, t);
    return v === null ? fallback : v;
}

function consumptionForecastRole(key) {
    if (telemetryMatches(key, [FORECAST_CONSUMPTION_LOWER_KEY])) return 'lower';
    if (telemetryMatches(key, [FORECAST_CONSUMPTION_UPPER_KEY])) return 'upper';
    if (telemetryMatches(key, [FORECAST_CONSUMPTION_KEY])) return 'mean';
    return null;
}

function consumptionSource(entry) {
    var source = entry.datasource || {};
    var id = source.entityId || entry.entityId;
    if (id && typeof id === 'object') id = id.id;
    return String(id || source.name || source.aliasName || 'default');
}

// Pas rišemo neposredno med časovno ujemajočima se mejama, nikoli do ničle.
// Vsak pravokotnik pokrije samo svoj 15-minutni interval; vrzeli ostanejo prazne.
function drawConsumptionRange(chart) {
    var area = chart.chartArea;
    var x = chart.scales.x;
    if (!area || !x) return;
    var c = chart.ctx;
    c.save();
    c.beginPath();
    c.rect(area.left, area.top, area.right - area.left, area.bottom - area.top);
    c.clip();
    c.fillStyle = CONSUMPTION_RANGE_COLOR;
    chart.data.datasets.forEach(function (lower, lowerIndex) {
        if (lower._consumptionRole !== 'lower' || !chart.isDatasetVisible(lowerIndex)) return;
        var y = chart.scales[lower.yAxisID || 'y'];
        if (!y) return;
        var upperIndex = chart.data.datasets.findIndex(function (d) {
            return d._consumptionRole === 'upper' && d._consumptionSource === lower._consumptionSource;
        });
        if (upperIndex < 0 || !chart.isDatasetVisible(upperIndex)) return;
        var upper = new Map(chart.data.datasets[upperIndex].data.map(function (p) { return [p.x, p.y]; }));
        lower.data.forEach(function (point, i) {
            if (point._intervalEnd) return;
            var high = upper.get(point.x);
            if (point.y == null || high == null || !isFinite(point.y) || !isFinite(high) || high < point.y) return;
            var end = Math.min(point.x + SOC_INTERVAL_MS,
                i + 1 < lower.data.length ? lower.data[i + 1].x : Infinity);
            var left = Math.max(area.left, x.getPixelForValue(point.x));
            var right = Math.min(area.right, x.getPixelForValue(end));
            if (right <= left) return;
            var top = y.getPixelForValue(high), bottom = y.getPixelForValue(point.y);
            var split = Math.max(left, Math.min(right, x.getPixelForValue(Date.now())));
            if (split > left) c.fillRect(left, top, split - left, bottom - top);
            if (right > split) {
                c.save();
                c.globalAlpha *= Math.max(0, Math.min(1, FUTURE_DATA_OPACITY));
                c.fillRect(split, top, right - split, bottom - top);
                c.restore();
            }
        });
    });
    c.restore();
}

// Koledarski dan v lokalnem časovnem pasu, kot pri ostalih časovnih oznakah.
function selectedDayBounds(ctx) {
    var reference = ctx.timeWindow && ctx.timeWindow.minTime;
    if (reference == null || !isFinite(Number(reference))) {
        reference = Infinity;
        (ctx.data || []).forEach(function (entry) {
            validTelemetryPoints(entry.data).forEach(function (p) { reference = Math.min(reference, p[0]); });
        });
        if (!isFinite(reference)) reference = Date.now();
    }
    var start = new Date(Number(reference));
    start.setHours(0, 0, 0, 0);
    var end = new Date(start.getTime());
    end.setDate(end.getDate() + 1);
    return { min: start.getTime(), max: end.getTime() };
}

function fullDayTicks(min, max, width) {
    var maxLabels = Math.max(2, Math.floor(width / 65) + 1);
    var steps = [1, 2, 3, 4, 6, 8, 12, 24];
    var hours = steps.find(function (step) { return 24 / step + 1 <= maxLabels; }) || 24;
    var ticks = [{ value: min }];
    for (var hour = hours; hour < 24; hour += hours) {
        var date = new Date(min);
        date.setHours(hour, 0, 0, 0);
        var time = date.getTime();
        if (time > ticks[ticks.length - 1].value && time < max) ticks.push({ value: time });
    }
    ticks.push({ value: max });
    return ticks;
}

function zoomTicks(min, max, width) {
    var labelWidth = max - min > 24 * 60 * 60 * 1000 ? 100 : 65;
    var maxLabels = Math.max(2, Math.floor(width / labelWidth) + 1);
    var steps = [15, 30, 60, 120, 180, 240, 360, 480, 720, 1440, 2880, 4320];
    var step = steps[steps.length - 1] * 60000;
    for (var i = 0; i < steps.length; i++) {
        if ((max - min) / (steps[i] * 60000) <= maxLabels - 1) {
            step = steps[i] * 60000;
            break;
        }
    }
    var ticks = [{ value: min }];
    // Oznake preblizu robov (npr. 13:57 in 14:00) bi se prekrivale, zato jih izpustimo.
    for (var t = Math.ceil(min / step) * step; t < max; t += step) {
        if (t - min >= step / 2 && max - t >= step / 2) ticks.push({ value: t });
    }
    ticks.push({ value: max });
    return ticks;
}

function canonicalSchedule(items) {
    var sorted = items.map(function (iv) {
        return { type: iv.type, from: Number(iv.xMin), to: Number(iv.xMax) };
    }).sort(function (a, b) { return a.type.localeCompare(b.type) || a.from - b.from; });
    var result = [];
    sorted.forEach(function (iv) {
        var previous = result[result.length - 1];
        if (previous && previous.type === iv.type && iv.from <= previous.to) previous.to = Math.max(previous.to, iv.to);
        else result.push(iv);
    });
    return result.sort(function (a, b) { return a.from - b.from || a.type.localeCompare(b.type); });
}

// Enaka oblika kot vhodni schedule_auto: [Unix čas v ms, -1 / 0 / 1].
function encodeManualSchedule(intervals, original, timeWindow, model) {
    var source = validTelemetryPoints(original);
    var from = source.length ? source[0][0] : Number(timeWindow && timeWindow.minTime);
    var to = source.length ? source[source.length - 1][0] + SOC_INTERVAL_MS : Number(timeWindow && timeWindow.maxTime);
    intervals.forEach(function (iv) {
        from = isFinite(from) ? Math.min(from, iv.from) : iv.from;
        to = isFinite(to) ? Math.max(to, iv.to) : iv.to;
    });
    if (!isFinite(from) || !isFinite(to) || to <= from) return [];
    var timestamps = new Set([from, to]);
    source.forEach(function (p) { timestamps.add(p[0]); });
    for (var t = from; t < to; t += SOC_INTERVAL_MS) timestamps.add(t);
    intervals.forEach(function (iv) { timestamps.add(iv.from); timestamps.add(iv.to); });
    return Array.from(timestamps).sort(function (a, b) { return a - b; }).map(function (ts) {
        var active = intervals.find(function (iv) { return iv.from <= ts && ts < iv.to; });
        var value = scheduleValueAt(ts, active, original, Object.assign({ original: original }, model || {}));
        return [ts, Math.round(value * 1000) / 1000];
    });
}

function telemetryMatches(key, names) {
    return key && names.some(function (name) {
        return [key.name, key.label].some(function (value) {
            return String(value || '').trim().toLowerCase() ===
                String(name || '').trim().toLowerCase();
        });
    });
}

// Razvrščene točke se shranijo za vsako tabelo posebej; ob spremembi dolžine ali zadnje točke se izračunajo znova.
// Velike serije (npr. moč na 10 s) se tako ne razvrščajo ob vsakem izrisu.
var TELEMETRY_POINTS_CACHE = typeof WeakMap === 'function' ? new WeakMap() : null;
function validTelemetryPoints(values) {
    if (!values || !values.length) return [];
    var lastPoint = values[values.length - 1];
    var stamp = values.length + ':' + (lastPoint ? lastPoint[0] + '/' + lastPoint[1] : '');
    var cached = TELEMETRY_POINTS_CACHE && TELEMETRY_POINTS_CACHE.get(values);
    if (cached && cached.stamp === stamp) return cached.points;
    var points = computeValidTelemetryPoints(values);
    if (TELEMETRY_POINTS_CACHE) TELEMETRY_POINTS_CACHE.set(values, { stamp: stamp, points: points });
    return points;
}

function computeValidTelemetryPoints(values) {
    return (values || []).filter(function (p) {
        return p && p[0] != null && p[1] != null && String(p[1]).trim() !== '' &&
            isFinite(Number(p[0])) && isFinite(Number(p[1]));
    }).map(function (p) { return [Number(p[0]), Number(p[1])]; })
        .sort(function (a, b) { return a[0] - b[0]; });
}

function mergeSocMeasurements(history, live, min, max) {
    var byTime = new Map();
    validTelemetryPoints(history).concat(validTelemetryPoints(live)).forEach(function (p) {
        if ((!isFinite(min) || p[0] >= min) && (!isFinite(max) || p[0] <= max)) byTime.set(p[0], p);
    });
    return Array.from(byTime.values()).sort(function (a, b) { return a[0] - b[0]; });
}

// Čista računska funkcija: urnik in sonce veljata do naslednje spremembe.
function calculateSocForecast(soc, sun, schedule, end, now, scheduleValues, maxDischargePower, totalCapacity, model) {
    var measured = validTelemetryPoints(soc).filter(function (p) { return p[0] <= now; });
    if (!measured.length) return [];
    var last = measured[measured.length - 1], time = last[0], value = last[1];
    if (!(end > time)) return [];
    var commands = validTelemetryPoints(scheduleValues);
    var powers = validTelemetryPoints(maxDischargePower);
    var capacities = validTelemetryPoints(totalCapacity);
    if (!powers.length || !capacities.length) return [];
    model = model || {};
    function setting(key, t, fallback) {
        var v = valueAtOrBefore(model[key], t);
        return v === null ? fallback : v;
    }
    var boundaries = [time, end];
    for (var t = (Math.floor(time / SOC_INTERVAL_MS) + 1) * SOC_INTERVAL_MS; t < end; t += SOC_INTERVAL_MS) boundaries.push(t);
    [commands, powers, capacities].forEach(function (series) {
        series.forEach(function (p) { if (p[0] > time && p[0] < end) boundaries.push(p[0]); });
    });
    schedule.forEach(function (iv) {
        [iv.xMin, iv.xMax].forEach(function (ts) { if (ts > time && ts < end) boundaries.push(ts); });
    });
    boundaries.sort(function (a, b) { return a - b; });
    var points = [{x: time, y: value}];
    for (var i = 1; i < boundaries.length; i++) {
        var next = boundaries[i];
        if (next <= time) continue;
        var action = valueAtOrBefore(commands, time);
        if (action === null) {
            var active = schedule.find(function (iv) { return iv.xMin <= time && time < iv.xMax; });
            action = active ? scheduleValueAt(time, active, model.original,
                Object.assign({ power: maxDischargePower }, model)) : 0;
        }
        var power = valueAtOrBefore(powers, time), capacity = valueAtOrBefore(capacities, time);
        if (power === null) power = powers[0][1];
        if (capacity === null) capacity = capacities[0][1];
        if (!(capacity > 0) || !(power > 0)) break;
        action = Math.max(-1, Math.min(1, action));
        var rate = power / capacity * 100 / 3600000 * action;
        var minimum = setting('minSoc', time, 0), maximum = setting('maxSoc', time, 100);
        var raw = value + rate * (next - time);
        if (rate && (raw > maximum || raw < minimum)) {
            var limit = raw > maximum ? maximum : minimum;
            var hit = time + (limit - value) / rate;
            if (hit > time && hit < next) points.push({x: hit, y: limit});
        }
        value = Math.max(minimum, Math.min(maximum, raw));
        points.push({x: next, y: value});
        time = next;
    }
    return points;
}

// Add future percentage telemetry keys to this list (values are already 0–100).
var PERCENT_DATA_KEYS = ['sun_percent', 'sun_data', 'SOC[%]', 'soc'];

// Te serije so prikazane stopničasto; ostale vidne serije so navadne črte.
var STEPPED_DATA_KEYS = ['price', 'bsp cena', 'sun_data', 'forecast_solar[kw]', 'forecast_battery[kw]', 'forecast_grid[kw]',
    'forecast_grid_import[kw]', 'forecast_grid_export[kw]'];

// Marsigroup: izmerjene vrednosti (do zdaj) ob napovedih. flip = obrni predznak, da se ujema z napovedjo
// (P_HEE_kW je + praznjenje, forecast_battery pa + polnjenje). Barva in ime iz nastavitev ključa na widgetu.
var MEASURED_KEYS = { 'p_objekt_kw': { flip: false }, 'p_se_kw': { flip: false }, 'p_prag_kw': { flip: false },
    'p_hee_kw': { flip: true } };
function measuredKeyInfo(dataKey) {
    return dataKey ? MEASURED_KEYS[String(dataKey.name || '').trim().toLowerCase()] || null : null;
}
// Preklop "Napoved": skrije vse napovedi (forecast_*), izmerjene vrednosti ostanejo.
var SHOW_FORECAST_STORAGE = 'marsiChartShowForecast';
function loadShowForecast() {
    try { return localStorage.getItem(SHOW_FORECAST_STORAGE) !== '0'; } catch (e) { return true; }
}
function saveShowForecast(on) {
    try { localStorage.setItem(SHOW_FORECAST_STORAGE, on ? '1' : '0'); } catch (e) { /* zasebno okno */ }
}

// Ti podatki so na voljo izračunom widgeta, na grafu pa se ne prikažejo.
var HIDDEN_DATA_KEYS = [
    'schedule_auto',
    'forecast_result[EUR]',
    'battery_model_power[kW]', 'battery_model_capacity[kWh]',
    'battery_model_min_soc[%]', 'battery_model_max_soc[%]',
    'max_discharge_power[kW]',
    'total_capacity[kWh]',
    'forecast_grid_to_battery[kW]', 'forecast_solar_to_battery[kW]',
    // Marsigroup: prejem/oddaja sta na traku energijskih tokov, na grafu podvajata napoved omrežja
    'forecast_grid_import[kW]', 'forecast_grid_export[kW]',
    // Deplast: cena (BSP, ključ 'price' iz aliasa entsoe) je prikazana – svoja os desno (David 2026-11-26)
    // Marsigroup: sun_percent podvaja "Sonce – napoved" (ostane za lokalni izračun SOC)
    'sun_percent', 'sun_data'
];

function isHiddenDataKey(dataKey) {
    if (telemetryMatches(dataKey, HIDDEN_DATA_KEYS)) return true;
    if (!dataKey) return false;
    return [dataKey.name, dataKey.label].some(function (value) {
        var key = String(value || '').trim().toLowerCase();
        return key.indexOf('max_discharge_power') !== -1 ||
            key.indexOf('total_capacity') !== -1;
    });
}

function isPercentDataKey(dataKey) {
    if (!dataKey) return false;
    return [dataKey.name, dataKey.label].some(function (value) {
        return String(value || '').toLowerCase().indexOf('[%]') !== -1;
    });
}

function isActivePowerDataKey(dataKey) {
    if (!dataKey) return false;
    return [dataKey.name, dataKey.label].some(function (value) {
        return String(value || '').trim().toLowerCase().indexOf('active_power_total') !== -1;
    });
}

// Vse, kar ima v imenu ali labelu "kw" (kW, KW, [kW], consumption[kW]), gre na os moči.
// "kwh" je izvzet.
function isKwDataKey(dataKey) {
    if (!dataKey) return false;
    return [dataKey.name, dataKey.label].some(function (value) {
        return String(value || '').toLowerCase().indexOf('[kw]') !== -1;
    });
}

function valueAtOrBefore(values, time) {
    var points = validTelemetryPoints(values);
    var low = 0, high = points.length - 1, found = -1;
    while (low <= high) {
        var middle = (low + high) >> 1;
        if (points[middle][0] <= time) {
            found = middle;
            low = middle + 1;
        } else high = middle - 1;
    }
    return found >= 0 ? points[found][1] : null;
}

// Poišče vrednost na dejanskem času, ne na skupnem indeksu različnih serij.
function telemetryAtTime(dataset, time) {
    var points = dataset.data || [];
    if (!points.length || !isFinite(time) || time < Number(points[0].x) ||
        time > Number(points[points.length - 1].x)) return null;
    var low = 0, high = points.length - 1;
    while (low < high) {
        var mid = Math.ceil((low + high) / 2);
        if (Number(points[mid].x) <= time) low = mid;
        else high = mid - 1;
    }
    var a = points[low], b = points[low + 1];
    if (a.y == null || !isFinite(Number(a.y))) return null;
    var value = Number(a.y), index = low;
    if (b && time > Number(a.x)) {
        if (b.y == null || !isFinite(Number(b.y))) return null;
        var fraction = (time - Number(a.x)) / (Number(b.x) - Number(a.x));
        if (!dataset.stepped) value += (Number(b.y) - value) * fraction;
        else if (dataset.stepped === 'after' || (dataset.stepped === 'middle' && fraction >= 0.5)) value = Number(b.y);
        if (fraction > 0.5) index++;
    }
    return { value: value, index: index };
}

// Marsigroup: graf mora ob nalaganju in ob "Cel dan" vedno pokazati realtime "Current day".
// TB ob povečavi preklopi okno widgeta na fiksno zgodovino; če se dashboard nato shrani, se ta
// zgodovina zapiše v nastavitve in graf se ob osvežitvi odpre na starem datumu. Zato okno popravimo sami.
function currentDayTimewindow(base) {
    var tw = JSON.parse(JSON.stringify(base || {}));
    tw.selectedTab = 0;
    tw.realtime = Object.assign({}, tw.realtime, { realtimeType: 1, quickInterval: 'CURRENT_DAY', timewindowMs: 86400000 });
    tw.aggregation = tw.aggregation || { type: 'NONE', limit: 50000 };
    return tw;
}
// Vrne true, če je okno nastavljeno na realtime "Current day" (ali je že bilo tako).
function forceRealtimeCurrentDay(onlyIfHistory) {
    var ctx = self.ctx;
    var sub = ctx.defaultSubscription;
    var cfg = ctx.widgetConfig || {};
    var current = (sub && sub.timeWindowConfig) || cfg.timewindow;
    var isRealtimeDay = current && current.selectedTab !== 1 && current.realtime &&
        current.realtime.quickInterval === 'CURRENT_DAY';
    if (onlyIfHistory && isRealtimeDay) return true;
    var tw = currentDayTimewindow(cfg.timewindow || current);
    cfg.timewindow = tw;                        // ob shranjevanju dashboarda ostane realtime
    if (sub && typeof sub.updateTimewindowConfig === 'function') {
        sub.originalTimewindow = JSON.parse(JSON.stringify(tw));   // tudi "reset" vrne na Current day
        sub.updateTimewindowConfig(tw);
        return true;
    }
    return false;
}

self.onInit = function () {
    forceRealtimeCurrentDay(true);
    Chart.Interaction.modes.socTimeCursor = function (chart, event) {
        var area = chart.chartArea;
        if (!area || event.x < area.left || event.x > area.right ||
            event.y < area.top || event.y > area.bottom) return [];
        var time = chart.scales.x.getValueForPixel(event.x);
        chart._tooltipTime = time;
        var selected = [];
        chart.data.datasets.forEach(function (dataset, datasetIndex) {
            if (!chart.isDatasetVisible(datasetIndex)) return;
            var sample = telemetryAtTime(dataset, time);
            if (!sample) return;
            var element = chart.getDatasetMeta(datasetIndex).data[sample.index];
            if (element) selected.push({ element: element, datasetIndex: datasetIndex, index: sample.index });
        });
        return selected;
    };
    var ctx = self.ctx;
    var container = ctx.$container[0];
    container.innerHTML =
        '<div style="display:flex; flex-direction:column; width:100%; min-width:0; max-width:100%; height:100%; gap:6px;">' +
        '  <div style="display:flex; flex-wrap:wrap; min-width:0; align-items:center; gap:8px; padding:8px 10px; border:1px solid #e8edf3; border-radius:10px; background:#fff; box-shadow:0 1px 3px rgba(20,45,75,0.06);">' +
        '    <button id="saveSchedule" type="button" style="display:none; background:#1976d2; color:white; border:0; border-radius:4px; padding:6px 14px; cursor:pointer;">Shrani</button>' +
        '    <button id="cancelSchedule" type="button" title="Zavrzi spremembe in vrni zadnji shranjeni urnik" style="display:none; background:#fff; color:#31506e; border:1px solid #c9d6e3; border-radius:4px; padding:5px 13px; margin-left:6px; cursor:pointer;">Prekliči</button>' +
        '    <span id="saveScheduleStatus" role="status" style="font-size:12px; margin-left:8px;"></span>' +
        '    <span style="display:flex; gap:4px; margin-left:8px;">' +
        // Marsigroup: gumbi za časovno obdobje so skriti (David: brez gumbov) – obdobje se spreminja s pinchom/kolescem
        '      <button id="panLeft" type="button" title="Prej" aria-label="Prej" style="display:none; border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#f8fafc; color:#31506e; font-size:12px; cursor:pointer;">◀</button>' +
        '      <button id="zoomOut" type="button" title="Daljše obdobje" aria-label="Oddalji" style="display:none; border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#f8fafc; color:#31506e; font-size:12px; cursor:pointer;">−</button>' +
        '      <button id="zoomIn" type="button" title="Krajše obdobje" aria-label="Približaj" style="display:none; border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#f8fafc; color:#31506e; font-size:12px; cursor:pointer;">+</button>' +
        '      <button id="panRight" type="button" title="Pozneje" aria-label="Pozneje" style="display:none; border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#f8fafc; color:#31506e; font-size:12px; cursor:pointer;">▶</button>' +
        '      <button id="zoomReset" type="button" title="Pokaži cel dan" style="border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#f8fafc; color:#31506e; font-size:12px; cursor:pointer;">Cel dan</button>' +
        '      <button id="forecastToggle" type="button" title="Prikaži / skrij napovedi (črtkano)" style="border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#f8fafc; color:#31506e; font-size:12px; cursor:pointer;">Napoved</button>' +
        '    </span>' +
        '    <span id="typePicker" role="group" aria-label="Tip intervala" style="display:none; gap:4px; margin-left:8px;">' +
    '      <button type="button" data-type="polnjenje" style="border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#fff; font-size:12px; cursor:pointer;">🟢 Polnjenje</button>' +
    '      <button type="button" data-type="praznjenje" style="border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#fff; font-size:12px; cursor:pointer;">🟠 Praznjenje (poraba)</button>' +
    '      <button type="button" data-type="omrezje" style="border:1px solid #d8e2ee; border-radius:6px; padding:5px 10px; background:#fff; font-size:12px; cursor:pointer;">🔴 V omrežje</button>' +
    '    </span>' +
    '    <span id="profitCalculator" style="display:none; font-size:13px; color:#26384a; margin-left:auto; white-space:nowrap; padding:6px 10px; border-radius:7px; background:#f2f7fc; border:1px solid #dce9f5;">' +
        '      Izmerjeni rezultat: <b id="actualProfit">ni izmerjeno</b> · Napoved: <b id="forecastProfit">–</b><span id="totalProfit"></span>' +
        '    </span>' +
        '    <span id="rangeLabel" style="font-size:12px; color:#555; margin-left:12px;"></span>' +
        '  </div>' +
        '  <div id="chartWrap" style="position:relative; flex:1; min-height:0; min-width:0; width:100%; padding:4px 8px 0; border:1px solid #edf1f5; border-radius:10px; background:#fff; box-sizing:border-box;">' +
        '    <canvas id="myChart" style="display:block; max-width:100%; width:100%; height:100%; cursor:grab; touch-action:pan-y;"></canvas>' +
        '  </div>' +
        '  <div id="flowWrap" style="position:relative; height:46px; flex-shrink:0; min-width:0; width:100%; padding:0 8px; border:1px solid #edf1f5; border-radius:10px; background:#fff; box-sizing:border-box;">' +
        '    <canvas id="flowTrack" style="display:block; max-width:100%; width:100%; height:100%;"></canvas>' +
        '  </div>' +
        '  <div id="trackWrap" style="display:none; position:relative; height:96px; flex-shrink:0; min-width:0; width:100%; padding:0 8px 6px; border:1px solid #edf1f5; border-radius:10px; background:#fff; box-sizing:border-box;">' +
        '    <canvas id="scheduleTrack" style="display:block; max-width:100%; width:100%; height:100%; touch-action:none;"></canvas>' +
        '    <button id="deleteInterval" type="button" title="Izbriši izbrani interval (Delete)" style="position:absolute; display:none; z-index:11; transform:translate(-50%,0); background:#fff; color:#c62828; border:1px solid #e3a5a5; border-radius:6px; padding:3px 10px; font-size:12px; cursor:pointer; box-shadow:0 2px 6px rgba(0,0,0,0.15);">Izbriši</button>' +
        '    <div id="dragTooltip" style="position:absolute; display:none; pointer-events:none; background:rgba(0,0,0,0.75); color:white; padding:4px 8px; border-radius:4px; font-size:12px; white-space:nowrap; z-index:10;"></div>' +
        '  </div>' +
        '</div>';

    var canvasElement = document.getElementById('myChart');
    var trackCanvas    = document.getElementById('scheduleTrack');
    var trackWrap      = document.getElementById('trackWrap');
    var flowCanvas     = document.getElementById('flowTrack');
    var flowWrap       = document.getElementById('flowWrap');
    var flowCtx        = flowCanvas.getContext('2d');
    var rangeLabel     = document.getElementById('rangeLabel');
    var actualProfit   = document.getElementById('actualProfit');
    var forecastProfit = document.getElementById('forecastProfit');
    var totalProfit    = document.getElementById('totalProfit');
    var dragTooltip    = document.getElementById('dragTooltip');
    var trackCtx       = trackCanvas.getContext('2d');
    var saveButton = container.querySelector('#saveSchedule');
    var saveStatus = container.querySelector('#saveScheduleStatus');
    var cancelButton = container.querySelector('#cancelSchedule');
    var deleteButton = container.querySelector('#deleteInterval');
    var zoomOutButton = container.querySelector('#zoomOut');
    var zoomInButton = container.querySelector('#zoomIn');
    var zoomResetButton = container.querySelector('#zoomReset');
    var typeButtons = Array.prototype.slice.call(container.querySelectorAll('#typePicker button'));
    var selectedType = 'omrezje';
    function syncTypeButtons() {
        typeButtons.forEach(function (button) {
            var type = button.getAttribute('data-type'), active = type === selectedType;
            button.setAttribute('aria-pressed', active ? 'true' : 'false');
            button.style.borderColor = active ? TYPE_COLORS[type] : '#d8e2ee';
            button.style.boxShadow = active ? '0 0 0 1px ' + TYPE_COLORS[type] : 'none';
            button.style.fontWeight = active ? '600' : '400';
        });
    }
    typeButtons.forEach(function (button) {
        button.addEventListener('click', function () {
            selectedType = button.getAttribute('data-type');
            syncTypeButtons();
        });
    });
    syncTypeButtons();
    var zoomRange = null;
    var panState = null;
    var baseDay = selectedDayBounds(ctx);
    // Na telefonu gumb "Cel dan" preklaplja med celim dnem in 4-urnim oknom.
    var phoneFullDay = false;  // Marsigroup: telefon privzeto pokaže 4 ure (3 h nazaj + 1 h naprej), "Cel dan" preklopi
    function isPhone() {
        return container.clientWidth > 0 && container.clientWidth < PHONE_WIDTH_PX;
    }
    // Privzeto prikazano obdobje (brez ročne povečave): na telefonu 4 ure okoli zdaj, sicer cel dan.
    function defaultRange() {
        if (!isPhone() || phoneFullDay) return baseDay;
        var now = Date.now();
        if (now < baseDay.min || now > baseDay.max) return baseDay;
        var span = PHONE_PAST_MS + PHONE_AHEAD_MS;
        // Okno ostane znotraj naloženega dne (npr. ob 1:00 je od 0:00 do 4:00).
        // Začetek na celo četrt ure, da se bloki urnika in oznake osi lepo poravnajo.
        var start = Math.floor((now - PHONE_PAST_MS) / SOC_INTERVAL_MS) * SOC_INTERVAL_MS;
        var min = Math.max(baseDay.min, Math.min(start, baseDay.max - span));
        return { min: min, max: min + span };
    }
    var loadedWindow = {
        min: Number(ctx.timeWindow && ctx.timeWindow.minTime),
        max: Number(ctx.timeWindow && ctx.timeWindow.maxTime)
    };
    var requestedWindows = [];
    var zoomRequestTimer = null;

    var hoverTime = null;

    function drawHoverTimeLine(drawingCtx, activeChart, top, bottom) {
        var axis = activeChart.scales.x;
        var area = activeChart.chartArea;
        if (hoverTime === null || !axis || !area) return;
        var x = axis.getPixelForValue(hoverTime);
        if (!isFinite(x) || x < area.left || x > area.right) return;
        drawingCtx.save();
        drawingCtx.beginPath();
        drawingCtx.rect(area.left, top, area.right - area.left, bottom - top);
        drawingCtx.clip();
        drawingCtx.beginPath();
        drawingCtx.setLineDash([5, 4]);
        drawingCtx.strokeStyle = '#808080';
        drawingCtx.lineWidth = 1.5;
        drawingCtx.moveTo(x, top);
        drawingCtx.lineTo(x, bottom);
        drawingCtx.stroke();
        drawingCtx.restore();
    }

    // Modra oznaka trenutnega časa; vidna samo znotraj prikazanega obdobja.
    function drawCurrentTimeLine(drawingCtx, activeChart, top, bottom) {
        var axis = activeChart.scales.x;
        if (!axis || !activeChart.chartArea) return;
        var now = Date.now();
        if (now < axis.min || now > axis.max) return;
        var x = axis.getPixelForValue(now);
        if (!isFinite(x)) return;
        drawingCtx.save();
        drawingCtx.beginPath();
        drawingCtx.rect(activeChart.chartArea.left, top,
            activeChart.chartArea.right - activeChart.chartArea.left, bottom - top);
        drawingCtx.clip();
        drawingCtx.beginPath();
        drawingCtx.setLineDash([]);
        drawingCtx.strokeStyle = '#2196f3';
        drawingCtx.lineWidth = 2;
        drawingCtx.moveTo(x, top);
        drawingCtx.lineTo(x, bottom);
        drawingCtx.stroke();
        drawingCtx.restore();
    }
    self.ctx.myChart = new Chart(canvasElement, {
        type: 'line',
        data: { datasets: [] },
        plugins: [{
            id: 'consumptionForecastRange',
            beforeDatasetsDraw: drawConsumptionRange
        }, {
            id: 'fullDayRange',
            beforeUpdate: function (activeChart) {
                var currentMin = Number(ctx.timeWindow && ctx.timeWindow.minTime);
                var currentMax = Number(ctx.timeWindow && ctx.timeWindow.maxTime);
                if (isFinite(currentMin) && isFinite(currentMax) &&
                    (currentMin !== loadedWindow.min || currentMax !== loadedWindow.max)) {
                    var requestIndex = requestedWindows.findIndex(function (request) {
                        return Math.abs(currentMin - request.min) < 60000 &&
                            Math.abs(currentMax - request.max) < 60000;
                    });
                    if (requestIndex < 0) {
                        var sameDay = selectedDayBounds(ctx).min === baseDay.min;
                        var sameDuration = Math.abs((currentMax - currentMin) -
                            (loadedWindow.max - loadedWindow.min)) < 60000;
                        if (!sameDay || !sameDuration) {
                            baseDay = selectedDayBounds(ctx);
                            zoomRange = null;
                        }
                        requestedWindows = [];
                    } else {
                        requestedWindows.splice(0, requestIndex + 1);
                    }
                    loadedWindow = { min: currentMin, max: currentMax };
                }
                var shown = zoomRange || defaultRange();
                activeChart.options.scales.x.min = shown.min;
                activeChart.options.scales.x.max = shown.max;
            }
        }, {
            id: 'futureDataOpacity',
            beforeDatasetsDraw: function (activeChart) {
                // Ista časovna meja za vse podatkovne serije v tem izrisu.
                activeChart._futureOpacityNow = Date.now();
            },
            beforeDatasetDraw: function (activeChart, args) {
                var area = activeChart.chartArea;
                var axis = activeChart.scales.x;
                var split = axis.getPixelForValue(activeChart._futureOpacityNow);
                if (!isFinite(split)) split = area.right;
                split = Math.max(area.left, Math.min(area.right, split));
                activeChart._futureOpacitySplit = split;

                // Običajni izris omejimo na preteklost.
                var c = activeChart.ctx;
                var dataset = activeChart.data.datasets[args.index];
                var hidePastSocForecast = dataset && dataset._receivedSocForecast;
                c.save();
                c.beginPath();
                c.rect(area.left, area.top,
                    hidePastSocForecast ? 0 : split - area.left,
                    area.bottom - area.top);
                c.clip();
            },
            afterDatasetDraw: function (activeChart, args) {
                var c = activeChart.ctx;
                c.restore();
                var area = activeChart.chartArea;
                var split = activeChart._futureOpacitySplit;
                if (split >= area.right) return;

                // Prihodnost izrišemo posebej s prosojnostjo. Rez je točno
                // pri trenutnem času, tudi sredi stopničastega odseka.
                c.save();
                try {
                    c.beginPath();
                    c.rect(split, area.top, area.right - split, area.bottom - area.top);
                    c.clip();
                    c.globalAlpha *= Math.max(0, Math.min(1, FUTURE_DATA_OPACITY));
                    args.meta.controller.draw();
                } finally {
                    c.restore();
                }
            }
        }, {
            id: 'currentTimeLine',
            afterDraw: function (activeChart) {
                var area = activeChart.chartArea;
                if (area) {
                    drawHoverTimeLine(activeChart.ctx, activeChart, area.top, area.bottom);
                    drawCurrentTimeLine(activeChart.ctx, activeChart, area.top, area.bottom);
                }
                // Trak vedno izrišemo skupaj z grafom (npr. po samodejni spremembi velikosti),
                // da nikoli ne ostane narisan po prejšnji velikosti grafa.
                if (ctx._renderTrack) ctx._renderTrack(true);
            }
        }],
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            interaction: { mode: 'socTimeCursor', intersect: false },
            scales: {
                x: {
                    type: 'time',
                    time: { unit: 'minute', displayFormats: { minute: 'HH:mm' } },
                    ticks: {
                        maxRotation: 0, autoSkip: false,
                        callback: function (value) {
                            if (Number(value) === this.max && this.min === baseDay.min &&
                                this.max === baseDay.max) return '24:00';
                            var date = new Date(Number(value));
                            var hour = String(date.getHours()).padStart(2, '0') + ':' +
                                String(date.getMinutes()).padStart(2, '0');
                            return this.max - this.min > 24 * 60 * 60 * 1000
                                ? String(date.getDate()).padStart(2, '0') + '.' +
                                  String(date.getMonth() + 1).padStart(2, '0') + ' ' + hour
                                : hour;
                        }
                    },
                    afterBuildTicks: function (axis) {
                        var width = axis.width || (axis.chart && axis.chart.width) || 600;
                        axis.ticks = axis.min === baseDay.min && axis.max === baseDay.max
                            ? fullDayTicks(axis.min, axis.max, width)
                            : zoomTicks(axis.min, axis.max, width);
                    }
                },
                // Deplast: os cene (BSP) desno; 'auto' = vidna samo, ko je na njej serija.
                y: {
                    display: 'auto',
                    position: 'right',
                    beginAtZero: false,
                    title: { display: true, text: 'BSP cena [€/MWh]' },
                    ticks: { callback: function (value) { return value + ' €'; } },
                    grid: { drawOnChartArea: false }
                },
                yPercent: {
                    type: 'linear',
                    position: 'right',
                    min: 0,
                    max: 100,
                    title: { display: true, text: 'Odstotki' },
                    ticks: {
                        stepSize: 20,
                        callback: function (value) { return value + ' %'; }
                    },
                    grid: { drawOnChartArea: false }
                },
                yPower: {
                    type: 'linear',
                    position: 'left',
                    title: { display: true, text: 'Moč [kW]' },
                    ticks: {
                        callback: function (value) { return value + ' kW'; }
                    }
                }
            },
            plugins: {
                tooltip: {
                    mode: 'socTimeCursor',
                    intersect: false,
                    callbacks: {
                        title: function (items) {
                            if (!items.length) return '';
                            return new Date(items[0].chart._tooltipTime).toLocaleString('sl-SI');
                        },
                        label: function (context) {
                            var label = context.dataset.label || '';
                            var sample = telemetryAtTime(context.dataset, context.chart._tooltipTime);
                            var value = sample ? sample.value.toLocaleString('sl-SI', { maximumFractionDigits: 2 }) : '–';
                            var unit = context.dataset.yAxisID === 'yPercent' ? ' %' :
                                (context.dataset.yAxisID === 'yPower' ? ' kW' : ' €/MWh');
                            return (label ? label + ': ' : '') + value + unit;
                        }
                    }
                }
            }
        }
    });

    var chart = self.ctx.myChart;

    function seriesByName(names) {
        return (ctx.data || []).find(function (entry) {
            return telemetryMatches(entry.dataKey, names);
        });
    }

    function scheduleModel() {
        function series(names) { var entry = seriesByName(names); return entry ? entry.data : null; }
        return {
            power: series(['battery_model_power[kw]']) || series(['max_charge_discharge_power[kw]', 'max_discharge_power[kw]']),
            capacity: series(['battery_model_capacity[kwh]']) || series(['battery_rated_capacity[kwh]', 'total_capacity[kwh]']),
            minSoc: series(['battery_model_min_soc[%]']),
            maxSoc: series(['battery_model_max_soc[%]']),
            load: series([FORECAST_CONSUMPTION_KEY]),
            solar: series(['forecast_solar[kw]']),
            grid: series(['forecast_grid[kw]']),
            battery: series(['forecast_battery[kw]']),
            gridImport: series(['forecast_grid_import[kw]']),
            gridExport: series(['forecast_grid_export[kw]']),
            price: series(['price']),
            original: series(['schedule_auto'])
        };
    }
    ctx._scheduleModel = scheduleModel;

    function formatProfit(value) {
        return value === null || !isFinite(value) ? '–' :
            value.toLocaleString('sl-SI', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' €';
    }

    function updateProfitCalculator() {
        if (!chart.scales.x || !actualProfit || !forecastProfit || !totalProfit) return;
        var rangeMin = Number(chart.scales.x.min);
        var rangeMax = Number(chart.scales.x.max);
        if (!isFinite(rangeMin) || !isFinite(rangeMax) || rangeMax <= rangeMin) return;

        // Napoved (ne meritev): prihodek izvoza baterije v omrežje − strošek polnjenja iz omrežja.
        var model = scheduleModel();
        var from = Math.max(rangeMin, Date.now());
        var socSeries = chart.data.datasets.find(function (d) { return d._socSeries; });
        var socSample = socSeries ? telemetryAtTime(socSeries, from) : null;
        model.socStart = socSample ? socSample.value : NaN;
        var profit = calculateProfit(from, rangeMax, intervals, model);
        actualProfit.textContent = 'ni izmerjeno';
        forecastProfit.textContent = profit.covered > 0 ? formatProfit(profit.total) : '–';
        totalProfit.textContent = profit.covered > 0
            ? ' (izvoz ' + formatProfit(profit.revenue) + ' − polnjenje ' + formatProfit(profit.cost) + ')' : '';
        forecastProfit.title = profit.covered > 0
            ? 'V omrežje ' + profit.exportedKwh.toFixed(1) + ' kWh, iz omrežja v baterijo ' + profit.chargedKwh.toFixed(1) + ' kWh'
            : 'Manjkajo podatki (št. 15-min intervalov): moč ' + profit.missing.power + ', napoved porabe/omrežja ' + profit.missing.forecast + ', cena ' + profit.missing.price;
    }

    function updateZoomButtons() {
        var span = chart.scales.x.max - chart.scales.x.min;
        zoomInButton.disabled = span <= MIN_ZOOM_MS + 1;
        zoomOutButton.disabled = span >= MAX_ZOOM_MS - 1;
        var today = new Date();
        today.setHours(0, 0, 0, 0);
        var tomorrow = new Date(today.getTime());
        tomorrow.setDate(tomorrow.getDate() + 1);
        if (isPhone()) {
            // Telefon: gumb vedno deluje kot preklop med 4 urami in celim dnem.
            zoomResetButton.disabled = false;
            zoomResetButton.textContent = phoneFullDay && !zoomRange ? '4 ure' : 'Cel dan';
            zoomResetButton.title = phoneFullDay && !zoomRange ? 'Pokaži zadnje 3 ure in 1 uro naprej' : 'Pokaži cel dan';
            return;
        }
        zoomResetButton.textContent = 'Cel dan';
        zoomResetButton.title = 'Pokaži cel dan';
        zoomResetButton.disabled = Math.abs(chart.scales.x.min - today.getTime()) < 1 &&
            Math.abs(chart.scales.x.max - tomorrow.getTime()) < 1;
    }
    // true, ko je widget zaradi povečave/premika sam zamenjal časovno okno (fiksno zgodovinsko).
    var zoomWindowRequested = false;
    // Del časa, za katerega so podatki že naloženi. Pri realtime "Current day" je maxTime lahko
    // trenutni čas, napoved do 24:00 pa je vseeno naložena, zato šteje cel prikazani dan.
    function loadedRange() {
        var min = Number(ctx.timeWindow && ctx.timeWindow.minTime);
        var max = Number(ctx.timeWindow && ctx.timeWindow.maxTime);
        if (!isFinite(min) || !isFinite(max)) return null;
        if (zoomWindowRequested) return { min: min, max: max };
        return { min: Math.min(min, baseDay.min), max: Math.max(max, baseDay.max) };
    }
    function requestVisibleData() {
        if (zoomRequestTimer) clearTimeout(zoomRequestTimer);
        zoomRequestTimer = setTimeout(function () {
            zoomRequestTimer = null;
            // V načinu urejanja ne menjaj okna: TB bi ga ob shranjevanju dashboarda zapisal v
            // nastavitve widgeta (fiksen datum namesto realtime "Current day").
            if (!zoomRange || ctx.isEdit || !ctx.timewindowFunctions ||
                !ctx.timewindowFunctions.onUpdateTimewindow) return;
            var loaded = loadedRange();
            if (!loaded || zoomRange.min < loaded.min || zoomRange.max > loaded.max) {
                zoomWindowRequested = true;
                requestedWindows.push({ min: zoomRange.min, max: zoomRange.max });
                ctx.timewindowFunctions.onUpdateTimewindow(zoomRange.min, zoomRange.max);
            }
        }, 200);
    }
    function applyZoom(anchor, factor) {
        var axis = chart.scales.x;
        var span = axis.max - axis.min;
        var nextSpan = Math.max(MIN_ZOOM_MS, Math.min(MAX_ZOOM_MS, span * factor));
        if (Math.abs(nextSpan - span) < 1) return;
        var fraction = Math.max(0, Math.min(1, (anchor - axis.min) / span));
        var nextMin = anchor - fraction * nextSpan;
        zoomRange = { min: nextMin, max: nextMin + nextSpan };
        chart.update('none');
        updateZoomButtons();
        requestVisibleData();
        if (ctx._renderTrack) ctx._renderTrack();
    }
    function zoomAtPointer(event) {
        var area = chart.chartArea;
        var rect = canvasElement.getBoundingClientRect();
        if (!area || !rect.width || !rect.height || area.right <= area.left) return;
        var x = (event.clientX - rect.left) * chart.width / rect.width;
        if (x < area.left || x > area.right) return;
        event.preventDefault();
        applyZoom(chart.scales.x.getValueForPixel(x), event.deltaY < 0 ? 0.8 : 1.25);
    }
    function startPan(event) {
        if (event.button !== 0 || panState || pinch) return;   // med pinchom ni premika
        var area = chart.chartArea;
        var rect = canvasElement.getBoundingClientRect();
        if (!area || !rect.width || !rect.height || area.right <= area.left) return;
        var x = (event.clientX - rect.left) * chart.width / rect.width;
        var y = (event.clientY - rect.top) * chart.height / rect.height;
        if (x < area.left || x > area.right || y < area.top || y > area.bottom) return;
        panState = {
            pointerId: event.pointerId,
            startX: event.clientX,
            min: chart.scales.x.min,
            max: chart.scales.x.max,
            plotWidth: (area.right - area.left) * rect.width / chart.width,
            moved: false
        };
        hoverTime = null;
        canvasElement.style.cursor = 'grabbing';
        canvasElement.setPointerCapture(event.pointerId);
    }
    function movePan(event) {
        if (!panState || pinch || event.pointerId !== panState.pointerId) return;
        if (Math.abs(event.clientX - panState.startX) < 3 && !panState.moved) return;
        panState.moved = true;
        var offset = (event.clientX - panState.startX) /
            panState.plotWidth * (panState.max - panState.min);
        zoomRange = { min: panState.min - offset, max: panState.max - offset };
        chart.update('none');
        updateZoomButtons();
        if (ctx._renderTrack) ctx._renderTrack(true);
        event.preventDefault();
    }
    function endPan(event) {
        if (!panState || event.pointerId !== panState.pointerId) return;
        var moved = panState.moved;
        panState = null;
        canvasElement.style.cursor = 'grab';
        if (canvasElement.hasPointerCapture(event.pointerId)) {
            canvasElement.releasePointerCapture(event.pointerId);
        }
        if (moved) {
            requestVisibleData();
            if (ctx._renderTrack) ctx._renderTrack();
        }
    }
    // Pinch (dva prsta skupaj/narazen) na telefonu: spremeni prikazano obdobje okoli sredine med prstoma.
    // touch-action:pan-y na canvasu pusti navpično drsenje strani, pinch in vodoravni premik dobi graf.
    // Med pinchom se premik z enim prstom prekine; manjkajoči podatki se naložijo ob koncu pincha.
    var touches = {};
    var pinch = null;
    function touchList() { return Object.keys(touches).map(function (k) { return touches[k]; }); }
    function pinchInfo() {
        var t = touchList(), rect = canvasElement.getBoundingClientRect();
        var mid = (t[0].x + t[1].x) / 2;
        var px = (mid - rect.left) * chart.width / rect.width;
        return { dist: Math.max(10, Math.abs(t[0].x - t[1].x)), anchor: chart.scales.x.getValueForPixel(px) };
    }
    canvasElement.addEventListener('pointerdown', function (e) {
        if (e.pointerType !== 'touch') return;
        touches[e.pointerId] = { x: e.clientX, y: e.clientY };
        if (touchList().length === 2) {
            if (panState) {
                if (canvasElement.hasPointerCapture(panState.pointerId)) canvasElement.releasePointerCapture(panState.pointerId);
                panState = null;
            }
            pinch = pinchInfo();
        }
    }, true);
    canvasElement.addEventListener('pointermove', function (e) {
        if (!touches[e.pointerId]) return;
        touches[e.pointerId] = { x: e.clientX, y: e.clientY };
        if (!pinch || touchList().length !== 2) return;
        var now = pinchInfo();
        var factor = pinch.dist / now.dist;          // prsta narazen -> factor < 1 -> krajše obdobje
        if (Math.abs(factor - 1) < 0.03) return;
        applyZoomLocal(pinch.anchor, factor);
        pinch = pinchInfo();
        e.preventDefault();
    }, true);
    function endTouch(e) {
        if (!touches[e.pointerId]) return;
        delete touches[e.pointerId];
        if (pinch && touchList().length < 2) { pinch = null; requestVisibleData(); }
    }
    canvasElement.addEventListener('pointerup', endTouch, true);
    canvasElement.addEventListener('pointercancel', endTouch, true);
    // kot applyZoom, a podatke naloži šele ob koncu pincha (ne ob vsakem premiku prstov)
    function applyZoomLocal(anchor, factor) {
        var axis = chart.scales.x;
        var span = axis.max - axis.min;
        var nextSpan = Math.max(MIN_ZOOM_MS, Math.min(MAX_ZOOM_MS, span * factor));
        if (Math.abs(nextSpan - span) < 1) return;
        var fraction = Math.max(0, Math.min(1, (anchor - axis.min) / span));
        var nextMin = anchor - fraction * nextSpan;
        zoomRange = { min: nextMin, max: nextMin + nextSpan };
        chart.update('none');
        updateZoomButtons();
        if (ctx._renderTrack) ctx._renderTrack(true);
    }
    canvasElement.addEventListener('wheel', zoomAtPointer, { passive: false });
    trackCanvas.addEventListener('wheel', zoomAtPointer, { passive: false });
    canvasElement.addEventListener('pointerdown', startPan);
    canvasElement.addEventListener('pointermove', movePan);
    canvasElement.addEventListener('pointerup', endPan);
    canvasElement.addEventListener('pointercancel', endPan);
    zoomInButton.addEventListener('click', function () {
        applyZoom((chart.scales.x.min + chart.scales.x.max) / 2, 0.5);
    });
    zoomOutButton.addEventListener('click', function () {
        applyZoom((chart.scales.x.min + chart.scales.x.max) / 2, 2);
    });
    // Premik obdobja za polovico prikazanega razpona (naloži manjkajoče podatke kot pri povečavi)
    function shiftView(direction) {
        var axis = chart.scales.x;
        var span = axis.max - axis.min;
        var delta = direction * span / 2;
        zoomRange = { min: axis.min + delta, max: axis.max + delta };
        chart.update('none');
        updateZoomButtons();
        requestVisibleData();
        if (ctx._renderTrack) ctx._renderTrack();
    }
    container.querySelector('#panLeft').addEventListener('click', function () { shiftView(-1); });
    container.querySelector('#panRight').addEventListener('click', function () { shiftView(1); });
    var forecastToggle = container.querySelector('#forecastToggle');
    ctx._showForecast = loadShowForecast();
    function updateForecastToggle() {
        var on = ctx._showForecast;
        forecastToggle.textContent = on ? 'Napoved: vklop' : 'Napoved: izklop';
        forecastToggle.style.background = on ? '#2F5D8A' : '#f8fafc';
        forecastToggle.style.color = on ? '#fff' : '#31506e';
        forecastToggle.setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    forecastToggle.addEventListener('click', function () {
        ctx._showForecast = !ctx._showForecast;
        saveShowForecast(ctx._showForecast);
        updateForecastToggle();
        self.onDataUpdated();
    });
    updateForecastToggle();
    zoomResetButton.addEventListener('click', function () {
        if (zoomRequestTimer) clearTimeout(zoomRequestTimer);
        zoomRequestTimer = null;
        var today = new Date();
        today.setHours(0, 0, 0, 0);
        var tomorrow = new Date(today.getTime());
        tomorrow.setDate(tomorrow.getDate() + 1);
        baseDay = { min: today.getTime(), max: tomorrow.getTime() };
        // Telefon: iz 4 ur (ali povečave) na cel dan, iz celega dne nazaj na 4 ure.
        phoneFullDay = isPhone() && (!!zoomRange || !phoneFullDay);
        zoomRange = null;
        // Vrni nastavljeno okno widgeta (realtime "Current day"), da se podatki spet sproti osvežujejo.
        // Marsigroup: vedno realtime "Current day", tudi če je v nastavitvah ostala fiksna zgodovina.
        if (forceRealtimeCurrentDay(false)) {
            zoomWindowRequested = false;
            requestedWindows = [];
        } else if (zoomWindowRequested && ctx.timewindowFunctions && ctx.timewindowFunctions.onResetTimewindow) {
            zoomWindowRequested = false;
            requestedWindows = [];
            ctx.timewindowFunctions.onResetTimewindow();
        } else {
            var loaded = loadedRange();
            if (!loaded || baseDay.min < loaded.min || baseDay.max > loaded.max) {
                // Nastavljeno okno ne vsebuje današnjega dne: naloži ga kot prej.
                zoomRange = { min: baseDay.min, max: baseDay.max };
                requestVisibleData();
            }
        }
        chart.update('none');
        updateZoomButtons();
        if (ctx._renderTrack) ctx._renderTrack();
    });
    ctx._removeZoomListeners = function () {
        if (zoomRequestTimer) clearTimeout(zoomRequestTimer);
        canvasElement.removeEventListener('wheel', zoomAtPointer);
        trackCanvas.removeEventListener('wheel', zoomAtPointer);
        canvasElement.removeEventListener('pointerdown', startPan);
        canvasElement.removeEventListener('pointermove', movePan);
        canvasElement.removeEventListener('pointerup', endPan);
        canvasElement.removeEventListener('pointercancel', endPan);
    };
    ctx._updateZoomButtons = updateZoomButtons;
    updateZoomButtons();
    var liveSoc = [];
    var liveSubscription = null;
    var liveRequest = null;
    var liveStarting = false;
    var disposed = false;

    function acceptLiveSoc(entries) {
        if (disposed) return;
        var entry = (entries || []).find(function (d) { return telemetryMatches(d.dataKey, ['soc[%]', 'soc']); });
        if (!entry) return;
        var min = ctx.timeWindow && ctx.timeWindow.minTime;
        liveSoc = mergeSocMeasurements(liveSoc, entry.data, min == null ? -Infinity : Number(min), Infinity);
        if (ctx._renderTrack) ctx._renderTrack();
    }
    ctx._acceptLiveSoc = acceptLiveSoc;
    ctx._ensureLiveSoc = function () {
        if (disposed || liveStarting || liveSubscription || !ctx.subscriptionApi) return;
        var source = (ctx.datasources || []).find(function (ds) {
            return (ds.dataKeys || []).some(function (key) { return telemetryMatches(key, ['soc[%]', 'soc']); });
        });
        if (!source) return;
        var copy = Object.assign({}, source);
        copy.dataKeys = source.dataKeys.filter(function (key) { return telemetryMatches(key, ['soc[%]', 'soc']); })
            .map(function (key) { return Object.assign({}, key); });
        copy.latestDataKeys = [];
        liveStarting = true;
        liveRequest = ctx.subscriptionApi.createSubscription({
            type: 'latest', datasources: [copy],
            callbacks: {
                onDataUpdated: function (subscription) { acceptLiveSoc(subscription.data); },
                onDataUpdateError: function (subscription, error) { console.error('SOC live update:', error); }
            }
        }, true).subscribe(function (subscription) {
            liveStarting = false;
            if (disposed) { ctx.subscriptionApi.removeSubscription(subscription.id); return; }
            liveSubscription = subscription;
            acceptLiveSoc(subscription.data);
        }, function (error) {
            liveStarting = false;
            console.error('SOC live subscription:', error);
        });
    };
    ctx._destroyLiveSoc = function () {
        disposed = true;
        if (liveRequest) liveRequest.unsubscribe();
        if (liveSubscription) ctx.subscriptionApi.removeSubscription(liveSubscription.id);
        ctx._acceptLiveSoc = null;
        ctx._ensureLiveSoc = null;
    };

    function updateSocForecast() {
        var data = ctx.data || [];
        var soc = data.find(function (d) { return telemetryMatches(d.dataKey, ['soc[%]', 'soc']); });
        var sun = data.find(function (d) { return telemetryMatches(d.dataKey, ['sun_data', 'sun_percent']); });
        var autoSchedule = data.find(function (d) { return telemetryMatches(d.dataKey, ['schedule_auto']); });
        var maxDischargePower = data.find(function (d) { return telemetryMatches(d.dataKey, ['battery_model_power[kw]']); }) || data.find(function (d) {
            return telemetryMatches(d.dataKey, ['battery_model_power[kw]', 'max_charge_discharge_power[kw]', 'max_discharge_power[kw]']);
        });
        var totalCapacity = data.find(function (d) { return telemetryMatches(d.dataKey, ['battery_model_capacity[kwh]']); }) || data.find(function (d) {
            return telemetryMatches(d.dataKey, ['battery_model_capacity[kwh]', 'battery_rated_capacity[kwh]', 'total_capacity[kwh]']);
        });
        var end = chart.scales.x.max;
        var now = Date.now();
        var min = chart.scales.x.min;
        var measurements = mergeSocMeasurements(soc && soc.data, liveSoc,
            min == null ? -Infinity : Number(min), Math.min(now, end));
        // Prihodnost je prejeta napoved SOC (forecasted_soc[%]) iz izračuna na strežniku.
        var received = data.find(function (d) { return telemetryMatches(d.dataKey, [FORECAST_SOC_KEY]); });
        var socSeries = chart.data.datasets.find(function (d) { return d._socSeries; });
        if (socSeries) {
            // Ena črta: izmerjeni SOC do zdaj, nato napoved. Dokler urnik ni spremenjen, je to prejeta
            // napoved strežnika; po spremembi urnika lokalni izračun za spremenjeni urnik.
            var measured = measurements
                .filter(function (p) { return p[0] <= now; })
                .map(function (p) { return { x: p[0], y: p[1] }; });
            var lastMeasured = measured.length ? measured[measured.length - 1].x : -Infinity;
            var edited = ctx._scheduleEdited || ctx._scheduleLocalOverride;
            var future;
            if (edited) {
                future = calculateSocForecast(measurements, sun && sun.data, intervals, end, now, [],
                    maxDischargePower && maxDischargePower.data, totalCapacity && totalCapacity.data, scheduleModel())
                    .slice(1);
            } else {
                future = validTelemetryPoints(received && received.data)
                    .filter(function (p) { return p[0] > Math.max(now, lastMeasured); })
                    .map(function (p) { return { x: p[0], y: p[1] }; });
            }
            socSeries.label = edited ? 'SOC (lokalna napoved)' : 'SOC';
            socSeries.data = measured.concat(future);
            // Stopničasto kot napoved omrežja.
            socSeries.stepped = 'before';
            socSeries.tension = 0;
            socSeries.borderDash = [];
            socSeries.yAxisID = 'yPercent';
        }
        chart.update('none');
    }

    // ========== STATE ==========
    var intervals = [];
    var savedSchedule = '[]';
    var savingSchedule = false;
    var saveRequest = null;
    ctx._scheduleEdited = false;
    ctx._scheduleLocalOverride = false;

    function syncSaveButton() {
        ctx._scheduleEdited = JSON.stringify(canonicalSchedule(intervals)) !== savedSchedule;
        saveButton.style.display = ctx._scheduleEdited || savingSchedule ? 'inline-block' : 'none';
        saveButton.disabled = savingSchedule || isDragging || isMoving || isResizing;
        saveButton.textContent = savingSchedule ? 'Shranjujem …' : 'Shrani';
        cancelButton.style.display = ctx._scheduleEdited && !savingSchedule ? 'inline-block' : 'none';
        cancelButton.disabled = savingSchedule || isDragging || isMoving || isResizing;
    }
    // Prekliči: zavrže neshranjene spremembe in vrne trak na zadnji shranjeni (oz. naloženi) urnik.
    function cancelSchedule() {
        if (savingSchedule || isDragging || isMoving || isResizing) return;
        var saved = [];
        try { saved = JSON.parse(savedSchedule) || []; } catch (e) { saved = []; }
        intervals = saved.map(function (s) {
            return { id: 'iv_' + (idCounter++), type: s.type, xMin: Number(s.from), xMax: Number(s.to) };
        });
        ctx._scheduleEdited = false;
        saveStatus.textContent = 'Spremembe so preklicane.';
        renderTrack();
    }
    function getScheduleDevice() {
        var entry = (ctx.data || []).find(function (d) { return telemetryMatches(d.dataKey, ['schedule_auto']); });
        var source = entry && entry.datasource;
        if (!source || !source.entityId) source = (ctx.datasources || []).find(function (ds) {
            return ds.entityId && (ds.dataKeys || []).some(function (key) { return telemetryMatches(key, ['schedule_auto']); });
        });
        if (!source) return null;
        var entity = source.entityId;
        var type = typeof entity === 'object' ? entity.entityType : source.entityType;
        if (type && type !== 'DEVICE') return null;
        return { entityId: typeof entity === 'object' ? entity.id : entity, entityName: source.entityName || source.name || '' };
    }
    function saveSchedule() {
        syncSaveButton();
        if (!ctx._scheduleEdited || saveButton.disabled) return;
        var device = getScheduleDevice();
        if (!device || !device.entityId) {
            saveStatus.textContent = 'Napaka: naprava za schedule_auto ni določena na widgetu.';
            return;
        }
        var snapshot = canonicalSchedule(intervals);
        var source = (ctx.data || []).find(function (d) { return telemetryMatches(d.dataKey, ['schedule_auto']); });
        var schedule = encodeManualSchedule(snapshot, source && source.data, ctx.timeWindow, scheduleModel());
        if (!schedule.length) {
            saveStatus.textContent = 'Napaka: časovno obdobje urnika ni določeno.';
            return;
        }
        var payload = { message: schedule, sender: 'schedule_manual', deviceName: device.entityName };
        savingSchedule = true;
        ctx._savingSchedule = true;
        saveStatus.textContent = '';
        syncSaveButton();
        function finish(error) {
            savingSchedule = false;
            ctx._savingSchedule = false;
            if (disposed) return;
            if (error) saveStatus.textContent = error;
            else {
                savedSchedule = JSON.stringify(snapshot);
                ctx._scheduleLocalOverride = true;
                saveStatus.textContent = 'Rule Engine je potrdil urnik.';
            }
            syncSaveButton();
        }
        try {
            saveRequest = self.ctx.http.post(
                '/api/rule-engine/DEVICE/' + encodeURIComponent(device.entityId) + '/15000', payload
            ).subscribe(function (response) {
                if (!response || response.success !== true) {
                    finish('Urnik ni bil potrjen. Spremembe so ohranjene.');
                    return;
                }
                finish(null);
            }, function (error) {
                finish('Napaka pri pošiljanju (' + error.status + '). Spremembe so ohranjene.');
            });
        } catch (error) {
            finish('Napaka pri pošiljanju. Spremembe so ohranjene.');
        }
    }
    function deleteSelectedInterval() {
        if (!selectedIntervalId || isDragging || isMoving || isResizing || savingSchedule) return;
        intervals = intervals.filter(function (iv) { return iv.id !== selectedIntervalId; });
        selectedIntervalId = null;
        ctx._scheduleEdited = true;
        renderTrack();
    }
    function onScheduleKey(e) {
        if (!selectedIntervalId) return;
        var tag = (e.target && e.target.tagName || '').toLowerCase();
        if (tag === 'input' || tag === 'textarea' || (e.target && e.target.isContentEditable)) return;
        if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteSelectedInterval(); }
        else if (e.key === 'Escape') { selectedIntervalId = null; renderTrack(); }
    }
    deleteButton.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
    deleteButton.addEventListener('click', deleteSelectedInterval);
    document.addEventListener('keydown', onScheduleKey);
    saveButton.addEventListener('click', saveSchedule);
    cancelButton.addEventListener('click', cancelSchedule);
    ctx._destroyScheduleSave = function () {
        saveButton.removeEventListener('click', saveSchedule);
        cancelButton.removeEventListener('click', cancelSchedule);
        deleteButton.removeEventListener('click', deleteSelectedInterval);
        document.removeEventListener('keydown', onScheduleKey);
        if (saveRequest) saveRequest.unsubscribe();
    };
    var idCounter = 0;
    var isDragging = false;
    var startX = null;
    var draftType = null;
    var ctrlHeld = false;
    var selectedIntervalId = null;
    var moveDownClientX = null;
    var moveIsClick = false;
    var createPointerId = null;
    var isResizing = false;
    var resizeIntervalId = null;
    var resizeEdge = null;
    var resizePointerId = null;
    var isMoving = false;
    var moveIntervalId = null;
    var movePointerId = null;
    var moveStartX = null;
    var moveOrigMin = null;
    var moveOrigMax = null;
    var draft = null;
    var EDGE_PX = 10;
    var STEP_MS = 15 * 60 * 1000;
    var COLORS = {
        polnjenje:  { bg: 'rgba(76, 175, 80, 0.35)',  border: 'rgba(76, 175, 80, 0.95)' },
        praznjenje: { bg: 'rgba(255, 152, 0, 0.35)',  border: 'rgba(239, 108, 0, 0.95)' },
        omrezje:    { bg: 'rgba(244, 67, 54, 0.35)',  border: 'rgba(198, 40, 40, 0.95)' }
    };

    // ========== TRACK LAYOUT ==========
    var LANE_H = 44, PAD_TOP = 8;
    // En skupni trak za vse tipe; intervali se ne prekrivajo.
    function laneRect() {
        return { y0: PAD_TOP, y1: PAD_TOP + LANE_H };
    }
    // Na traku riše izbrani tip iz orodne vrstice.
    function typeAtY(yPixel) {
        var lane = laneRect();
        if (yPixel < lane.y0 - 4 || yPixel > lane.y1 + 4) return null;
        return selectedType;
    }

    // ========== HELPERS ==========
    function snapToStep(ts) { return Math.round(ts / STEP_MS) * STEP_MS; }
    function formatTime(ts) {
        var d = new Date(ts);
        return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    }
    function formatDuration(from, to) {
        var mins = Math.round((to - from) / 60000);
        var h = Math.floor(mins / 60);
        var m = mins % 60;
        return (h > 0 ? h + 'h ' : '') + m + 'min';
    }

    // ========== INTERVAL LOGIC (nespremenjeno) ==========
    function subtractRange(interval, cutMin, cutMax) {
        var min = interval.xMin, max = interval.xMax;
        if (cutMax <= min || cutMin >= max) return [interval];
        var pieces = [];
        if (cutMin > min) pieces.push({ id: 'iv_' + (idCounter++), type: interval.type, xMin: min, xMax: cutMin });
        if (cutMax < max) pieces.push({ id: 'iv_' + (idCounter++), type: interval.type, xMin: cutMax, xMax: max });
        return pieces;
    }
    function mergeOverlappingOrTouching(xMin, xMax, candidates) {
        var mergedMin = xMin, mergedMax = xMax;
        var pool = candidates.slice();
        var changed = true;
        while (changed) {
            changed = false;
            for (var i = pool.length - 1; i >= 0; i--) {
                var iv = pool[i];
                if (iv.xMax >= mergedMin && iv.xMin <= mergedMax) {
                    mergedMin = Math.min(mergedMin, iv.xMin);
                    mergedMax = Math.max(mergedMax, iv.xMax);
                    pool.splice(i, 1);
                    changed = true;
                }
            }
        }
        return { xMin: mergedMin, xMax: mergedMax, remaining: pool };
    }
    function addInterval(xMin, xMax, type, addAsNew) {
        if (xMax <= xMin) return;
        ctx._scheduleEdited = true;
        var sameType  = intervals.filter(function (iv) { return iv.type === type; });
        var otherType = intervals.filter(function (iv) { return iv.type !== type; });
        if (!addAsNew) {
            var newIntervals = [];
            for (var i = 0; i < otherType.length; i++) newIntervals = newIntervals.concat(subtractRange(otherType[i], xMin, xMax));
            newIntervals.push({ id: 'iv_' + (idCounter++), type: type, xMin: xMin, xMax: xMax });
            intervals = newIntervals;
        } else {
            var cutOthers = [];
            for (var j = 0; j < otherType.length; j++) cutOthers = cutOthers.concat(subtractRange(otherType[j], xMin, xMax));
            var merged = mergeOverlappingOrTouching(xMin, xMax, sameType);
            intervals = cutOthers.concat(merged.remaining);
            intervals.push({ id: 'iv_' + (idCounter++), type: type, xMin: merged.xMin, xMax: merged.xMax });
        }
        renderTrack();
    }

    // ========== RISANJE TRAKU ==========
    function setupTrackCanvas() {
        var dpr = window.devicePixelRatio || 1;
        var w = trackCanvas.clientWidth, h = trackCanvas.clientHeight;
        trackCanvas.width = Math.max(1, Math.round(w * dpr));
        trackCanvas.height = Math.max(1, Math.round(h * dpr));
        trackCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function roundRect(c, x, y, w, h, r) {
        c.beginPath();
        c.moveTo(x + r, y);
        c.arcTo(x + w, y, x + w, y + h, r);
        c.arcTo(x + w, y + h, x, y + h, r);
        c.arcTo(x, y + h, x, y, r);
        c.arcTo(x, y, x + w, y, r);
        c.closePath();
    }

    // Kje je graf dejansko na zaslonu glede na trak: odmik d in merilo k (CSS px).
    // Trak riše v koordinatah grafa (chartArea), zato ga preslikamo na pravi položaj grafa.
    // Na telefonu se velikost widgeta med drsenjem spreminja in graf/trak se prilagodita
    // ob različnih trenutkih; brez tega je bil trak včasih stisnjen ali zamaknjen.
    function trackMapping() {
        var cRect = canvasElement.getBoundingClientRect(), tRect = trackCanvas.getBoundingClientRect();
        var k = chart.width > 0 && cRect.width > 0 ? cRect.width / chart.width : 1;
        return { d: cRect.left - tRect.left, k: k };
    }
    // Položaj kazalca na traku v koordinatah grafa.
    function trackPointerX(e) {
        var cRect = canvasElement.getBoundingClientRect();
        var x = cRect.width > 0 ? (e.clientX - cRect.left) * chart.width / cRect.width : 0;
        return Math.max(0, Math.min(chart.width, x));
    }
    var renderingTrack = false;
    function setupFlowCanvas() {
        var dpr = window.devicePixelRatio || 1;
        flowCanvas.width = Math.max(1, Math.round(flowCanvas.clientWidth * dpr));
        flowCanvas.height = Math.max(1, Math.round(flowCanvas.clientHeight * dpr));
        flowCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    // Marsigroup (David 2026-11-25): samo pas baterije (polni/prazni) z legendo, brez omrežja,
    // lastne rabe in brez napisa ob pasu.
    function renderFlow() {
        var w = flowCanvas.clientWidth, h = flowCanvas.clientHeight;
        flowCtx.clearRect(0, 0, w, h);
        var area = chart.chartArea;
        if (!area || !chart.scales.x) return;
        var left = area.left, right = area.right, axis = chart.scales.x;
        var model = scheduleModel();
        var lanes = [{ name: '', y: 20 }];
        var laneH = 18;

        // Legenda
        var legend = [['polni', 'Polnjenje'], ['prazni', 'Praznjenje']];
        flowCtx.font = '11px sans-serif';
        flowCtx.textBaseline = 'middle';
        flowCtx.textAlign = 'left';
        var lx = left;
        legend.forEach(function (item) {
            flowCtx.fillStyle = FLOW_COLORS[item[0]];
            flowCtx.fillRect(lx, 4, 10, 10);
            flowCtx.fillStyle = '#31506e';
            flowCtx.fillText(item[1], lx + 14, 9.5);
            lx += 14 + flowCtx.measureText(item[1]).width + 14;
        });

        lanes.forEach(function (lane) {
            flowCtx.fillStyle = '#fafafa';
            flowCtx.strokeStyle = '#e0e0e0';
            roundRect(flowCtx, left, lane.y, right - left, laneH, 3);
            flowCtx.fill();
            flowCtx.stroke();
            flowCtx.fillStyle = '#31506e';
            flowCtx.textAlign = 'right';
            // Oznaka mora biti v levem robu (os y); predolgo pomanjšamo.
            var room = Math.max(20, left - 8), size = 11;
            flowCtx.font = size + 'px sans-serif';
            while (size > 8 && flowCtx.measureText(lane.name).width > room) flowCtx.font = (--size) + 'px sans-serif';
            if (lane.name) flowCtx.fillText(lane.name, Math.max(6, left - 6), lane.y + laneH / 2);
            flowCtx.font = '11px sans-serif';
        });

        var start = Math.floor(Number(axis.min) / SOC_INTERVAL_MS) * SOC_INTERVAL_MS;
        var end = Number(axis.max);
        for (var t = start; t < end; t += SOC_INTERVAL_MS) {
            var flow = energyFlowAt(model, t);
            if (!flow) continue;
            var x0 = Math.max(left, axis.getPixelForValue(t));
            var x1 = Math.min(right, axis.getPixelForValue(t + SOC_INTERVAL_MS));
            if (x1 <= x0) continue;
            if (flow.batteryState) {
                flowCtx.globalAlpha = 0.85;
                flowCtx.fillStyle = FLOW_COLORS[flow.batteryState];
                flowCtx.fillRect(x0, lanes[0].y + 1, x1 - x0, laneH - 2);
            }
        }
        flowCtx.globalAlpha = 1;

        drawHoverTimeLine(flowCtx, chart, lanes[0].y - 2, h);
        drawCurrentTimeLine(flowCtx, chart, lanes[0].y - 2, h);

        // Vrednosti pod miško
        if (hoverTime !== null) {
            var f = energyFlowAt(model, Math.floor(hoverTime / SOC_INTERVAL_MS) * SOC_INTERVAL_MS);
            if (f) {
                function kw(v) { return v === null ? '–' : v.toLocaleString('sl-SI', { maximumFractionDigits: 1 }) + ' kW'; }
                var text = (f.batteryState === 'polni' ? 'polni ' : f.batteryState === 'prazni' ? 'prazni ' : '') + kw(f.battery);
                flowCtx.font = '11px sans-serif';
                var tw = flowCtx.measureText(text).width + 12;
                var hx = axis.getPixelForValue(hoverTime);
                var bx = Math.min(right - tw, Math.max(left, hx + 8));
                flowCtx.fillStyle = 'rgba(0,0,0,0.75)';
                roundRect(flowCtx, bx, 1, tw, 16, 3);
                flowCtx.fill();
                flowCtx.fillStyle = '#fff';
                flowCtx.textAlign = 'left';
                flowCtx.fillText(text, bx + 6, 9.5);
            }
        }
    }

    function renderTrack(hoverOnly) {
        if (renderingTrack) return;
        renderingTrack = true;
        try { drawTrack(hoverOnly); } finally { renderingTrack = false; }
    }
    function drawTrack(hoverOnly) {
        // Graf, ki ga brskalnik prikaže v drugačni velikosti, kot jo pozna Chart.js, najprej uskladimo.
        if (canvasElement.clientWidth > 0 && (Math.abs(canvasElement.clientWidth - chart.width) > 1 ||
            Math.abs(canvasElement.clientHeight - chart.height) > 1)) chart.resize();
        var dpr = window.devicePixelRatio || 1;
        if (trackCanvas.width !== Math.max(1, Math.round(trackCanvas.clientWidth * dpr)) ||
            trackCanvas.height !== Math.max(1, Math.round(trackCanvas.clientHeight * dpr))) setupTrackCanvas();
        syncSaveButton();
        if (hoverOnly !== true) updateSocForecast();
        updateProfitCalculator();
        var w = trackCanvas.clientWidth, h = trackCanvas.clientHeight;
        trackCtx.clearRect(0, 0, w, h);

        var area = chart.chartArea;
        if (!area) return;
        var left = area.left, right = area.right;
        var map = trackMapping();
        trackCtx.save();
        trackCtx.translate(map.d, 0);
        trackCtx.scale(map.k, 1);

        // vertikalne mrežne črte (poravnane z osjo grafa zgoraj)
        var ticks = (chart.scales.x && chart.scales.x.ticks) || [];
        trackCtx.strokeStyle = 'rgba(0,0,0,0.08)';
        trackCtx.setLineDash([3, 3]);
        trackCtx.lineWidth = 1;
        for (var i = 0; i < ticks.length; i++) {
            var xp = chart.scales.x.getPixelForValue(ticks[i].value);
            trackCtx.beginPath();
            trackCtx.moveTo(xp, 0);
            trackCtx.lineTo(xp, h);
            trackCtx.stroke();
        }
        trackCtx.setLineDash([]);

        // ozadja vrstic + oznake v levem robu
        (function () {
            var lane = laneRect();
            trackCtx.fillStyle = '#fafafa';
            trackCtx.strokeStyle = '#e0e0e0';
            roundRect(trackCtx, left, lane.y0, right - left, lane.y1 - lane.y0, 4);
            trackCtx.fill();
            trackCtx.stroke();
            trackCtx.fillStyle = '#31506e';
            trackCtx.font = '11px sans-serif';
            trackCtx.textAlign = 'right';
            trackCtx.textBaseline = 'middle';
            trackCtx.fillText('Urnik', Math.max(6, left - 6), (lane.y0 + lane.y1) / 2);
        })();
        trackCtx.textAlign = 'left';

        // Blok, ki sega čez rob okna, odrežemo z masko (clip): na robu ostane odprt,
        // namesto da bi narisali okvir, kot da se tam konča. Rob bloka zunaj okna
        // narišemo malo izven območja, da se zaobljen vogal ne vidi.
        function clipToPlot(draw) {
            trackCtx.save();
            trackCtx.beginPath();
            trackCtx.rect(left, 0, right - left, h);
            trackCtx.clip();
            draw();
            trackCtx.restore();
        }
        function blockPixels(iv) {
            var x0 = chart.scales.x.getPixelForValue(iv.xMin);
            var x1 = chart.scales.x.getPixelForValue(iv.xMax);
            if (!(Math.min(x1, right) > Math.max(x0, left))) return null;
            return { x0: Math.max(left - 6, x0), x1: Math.min(right + 6, x1) };
        }
        function drawBlock(iv, dashed) {
            var lane = laneRect(iv.type);
            var col = COLORS[iv.type];
            var px = blockPixels(iv);
            if (!px) return;
            clipToPlot(function () {
                trackCtx.fillStyle = col.bg;
                trackCtx.strokeStyle = col.border;
                trackCtx.lineWidth = 1.5;
                if (dashed) trackCtx.setLineDash([4, 3]);
                roundRect(trackCtx, px.x0, lane.y0, px.x1 - px.x0, lane.y1 - lane.y0, 4);
                trackCtx.fill();
                trackCtx.stroke();
                trackCtx.setLineDash([]);
            });
        }
        for (var k = 0; k < intervals.length; k++) drawBlock(intervals[k], false);
        var selectedIv = selectedIntervalId && intervals.find(function (iv) { return iv.id === selectedIntervalId; });
        if (!selectedIv) selectedIntervalId = null;
        if (selectedIv && !isMoving && !isResizing) {
            var sLane = laneRect(selectedIv.type);
            var sPx = blockPixels(selectedIv);
            if (sPx) {
                clipToPlot(function () {
                    trackCtx.strokeStyle = '#1b2a3a';
                    trackCtx.lineWidth = 2;
                    trackCtx.setLineDash([4, 3]);
                    roundRect(trackCtx, sPx.x0 - 2, sLane.y0 - 2, sPx.x1 - sPx.x0 + 4, sLane.y1 - sLane.y0 + 4, 5);
                    trackCtx.stroke();
                });
                // Gumb "Izbriši" na sredini vidnega dela bloka.
                var sx0 = Math.max(left, sPx.x0), sx1 = Math.min(right, sPx.x1);
                var cRect = trackCanvas.getBoundingClientRect(), wRect = trackWrap.getBoundingClientRect();
                deleteButton.style.left = (cRect.left - wRect.left + map.d + map.k * (sx0 + sx1) / 2) + 'px';
                deleteButton.style.top = Math.max(0, cRect.top - wRect.top + sLane.y1 + 6) + 'px';
                deleteButton.style.display = 'block';
            } else deleteButton.style.display = 'none';
        } else deleteButton.style.display = 'none';
        if (draft) drawBlock({ type: draft.type, xMin: draft.xMin, xMax: draft.xMax }, true);

        drawHoverTimeLine(trackCtx, chart, 0, h);
        drawCurrentTimeLine(trackCtx, chart, 0, h);
        trackCtx.restore();

        renderFlow();

        self.ctx.intervals = intervals.map(function (iv) {
            return { type: iv.type, from: iv.xMin, to: iv.xMax };
        });
    }

    // ========== NALAGANJE IZ SCHEDULE ==========
    function loadIntervalsFromSchedule(dataArr) {
        var scheduleData = null;
        for (var i = 0; i < dataArr.length; i++) {
            var d = dataArr[i];
            if (telemetryMatches(d.dataKey, ['schedule_auto'])) {
                scheduleData = d.data;
                break;
            }
        }
        if (!scheduleData || scheduleData.length === 0) { console.log('Ni schedule podatkov'); return; }

        intervals = [];
        idCounter = 0;
        var currentType = null, currentStart = null;
        var model = scheduleModel();

        for (var i = 0; i < scheduleData.length; i++) {
            var ts = scheduleData[i][0];
            var val = Number(scheduleData[i][1]);
            var type = classifyAction(val, ts, model);

            if (type !== currentType) {
                if (currentType !== null && currentStart !== null) {
                    intervals.push({ id: 'iv_' + (idCounter++), type: currentType, xMin: currentStart, xMax: ts });
                }
                currentType = type;
                currentStart = (type !== null) ? ts : null;
            }
        }
        if (currentType !== null && currentStart !== null) {
            var lastTs = scheduleData[scheduleData.length - 1][0];
            intervals.push({ id: 'iv_' + (idCounter++), type: currentType, xMin: currentStart, xMax: lastTs + STEP_MS });
        }
        savedSchedule = JSON.stringify(canonicalSchedule(intervals));
        renderTrack();
    }
    self.ctx.loadIntervalsFromSchedule = loadIntervalsFromSchedule;

    // ========== HIT TESTING (na traku, upošteva tudi lano/y) ==========
    // Blok pod miško ima prednost: rob je največ četrtina njegove širine, sicer se blok premakne.
    // Zunaj blokov se prime najbližji rob (do polovice EDGE_PX).
    function findEdgeAtPixel(xPixel, yPixel) {
        var lane = laneRect();
        if (yPixel < lane.y0 - 4 || yPixel > lane.y1 + 4) return null;
        var inside = findIntervalAtPixel(xPixel, yPixel);
        if (inside) {
            var minPx = chart.scales.x.getPixelForValue(inside.xMin);
            var maxPx = chart.scales.x.getPixelForValue(inside.xMax);
            var zone = Math.min(EDGE_PX, Math.max(2, (maxPx - minPx) / 4));
            if (xPixel - minPx <= zone) return { interval: inside, edge: 'min' };
            if (maxPx - xPixel <= zone) return { interval: inside, edge: 'max' };
            return null;
        }
        var best = null, bestDist = EDGE_PX / 2;
        for (var i = 0; i < intervals.length; i++) {
            var iv = intervals[i];
            var dMin = Math.abs(xPixel - chart.scales.x.getPixelForValue(iv.xMin));
            var dMax = Math.abs(xPixel - chart.scales.x.getPixelForValue(iv.xMax));
            if (dMin <= bestDist) { bestDist = dMin; best = { interval: iv, edge: 'min' }; }
            if (dMax <= bestDist) { bestDist = dMax; best = { interval: iv, edge: 'max' }; }
        }
        return best;
    }
    function findIntervalAtPixel(xPixel, yPixel) {
        for (var i = 0; i < intervals.length; i++) {
            var iv = intervals[i];
            var lane = laneRect(iv.type);
            if (yPixel < lane.y0 - 4 || yPixel > lane.y1 + 4) continue;
            var minPx = chart.scales.x.getPixelForValue(iv.xMin);
            var maxPx = chart.scales.x.getPixelForValue(iv.xMax);
            if (xPixel >= minPx && xPixel <= maxPx) return iv;
        }
        return null;
    }

    // ========== DOGODKI (samo na traku, levi gumb) ==========
    trackCanvas.addEventListener('contextmenu', function (e) { e.preventDefault(); });

    trackCanvas.addEventListener('pointerdown', function (e) {
        if (e.button !== 0) return;
        selectedIntervalId = null;
        deleteButton.style.display = 'none';
        moveDownClientX = e.clientX;
        moveIsClick = true;
        var rect = trackCanvas.getBoundingClientRect();
        var xPixel = trackPointerX(e);
        var yPixel = e.clientY - rect.top;

        var edge = findEdgeAtPixel(xPixel, yPixel);
        if (edge) {
            e.preventDefault();
            isResizing = true;
            resizePointerId = e.pointerId;
            trackCanvas.setPointerCapture(e.pointerId);
            resizeIntervalId = edge.interval.id;
            resizeEdge = edge.edge;
            dragTooltip.style.display = 'block';
            updateResizeDraft(e);
            return;
        }
        var hit = findIntervalAtPixel(xPixel, yPixel);
        if (hit) {
            e.preventDefault();
            isMoving = true;
            movePointerId = e.pointerId;
            trackCanvas.setPointerCapture(e.pointerId);
            moveIntervalId = hit.id;
            moveStartX = snapToStep(chart.scales.x.getValueForPixel(xPixel));
            moveOrigMin = hit.xMin;
            moveOrigMax = hit.xMax;
            dragTooltip.style.display = 'block';
            updateMoveDraft(e);
            return;
        }

        var area = chart.chartArea;
        if (!area || xPixel < area.left || xPixel > area.right) return;

        // Tip se določi kar glede na to, v kateri lan (zgornji/spodnji) si kliknil
        var type = typeAtY(yPixel);
        if (!type) return;

        e.preventDefault();
        isDragging = true;
        draftType = type;
        createPointerId = e.pointerId;
        trackCanvas.setPointerCapture(e.pointerId);
        ctrlHeld = e.ctrlKey || e.metaKey;
        startX = snapToStep(chart.scales.x.getValueForPixel(xPixel));
        dragTooltip.style.display = 'block';
        updateCreateDraft(e);
    });

    trackCanvas.addEventListener('pointermove', function (e) {
        if (isDragging || isResizing || isMoving) return;
        var rect = trackCanvas.getBoundingClientRect();
        var xPixel = trackPointerX(e);
        var yPixel = e.clientY - rect.top;
        if (findEdgeAtPixel(xPixel, yPixel)) trackCanvas.style.cursor = 'ew-resize';
        else if (findIntervalAtPixel(xPixel, yPixel)) trackCanvas.style.cursor = 'grab';
        else if (typeAtY(yPixel)) trackCanvas.style.cursor = 'crosshair';
        else trackCanvas.style.cursor = 'default';
    });

    function showTooltip(e, fromTs, toTs, type) {
        var wrapRect = trackWrap.getBoundingClientRect();
        dragTooltip.style.left = (e.clientX - wrapRect.left + 12) + 'px';
        dragTooltip.style.top  = (e.clientY - wrapRect.top - 30) + 'px';
        var text = formatTime(fromTs) + ' – ' + formatTime(toTs) + ' (' + formatDuration(fromTs, toTs) + ')';
        dragTooltip.textContent = text;
        rangeLabel.textContent = (TYPE_ICONS[type] || '') + ' ' + (TYPE_NAMES[type] || '') + ': ' + text;
    }

    function updateCreateDraft(e) {
        var xPixel = trackPointerX(e);
        var currentX = snapToStep(chart.scales.x.getValueForPixel(xPixel));
        var fromTs = Math.min(startX, currentX);
        var toTs   = Math.max(startX, currentX);
        if (toTs === fromTs) toTs = fromTs + STEP_MS;
        draft = { xMin: fromTs, xMax: toTs, type: draftType, ctrl: ctrlHeld };
        renderTrack();
        showTooltip(e, fromTs, toTs, draftType);
    }
    function updateResizeDraft(e) {
        ctx._scheduleEdited = true;
        var target = intervals.find(function (iv) { return iv.id === resizeIntervalId; });
        if (!target) { isResizing = false; return; }
        var snapped = snapToStep(chart.scales.x.getValueForPixel(trackPointerX(e)));
        var newMin = target.xMin, newMax = target.xMax;
        if (resizeEdge === 'min') newMin = Math.min(snapped, target.xMax - STEP_MS);
        else newMax = Math.max(snapped, target.xMin + STEP_MS);
        target.xMin = newMin; target.xMax = newMax;
        target._newMin = newMin; target._newMax = newMax;
        renderTrack();
        showTooltip(e, newMin, newMax, target.type);
    }
    function updateMoveDraft(e) {
        ctx._scheduleEdited = true;
        var target = intervals.find(function (iv) { return iv.id === moveIntervalId; });
        if (!target) { isMoving = false; return; }
        var currentX = snapToStep(chart.scales.x.getValueForPixel(trackPointerX(e)));
        var delta = currentX - moveStartX;
        var newMin = moveOrigMin + delta;
        var newMax = moveOrigMax + delta;
        target.xMin = newMin; target.xMax = newMax;
        target._newMin = newMin; target._newMax = newMax;
        renderTrack();
        showTooltip(e, newMin, newMax, target.type);
    }

    trackCanvas.addEventListener('pointermove', function (e) {
        if (isResizing && e.pointerId === resizePointerId) { updateResizeDraft(e); return; }
        if (isMoving && e.pointerId === movePointerId) {
            if (Math.abs(e.clientX - moveDownClientX) > 3) moveIsClick = false;
            if (!moveIsClick) updateMoveDraft(e);
            return;
        }
        if (isDragging && e.pointerId === createPointerId) {
            ctrlHeld = e.ctrlKey || e.metaKey;
            updateCreateDraft(e);
        }
    });

    function finishCreate() {
        isDragging = false;
        dragTooltip.style.display = 'none';
        rangeLabel.textContent = '';
        if (draft) { var d = draft; draft = null; addInterval(d.xMin, d.xMax, d.type, true); }
        else renderTrack();
        startX = null; createPointerId = null; draftType = null;
    }
    function finalizeEdit(intervalId) {
        var target = intervals.find(function (iv) { return iv.id === intervalId; });
        if (target && target._newMin !== undefined) {
            var newMin = target._newMin, newMax = target._newMax;
            delete target._newMin; delete target._newMax;
            var others = intervals.filter(function (iv) { return iv.id !== target.id; });
            var sameType  = others.filter(function (iv) { return iv.type === target.type; });
            var otherType = others.filter(function (iv) { return iv.type !== target.type; });
            var cutOthers = [];
            for (var i = 0; i < otherType.length; i++) cutOthers = cutOthers.concat(subtractRange(otherType[i], newMin, newMax));
            var merged = mergeOverlappingOrTouching(newMin, newMax, sameType);
            intervals = cutOthers.concat(merged.remaining);
            intervals.push({ id: target.id, type: target.type, xMin: merged.xMin, xMax: merged.xMax });
            renderTrack();
        }
    }
    function finishResize() {
        isResizing = false;
        dragTooltip.style.display = 'none';
        rangeLabel.textContent = '';
        finalizeEdit(resizeIntervalId);
        resizeIntervalId = null; resizeEdge = null; resizePointerId = null;
    }
    function finishMove() {
        isMoving = false;
        dragTooltip.style.display = 'none';
        rangeLabel.textContent = '';
        var clickedId = moveIntervalId;
        if (moveIsClick) {
            var clicked = intervals.find(function (iv) { return iv.id === clickedId; });
            if (clicked) { clicked.xMin = moveOrigMin; clicked.xMax = moveOrigMax; delete clicked._newMin; delete clicked._newMax; }
        } else finalizeEdit(clickedId);
        moveIntervalId = null; movePointerId = null; moveStartX = null; moveOrigMin = null; moveOrigMax = null;
        selectedIntervalId = moveIsClick ? clickedId : null;
        moveIsClick = false;
        renderTrack();
    }

    trackCanvas.addEventListener('pointerup', function (e) {
        if (isResizing && e.pointerId === resizePointerId) finishResize();
        else if (isMoving && e.pointerId === movePointerId) finishMove();
        else if (isDragging && e.pointerId === createPointerId) finishCreate();
    });
    trackCanvas.addEventListener('pointercancel', function (e) {
        if (isResizing && e.pointerId === resizePointerId) finishResize();
        else if (isMoving && e.pointerId === movePointerId) finishMove();
        else if (isDragging && e.pointerId === createPointerId) finishCreate();
    });

    // Skupna oznaka časa pod miško na grafu in urniku.
    function moveHoverLine(e) {
        if (panState && e.currentTarget === canvasElement) return;
        var rect = canvasElement.getBoundingClientRect();
        var area = chart.chartArea;
        if (!area || !chart.scales.x || !rect.width) return;
        var x = (e.clientX - rect.left) * chart.width / rect.width;
        hoverTime = x >= area.left && x <= area.right
            ? chart.scales.x.getValueForPixel(x) : null;
        chart.draw();
        renderTrack(true);
    }
    function clearHoverLine() {
        hoverTime = null;
        chart.draw();
        renderTrack(true);
    }
    [canvasElement, trackCanvas, flowCanvas].forEach(function (canvas) {
        canvas.addEventListener('pointermove', moveHoverLine);
        canvas.addEventListener('pointerleave', clearHoverLine);
        canvas.addEventListener('pointercancel', clearHoverLine);
    });
    self.ctx._removeHoverListeners = function () {
        [canvasElement, trackCanvas, flowCanvas].forEach(function (canvas) {
            canvas.removeEventListener('pointermove', moveHoverLine);
            canvas.removeEventListener('pointerleave', clearHoverLine);
            canvas.removeEventListener('pointercancel', clearHoverLine);
        });
    };

    // ========== RESIZE OPAZOVANJE TRAKU ==========
    setupTrackCanvas();
    setupFlowCanvas();
    self.ctx._trackResizeObserver = new ResizeObserver(function () {
        setupTrackCanvas();
        setupFlowCanvas();
        renderTrack();
    });
    self.ctx._trackResizeObserver.observe(trackWrap);
    self.ctx._trackResizeObserver.observe(flowWrap);

    self.ctx._renderTrack = renderTrack;
    self.onDataUpdated();
    ctx._ensureLiveSoc();
    self.ctx._currentTimeTimer = setInterval(function () {
        chart.draw();
        renderTrack();
    }, 1000);
};

self.onDataUpdated = function () {
    var ctx = self.ctx;
    var chart = self.ctx.myChart;
    if (!chart) return;
    if (ctx._ensureLiveSoc) ctx._ensureLiveSoc();

    var datasets = [];
    var updateNow = Date.now();
    for (var i = 0; i < (ctx.data || []).length; i++) {
        var dataKey = ctx.data[i].dataKey;
        var isSoc = telemetryMatches(dataKey, ['soc[%]', 'soc']);
        var isForecastSoc = telemetryMatches(dataKey, [FORECAST_SOC_KEY]);
        var isActivePower = isActivePowerDataKey(dataKey);
        var forecastRole = consumptionForecastRole(dataKey);
        var isIntervalForecast = !!forecastRole || telemetryMatches(dataKey,
            ['forecast_solar[kw]', 'forecast_battery[kw]', 'forecast_grid[kw]',
             'forecast_grid_import[kw]', 'forecast_grid_export[kw]']);
        var isStepped = !!forecastRole || telemetryMatches(dataKey, STEPPED_DATA_KEYS);
        if (isHiddenDataKey(dataKey) || isForecastSoc) continue;
        if (isIntervalForecast && ctx._showForecast === false) continue;
        var measured = measuredKeyInfo(dataKey);
        var values = ctx.data[i].data || [];
        var seriesData = values.map(function (point) {
            var y = point[1] == null || point[1] === '' ? null : Number(point[1]);
            if (y != null && measured && measured.flip) y = -y;
            return { x: Number(point[0]), y: y };
        }).filter(function (point) {
            return isFinite(point.x) && (isIntervalForecast || point.y != null) && (point.y == null || isFinite(point.y)) &&
                (!(isActivePower || measured) || point.x <= updateNow) &&
                // Deplast (David 2026-11-26): napoved tudi za nazaj (zadnji plan pred vsakim intervalom), ob izmerjenem
                (!isForecastSoc || point.x >= updateNow);
        }).sort(function (a, b) { return a.x - b.x; });
        // Actual battery telemetry ends at now; forecast_battery is the separate planned power.
        if (isIntervalForecast && seriesData.length) {
            var complete = [];
            seriesData.forEach(function (point, index) {
                complete.push(point);
                var next = seriesData[index + 1];
                if (next && next.x - point.x > SOC_INTERVAL_MS) {
                    complete.push({ x: point.x + SOC_INTERVAL_MS, y: null });
                }
            });
            var last = complete[complete.length - 1];
            complete.push({ x: last.x + SOC_INTERVAL_MS, y: last.y, _intervalEnd: true });
            seriesData = complete;
        }
        var forecastLabels = { mean: 'Poraba – napoved [kW]', lower: 'Spodnja meja porabe', upper: 'Zgornja meja porabe' };
        var color = forecastRole ? CONSUMPTION_FORECAST_COLOR : (dataKey ? dataKey.color : '#999');
        if (telemetryMatches(dataKey, ['forecast_grid_import[kw]'])) color = FLOW_COLORS.prejem;
        if (telemetryMatches(dataKey, ['forecast_grid_export[kw]'])) color = FLOW_COLORS.oddaja;
        var label = forecastRole ? forecastLabels[forecastRole] :
            (isSoc ? 'SOC' :
                (isForecastSoc ? 'SOC napoved (prejeta)' :
                    (dataKey ? (dataKey.label || dataKey.name) : ('ds' + i))));
        var energyLabels = {'forecast_solar[kw]': 'Sonce – napoved [kW]', 'forecast_battery[kw]': 'Hranilnik – napoved: + polnjenje [kW]', 'forecast_grid[kw]': 'Omrežje – napoved: + nakup / − prodaja [kW]', 'forecast_grid_import[kw]': 'Omrežje: prejem [kW]', 'forecast_grid_export[kw]': 'Omrežje: oddaja [kW]', 'power_active_total[kw]': 'Sončna proizvodnja [kW]', 'price': 'BSP cena [€/MWh]', 'bsp cena': 'BSP cena [€/MWh]'};
        Object.keys(energyLabels).forEach(function (key) { if (telemetryMatches(dataKey, [key])) label = energyLabels[key]; });
        datasets.push({
            _socSeries: isSoc,
            _receivedSocForecast: isForecastSoc,
            _consumptionRole: forecastRole,
            _consumptionSource: consumptionSource(ctx.data[i]),
            label: label,
            yAxisID: isPercentDataKey(dataKey) ? 'yPercent' : (isKwDataKey(dataKey) || measured ? 'yPower' : 'y'),
            data: seriesData,
            borderColor: forecastRole && forecastRole !== 'mean' ? 'rgba(21, 149, 107, 0.65)' : color,
            backgroundColor: forecastRole ? CONSUMPTION_RANGE_COLOR : color,
            borderWidth: forecastRole === 'mean' ? 2.8 : (forecastRole ? 0 : 2),
            // napovedi črtkano, izmerjeno polno (enaka barva za par napoved/izmerjeno)
            borderDash: (isIntervalForecast && forecastRole !== 'lower' && forecastRole !== 'upper') ? [6, 4] : [],
            spanGaps: measured ? 5 * 60 * 1000 : false,
            fill: false,
            tension: 0,
            stepped: isStepped ? 'before' : false,
            pointRadius: 0,
            pointHoverRadius: 4,
            pointHoverBackgroundColor: color,
            pointHoverBorderColor: '#fff',
            pointHoverBorderWidth: 2
        });
    }
    chart.data.datasets = datasets;
    // Realtime osvežitev brez animacije prepreči navpično poskakovanje grafa.
    chart.update('none');
    if (ctx._updateZoomButtons) ctx._updateZoomButtons();

    if (self.ctx._renderTrack) self.ctx._renderTrack();

    if (!self.ctx._scheduleEdited && !self.ctx._scheduleLocalOverride && !self.ctx._savingSchedule) {
        var hasSchedule = false;
        for (var i = 0; i < (ctx.data || []).length; i++) {
            if (telemetryMatches(ctx.data[i].dataKey, ['schedule_auto']) &&
                ctx.data[i].data && ctx.data[i].data.length > 0) { hasSchedule = true; break; }
        }
        if (hasSchedule && self.ctx.loadIntervalsFromSchedule) {
            self.ctx.loadIntervalsFromSchedule(ctx.data);
            self.ctx._intervalsLoaded = true;
        }
    }
};

self.onLatestDataUpdated = function () {
    if (self.ctx._acceptLiveSoc) self.ctx._acceptLiveSoc(self.ctx.latestData);
};

self.onResize = function () {
    if (self.ctx.myChart) self.ctx.myChart.resize();
    if (self.ctx._renderTrack) requestAnimationFrame(self.ctx._renderTrack);
};

self.onDestroy = function () {
    if (self.ctx._removeZoomListeners) self.ctx._removeZoomListeners();
    if (self.ctx._destroyScheduleSave) self.ctx._destroyScheduleSave();
    if (self.ctx._destroyLiveSoc) self.ctx._destroyLiveSoc();
    if (self.ctx._removeHoverListeners) self.ctx._removeHoverListeners();
    if (self.ctx._currentTimeTimer) clearInterval(self.ctx._currentTimeTimer);
    if (self.ctx.myChart) self.ctx.myChart.destroy();
    if (self.ctx._trackResizeObserver) self.ctx._trackResizeObserver.disconnect();
};


// ========== OZEK ZASLON (TELEFON) ==========
// Pod NARROW_PX širine widgeta: legenda za gumbom, brez naslovov osi in osi odstotkov,
// manjše pisave, glava v več vrsticah. Na širšem zaslonu ostane vse kot prej.
(function () {
    var NARROW_PX = 560;
    var originalInit = self.onInit;
    var originalResize = self.onResize;
    var originalDestroy = self.onDestroy;

    function setStyles(element, narrow, compactStyles) {
        if (!element) return;
        if (!element._wideStyles) {
            element._wideStyles = {};
            Object.keys(compactStyles).forEach(function (name) { element._wideStyles[name] = element.style[name]; });
        }
        Object.keys(compactStyles).forEach(function (name) {
            element.style[name] = narrow ? compactStyles[name] : element._wideStyles[name];
        });
    }

    function applyCompact(force) {
        var ctx = self.ctx;
        var chart = ctx.myChart;
        var root = ctx.$container && ctx.$container[0];
        if (!chart || !root || !root.clientWidth) return;
        var narrow = root.clientWidth < NARROW_PX;
        if (!force && ctx._compact === narrow) return;
        ctx._compact = narrow;

        // Surove nastavitve (chart.options je Proxy, prepis iz njega povzroči rekurzijo).
        var options = chart.config.options;
        if (!ctx._wideAxes) {
            ctx._wideAxes = {
                percentDisplay: options.scales.yPercent.display,
                powerCallback: options.scales.yPower.ticks.callback
            };
        }
        var small = narrow ? { size: 10 } : undefined;
        ['x', 'y', 'yPercent', 'yPower'].forEach(function (id) {
            var scale = options.scales[id];
            if (!scale) return;
            if (scale.title) scale.title.display = !narrow;
            scale.ticks.font = small;
        });
        // Marsigroup (David 2026-11-25): os % (SOC) tudi na telefonu, kompaktna (manjša pisava, korak 25 %).
        options.scales.yPercent.display = ctx._wideAxes.percentDisplay;
        options.scales.yPercent.ticks.stepSize = narrow ? 25 : 20;
        options.scales.yPower.ticks.callback = narrow
            ? function (value) { return value; }
            : ctx._wideAxes.powerCallback;
        options.plugins.legend = options.plugins.legend || {};
        options.plugins.legend.display = !narrow || !!ctx._legendOpen;
        options.plugins.legend.labels = Object.assign(options.plugins.legend.labels || {},
            narrow ? { boxWidth: 10, padding: 6, font: { size: 10 } } : { boxWidth: 40, padding: 10, font: undefined });
        chart.update('none');
        if (ctx._updateZoomButtons) ctx._updateZoomButtons();

        var profit = root.querySelector('#profitCalculator');
        var header = profit && profit.parentElement;
        setStyles(header, narrow, { gap: '6px', padding: '6px 8px' });
        setStyles(profit, narrow, { whiteSpace: 'normal', marginLeft: '0', width: '100%', fontSize: '12px', boxSizing: 'border-box' });
        setStyles(root.querySelector('#typePicker'), narrow, { marginLeft: '0', flexWrap: 'wrap' });
        root.querySelectorAll('#typePicker button, #zoomReset, #zoomIn, #zoomOut, #panLeft, #panRight, #forecastToggle').forEach(function (button) {
            setStyles(button, narrow, { padding: '7px 9px', fontSize: '12px' });
        });
        setStyles(root.querySelector('#chartWrap'), narrow, { padding: '2px 2px 0' });
        // Trak riše v koordinatah grafa (chartArea), zato mora imeti enak levi/desni odmik
        // kot graf; sicer je na telefonu zamaknjen za 6 px in bloki štrlijo čez rob okna.
        setStyles(root.querySelector('#trackWrap'), narrow, { padding: '0 2px 6px' });

        var legendButton = root.querySelector('#legendToggle');
        if (!legendButton) {
            var reset = root.querySelector('#zoomReset');
            if (reset && reset.parentElement) {
                legendButton = document.createElement('button');
                legendButton.id = 'legendToggle';
                legendButton.type = 'button';
                legendButton.style.cssText = reset.style.cssText;
                legendButton.addEventListener('click', function () {
                    ctx._legendOpen = !ctx._legendOpen;
                    applyCompact(true);
                });
                reset.parentElement.appendChild(legendButton);
            }
        }
        if (legendButton) {
            legendButton.style.display = narrow ? '' : 'none';
            legendButton.textContent = ctx._legendOpen ? 'Skrij legendo' : 'Legenda';
        }
        if (ctx._renderTrack) requestAnimationFrame(ctx._renderTrack);
    }

    self.onInit = function () {
        originalInit.apply(this, arguments);
        self.ctx._compact = null;
        applyCompact(true);
    };
    self.onResize = function () {
        applyCompact(false);
        if (originalResize) originalResize.apply(this, arguments);
    };
    self.onDestroy = function () {
        if (originalDestroy) originalDestroy.apply(this, arguments);
    };
})();


// ========== SKRITE SERIJE ==========
// Klik na legendo skrije serijo. onDataUpdated ob vsakem nalaganju (npr. premik grafa) zgradi
// serije na novo, zato si skrite zapomnimo po imenu in jih po vsaki posodobitvi znova skrijemo.
(function () {
    var originalInit = self.onInit;
    var originalDataUpdated = self.onDataUpdated;

    // Na telefonu so te serije privzeto skrite; uporabnik jih lahko prikaže v legendi.
    var MOBILE_HIDDEN = [/^active_power_total/i, /^consumption\[kw\]/i];
    // Marsigroup (David 2026-11-25): privzeto samo poraba, sonce, omrežje in SOC; ostalo se vklopi v legendi
    var DEFAULT_HIDDEN = [/^hranilnik/i, /^spodnja meja porabe/i, /^zgornja meja porabe/i];
    var NARROW_PX = 560;
    function hiddenSeries() {
        return self.ctx._hiddenSeries || (self.ctx._hiddenSeries = {});
    }
    function applyMobileDefaults() {
        var chart = self.ctx.myChart;
        var root = self.ctx.$container && self.ctx.$container[0];
        if (!chart || !root || !root.clientWidth) return;
        var narrow = root.clientWidth < NARROW_PX;
        var hidden = hiddenSeries();
        chart.data.datasets.forEach(function (dataset) {
            var label = dataset && dataset.label;
            if (!label || label in hidden) return;
            if (DEFAULT_HIDDEN.some(function (pattern) { return pattern.test(label); }) ||
                (narrow && MOBILE_HIDDEN.some(function (pattern) { return pattern.test(label); }))) hidden[label] = true;
        });
    }
    function restoreHidden() {
        var chart = self.ctx.myChart;
        if (!chart) return;
        applyMobileDefaults();
        var hidden = hiddenSeries();
        var changed = false;
        chart.data.datasets.forEach(function (dataset, index) {
            if (!dataset || !(dataset.label in hidden)) return;
            if (chart.isDatasetVisible(index) === hidden[dataset.label]) {
                chart.setDatasetVisibility(index, !hidden[dataset.label]);
                changed = true;
            }
        });
        if (changed) chart.update('none');
    }

    self.onInit = function () {
        originalInit.apply(this, arguments);
        var chart = self.ctx.myChart;
        if (!chart) return;
        var options = chart.config.options;
        options.plugins.legend = options.plugins.legend || {};
        options.plugins.legend.onClick = function (event, item, legend) {
            var index = item.datasetIndex;
            var visible = !legend.chart.isDatasetVisible(index);
            legend.chart.setDatasetVisibility(index, visible);
            var dataset = legend.chart.data.datasets[index];
            if (dataset && dataset.label) hiddenSeries()[dataset.label] = !visible;
            legend.chart.update('none');
        };
        restoreHidden();
    };
    self.onDataUpdated = function () {
        originalDataUpdated.apply(this, arguments);
        restoreHidden();
    };
})();
