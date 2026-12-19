import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { decode, encode } from './evidence.mjs';
import { scene, sha } from './inputs.mjs';
import { pins, summarize } from './replay.mjs';

const load = name => JSON.parse(readFileSync(new URL(name, import.meta.url), 'utf8'));
const receipt = load('paired.json');

test('regenerate pinned linear RGB inputs', () => {
  assert.deepEqual([0, 1].map(i => sha(scene(i))), pins.inputs);
});

test('lossless numeric receipt and independently checked paired statistics', () => {
  const batch = decode(receipt);
  assert.deepEqual(encode(batch), receipt);
  const result = summarize(batch);
  const expected = load('summary.json');
  assert.deepEqual(result.metrics, expected.metrics);
  assert.deepEqual(result.aa, expected.aa);
  assert.equal(result.verdict, expected.verdict);
  for (const arm of ['A', 'B']) {
    const perPosition = result.positions[arm].map(p => p.stalls);
    assert.deepEqual(perPosition, expected.stalls[arm]);
    assert.equal(result.stalls.filter(s => s.arm === arm).length,
      perPosition.reduce((a, b) => a + b));
  }
});

for (const [label, tamper] of [
  ['missing A/A calibration', b => b.aaPairs.pop()],
  ['changed binary', b => b.abPairs[0].armB.runtime.loadedFromOrtDir = false],
  ['unverified thread setter', b => b.abPairs[0].armA.setters.intraOp.ok = false],
  ['overlapping processes', b => b.abPairs[1].armA.startedAtMs = 0],
  ['missing inference', b => b.abPairs[0].armA.actualRunSuccesses--],
  ['hidden threshold flip', b => b.abPairs[0].metrics.image0.probThresholdFlips++],
  ['masked time', b => b.abPairs[0].armA.calls[2].maskMs = 0],
  ['wrong scene', b => b.pins.inputs.reverse()],
]) {
  test('reject ' + label, () => {
    const batch = decode(structuredClone(receipt));
    tamper(batch);
    assert.throws(() => summarize(batch));
  });
}
