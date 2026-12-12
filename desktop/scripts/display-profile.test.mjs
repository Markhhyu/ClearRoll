import assert from 'node:assert/strict';
import test from 'node:test';
import { checkDisplayRoute } from './display-profile.mjs';

function fixture(monitors = ['A', 'B']) {
  const moves = [];
  const output = { proof: 'proof', pixels: 'pixels', icc: 'output', width: 240, height: 160 };
  const start = { monitor: 'A', sequence: 1, status: 'icc', sha256: 'one' };
  return {
    monitors, moves, output, start,
    move(monitor, previous) {
      moves.push(monitor);
      return { monitor, sequence: previous + 1, status: 'icc', sha256: monitor === 'B' ? 'two' : 'one' };
    },
    capture: () => output,
  };
}

test('no motion or captures on a single display', async () => {
  const options = fixture(['A']);
  options.capture = () => assert.fail('unexpected capture');
  assert.match((await checkDisplayRoute(options)).skipReason, /one display/);
  assert.deepEqual(options.moves, []);
});

test('same or unavailable profiles do not count as different ICCs', async () => {
  for (const status of ['icc', 'missing', 'invalid']) {
    const options = fixture(['A', 'C']);
    const original = options.move;
    options.move = (monitor, previous) => monitor === 'C' && status !== 'icc'
      ? { monitor, sequence: previous + 1, status } : original(monitor, previous);
    assert.match((await checkDisplayRoute(options)).skipReason, /distinct valid/);
    assert.equal(options.moves.at(-1), 'A');
  }
});

test('try other displays until a distinct pair completes a full round trip', async () => {
  const options = fixture(['A', 'C', 'B']);
  const captures = [];
  options.capture = index => { captures.push(index); return options.output; };
  const result = await checkDisplayRoute(options);
  assert.equal(result.skipReason, undefined);
  assert.deepEqual(result.route.map(draw => draw.monitor), ['A', 'C', 'A', 'B', 'A']);
  assert.deepEqual(captures, [0, 1, 2, 3, 4]);
});

test('reject stale draws, wrong monitors and a changed original profile', async () => {
  for (const patch of [{ sequence: 1 }, { monitor: 'C' }, { sha256: 'changed' }]) {
    const options = fixture();
    const original = options.move;
    options.move = (monitor, previous) => {
      const draw = original(monitor, previous);
      return (monitor === 'A') === ('sha256' in patch) ? { ...draw, ...patch } : draw;
    };
    await assert.rejects(checkDisplayRoute(options), /fresh canvas|original display profile/);
    assert.deepEqual(options.moves, ['B', 'A']);
  }
});

test('check every output on both legs and restore the window after failure', async () => {
  for (const leg of [1, 2]) {
    for (const key of Object.keys(fixture().output)) {
      const options = fixture();
      options.capture = index => index === leg ? { ...options.output, [key]: 'changed' } : options.output;
      await assert.rejects(checkDisplayRoute(options), new RegExp('fixed output: ' + key));
      assert.deepEqual(options.moves, ['B', 'A']);
    }
  }
});

test('retain both the verification error and a failed restore', async () => {
  const options = fixture();
  options.move = monitor => { throw new Error(monitor === 'B' ? 'move failed' : 'disconnected'); };
  await assert.rejects(checkDisplayRoute(options), /move failed.*disconnected/);
});
