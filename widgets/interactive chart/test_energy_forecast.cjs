const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const context = {self: {ctx: {}}, console};
vm.createContext(context);
vm.runInContext(fs.readFileSync(__dirname + '/widget interactive chart prices.js', 'utf8'), context);
const t = 1800000000000, dt = 900000;
// Identical schedule gives identical SOC at night or with full sun.
function forecast(sun, command) {
    return context.calculateSocForecast([[t, 50]], [[t, sun]], [], t + dt, t,
        [[t, command]], [[t, 100]], [[t, 200]], {});
}
assert.equal(forecast(0, 1).at(-1).y, 62.5);
assert.equal(forecast(100, 1).at(-1).y, 62.5);
assert.equal(forecast(100, -1).at(-1).y, 37.5);
const limited = context.calculateSocForecast([[t, 50]], [], [], t + dt, t,
    [[t, 1]], [[t, 100]], [[t, 200]], {maxSoc: [[t, 60]]});
assert.equal(limited.at(-1).y, 60);
assert.equal(context.consumptionForecastRole({name: 'forecast_consumption_lower[kW]'}), 'lower');
assert.equal(context.isHiddenDataKey({name: 'forecast_result[EUR]'}), true);
assert.equal(context.isKwDataKey({name: 'forecast_solar[kW]'}), true);

// Three schedule types: 100 kW battery, load 30 kW, solar 10 kW -> net load 20 kW, price 200 EUR/MWh.
const m = {power: [[t, 100]], load: [[t, 30]], solar: [[t, 10]], price: [[t, 200]]};
assert.equal(context.netLoadAt(m, t), 20);
assert.equal(context.actionForType('praznjenje', t, m), -0.2);   // orange covers only consumption
assert.equal(context.actionForType('omrezje', t, m), -1);        // red discharges at full power
assert.equal(context.classifyAction(-0.2, t, m), 'praznjenje');
assert.equal(context.classifyAction(-0.5, t, m), 'omrezje');
assert.equal(context.classifyAction(0.3, t, m), 'polnjenje');
// Without solar forecast the net load comes from forecast_grid − schedule_auto × power.
const g = {power: [[t, 100]], load: [[t, 30]], grid: [[t, -80]], original: [[t, -1]]};
assert.equal(context.netLoadAt(g, t), 20);
assert.equal(context.classifyAction(-1, t, g), 'omrezje');
// Algorithm value is kept while the type matches.
assert.equal(context.scheduleValueAt(t, {type: 'omrezje'}, [[t, -0.45]], m), -0.45);
assert.equal(context.scheduleValueAt(t, {type: 'praznjenje'}, [[t, -0.45]], m), -0.2);
// Profit = battery export revenue − grid charging cost.
const iv = type => [{type, xMin: t, xMax: t + dt}];
let p = context.calculateProfit(t, t + dt, iv('omrezje'), m);       // 80 kW export × 0.25 h × 200 €/MWh
assert.ok(Math.abs(p.total - 4) < 1e-9 && p.cost === 0);
assert.equal(context.calculateProfit(t, t + dt, iv('praznjenje'), m).total, 0);
p = context.calculateProfit(t, t + dt, iv('polnjenje'), m);        // 100 kW from grid
assert.ok(Math.abs(p.cost - 5) < 1e-9);
// Solar surplus charges the battery for free.
const sunny = {power: [[t, 100]], load: [[t, 30]], solar: [[t, 50]], price: [[t, 200]]};
assert.equal(context.netLoadAt(sunny, t), -20);
assert.ok(context.actionForType('praznjenje', t, sunny) === 0);
assert.ok(Math.abs(context.calculateProfit(t, t + dt, iv('polnjenje'), sunny).cost - 4) < 1e-9);
// Empty battery cannot export.
assert.equal(context.calculateProfit(t, t + dt, iv('omrezje'), Object.assign({capacity: [[t, 215]], socStart: 0}, m)).total, 0);
// Saving encodes orange with its consumption fraction.
const enc = context.encodeManualSchedule([{type: 'praznjenje', from: t, to: t + dt}, {type: 'omrezje', from: t + dt, to: t + 2 * dt}],
    [], {minTime: t, maxTime: t + 2 * dt}, m);
assert.equal(JSON.stringify(enc.map(x => x[1])), '[-0.2,-1,0]');
// Local SOC with orange: 20 kW for 15 min on 200 kWh = −2.5 %.
const soc = context.calculateSocForecast([[t, 50]], [], [{type: 'praznjenje', xMin: t, xMax: t + dt}], t + dt, t, [], [[t, 100]], [[t, 200]], m);
assert.equal(soc.at(-1).y, 47.5);
console.log('Widget SOC, units, schedule types and profit OK');
