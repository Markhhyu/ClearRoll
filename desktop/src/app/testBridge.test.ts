import { beforeEach, describe, expect, it, vi } from 'vitest';
import { computeFramePixelStats, initTestBridge } from './testBridge';
import { sessionStore } from '../state/session';
import { libraryStore } from '../state/library';
import { presetsStore } from '../state/presets';
import { newSidecar } from '@shared/sidecar';
import { emptyCatalog } from '@shared/catalog';

describe('computeFramePixelStats', () => {
  it('computes deterministic luma, RGB stats, channel spread, and checksum for rgba8 and rgba16 buffers', () => {
    const rgba8 = new Uint8Array([
      255, 0, 0, 255,
      0, 255, 0, 255,
      0, 0, 255, 255,
      128, 128, 128, 255,
    ]);
    const stats8 = computeFramePixelStats({
      width: 2,
      height: 2,
      data: rgba8,
      format: 'rgba8',
      colorSpace: 'sRGB',
      tier: 'live',
    });
    expect(stats8.sampleCount).toBe(4);
    expect(stats8.nonZeroPixels).toBe(4);
    expect(stats8.minLuma).toBeCloseTo(0.0722, 3);
    expect(stats8.maxLuma).toBeCloseTo(0.7152, 3);
    expect(stats8.stdDevLuma).toBeGreaterThan(0.1);
    expect(stats8.checksum).toBeGreaterThan(0);
    expect(stats8.maxChannelSpread).toBeCloseTo(1.0, 4);

    const roiTop = computeFramePixelStats(
      {
        width: 2,
        height: 2,
        data: rgba8,
        format: 'rgba8',
        colorSpace: 'sRGB',
        tier: 'live',
      },
      { x: 0, y: 0, width: 1, height: 0.5 },
    );
    expect(roiTop.sampleCount).toBe(2);
    expect(roiTop.meanRgb[2]).toBe(0);

    const u16 = new Uint16Array([
      0, 0, 0, 65535,
      65535, 65535, 65535, 65535,
    ]);
    const stats16 = computeFramePixelStats({
      width: 2,
      height: 1,
      data: new Uint8Array(u16.buffer),
      format: 'rgba16',
      colorSpace: 'Display P3',
      tier: 'full',
    });
    expect(stats16.format).toBe('rgba16');
    expect(stats16.nonZeroPixels).toBe(1);
    expect(stats16.minLuma).toBe(0);
    expect(stats16.maxLuma).toBeCloseTo(1, 5);
    expect(stats16.meanLuma).toBeCloseTo(0.5, 5);
    expect(stats16.meanChannelSpread).toBe(0);
  });
});

describe('ClearRollTestBridge v3 takeover APIs', () => {
  beforeEach(() => {
    const win = {
      location: { search: '?testBridge=1' },
      addEventListener: vi.fn(),
    } as unknown as Record<string, unknown>;
    (globalThis as Record<string, unknown>).window = win;
    (globalThis as Record<string, unknown>).location = win.location;
    sessionStore.setState({
      selection: '/mock/a.tif',
      frames: [{ path: '/mock/a.tif', name: 'a.tif', size: 100, mtime_ms: 1 }],
      sidecar: newSidecar(),
      pair: null,
      clipboard: null,
    });
    libraryStore.setState({ catalog: emptyCatalog(), selection: [] });
    presetsStore.setState({ presets: [], ready: true, error: null });
  });

  it('exposes v3 state snapshot, presets list, border setter, and pages toggle', async () => {
    const bridge = await initTestBridge();
    expect(bridge).not.toBeNull();
    expect(bridge!.version).toBe(3);

    const state = bridge!.getState();
    expect(state.pair).toEqual({ active: false, left: null, right: null, complete: false });
    expect(state.presets.builtinCount).toBeGreaterThan(0);
    expect(state.clipboard.hasCopied).toBe(false);
    expect(state.border).toBe('');

    const presetList = bridge!.listPresets();
    expect(presetList.builtin.length).toBe(state.presets.builtinCount);
    expect(presetList.builtin[0]?.name).toBeTruthy();

    bridge!.setFrameBorder('black');
    expect(bridge!.getState().border).toBe('black');

    bridge!.copySettings();
    expect(bridge!.getState().clipboard.hasCopied).toBe(true);

    // WP-3E print-side dodge/burn is readable and drivable without the panel:
    // the snapshot carries the layer count and each layer's visibility and EV,
    // and the full sidecar carries the records a save would write.
    expect(state.dodgeBurn).toEqual({ count: 0, layers: [] });
    const layerId = bridge!.addDodgeBurnLayer('radial', { ev: 1.5, feather: 0.5 });
    expect(bridge!.getState().dodgeBurn.count).toBe(1);
    expect(bridge!.getState().dodgeBurn.layers[0]).toMatchObject({
      id: layerId, kind: 'radial', enabled: true, invert: false, ev: 1.5,
    });
    expect(bridge!.getFullSidecar().adjustments.dodgeBurn?.[0]?.ev).toBe(1.5);
    expect(bridge!.updateDodgeBurnLayer(layerId, { ev: -2, enabled: false })).toBe(true);
    expect(bridge!.getState().dodgeBurn.layers[0]).toMatchObject({ ev: -2, enabled: false });
    expect(bridge!.removeDodgeBurnLayer(layerId)).toBe(true);
    expect(bridge!.getState().dodgeBurn.count).toBe(0);
    // The last layer leaves no empty key behind for the save path.
    expect(bridge!.getFullSidecar().adjustments).not.toHaveProperty('dodgeBurn');

    const packs = await bridge!.getPacks();
    expect(Array.isArray(packs.packs)).toBe(true);

    const entries = bridge!.libraryGetEntries();
    expect(entries.total).toBe(0);

    await expect(bridge!.getAgentAccess()).rejects.toThrow(/desktop app/i);
  });
});
