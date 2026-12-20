// Reuse #356's native-call invariants. Python handles signal and workload statistics.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { schedule } from './series.mjs';
import { original, verifyArm } from '../decay/verify.mjs';

export function verify(data) {
  assert.equal(data.probe, original);
  assert.equal(data.blocks.length, 4);
  let end = 0;
  for (const [i, block] of data.blocks.entries()) {
    if (i === 2 && data.excluded) {
      const prefix = data.excluded.runs;
      assert(prefix.length < schedule(false).length);
      for (const [j, row] of prefix.entries()) {
        const { role, workers, seconds, meter, start, wall, probe } = row;
        assert.deepEqual({ role, workers, seconds, meter }, schedule(false)[j]);
        assert(start >= end && wall > 0);
        if (!workers) assert.equal(verifyArm(probe, 'B').outerWallMs, wall);
        end = start + wall;
      }
    }
    const plan = schedule(i % 2 === 1);
    assert.equal(block.runs.length, plan.length);
    assert.equal(block.owner, ['lead', 'independent', 'independent', 'lead'][i]);
    assert(block.elapsed > 0 && block.elapsed <= 3600000);
    let accounted = 0;
    for (const [j, row] of block.runs.entries()) {
      const { workers, seconds, meter, role, wait, total, wall, gap, start, probe } = row;
      assert.deepEqual({ workers, seconds, meter, role }, plan[j]);
      for (const x of [wait, total, wall, gap, start]) assert(Number.isFinite(x));
      assert(start >= end && wait >= 4500 && wait <= 20000);
      assert(gap >= 4500 && gap <= 20000 && total >= wall - 1 && total <= wall + 15000);
      if (j) assert(Math.abs(start - end - gap) < 0.01);
      accounted += wait + total;
      end = start + wall;
      if (workers) {
        assert.equal(probe, null);
        assert(wall >= seconds * 1000 - 1 && wall <= (seconds + Math.max(5, seconds / 10)) * 1000);
      } else {
        assert.equal(probe.startMs, 0); // relative to that arm's own launch
        assert.equal(verifyArm(probe, 'B').outerWallMs, wall);
        assert(wall <= 240000);
      }
    }
    assert(block.elapsed >= accounted && block.elapsed - accounted <= 15000);
  }
}

if (import.meta.main) {
  verify(JSON.parse(readFileSync(process.argv[2] ?? join(import.meta.dirname, 'study.json'), 'utf8')));
  console.log('Verified four serial blocks including twelve ISNet sessions.');
}
