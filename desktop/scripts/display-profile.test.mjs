import assert from 'node:assert/strict';
import test from 'node:test';
import { checkDisplayRoute, readCanvasConfiguration, supportsP3OnScratchCanvas } from './display-profile.mjs';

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

function unavailableStart(status, monitors = ['A', 'B', 'C']) {
  const options = fixture(monitors);
  options.start = { monitor: 'A', sequence: 1, status };
  const move = options.move;
  options.move = (monitor, previous) => {
    const draw = move(monitor, previous);
    return monitor === 'A' ? { ...options.start, sequence: draw.sequence } : draw;
  };
  return options;
}

test('use two valid displays even if the launch display lacks a usable ICC', async () => {
  for (const status of ['missing', 'invalid']) {
    const options = unavailableStart(status, ['A', 'B', 'B', 'C', 'D']);
    const captures = [];
    options.capture = index => { captures.push(index); return options.output; };
    const result = await checkDisplayRoute(options);
    assert.equal(result.skipReason, undefined);
    assert.deepEqual(result.route.map(draw => draw.monitor), ['A', 'B', 'C', 'B', 'A']);
    assert.deepEqual(captures, [0, 1, 2, 3, 4]);
  }
});

test('a lone usable ICC or identical ICCs still skip and restore the launch display', async () => {
  for (const monitors of [['A', 'B'], ['A', 'C', 'D']]) {
    const options = unavailableStart('missing', monitors);
    assert.match((await checkDisplayRoute(options)).skipReason, /distinct valid/);
    assert.equal(options.moves.at(-1), 'A');
  }
});

test('detect a changed intermediate ICC and restore the launch display', async () => {
  const options = unavailableStart('invalid');
  const move = options.move;
  options.move = (monitor, previous) => {
    const draw = move(monitor, previous);
    if (monitor === 'B' && previous > 1) draw.sha256 = 'replaced';
    return draw;
  };
  await assert.rejects(checkDisplayRoute(options), /display profile changed/);
  assert.deepEqual(options.moves, ['B', 'C', 'B', 'A']);
});

test('verify fixed output on every leg including the return from the usable pair', async () => {
  for (const leg of [1, 2, 3, 4]) {
    const options = unavailableStart('missing');
    options.capture = index => index === leg ? { ...options.output, pixels: 'changed' } : options.output;
    await assert.rejects(checkDisplayRoute(options), /fixed output: pixels/);
    assert.equal(options.moves.at(-1), 'A');
  }
});

test('complete a distinct round trip exactly when one exists across one to five displays', async () => {
  const profiles = [
    { status: 'invalid' }, { status: 'missing' },
    ...['one', 'two', 'three'].map(sha256 => ({ status: 'icc', sha256 })),
  ];
  for (let count = 1; count <= 5; count++) {
    const monitors = Array.from({ length: count }, (_, i) => String(i));
    // Each digit in base five represents the profile on one screen.
    for (let code = 0; code < profiles.length ** count; code++) {
      const screens = monitors.map((_, i) => profiles[Math.floor(code / profiles.length ** i) % profiles.length]);
      const hashes = new Set(screens.filter(p => p.status === 'icc').map(p => p.sha256));
      const options = fixture(monitors);
      options.start = { monitor: '0', sequence: 1, ...screens[0] };
      options.move = (monitor, previous) => ({ monitor, sequence: previous + 1, ...screens[monitor] });
      const { route, skipReason } = await checkDisplayRoute(options);
      assert.equal(route.at(-1).monitor, '0');
      assert.equal(!skipReason, hashes.size >= 2);
      if (!skipReason) {
        assert.ok(route.some((first, i) => first.status === 'icc' && route[i + 1]?.status === 'icc' &&
          first.sha256 !== route[i + 1].sha256 && route[i + 2]?.monitor === first.monitor));
      }
    }
  }
});

function scratch(t, context) {
  const saved = Object.getOwnPropertyDescriptor(globalThis, 'document');
  t.after(() => {
    if (saved) Object.defineProperty(globalThis, 'document', saved);
    else delete globalThis.document;
  });
  const active = { getConfiguration: () => ({ device: {} }) };
  globalThis.document = {
    createElement: () => ({ getContext: () => context }),
    querySelector: () => ({ getContext: () => active }),
  };
}

test('P3 probe distinguishes a missing or read-only WebGL tag from a writable one', (t) => {
  let released = 0;
  const gl = { isContextLost: () => false, getExtension: () => ({ loseContext: () => released++ }) };
  scratch(t, gl);
  assert.equal(supportsP3OnScratchCanvas('webgl2'), false);
  Object.defineProperty(gl, 'drawingBufferColorSpace', { value: 'srgb', configurable: true });
  assert.equal(supportsP3OnScratchCanvas('webgl2'), false);
  Object.defineProperty(gl, 'drawingBufferColorSpace', { writable: true });
  assert.equal(supportsP3OnScratchCanvas('webgl2'), true);
  gl.isContextLost = () => true;
  assert.throws(() => supportsP3OnScratchCanvas('webgl2'), /Unreadable/);
  assert.equal(released, 4);
});

test('WebGPU scratch probe checks both formats and fails on unreadable configurations', (t) => {
  let format;
  let released = 0;
  const gpu = {
    configure: config => { format = config.format; },
    getConfiguration: () => ({ colorSpace: format === 'rgba16float' ? 'srgb' : 'display-p3' }),
    unconfigure: () => released++,
  };
  scratch(t, gpu);
  const saved = Object.getOwnPropertyDescriptor(globalThis.navigator, 'gpu');
  Object.defineProperty(globalThis.navigator, 'gpu', {
    value: { getPreferredCanvasFormat: () => 'bgra8unorm' }, configurable: true,
  });
  t.after(() => {
    if (saved) Object.defineProperty(globalThis.navigator, 'gpu', saved);
    else delete globalThis.navigator.gpu;
  });
  assert.equal(supportsP3OnScratchCanvas('webgpu'), true);
  assert.equal(format, 'bgra8unorm');
  gpu.getConfiguration = () => ({ colorSpace: 'srgb' });
  assert.equal(supportsP3OnScratchCanvas('webgpu'), false);
  gpu.getConfiguration = () => null;
  assert.throws(() => supportsP3OnScratchCanvas('webgpu'), /Unreadable/);
  assert.equal(released, 3);
});

test('verify WebGPU HDR and precision against the active Develop canvas', async (t) => {
  const renderer = { backend: 'webgpu', displayPrecision: 'float16', hdrMode: 'extended' };
  const config = { format: 'rgba16float', colorSpace: 'srgb', toneMapping: { mode: 'extended' } };
  const context = { getConfiguration: () => config };
  t.mock.method(context, 'getConfiguration');
  const globals = {
    document: { querySelector: () => ({ getContext: () => context }) },
    __CLEARROLL_TEST__: { getTelemetry: () => ({ telemetry: { renderer } }) },
  };
  for (const [key, value] of Object.entries(globals)) {
    const saved = Object.getOwnPropertyDescriptor(globalThis, key);
    t.after(() => {
      if (saved) Object.defineProperty(globalThis, key, saved);
      else delete globalThis[key];
    });
    Object.defineProperty(globalThis, key, { value, configurable: true });
  }
  const actual = await readCanvasConfiguration();
  assert.equal(context.getConfiguration.mock.callCount(), 1);
  assert.equal(actual.toneMapping, 'extended');
  assert.equal(actual.format, 'rgba16float');
  config.format = 'bgra8unorm';
  await assert.rejects(readCanvasConfiguration(), /disagrees/);
  renderer.displayPrecision = 'unorm8';
  await assert.rejects(readCanvasConfiguration(), /disagrees/);
  delete config.toneMapping;
  await assert.rejects(readCanvasConfiguration(), /disagrees/);
  renderer.hdrMode = 'standard';
  assert.equal((await readCanvasConfiguration()).toneMapping, 'standard');
});
