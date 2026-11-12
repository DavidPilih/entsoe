// Test traku energijskih tokov v kopiji widgeta (Marsigroup).
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const context = {self: {ctx: {}}, console};
vm.createContext(context);
vm.runInContext(fs.readFileSync(__dirname + '/widget interactive chart prices COPY.js', 'utf8'), context);
const t = 1800000000000;
// Baterija prazni 60 kW, poraba 130, sonce 20, iz omrežja 50 → lastna raba (130−50)/130.
let f = context.energyFlowAt({battery: [[t, -60]], gridImport: [[t, 50]], gridExport: [[t, 0]],
                              load: [[t, 130]], solar: [[t, 20]]}, t);
assert.equal(f.batteryState, 'prazni');
assert.equal(f.gridState, 'prejem');
assert.ok(Math.abs(f.selfShare - 80 / 130) < 1e-9);
// Polnjenje ponoči: vse iz omrežja, lastna raba 0.
f = context.energyFlowAt({battery: [[t, 110]], gridImport: [[t, 185]], gridExport: [[t, 0]], load: [[t, 75]]}, t);
assert.equal(f.batteryState, 'polni');
assert.equal(f.selfShare, 0);
// Oddaja: brez prejema, lastna raba 100 %.
f = context.energyFlowAt({battery: [[t, 0]], gridImport: [[t, 0]], gridExport: [[t, 30]], load: [[t, 40]]}, t);
assert.equal(f.batteryState, null);
assert.equal(f.gridState, 'oddaja');
assert.equal(f.selfShare, 1);
// Brez novih ključev se omrežje izpelje iz forecast_grid.
f = context.energyFlowAt({grid: [[t, -12]], load: [[t, 10]]}, t);
assert.equal(f.gridState, 'oddaja');
assert.equal(f.exported, 12);
assert.equal(context.energyFlowAt({}, t), null);
console.log('test_energy_flow OK');
