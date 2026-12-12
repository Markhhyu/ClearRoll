// The mock host's WP-3I lens decode face (design §6.2/§6.3, §2.1-3, §7.1).
//
// Two things are being proven here:
//  1. `dev:mock` and the Playwright shim can exercise the panel's manual pick, the
//     three correction switches and the DNG opcode switch — the mock accepts the same
//     three decode keys the real host accepts and echoes the same metadata blocks.
//  2. A request that does not name them still gets the HEAD reply, byte for byte, so
//     the mock keeps standing in for a host that predates WP-3I.
import { describe, expect, it } from 'vitest';
import { MockHost } from './core';

const call = async (host: MockHost, method: string, params: Record<string, unknown>) =>
  host.handle({ id: 1, method, params });

const ok = async (host: MockHost, method: string, params: Record<string, unknown>) => {
  const reply = await call(host, method, params);
  expect(reply.header).toMatchObject({ ok: true });
  return reply.header.result as Record<string, unknown>;
};

const failure = async (host: MockHost, method: string, params: Record<string, unknown>) => {
  const reply = await call(host, method, params);
  expect(reply.header.ok).toBe(false);
  return reply.header.error as { code: string; message: string };
};

const RAW = '/owned/frame.ARW';
const DNG = '/owned/frame.dng';

type LensCorrection = {
  available: boolean; applied: boolean; profile: string; reason: string; distortion: boolean;
  tca: boolean; vignetting: boolean; scale: number; selection: 'auto' | 'manual';
  requested?: { camera?: string; lens: string; focal_mm?: number; aperture?: number };
};
type LensOpcodes = {
  requested: 'ignore' | 'apply'; present: boolean; applied: boolean;
  lists: { 1: number; 2: number; 3: number }; applied_ids: number[]; reason?: string;
};

const lensOf = (metadata: Record<string, unknown>) => metadata.lens_correction as LensCorrection;
const opcodesOf = (metadata: Record<string, unknown>) => metadata.lens_opcodes as LensOpcodes;

describe('the mock host keeps the default decode reply identical', () => {
  it('answers a decode that names no lens key exactly as `probe` does', async () => {
    const host = new MockHost();
    const probe = await ok(host, 'probe', { path: RAW });
    for (const decode of [undefined, { raw_mode: 'compatible16' }, { white_balance: { mode: 'as_shot' } }, { lens_correction: false }]) {
      const opened = await ok(host, 'open', { path: RAW, params: {}, ...(decode === undefined ? {} : { decode }) });
      expect(opened.metadata).not.toHaveProperty('lens_correction');
      expect(opened.metadata).not.toHaveProperty('lens_opcodes');
      expect(opened.metadata).not.toHaveProperty('color_calibration');
      // Byte for byte, including key order: the only block this mock has ever added to the
      // HEAD reply is `profile`, which the host has always answered at probe time.
      expect(JSON.stringify(opened.metadata)).toBe(JSON.stringify(probe.metadata));
    }
  });

  it('keeps every pre-WP-3I metadata field where it was', async () => {
    const metadata = (await ok(new MockHost(), 'probe', { path: RAW })).metadata as Record<string, unknown>;
    // Same keys, same order as before WP-3I, with `profile` inserted where the host puts it.
    expect(Object.keys(metadata)).toEqual(['as_shot', 'make', 'model', 'lens', 'iso', 'shutter_s',
      'aperture', 'focal_mm', 'profile', 'datetime_original', 'orientation']);
    expect(metadata).toMatchObject({ make: 'Mock', lens: '50mm f/1.8', iso: expect.any(Number), focal_mm: 50,
      orientation: 1 });
  });

  it('drops the lens blocks again when a re-decode goes back to the defaults', async () => {
    const host = new MockHost();
    const probe = await ok(host, 'probe', { path: RAW });
    const opened = await ok(host, 'open', { path: RAW, params: {} });
    const session = String(opened.session);
    const picked = await ok(host, 'redecode', { session, decode: { lens_selection: { lens: 'something else' } } });
    expect(lensOf(picked.metadata as Record<string, unknown>).available).toBe(false);
    const back = await ok(host, 'redecode', { session, decode: { white_balance: { mode: 'as_shot' } } });
    expect(JSON.stringify(back.metadata)).toBe(JSON.stringify(probe.metadata));
  });
});

describe('the mock host accepts the WP-3I lens decode keys', () => {
  it('echoes a manual pick the way the real host reports it', async () => {
    const host = new MockHost();
    const probe = await ok(host, 'probe', { path: RAW });
    const metadata = probe.metadata as Record<string, unknown>;
    const opened = await ok(host, 'open', { path: RAW, params: {}, decode: { lens_selection: {
      camera: String(metadata.model), lens: String(metadata.lens), focal_mm: 50, aperture: 2.5,
    } } });
    const lens = lensOf(opened.metadata as Record<string, unknown>);
    expect(lens).toMatchObject({ selection: 'manual', available: true, applied: false, distortion: true, tca: true, vignetting: true });
    expect(lens.requested).toEqual({ camera: String(metadata.model), lens: String(metadata.lens), focal_mm: 50, aperture: 2.5 });
    // Nothing is applied while the master switch is off, but the profile is known.
    expect(lens.profile).toBe('Mock Lens 50mm f/1.8');
  });

  it('matches the synthetic profile name too, and refuses a name it does not ship', async () => {
    const host = new MockHost();
    const byName = await ok(host, 'open', { path: RAW, params: {}, decode: { lens_selection: { lens: 'Mock Lens 50mm f/1.8' } } });
    expect(lensOf(byName.metadata as Record<string, unknown>).available).toBe(true);
    const unknown = await ok(host, 'open', { path: RAW, params: {}, decode: { lens_selection: { lens: 'FE 50mm f/2.5 G' } } });
    const lens = lensOf(unknown.metadata as Record<string, unknown>);
    expect(lens).toMatchObject({ available: false, applied: false, profile: '',
      reason: 'manually selected lens is not in the lens database' });
    const wrongCamera = await ok(host, 'open', { path: RAW, params: {}, decode: { lens_selection: { camera: 'ILCE-7M4', lens: '50mm f/1.8' } } });
    expect(lensOf(wrongCamera.metadata as Record<string, unknown>).reason)
      .toBe('manually selected camera is not in the lens database');
  });

  it('subtracts a switched-off correction and reports all-off as available but not applied', async () => {
    const host = new MockHost();
    const one = await ok(host, 'open', { path: RAW, params: {}, decode: { lens_correction: true, lens_effects: { tca: false } } });
    expect(lensOf(one.metadata as Record<string, unknown>))
      .toMatchObject({ available: true, applied: true, distortion: true, tca: false, vignetting: true });
    const none = await ok(host, 'open', { path: RAW, params: {}, decode: {
      lens_correction: true, lens_effects: { distortion: false, tca: false, vignetting: false },
    } });
    // §6.3-3: still available, nothing applied, not an error.
    expect(lensOf(none.metadata as Record<string, unknown>))
      .toMatchObject({ available: true, applied: false, distortion: false, tca: false, vignetting: false });
  });

  it('reports an embedded opcode list only for a DNG', async () => {
    const host = new MockHost();
    const dng = await ok(host, 'open', { path: DNG, params: {}, decode: { lens_opcodes: 'apply' } });
    expect(opcodesOf(dng.metadata as Record<string, unknown>)).toMatchObject({
      requested: 'apply', present: true, applied: true, lists: { 1: 0, 2: 0, 3: 1 }, applied_ids: [3],
    });
    const arw = await ok(host, 'open', { path: RAW, params: {}, decode: { lens_opcodes: 'apply' } });
    expect(opcodesOf(arw.metadata as Record<string, unknown>)).toMatchObject({
      requested: 'apply', present: false, applied: false, applied_ids: [],
      reason: 'this file is not a DNG; no embedded opcode lists',
    });
    const ignored = await ok(host, 'open', { path: DNG, params: {}, decode: { lens_opcodes: 'ignore' } });
    expect(opcodesOf(ignored.metadata as Record<string, unknown>))
      .toMatchObject({ requested: 'ignore', present: true, applied: false, applied_ids: [] });
  });
});

describe('the mock host echoes the profile and calibration requests', () => {
  // §4.2/§7.1: the host answers "does this file carry profile tables?" on every probe, so
  // `profile` is part of the default reply — that is what makes the `dev:mock` embedded
  // switch offerable at all.
  it('reports a synthetic embedded profile for a .dng', async () => {
    const profile = (await ok(new MockHost(), 'probe', { path: DNG })).metadata;
    // `present` + `source: 'embedded'` are exactly what the dev:mock embedded switch
    // checks before it offers itself (desktop/src/panels/rail/negative/CalibrationRows.tsx).
    expect((profile as Record<string, unknown>).profile).toMatchObject({
      requested: false, applied: false, source: 'embedded', present: true,
      name: 'Mock Standard', calibration_signature: 'com.mock',
      hue_sat_map: { hue: 90, sat: 30, val: 1, encoding: 'linear', interpolated: false },
      look_table: { hue: 32, sat: 16, val: 1, encoding: 'sRGB' },
      encoding_ignored_for_2_5d: false, ignored: [],
    });
  });

  it('applies the embedded profile once the decode asks for it', async () => {
    const opened = await ok(new MockHost(), 'open', { path: DNG, params: {},
      decode: { camera_profile: { source: 'embedded' } } });
    expect((opened.metadata as Record<string, unknown>).profile).toMatchObject({
      requested: true, applied: true, source: 'embedded', present: true, name: 'Mock Standard',
    });
  });

  it('says why a non-DNG file carries no embedded profile', async () => {
    const host = new MockHost();
    for (const path of [RAW, '/owned/frame.png']) {
      expect(((await ok(host, 'probe', { path })).metadata as { profile?: Record<string, unknown> }).profile)
        .toMatchObject({ requested: false, applied: false, source: 'embedded', present: false,
          reason: 'this file is not a DNG; no embedded camera profile' });
    }
    const asked = await ok(host, 'open', { path: RAW, params: {}, decode: { camera_profile: { source: 'embedded' } } });
    expect((asked.metadata as Record<string, unknown>).profile).toMatchObject({
      requested: true, applied: false, present: false,
      reason: 'this file is not a DNG; no embedded camera profile',
    });
  });

  it('reports a .dcp request it cannot read, and says why', async () => {
    const file = await ok(new MockHost(), 'open', { path: DNG, params: {},
      decode: { camera_profile: { source: 'file', path: 'C:/profiles/a7m4.dcp' } } });
    expect((file.metadata as Record<string, unknown>).profile).toMatchObject({
      requested: true, applied: false, source: 'file', path: 'C:/profiles/a7m4.dcp', present: false,
      reason: 'the mock host does not read profile files',
    });
  });

  it('reports a dual-illuminant request without inventing matrices', async () => {
    const host = new MockHost();
    const dng = await ok(host, 'open', { path: DNG, params: {}, decode: { color_calibration: 'dng-dual' } });
    expect((dng.metadata as Record<string, unknown>).color_calibration).toMatchObject({
      requested: 'dng-dual', available: false, illuminant1_k: 0, illuminant2_k: 0,
      reason: 'the mock host has no dual-illuminant calibration',
    });
    const arw = await ok(host, 'open', { path: RAW, params: {}, decode: { color_calibration: 'dng-dual' } });
    expect(((arw.metadata as Record<string, unknown>).color_calibration as { reason: string }).reason)
      .toBe('this file is not a DNG; no dual-illuminant calibration');
  });

  it('accepts an input colour-space override and validates it', async () => {
    const host = new MockHost();
    const opened = await ok(host, 'open', { path: '/owned/frame.png', params: {},
      decode: { input_color_space_override: 'srgb' } });
    expect(opened.metadata).not.toHaveProperty('lens_correction');
    const error = await failure(host, 'open', { path: '/owned/frame.png', params: {},
      decode: { input_color_space_override: 'p3' } });
    expect(error).toEqual({ code: 'bad_request',
      message: 'decode.input_color_space_override must be auto, srgb, display-p3, adobe-rgb, or linear-prophoto' });
  });
});

describe('the mock host refuses what the real host refuses', () => {
  it.each([
    [{ lens_effects: { sharpness: false } }, 'bad_request', 'decode.lens_effects.sharpness is not supported'],
    [{ lens_effects: { tca: 'no' } }, 'bad_request', 'decode.lens_effects.tca must be boolean'],
    [{ lens_effects: [] }, 'bad_request', 'lens_effects must be an object'],
    [{ lens_selection: 'FE 50mm f/2.5 G' }, 'bad_request', 'lens_selection must be an object'],
    [{ lens_selection: { camera: 'ILCE-7M4' } }, 'bad_request', 'decode.lens_selection.lens is required'],
    [{ lens_selection: { lens: '' } }, 'bad_request', 'decode.lens_selection.lens must be a non-empty string'],
    [{ lens_selection: { lens: 50 } }, 'bad_request', 'decode.lens_selection.lens must be a non-empty string'],
    [{ lens_selection: { lens: 'L', camera: 7 } }, 'bad_request', 'decode.lens_selection.camera must be a string'],
    [{ lens_selection: { lens: 'L', focal_mm: 0 } }, 'bad_request', 'decode.lens_selection.focal_mm must be a positive number'],
    [{ lens_selection: { lens: 'L', aperture: -2 } }, 'bad_request', 'decode.lens_selection.aperture must be a positive number'],
    [{ lens_selection: { lens: 'L', serial: '1234' } }, 'bad_request', 'decode.lens_selection.serial is not supported'],
    [{ lens_opcodes: 'ons' }, 'bad_request', 'decode.lens_opcodes must be ignore or apply'],
    [{ lens_opcodes: true }, 'bad_request', 'lens_opcodes must be a string'],
    [{ lens_correction: 'yes' }, 'bad_request', 'lens_correction must be boolean'],
    [{ lens_correction: true, lens_opcodes: 'apply' }, 'bad_request',
      'decode.lens_correction and decode.lens_opcodes cannot both be enabled: the lens profile and the DNG opcodes would correct distortion and vignetting twice'],
    [{ profile: { source: 'embedded' } }, 'unsupported', 'decode.profile is not supported'],
  ])('rejects %j', async (decode, code, message) => {
    const error = await failure(new MockHost(), 'open', { path: RAW, params: {}, decode });
    expect(error).toEqual({ code, message });
  });

  it('validates the lens keys on a re-decode and on an export too', async () => {
    const host = new MockHost();
    const opened = await ok(host, 'open', { path: RAW, params: {} });
    const session = String(opened.session);
    expect((await failure(host, 'redecode', { session, decode: { lens_opcodes: 'apply-all' } })).code).toBe('bad_request');
    expect((await failure(host, 'export_frame', { session, path: '/owned/out.tif', format: 'tiff16',
      decode: { lens_effects: { vignetting: 'off' } } })).message).toBe('decode.lens_effects.vignetting must be boolean');
  });

  it('keeps white balance at decode RAW-only, as before', async () => {
    const error = await failure(new MockHost(), 'open', { path: '/owned/frame.png', params: {},
      decode: { white_balance: { mode: 'as_shot' } } });
    expect(error).toEqual({ code: 'unsupported', message: 'white balance at decode needs a RAW file' });
  });
});
