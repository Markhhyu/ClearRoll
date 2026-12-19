import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { replay } from './replay.mjs';

const fixture = JSON.parse(readFileSync(new URL('crossover.json', import.meta.url)));
test('pilot and both orders keep 12 calls in every fresh process', () => {
  const result = replay(fixture);
  assert.equal(result.pilot.length, 2);
  assert.equal(result.crossover.length, 4);
  assert.deepEqual(result.crossover.map(b => b.summaries.map(r => r.arm).join('')), Array(4).fill('ABA'));
  for (const row of result.crossover.flatMap(group => group.summaries)) {
    assert.equal(row.waitMs, 0);
    assert(row.outerWallMs >= row.activeMs);
  }
});

const mutations = {
  'wrong runtime': x => { x.pins.ortDllSha256 = x.pins.directML; },
  'different binary': x => { x.blocks[1].probe = 'f'.repeat(64); },
  'changed session settings': x => { x.settings = 'a'.repeat(64); },
  'lost recovery': x => { x.check.recovered = false; },
  'missing negative': x => x.check.rejected.pop(),
  'recovery not clean': x => { x.check.afterFailure = x.check.reference; },
  'missing pilot': x => x.pilots.shift(),
  'one direction only': x => x.blocks.reverse().splice(2),
  'relabelled launch environment': x => { x.blocks[2].owner = 'lead'; },
  'implicit thread switch': x => { x.blocks[0].rows[1].arm = 'A'; },
  'overlap': x => { x.blocks[2].rows[1].startMs = x.blocks[2].rows[0].startMs; },
  'early handoff': x => { x.blocks[1].rows[0].startMs -= 25000; },
  'hidden cooldown': x => { x.blocks[1].rows[1].startMs += 20000; },
  'interference boundary': x => { x.blocks[1].rows[1].peakResidual = 40; },
  'missing telemetry': x => { x.blocks[1].rows[0].samples = 0; },
  'fingerprint mismatch': (_, r) => { r.outputs = '0'.repeat(64); },
  'changed input order': (_, r) => { r.fingerprints[2] = 1; },
  'lost call': (_, r) => r.calls.pop(),
  'bad P95': (_, r) => { r.p95FullCallMs += 1; },
  'missing time': (_, r) => { r.primaryMs -= 10; },
  'zero CPU time': (_, r) => { r.processCpuMs = 0; },
  'peak budget': (_, r) => { r.peakWorkingSetBytes = 6 * 2 ** 30 + 1; },
  'process time limit': (_, r) => { r.outerWallMs = 240001; },
};
for (const [name, change] of Object.entries(mutations)) {
  test('reject ' + name, () => {
    const x = structuredClone(fixture);
    change(x, x.blocks[0].rows[0]);
    assert.throws(() => replay(x));
  });
}
for (const [column, delta] of Object.entries({
  imageId: 1, position: 1, elapsedMs: 500, waitMs: 3000, ac: -1, normalizeMs: 1, runMs: 500,
})) {
  test('reject altered ' + column, () => {
    const x = structuredClone(fixture);
    const index = x.columns.indexOf(column);
    assert(index >= 0);
    x.pilots[0].rows[0].calls[2][index] += delta;
    assert.throws(() => replay(x));
  });
}
