import { describe, expect, it } from 'vitest';
import type { FileMetadata } from '@shared/protocol';
import { DECODE_DEFAULT, type DecodeSettings } from '@shared/sidecar';
import {
  cameraProfileOf,
  cameraProfileStatus,
  colorCalibrationOf,
  dualIlluminantAvailable,
  dualIlluminantReason,
  embeddedProfileAvailable,
  embeddedProfileReason,
  profileFilePath,
  withCameraProfile,
  withColorCalibration,
  withEmbeddedProfile,
} from './calibration';

const decode = (patch: Partial<DecodeSettings> = {}): DecodeSettings => ({ ...DECODE_DEFAULT, ...patch });

const embeddedProfile = (present: boolean, applied = false, reason?: string): FileMetadata => ({
  profile: {
    requested: present, applied, source: 'embedded', present,
    encoding_ignored_for_2_5d: false, weight_g: 0.42, white_point_k: 6504, ignored: [],
    ...(reason ? { reason } : {}),
  },
});

describe('the dual-illuminant switch', () => {
  it('is the decoder until the sidecar asks for dng-dual, and back to nothing when switched off', () => {
    expect(colorCalibrationOf({})).toBe('decoder');
    const on = withColorCalibration(decode(), 'dng-dual');
    expect(on.colorCalibration).toBe('dng-dual');
    const off = withColorCalibration(on, 'decoder');
    expect('colorCalibration' in off).toBe(false);
    expect(off).toEqual(decode());
  });

  it('reports availability only for a file the host called interpolatable', () => {
    expect(dualIlluminantAvailable(null)).toBe(false);
    expect(dualIlluminantAvailable({ color_calibration: { requested: 'decoder', available: false,
      illuminant1_k: 0, illuminant2_k: 0, weight_g: 0, white_point: { temperature_k: 0, tint: 0 } } })).toBe(false);
    expect(dualIlluminantAvailable({ color_calibration: { requested: 'decoder', available: true,
      illuminant1_k: 2856, illuminant2_k: 6504, weight_g: 0.42, white_point: { temperature_k: 4980, tint: 3 } } })).toBe(true);
  });

  it('prefers the host reason and falls back to a keyed explanation', () => {
    const metadata: FileMetadata = { color_calibration: { requested: 'decoder', available: false,
      illuminant1_k: 0, illuminant2_k: 0, weight_g: 0, white_point: { temperature_k: 0, tint: 0 },
      reason: 'this file is not a DNG; no dual-illuminant calibration' } };
    // The two refusal reasons this contract knows are said in the interface language…
    expect(dualIlluminantReason(metadata)).toBe('This file has no second calibration illuminant to interpolate.');
    // …and anything else the host says passes through unchanged.
    expect(dualIlluminantReason({ color_calibration: { requested: 'decoder', available: false,
      illuminant1_k: 0, illuminant2_k: 0, weight_g: 0, white_point: { temperature_k: 0, tint: 0 },
      reason: 'DNG color calibration matrix is singular' } })).toBe('DNG color calibration matrix is singular');
    expect(dualIlluminantReason(null)).toContain('ColorMatrix');
  });
});

describe('the camera profile', () => {
  it('stores one of the two sources and clears without leaving a key', () => {
    const file = withCameraProfile(decode(), { source: 'file', path: '  C:/profiles/a7m4.dcp ' });
    expect(file.cameraProfile).toEqual({ source: 'file', path: 'C:/profiles/a7m4.dcp' });
    expect(profileFilePath(file)).toBe('C:/profiles/a7m4.dcp');
    const embedded = withCameraProfile(decode(), { source: 'embedded' });
    expect(cameraProfileOf(embedded)).toEqual({ source: 'embedded' });
    expect(profileFilePath(embedded)).toBeUndefined();
    for (const cleared of [
      withCameraProfile(file, null),
      withCameraProfile(file, { source: 'file', path: '   ' }),
      withEmbeddedProfile(embedded, false),
    ]) {
      expect('cameraProfile' in cleared).toBe(false);
      expect(cleared).toEqual(decode());
    }
    // One value: choosing the other source replaces it.
    expect(withEmbeddedProfile(file, true).cameraProfile).toEqual({ source: 'embedded' });
    expect(withCameraProfile(embedded, { source: 'file', path: 'C:/b.dcp' }).cameraProfile)
      .toEqual({ source: 'file', path: 'C:/b.dcp' });
  });

  it('only offers the embedded source when the file carries a profile of its own', () => {
    expect(embeddedProfileAvailable(null)).toBe(false);
    expect(embeddedProfileAvailable(embeddedProfile(true))).toBe(true);
    expect(embeddedProfileAvailable(embeddedProfile(false, false, 'this file is not a DNG; no embedded camera profile')))
      .toBe(false);
    expect(embeddedProfileReason(embeddedProfile(false, false, 'DNG has no profile tables')))
      .toBe('This DNG carries no camera profile tables.');
    expect(embeddedProfileReason(embeddedProfile(false, false, 'camera profile is not a TIFF')))
      .toBe('camera profile is not a TIFF');
    expect(embeddedProfileReason(null)).toContain('embedded');
  });

  it('distinguishes neutral tables from missing or unsupported ones', () => {
    const status = (reason: string) =>
      cameraProfileStatus(embeddedProfile(true, false, reason), { source: 'embedded' });
    expect(status('camera profile tables leave colors unchanged')).toBe('Profile leaves colors unchanged');
    expect(status('no hue/sat or look table')).toBe('No color tables in this profile');
    expect(status('camera profile table encoding is not supported')).toBe('Unsupported color table encoding');
  });

  it('describes what the host did with the chosen source', () => {
    expect(cameraProfileStatus(null, undefined)).toBe('');
    expect(cameraProfileStatus(null, { source: 'file', path: 'C:/a.dcp' })).toBe('');
    expect(cameraProfileStatus(embeddedProfile(true, true), { source: 'embedded' })).toBe('applied');
    expect(cameraProfileStatus(embeddedProfile(true, false, 'camera profile is not a TIFF'), { source: 'embedded' }))
      .toBe('camera profile is not a TIFF');
  });

  it('never mutates the settings it is given', () => {
    const original = decode({ colorCalibration: 'dng-dual', cameraProfile: { source: 'file', path: 'C:/a.dcp' } });
    const copy = structuredClone(original);
    withColorCalibration(original, 'decoder');
    withCameraProfile(original, { source: 'file', path: 'C:/b.dcp' });
    withEmbeddedProfile(original, true);
    expect(original).toEqual(copy);
  });
});
