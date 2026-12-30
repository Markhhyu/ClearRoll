import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { newSidecar, copyPhotoVariant, encodeSidecar, decodeSidecar } from '@shared/sidecar';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult } from '@shared/protocol';
import type * as Session from './session';

const fake = vi.hoisted(() => ({ solve: vi.fn(), params: vi.fn(async () => ({})), save: vi.fn(async () => '') }));
vi.mock('../ports/host', () => ({ HostCallError: class extends Error {}, hostPort: () => ({
  solve: fake.solve, setParams: fake.params,
  render: async () => ({ width: 6, height: 4, data: new Uint8Array(96), colorSpace: 'sRGB', tier: 'live', ms: 1 }),
}) }));
vi.mock('../platform', () => ({ platform: () => ({ log: vi.fn(), sidecarSave: fake.save }),
  baseName: (p: string) => p, dirName: () => '/owned' }));
let session: typeof Session;
beforeEach(async () => {
  vi.useFakeTimers(); vi.resetModules(); vi.clearAllMocks();
  vi.spyOn(performance, 'now').mockReturnValue(10000);
  fake.solve.mockResolvedValue({ solved_params: { exposure_compensation_ev: 1.25 } });
  session = await import('./session');
  const hello = { methods: ['solve'] } as HelloResult;
  session.sessionStore.setState({ engineSession: 'one', selection: '/owned/a.RAF', hello,
    hostState: { phase: 'ready', hello }, gate: ALL_FEATURES, nativeSize: { width: 6, height: 4 }, sidecar: newSidecar() });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); });
const state = () => session.sessionStore.getState();

describe('one history step per camera exposure gesture', () => {
  beforeEach(() => {
    session.sessionStore.setState({ sidecar: { ...state().sidecar, params: {
      // Use the normal full-frame framing after open-time derivation.
      ...state().sidecar.params, autoExposure: false, exposureBaselineEV: .25, exposureCompensationEV: -.5, printBrightnessStops: .75,
      filmEdge: { ...state().sidecar.params.filmEdge, framing: '0.000000,0.000000,1.000000,1.000000,0.0000,0,0,0' },
    } } });
  });
  it.each(['exposure', 'metering', 'section'] as const)('separates %s from a preceding short or slow drag', action => {
    for (const delay of [100, 600]) {
      const sidecar = state().sidecar;
      session.sessionStore.setState({ sidecar: { ...sidecar, params: { ...sidecar.params, cameraSsfProfile: 'sony_a7m4' } }, undo: [], redo: [] });
      const start = state().sidecar.params;
      const drag = session.beginCameraExposureGesture();
      drag(1);
      const edited = state().sidecar.params;
      vi.mocked(performance.now).mockReturnValue(performance.now() + delay);
      if (action === 'metering') session.setCameraMetering('protect_highlights');
      else if (action === 'section') session.resetCameraSection();
      else session.resetCameraExposure();
      const reset = state().sidecar.params;
      expect(reset).toMatchObject({ autoExposure: action === 'metering', exposureBaselineEV: 0,
        exposureCompensationEV: 0, printBrightnessStops: .75, cameraSsfProfile: action === 'section' ? 'off' : 'sony_a7m4' });
      if (action === 'metering') expect(reset.autoExposureMethod).toBe('protect_highlights');
      expect(state().undo).toHaveLength(2);
      drag(3);
      expect(state().sidecar.params).toEqual(reset);
      session.undo(); expect(state().sidecar.params).toEqual(edited);
      session.undo(); expect(state().sidecar.params).toEqual(start);
      session.redo(); expect(state().sidecar.params).toEqual(edited);
      session.redo(); expect(state().sidecar.params).toEqual(reset);
      session.undo(); session.undo();
    }
  });
  it('resets just a non-default profile in one step and leaves redo intact on a no-op', () => {
    const sidecar = state().sidecar;
    session.sessionStore.setState({ sidecar: { ...sidecar, params: { ...sidecar.params, exposureBaselineEV: 0,
      exposureCompensationEV: 0, cameraSsfProfile: 'sony_a7m4' } } });
    session.resetCameraSection();
    expect(state().sidecar.params.cameraSsfProfile).toBe('off');
    expect(state().undo).toHaveLength(1);
    session.beginCameraExposureGesture()(1); session.undo();
    const { undo, redo } = state();
    session.resetCameraExposure(); session.resetCameraSection(); session.setCameraMetering('custom');
    expect(state().undo).toBe(undo);
    expect(state().redo).toBe(redo);
    session.undo();
    expect(state().sidecar.params.cameraSsfProfile).toBe('sony_a7m4');
  });
  it('keeps a manual drag through the first open reply but not a replacement session', () => {
    session.sessionStore.setState({ engineSession: null, developing: true });
    const drag = session.beginCameraExposureGesture();
    drag(0);
    session.sessionStore.setState({ engineSession: 'first', developing: false });
    drag(1);
    expect(session.cameraExposureTotal()).toBe(1);
    session.sessionStore.setState({ engineSession: 'replacement' });
    drag(2);
    expect(session.cameraExposureTotal()).toBe(1);
    expect(state().undo).toHaveLength(1);
    session.undo();
    expect(session.cameraExposureTotal()).toBe(-.25);
  });
  it('drops the old variant’s move even when session and history references are unchanged', () => {
    const drag = session.beginCameraExposureGesture();
    drag(0);
    const copy = copyPhotoVariant(state().sidecar, 'b', 'Copy');
    session.sessionStore.setState({ sidecar: copy });
    const undo = state().undo;
    drag(2);
    expect(state().sidecar).toBe(copy);
    expect(state().undo).toBe(undo);
    session.beginCameraExposureGesture()(1);
    expect(session.cameraExposureTotal()).toBe(1);
    session.undo();
    expect(state().sidecar.document?.activeVariantId).toBe('b');
    expect(session.cameraExposureTotal()).toBe(0);
  });
  it('keeps the initial snapshot across long pauses, even at the history limit', () => {
    for (let i = 0; i < 60; i++) session.beginGesture();
    const before = state().sidecar.params;
    const drag = session.beginCameraExposureGesture();
    drag(0);
    vi.mocked(performance.now).mockReturnValue(10650); drag(1 / 3);
    vi.mocked(performance.now).mockReturnValue(11310); drag(1);
    const final = { ...before, exposureBaselineEV: 1.5 };
    expect(state().sidecar.params).toEqual(final);
    expect(state().undo).toHaveLength(60);
    session.undo();
    expect(state().sidecar.params).toEqual(before);
    session.redo();
    expect(state().sidecar.params).toEqual(final);
  });
  it('separates rapid gestures, ignores empty inputs and never resurrects a drag after undo', () => {
    const first = session.beginCameraExposureGesture();
    first(-.25); first(Number.NaN);
    expect(state().undo).toHaveLength(0);
    first(0);
    const next = session.beginCameraExposureGesture();
    next(1);
    expect(state().undo).toHaveLength(2);
    first(2);
    expect(session.cameraExposureTotal()).toBe(1);
    session.undo();
    next(2);
    session.beginCameraExposureGesture()(0);
    expect(session.cameraExposureTotal()).toBe(0);
    expect(state().redo).toHaveLength(1);
    session.redo();
    expect(session.cameraExposureTotal()).toBe(1);
    session.undo(); session.undo();
    expect(session.cameraExposureTotal()).toBe(-.25);
  });
  it.each([{ selection: '/owned/b.RAF' }, { engineSession: 'replacement' }, { batchExporting: true }])(
    'drops late moves when the editing target changes %o', change => {
      const drag = session.beginCameraExposureGesture();
      drag(0);
      const before = state();
      session.sessionStore.setState(change);
      drag(1);
      expect(state().sidecar).toBe(before.sidecar);
      session.sessionStore.setState({ selection: before.selection, engineSession: before.engineSession, batchExporting: false });
      drag(2);
      expect(state().sidecar).toBe(before.sidecar);
      expect(state().undo).toBe(before.undo);
    });
});

describe('exposure handoff', () => {
  it('uses the same pre-scene exposure after As Shot and manual re-entry', async () => {
    await session.requestPrint();
    const metered = session.cameraExposureTotal()!;
    session.resetCameraExposure();
    session.setCameraExposureTotal(metered);
    expect(state().sidecar.params).toMatchObject({ autoExposure: false, exposureBaselineEV: metered, exposureCompensationEV: 0 });
    session.setCameraExposureTotal(metered + .5);
    expect(state().sidecar.params.exposureBaselineEV).toBe(metered + .5);
    expect(state().sidecar.params.exposureCompensationEV).toBe(0);
  });
  it('shows meter plus existing compensation and freezes only the exposure state', async () => {
    session.sessionStore.setState({ sidecar: { ...state().sidecar, params: { ...state().sidecar.params, exposureCompensationEV: .4 } } });
    await session.requestPrint();
    expect(session.cameraExposureTotal()).toBe(1.65);
    const before = structuredClone(state().sidecar);
    session.setCameraMetering('custom');
    expect(state().sidecar.params).toEqual({ ...before.params, autoExposure: false, exposureBaselineEV: 1.25 });
    expect(state().sidecar.decode).toEqual(before.decode);
    expect(state().sidecar.adjustments).toEqual(before.adjustments);
    expect(session.cameraExposureTotal()).toBe(1.65);
    const saved = decodeSidecar(encodeSidecar(state().sidecar));
    expect(saved.params.exposureBaselineEV).toBe(1.25);
    expect(saved.params.exposureCompensationEV).toBe(.4);
    session.setCameraExposureTotal(2.15);
    expect(state().sidecar.params.exposureCompensationEV).toBe(.4);
    expect(state().sidecar.params.exposureBaselineEV).toBe(1.75);
    expect(fake.solve).toHaveBeenCalledTimes(1);
  });
  it('manual editing owns one undo step, then As Shot clears both exposure terms', async () => {
    await session.requestPrint();
    const before = structuredClone(state().sidecar);
    session.beginGesture(); session.setCameraExposureTotal(2);
    expect(session.cameraExposureTotal()).toBe(2);
    expect(state().sidecar.params).toEqual({ ...before.params, autoExposure: false, exposureBaselineEV: 2 });
    session.undo();
    expect(state().sidecar.params).toEqual(before.params);
    expect(session.cameraExposureTotal()).toBe(1.25);
    session.setCameraMetering('custom'); session.resetCameraExposure();
    expect(session.cameraExposureTotal()).toBe(0);
    expect(state().sidecar.params.autoExposure).toBe(false);
    expect(state().sidecar.params.exposureBaselineEV).toBe(0);
  });
  it('rejects an old method reading while a new meter is pending', async () => {
    let release!: (r: unknown) => void;
    fake.solve.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const pending = session.requestPrint();
    await vi.advanceTimersByTimeAsync(0);
    expect(fake.solve).toHaveBeenCalledTimes(1);
    session.setCameraMetering('center');
    expect(session.cameraExposureTotal()).toBeNull();
    session.setCameraMetering('custom');
    expect(state().sidecar.params.autoExposure).toBe(true);
    fake.solve.mockResolvedValue({ solved_params: { exposure_compensation_ev: -.5 } });
    release({ solved_params: { exposure_compensation_ev: 7 } }); await pending;
    expect(session.cameraExposureTotal()).toBe(-.5);
    expect(state().exposureReadings.some((r) => r.ev === 7)).toBe(false);
  });
  it('large readings are retained exactly rather than clamped to the slider’s old bounds', async () => {
    fake.solve.mockResolvedValue({ solved_params: { exposure_compensation_ev: 12 } });
    await session.requestPrint(); session.setCameraMetering('custom');
    expect(session.cameraExposureTotal()).toBe(12);
    session.setCameraExposureTotal(12.5);
    expect(state().sidecar.params.exposureCompensationEV).toBe(0);
    expect(state().sidecar.params.exposureBaselineEV).toBe(12.5);
    session.setCameraMetering('balanced');
    expect(state().sidecar.params).toMatchObject({ autoExposure: true, exposureBaselineEV: 0, exposureCompensationEV: 0 });
  });
  it('does not adopt a late reading after switching photographs', async () => {
    let release!: (r: unknown) => void;
    fake.solve.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const pending = session.requestPrint(); await vi.advanceTimersByTimeAsync(0);
    session.sessionStore.setState({ selection: '/owned/next.RAF', engineSession: null });
    release({ solved_params: { exposure_compensation_ev: 3 } }); await pending;
    expect(session.cameraExposureTotal()).toBeNull();
    expect(state().exposureReadings).toEqual([]);
    session.setCameraExposureTotal(2);
    expect(state().sidecar.params.autoExposure).toBe(true);
  });
});
