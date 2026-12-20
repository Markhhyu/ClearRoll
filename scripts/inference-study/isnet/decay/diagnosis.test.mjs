import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { replay } from './diagnosis.mjs';

const evidence = JSON.parse(readFileSync(new URL('contrasts.json', import.meta.url)));
test('verify both wrapper orders, both CPU controls and both rest orders', () => {
  const observed = replay(evidence);
  assert.equal(observed.controls.length, 2);
  assert.equal(observed.interval.length, 6);
  assert.equal(observed.inverse.length + observed.extra.length, 6);
});

const mutants = {
  'probe changed': x => { x.probe = x.pins.ortDllSha256; },
  'wrong wrapper': x => { x.r2[1].runs[0].observed = true; },
  'missing observed telemetry': x => { x.r2[0].runs[0].env = null; },
  'missing reversal': x => x.r3.runs.pop(),
  'swapped rest order': x => x.r3.runs.reverse(),
  'hidden wait': x => { x.r3.runs[1].startMs += 30000; },
  'short rest': x => { x.r3.runs[0].waitMs = 0; },
  'fabricated total': x => { x.r3.elapsedMs += 60000; },
  'lost output': x => { x.r2[0].runs[0].outputs = null; },
  'memory budget': x => { x.r3.runs[3].peakWorkingSetBytes = 1e10; },
  'failed sample': x => { x.r2[0].runs[1].peakResidual = 40; },
  'partial CPU cohort': x => x.controls[0].runs[0].workers.pop(),
  'overlapping controls': x => { x.controls[0].runs[0].startMs = x.r2[0].startMs; },
  'counter reversal': x => { x.controls[1].runs[0].workers[0][2][2] = 0; },
  'lost CPU tail': x => x.controls[1].runs[1].workers[0].splice(3),
  'missing CPU recovery': x => x.controls[0].runs.pop(),
};
for (const [name, change] of Object.entries(mutants)) {
  test('reject ' + name, () => {
    const x = structuredClone(evidence);
    change(x);
    assert.throws(() => replay(x));
  });
}
