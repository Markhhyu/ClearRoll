import assert from 'node:assert/strict';
import test from 'node:test';
import { timingGroups } from './render-timing.mjs';

function frame(traceId, extra = {}) {
  return {
    traceId, tier: 'live', width: 2560, height: 1707, format: 'rgba8',
    status: 'presented', reprinted: true,
    schedule_ms: 4, engine_ms: 7, transport_ms: 118, present_ms: 2,
    ...extra,
  };
}

test('groups cold and cached samples without counting startup traces in an interaction', () => {
  const initial = frame('startup', { reprinted: false, engine_ms: 220 });
  const result = timingGroups([initial], [
    initial, frame('ready', { status: 'ready' }), frame('stale', { status: 'stale' }),
    frame('cold', { reprinted: false, engine_ms: 180 }),
    ...Array.from({ length: 19 }, (_, i) => frame(`cached-${i}`)),
    frame('wide', { format: 'rgba16', width: 3840 }), frame('full', { tier: 'full' }),
  ]);
  assert.equal(result.frames.length, 24);
  const [cold, warm, wide, full] = result.groups;
  assert.equal(cold.printCache, 'miss');
  assert.equal(cold.timings.engine_ms.p95_ms, 180);
  assert.equal(warm.printCache, 'hit');
  assert.equal(warm.presented, 19);
  assert.equal(warm.timings.engine_ms.p95_ms, 7);
  assert.equal(wide.format, 'rgba16');
  assert.equal(full.tier, 'full');
});

test('computes whole-frame percentiles from individual traces and omits incomplete totals', () => {
  const [result] = timingGroups([], [
    frame('a', { engine_ms: 100, transport_ms: 10 }),
    frame('b', { engine_ms: 10, transport_ms: 100 }),
    frame('mock', { engine_ms: undefined, transport_ms: undefined }),
  ]).groups;
  assert.deepEqual(result.total, { samples: 2, p50_ms: 116, p95_ms: 116 });
  assert.equal(result.timings.engine_ms.p95_ms, 100);
  assert.equal(result.timings.transport_ms.p95_ms, 100);
});
