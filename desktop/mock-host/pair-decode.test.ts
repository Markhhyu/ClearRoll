// The mock host's half-frame pair decode face (design §6.2/§6.3, §2.1-3, §7.1).
//
// A hole persists the sidecar schema, not the flat decode wire, so the mock translates
// it exactly like the host's `engine/host/decode_wire.cpp::pair_decode_wire()` and then
// validates it like a single frame. Two layers are pinned here:
//  - the translation itself (`pairDecodeWire`), including the `focalMm` → `focal_mm`
//    rename, the untouched pass-through of unknown sub-fields (they must reach the
//    validator and be refused there, never vanish) and a default hole adding no key;
//  - the end-to-end hole echo through `open_pair`/`update_pair`, which is the same
//    metadata a single frame reports for the same request.
//
// Note: the desktop's `decodeSidecar()` normalisation drops unknown or malformed sub-
// fields before a pair leaves the app, so the invalid-value refusals that a hand-written
// `.spektrapair` could still trigger are proven on the translation fed to the same
// validator; the one refusal a real sidecar can reach — the §2.3-1 mutual exclusion — is
// covered end-to-end below.
import { describe, expect, it } from 'vitest';
import { newHole, newPair, type HalfFramePair } from '../src/shared/pair';
import { MockHost, pairDecodeWire } from './core';

interface LensBlock {
  available: boolean;
  applied: boolean;
  selection: 'auto' | 'manual';
  requested?: { camera?: string; lens: string; focal_mm?: number; aperture?: number };
  distortion: boolean;
  tca: boolean;
  vignetting: boolean;
}

interface OpcodesBlock {
  requested: 'ignore' | 'apply';
  present: boolean;
  applied: boolean;
  lists: Record<string, number>;
  applied_ids: number[];
}

type Metadata = Record<string, unknown> & { lens_correction?: LensBlock; lens_opcodes?: OpcodesBlock };
type HoleInfo = { metadata: Metadata };
type PairResult = { session: string; pair_info: Record<'left' | 'right', HoleInfo> };
type OpenResult = { session: string; metadata: Metadata };

const call = async (host: MockHost, method: string, params: Record<string, unknown>) =>
  host.handle({ id: 1, method, params });

const ok = async <T>(host: MockHost, method: string, params: Record<string, unknown>): Promise<T> => {
  const reply = await call(host, method, params);
  expect(reply.header).toMatchObject({ ok: true });
  return reply.header.result as T;
};

const failure = async (host: MockHost, method: string, params: Record<string, unknown>) => {
  const reply = await call(host, method, params);
  expect(reply.header.ok).toBe(false);
  return reply.header.error as { code: string; message: string };
};

const LEFT = '/owned/pair-a.ARW';
const RIGHT = '/owned/pair-b.ARW';
const LEFT_DNG = '/owned/pair-a.dng';

/** A pair whose holes keep the persisted sidecar decode shape from `newHole()`. */
function pairWith(left = LEFT, right = RIGHT): HalfFramePair {
  const pair = newPair('/owned');
  pair.left = newHole(left);
  pair.right = newHole(right);
  return pair;
}

/** Patch one hole's persisted decode the way a sidecar would carry it. */
function withDecode(pair: HalfFramePair, side: 'left' | 'right', decode: Record<string, unknown>) {
  pair[side] = { ...pair[side]!, decode: { ...pair[side]!.decode, ...decode } as never };
  return pair;
}

const openPair = (host: MockHost, pair: HalfFramePair) =>
  ok<PairResult>(host, 'open_pair', { path: '/owned/roll.spektrapair', pair, params: {} });

describe('pair_decode_wire mirrors the host translation', () => {
  it('forwards the WP-3I keys under their wire names', () => {
    expect(pairDecodeWire({
      rawMode: 'headroom',
      lensCorrection: true,
      lensOpcodes: 'apply',
      colorCalibration: 'dng-dual',
      lensEffects: { distortion: false, tca: true },
      lensSelection: { camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G', focalMm: 50, aperture: 2.5 },
      cameraProfile: { source: 'file', path: 'C:/profiles/a7m4.dcp' },
      inputColorSpaceOverride: 'srgb',
    })).toEqual({
      raw_mode: 'headroom',
      lens_correction: true,
      lens_opcodes: 'apply',
      color_calibration: 'dng-dual',
      lens_effects: { distortion: false, tca: true },
      lens_selection: { camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G', focal_mm: 50, aperture: 2.5 },
      camera_profile: { source: 'file', path: 'C:/profiles/a7m4.dcp' },
      input_color_space_override: 'srgb',
    });
  });

  it('adds nothing for a hole that never opted in', () => {
    // `newHole()` persists the sidecar defaults: `lens_correction: false` is the only
    // decode key a default hole has ever sent.
    expect(pairDecodeWire(newHole(LEFT).decode as unknown as Record<string, unknown>))
      .toEqual({ lens_correction: false });
  });

  it('passes unknown sub-fields through so the validator can refuse them', () => {
    expect(pairDecodeWire({ lensSelection: { lens: 'L', serial: '1234' } }))
      .toEqual({ lens_selection: { lens: 'L', serial: '1234' } });
    expect(pairDecodeWire({ lensEffects: { sharpness: false } }))
      .toEqual({ lens_effects: { sharpness: false } });
    expect(pairDecodeWire({ cameraProfile: { source: 'embedded', serial: 'x' } }))
      .toEqual({ camera_profile: { source: 'embedded', serial: 'x' } });
  });

  it('only names a custom white balance, and ignores keys the schema does not forward', () => {
    expect(pairDecodeWire({ whiteBalance: 'Custom', temperature: 6200, tint: 4 }))
      .toEqual({ white_balance: { mode: 'custom', temperature_k: 6200, tint: 4 } });
    expect(pairDecodeWire({ whiteBalance: 'As Shot', futureDecodeKey: 'ignored' })).toEqual({});
  });
});

describe('a pair hole gets the same decode face as a single frame', () => {
  it('keeps the HEAD reply for a default hole', async () => {
    const host = new MockHost();
    const probe = await ok<OpenResult>(host, 'probe', { path: LEFT });
    const opened = await openPair(host, pairWith());
    const hole = opened.pair_info.left.metadata;
    // `profile` is the one block the host always reports (it answers "does this file carry
    // tables?"); the three opt-in blocks stay absent.
    for (const key of ['lens_correction', 'lens_opcodes', 'color_calibration']) expect(hole).not.toHaveProperty(key);
    expect(hole.profile).toMatchObject({ present: false, source: 'embedded',
      reason: 'this file is not a DNG; no embedded camera profile' });
    // Byte for byte, including key order: a default hole is HEAD's pair reply.
    expect(JSON.stringify(hole)).toBe(JSON.stringify(probe.metadata));
  });

  it('forwards the manual pick and renames focalMm to focal_mm', async () => {
    const host = new MockHost();
    const probe = await ok<OpenResult>(host, 'probe', { path: LEFT });
    const model = String(probe.metadata.model);
    const opened = await openPair(host, withDecode(pairWith(), 'left', {
      lensSelection: { camera: model, lens: 'Mock Lens 50mm f/1.8', focalMm: 85, aperture: 4 },
    }));
    const lens = opened.pair_info.left.metadata.lens_correction!;
    expect(lens).toMatchObject({ selection: 'manual', available: true, applied: false });
    // `focal_mm` (not `focalMm`) is the proof the rename ran: the validator only knows
    // the wire name.
    expect(lens.requested).toEqual({ camera: model, lens: 'Mock Lens 50mm f/1.8', focal_mm: 85, aperture: 4 });
    const single = await ok<OpenResult>(host, 'open', { path: LEFT, params: {}, decode: { lens_selection: {
      camera: model, lens: 'Mock Lens 50mm f/1.8', focal_mm: 85, aperture: 4,
    } } });
    expect(single.metadata.lens_correction).toEqual(lens);
  });

  it('forwards the correction switches and the opcode opt-in', async () => {
    const host = new MockHost();
    const opened = await openPair(host, withDecode(pairWith(LEFT_DNG, RIGHT), 'left', {
      lensCorrection: true,
      lensEffects: { tca: false },
    }));
    expect(opened.pair_info.left.metadata.lens_correction)
      .toMatchObject({ available: true, applied: true, distortion: true, tca: false, vignetting: true });
    // The right hole is untouched, so it keeps HEAD's shape.
    expect(opened.pair_info.right.metadata).not.toHaveProperty('lens_correction');

    const opcodes = await openPair(host, withDecode(pairWith(LEFT_DNG, RIGHT), 'left', { lensOpcodes: 'apply' }));
    expect(opcodes.pair_info.left.metadata.lens_opcodes)
      .toMatchObject({ requested: 'apply', present: true, applied: true, lists: { 1: 0, 2: 0, 3: 1 }, applied_ids: [3] });
  });

  it('forwards the camera profile and the dual-illuminant request', async () => {
    const host = new MockHost();
    const opened = await openPair(host, withDecode(pairWith(LEFT_DNG, RIGHT), 'left', {
      cameraProfile: { source: 'embedded' },
      colorCalibration: 'dng-dual',
    }));
    // A `.dng` hole carries a synthetic profile, so the embedded request applies.
    expect(opened.pair_info.left.metadata.profile).toMatchObject({
      requested: true, applied: true, source: 'embedded', present: true, name: 'Mock Standard',
    });
    expect(opened.pair_info.left.metadata.color_calibration).toMatchObject({
      requested: 'dng-dual', available: false, reason: 'the mock host has no dual-illuminant calibration',
    });
    // Same request on a single frame reports the identical blocks.
    const single = await ok<OpenResult>(host, 'open', { path: LEFT_DNG, params: {},
      decode: { camera_profile: { source: 'embedded' }, color_calibration: 'dng-dual' } });
    expect(single.metadata.profile).toEqual(opened.pair_info.left.metadata.profile);
    expect(single.metadata.color_calibration).toEqual(opened.pair_info.left.metadata.color_calibration);
    // A file profile is echoed with its path, and says the mock cannot read it.
    const file = await openPair(host, withDecode(pairWith(), 'left', {
      cameraProfile: { source: 'file', path: 'C:/profiles/a7m4.dcp' },
    }));
    expect(file.pair_info.left.metadata.profile).toMatchObject({
      source: 'file', present: false, path: 'C:/profiles/a7m4.dcp', reason: 'the mock host does not read profile files',
    });
  });

  it('re-echoes a hole after update_pair changes its decode', async () => {
    const host = new MockHost();
    const opened = await openPair(host, pairWith());
    expect(opened.pair_info.left.metadata).not.toHaveProperty('lens_correction');
    const updated = await ok<PairResult>(host, 'update_pair', { session: opened.session, params: {},
      pair: withDecode(pairWith(), 'left', { lensSelection: { lens: 'Mock Lens 50mm f/1.8' } }) });
    expect(updated.pair_info.left.metadata.lens_correction).toMatchObject({ selection: 'manual', available: true });
    // …and a re-render of the pair still works with a lens request on a hole.
    const view = await ok<PairResult>(host, 'render_view', { session: opened.session, tier: 'full', display: 'srgb', generation: 1 });
    expect(view.pair_info.left.metadata.lens_correction!.selection).toBe('manual');
  });
});

describe('a pair hole is refused exactly like a single frame', () => {
  it('refuses the lens profile and the embedded opcodes together (§2.3-1)', async () => {
    const error = await failure(new MockHost(), 'open_pair', { path: '/owned/roll.spektrapair',
      pair: withDecode(pairWith(), 'left', { lensCorrection: true, lensOpcodes: 'apply' }), params: {} });
    expect(error).toEqual({ code: 'bad_request', message:
      'decode.lens_correction and decode.lens_opcodes cannot both be enabled: '
      + 'the lens profile and the DNG opcodes would correct distortion and vignetting twice' });
  });

  it('refuses it on update_pair too', async () => {
    const host = new MockHost();
    const opened = await openPair(host, pairWith());
    const error = await failure(host, 'update_pair', { session: opened.session, params: {},
      pair: withDecode(pairWith(), 'right', { lensCorrection: true, lensOpcodes: 'apply' }) });
    expect(error.code).toBe('bad_request');
    expect(error.message).toMatch(/cannot both be enabled/);
  });

  it('refuses the malformed sub-fields a hand-written pair could still carry', async () => {
    // A pair this app writes has already been through `decodeSidecar()`, which drops
    // malformed sub-fields. The host reads the recipe as JSON, so the mock validates the
    // hole exactly as written — the refusals below are the host's own messages.
    for (const [camel, message] of [
      [{ lensSelection: { lens: 'L', serial: '1234' } }, 'decode.lens_selection.serial is not supported'],
      [{ lensSelection: { lens: '' } }, 'decode.lens_selection.lens must be a non-empty string'],
      [{ lensSelection: { lens: 'L', focalMm: 0 } }, 'decode.lens_selection.focal_mm must be a positive number'],
      [{ lensEffects: { sharpness: false } }, 'decode.lens_effects.sharpness is not supported'],
      [{ lensEffects: { tca: 'no' } }, 'decode.lens_effects.tca must be boolean'],
      [{ lensOpcodes: 'ons' }, 'decode.lens_opcodes must be ignore or apply'],
      [{ colorCalibration: 'dual' }, 'decode.color_calibration must be decoder or dng-dual'],
      [{ cameraProfile: { source: 'bogus' } }, 'decode.camera_profile.source must be embedded or file'],
      [{ cameraProfile: { source: 'embedded', serial: 'x' } }, 'decode.camera_profile.serial is not supported'],
    ] as const) {
      const pair = withDecode(pairWith(), 'left', camel);
      const error = await failure(new MockHost(), 'open_pair', { path: '/owned/roll.spektrapair', pair, params: {} });
      expect(error).toEqual({ code: 'bad_request', message });
    }
  });
});
