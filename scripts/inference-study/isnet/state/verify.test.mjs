import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { verify } from './verify.mjs';

const data = JSON.parse(readFileSync(join(import.meta.dirname, 'study.json'), 'utf8'));
test('both orders and all calls', () => verify(data));
test('the interrupted prefix cannot be spliced into the replacement', () => {
  const changed = structuredClone(data);
  changed.blocks[2].runs[0] = changed.excluded.runs[0];
  assert.throws(() => verify(changed));
});
for (const [label, mutate] of Object.entries({
  missing: rows => rows.pop(),
  order: rows => rows.reverse(),
  hiddenWait: rows => { rows[1].wait += 20000; },
  overlap: rows => { rows[1].start = rows[0].start; },
  off: rows => { rows[0].meter = false; },
  output: (_, p) => { p.fingerprints[3] = 0; },
  thread: (_, p) => { p.arm = 'A'; },
  cpu: (_, p) => { p.processCpuMs = 0; },
  dropped: (_, p) => p.calls.pop(),
  tail: (_, p) => { p.p95FullCallMs *= 2; },
})) {
  test('reject ' + label, () => {
    const changed = structuredClone(data);
    const rows = changed.blocks[1].runs;
    mutate(rows, rows.find(r => r.probe).probe);
    assert.throws(() => verify(changed));
  });
}
