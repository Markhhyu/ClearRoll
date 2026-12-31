// W14: copy beside the mounted session.ts and refresh.cjs in a private archive.
// Use the real edit and history actions. Host, viewport readiness and storage are doubles.
import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { ALL_FEATURES } from '@shared/params';
import { installRefresh } from './refresh.cjs';
import type * as Session from './session';

vi.mock('../ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({
    setParams: async () => ({}),
    render: async () => ({ width: 6, height: 4, data: new Uint8Array(96), colorSpace: 'sRGB', tier: 'live', ms: 1 }),
  }),
}));
vi.mock('../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarSave: vi.fn(async () => '') }),
  baseName: (p: string) => p, dirName: () => '/owned',
}));

let s: typeof Session;
const get = () => s.sessionStore.getState();
const ev = () => get().sidecar.adjustments.exposure;
const update = (value: number) => (a: ReturnType<typeof get>['sidecar']['adjustments']) => ({ ...a, exposure: value });
beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.stubGlobal('window', globalThis);
  s = await import('./session');
  const hello = { methods: [] };
  const doc = newSidecar();
  s.sessionStore.setState({
    engineSession: 'one', selection: '/owned/a.png', hello, hostState: { phase: 'ready', hello },
    nativeSize: { width: 6, height: 4 }, gate: ALL_FEATURES,
    sidecar: { ...doc, processVersion: 2, adjustments: update(.6875)(doc.adjustments) },
  });
  vi.stubGlobal('__spk', {sessionStore: s.sessionStore});
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals(); });

function bind(arm: string) {
  installRefresh({arm, test:'time'});
  const w = window.__refresh;
  expect(w.delay()).toBe(450);
  w.undo();
  expect(w.delay()).toBe(arm === 'eager' ? 0 : 450);
  w.begin();
  return w;
}

it.each(['base','eager'])('end after a real preview loses validity (%s)', arm => {
  const w = bind(arm);
  let valid = true;
  const values: number[] = [];
  const remove = s.registerLinearViewport({session:'one', current: () => valid, options:{long_edge:640}},
    a => { values.push(a.exposure); return true; }, vi.fn());
  expect(s.previewLinearAdjustment(update(1.5), performance.now())).toBe(true);
  valid = false;
  remove();
  expect(s.previewLinearAdjustment(update(-2), performance.now())).toBe(false);
  expect(values).toEqual([1.5]);
  expect(get().undo).toHaveLength(0);
  expect(ev()).toBe(.6875);
  w.armRelease();
  s.beginGesture();
  s.commitLinearAdjustment(update(-2));
  expect(w.delay()).toBe(450);
  expect(get().undo).toHaveLength(1);
  expect(ev()).toBe(arm === 'base' ? .6875 : -2);
  if (arm === 'eager') {
    s.undo(); expect(ev()).toBe(.6875);
    s.redo(); expect(ev()).toBe(-2);
    expect(get().undo).toHaveLength(1);
  }
});

it('applies a release exactly once without a viewport', () => {
  const w = bind('eager');
  const fn = vi.fn(update(2.125));
  w.armRelease(); s.beginGesture(); s.commitLinearAdjustment(fn);
  expect(fn).toHaveBeenCalledTimes(1);
  expect(ev()).toBe(2.125);
  expect(get().undo).toHaveLength(1);
  expect(w.takeRelease()).toBeUndefined();
});

it.each(['selection','engine','external','sidecar','undo','redo','redecode','export'])('blocks stale %s before creating undo', key => {
  const w = bind('eager');
  const cases = {
    selection:{selection:'/owned/b.png'}, engine:{engineSession:'two'}, external:{externalEditConflict:true},
    sidecar:{sidecar:{...get().sidecar}}, undo:{undo:[]}, redo:{redo:[]},
    redecode:{redecoding:true}, export:{batchExporting:true},
  };
  s.sessionStore.setState(cases[key]);
  expect(() => w.armRelease()).toThrow('owner changed');
  expect(w.takeRelease()).toBeUndefined();
  expect(ev()).toBe(.6875);
  expect(get().undo).toHaveLength(0);
});
