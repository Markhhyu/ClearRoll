import { describe, expect, it } from 'vitest';
import { DECODE_DEFAULT } from './sidecar';
import { applyBoxes, boxesOf, decodeWire, isRawPath, shownDecode, withPreset, withTemperature, withTint } from './whiteBalance';

const shot = { temperature: 4870, tint: 7.5 };

describe('the As Shot boxes (WhiteBalanceBoxes)', () => {
  it('read unticked and do nothing before a decode reported the camera pair', () => {
    expect(boxesOf(DECODE_DEFAULT, null)).toEqual({ temp: false, tint: false });
    expect(applyBoxes(DECODE_DEFAULT, null, { temp: false })).toBe(DECODE_DEFAULT);
  });
  it('As Shot reads both ticked and shows the camera pair', () => {
    expect(boxesOf(DECODE_DEFAULT, shot)).toEqual({ temp: true, tint: true });
    expect(shownDecode(DECODE_DEFAULT, shot)).toMatchObject({ temperature: 4870, tint: 7.5 });
  });
  it('dragging one axis is Custom; the other box stays ticked', () => {
    const d = withTemperature(DECODE_DEFAULT, shot, 6000);
    expect(d).toMatchObject({ whiteBalance: 'Custom', temperature: 6000, tint: 7.5 });
    expect(boxesOf(d, shot)).toEqual({ temp: false, tint: true });
  });
  it('a Custom value pinned to the camera reads ticked; ticking both is As Shot', () => {
    const d = withTint(withTemperature(DECODE_DEFAULT, shot, 6000), shot, 20);
    expect(boxesOf(d, shot)).toEqual({ temp: false, tint: false });
    const t = applyBoxes(d, shot, { temp: true });
    expect(t).toMatchObject({ whiteBalance: 'Custom', temperature: 4870, tint: 20 });
    expect(applyBoxes(t, shot, { tint: true }).whiteBalance).toBe('As Shot');
  });
  it('unticking leaves the value where it was, as Custom', () => {
    expect(applyBoxes(DECODE_DEFAULT, shot, { tint: false })).toMatchObject({ whiteBalance: 'Custom', temperature: 4870, tint: 7.5 });
  });
  it('a preset sets its own pair', () => {
    expect(withPreset(DECODE_DEFAULT, shot, 'Tungsten')).toMatchObject({ whiteBalance: 'Tungsten', temperature: 3200, tint: 0 });
    expect(withPreset({ ...DECODE_DEFAULT, whiteBalance: 'Shade', temperature: 7500 }, shot, 'As Shot')).toMatchObject({ temperature: 4870, tint: 7.5 });
  });
});

describe('the wire', () => {
  it('sends a requested Lensfun correction independently of white balance and keeps raster decode untouched', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, lensCorrection: true }, true)).toEqual({ white_balance: { mode: 'as_shot' }, lens_correction: true });
    expect(decodeWire({ ...DECODE_DEFAULT, lensCorrection: true }, false)).toBeNull();
  });
  it('As Shot is the camera mode; everything else is custom numbers', () => {
    expect(decodeWire(DECODE_DEFAULT, true)).toEqual({ white_balance: { mode: 'as_shot' } });
    expect(decodeWire({ ...DECODE_DEFAULT, whiteBalance: 'Daylight', temperature: 5500, tint: 0 }, true)).toEqual({
      white_balance: { mode: 'custom', temperature_k: 5500, tint: 0 },
    });
  });
  it('a raster carries no decode white balance (the host refuses it)', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, whiteBalance: 'Custom' }, false)).toBeNull();
    expect(isRawPath('/a/B.CR2')).toBe(true);
    expect(isRawPath('/a/b.tif')).toBe(false);
  });

  it('encodes explicit non-RAW inputColorSpaceOverride while keeping auto as null', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, inputColorSpaceOverride: 'auto' }, false)).toBeNull();
    expect(decodeWire({ ...DECODE_DEFAULT, inputColorSpaceOverride: 'srgb' }, false)).toEqual({
      input_color_space_override: 'srgb',
    });
    expect(decodeWire({ ...DECODE_DEFAULT, inputColorSpaceOverride: 'adobe-rgb' }, false)).toEqual({
      input_color_space_override: 'adobe-rgb',
    });
  });
});

// WP-3I §2.1: the lens group is opt-in, so the wire must not grow a key a sidecar
// never asked for — that is what keeps the default decode byte-identical to HEAD.
describe('the WP-3I lens group on the wire', () => {
  it('adds nothing for a sidecar that never opted in', () => {
    expect(decodeWire(DECODE_DEFAULT, true)).toEqual({ white_balance: { mode: 'as_shot' } });
    expect(decodeWire({ ...DECODE_DEFAULT, lensCorrection: true }, true))
      .toEqual({ white_balance: { mode: 'as_shot' }, lens_correction: true });
  });
  it('sends only the corrections that were switched off', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, lensCorrection: true, lensEffects: { tca: false } }, true))
      .toEqual({ white_balance: { mode: 'as_shot' }, lens_correction: true, lens_effects: { tca: false } });
    // The three defaults are not a request: they are what absence already means.
    expect(decodeWire({ ...DECODE_DEFAULT, lensCorrection: true, lensEffects: { distortion: true, tca: true, vignetting: true } }, true))
      .toEqual({ white_balance: { mode: 'as_shot' }, lens_correction: true });
    // Sub-switches only exist under `lens_correction` (§2.3-3), so nothing is sent alone.
    expect(decodeWire({ ...DECODE_DEFAULT, lensEffects: { tca: false } }, true))
      .toEqual({ white_balance: { mode: 'as_shot' } });
  });
  it('maps the manual pick to snake_case and sends it even while the master switch is off', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, lensSelection: { lens: 'FE 50mm f/2.5 G' } }, true)).toEqual({
      white_balance: { mode: 'as_shot' },
      lens_selection: { lens: 'FE 50mm f/2.5 G' },
    });
    expect(decodeWire({ ...DECODE_DEFAULT, lensSelection: {
      camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G', focalMm: 50, aperture: 2.5,
    } }, true)).toEqual({
      white_balance: { mode: 'as_shot' },
      lens_selection: { camera: 'ILCE-7M4', lens: 'FE 50mm f/2.5 G', focal_mm: 50, aperture: 2.5 },
    });
  });
  it('carries the DNG opcode opt-in and combines with the white balance', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, lensOpcodes: 'apply' }, true))
      .toEqual({ white_balance: { mode: 'as_shot' }, lens_opcodes: 'apply' });
    expect(decodeWire({ ...DECODE_DEFAULT, lensOpcodes: 'ignore' }, true))
      .toEqual({ white_balance: { mode: 'as_shot' } });
    expect(decodeWire({ ...DECODE_DEFAULT, whiteBalance: 'Custom', temperature: 5200, tint: 3, lensOpcodes: 'apply',
      lensSelection: { lens: 'L' } }, true)).toEqual({
      white_balance: { mode: 'custom', temperature_k: 5200, tint: 3 },
      lens_selection: { lens: 'L' },
      lens_opcodes: 'apply',
    });
  });
  it('leaves raster inputs on the input-profile path', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, lensOpcodes: 'apply', lensSelection: { lens: 'L' } }, false)).toBeNull();
  });

  // WP-3I §2.1-1/2: the dual-illuminant matrix and a `.dcp` profile are decode opt-ins.
  it('sends the dual-illuminant request only when it was chosen', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, colorCalibration: 'dng-dual' }, true))
      .toEqual({ white_balance: { mode: 'as_shot' }, color_calibration: 'dng-dual' });
    expect(decodeWire({ ...DECODE_DEFAULT, colorCalibration: 'decoder' }, true))
      .toEqual({ white_balance: { mode: 'as_shot' } });
    // The host refuses a dual matrix on a raster source, so it is a RAW/DNG request.
    expect(decodeWire({ ...DECODE_DEFAULT, colorCalibration: 'dng-dual' }, false)).toBeNull();
  });

  it('sends a .dcp profile path for RAW and raster inputs alike', () => {
    const file = { source: 'file' as const, path: '  C:/profiles/a7m4.dcp ' };
    expect(decodeWire({ ...DECODE_DEFAULT, cameraProfile: file }, true)).toEqual({
      white_balance: { mode: 'as_shot' },
      camera_profile: { source: 'file', path: 'C:/profiles/a7m4.dcp' },
    });
    // The host applies profile tables on the raster path too (§2.1-2), so the file is
    // sent there as well — and a raster keeps its input-profile override alongside it.
    expect(decodeWire({ ...DECODE_DEFAULT, cameraProfile: { source: 'file', path: 'C:/a.dcp' } }, false))
      .toEqual({ camera_profile: { source: 'file', path: 'C:/a.dcp' } });
    expect(decodeWire({ ...DECODE_DEFAULT, cameraProfile: { source: 'file', path: 'C:/a.dcp' },
      inputColorSpaceOverride: 'srgb' }, false))
      .toEqual({ input_color_space_override: 'srgb', camera_profile: { source: 'file', path: 'C:/a.dcp' } });
    expect(decodeWire({ ...DECODE_DEFAULT, cameraProfile: { source: 'file', path: '   ' } }, false)).toBeNull();
  });

  it('sends the DNG’s own profile as the host’s embedded object', () => {
    expect(decodeWire({ ...DECODE_DEFAULT, cameraProfile: { source: 'embedded' } }, true)).toEqual({
      white_balance: { mode: 'as_shot' },
      camera_profile: { source: 'embedded' },
    });
  });
});
