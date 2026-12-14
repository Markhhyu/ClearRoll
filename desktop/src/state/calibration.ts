// calibration.ts — WP-3I §2.1-1/2: the decode-stage colour calibration a photograph can
// opt into — a DNG's two illuminants and a camera profile that supplies the
// HueSatMap/LookTable following the colour matrix. Both are explicit sidecar fields (an
// absent key is HEAD), so a recipe that never touches them writes nothing and the host
// keeps its single-matrix decode.
//
// The profile has two sources (design §2.1-2): a `.dcp` on disk, chosen through the app's
// existing file dialog (`platform().pickFiles`, whose filter list carries an "All files"
// entry), or the DNG's own embedded profile. This module holds the choice and the host's
// verdict about it.

import type { FileMetadata } from '@shared/protocol';
import {
  cameraProfilePath,
  decodeCameraProfile,
  type CameraProfileSetting,
  type ColorCalibrationMode,
  type DecodeSettings,
} from '@shared/sidecar';
import { t } from '../i18n';
import type { StringKey } from '../i18n';
import { hostMessage } from '../i18n/hostMessages';
import { platform } from '../platform';
import { setDecode } from './session';

/**
 * The refusal reasons the host reports for the embedded source and the dual matrix
 * (design §4.9/§3.1), said in the interface language. Any other engine message passes
 * through `hostMessage` unchanged, like everywhere else.
 */
const EMBEDDED_REASON_KEYS: Record<string, StringKey> = {
  'this file is not a DNG; no embedded camera profile': 'negativeTab.thisFileIsNotADngNoEmbeddedProfile',
  'DNG has no profile tables': 'negativeTab.thisDngHasNoProfileTables',
};
const PROFILE_REASON_KEYS: Record<string, StringKey> = {
  'camera profile tables leave colors unchanged': 'negativeTab.cameraProfileNeutral',
  'no hue/sat or look table': 'negativeTab.cameraProfileNoTables',
  'camera profile table encoding is not supported': 'negativeTab.cameraProfileUnsupportedEncoding',
};
const DUAL_REASON_KEYS: Record<string, StringKey> = {
  'decode.color_calibration=dng-dual requires a DNG with two calibration illuminants':
    'negativeTab.dualNeedsTwoCalibrationIlluminants',
  'this file is not a DNG; no dual-illuminant calibration': 'negativeTab.dualNeedsTwoCalibrationIlluminants',
};

export function colorCalibrationOf(d: Pick<DecodeSettings, 'colorCalibration'>): ColorCalibrationMode {
  return d.colorCalibration === 'dng-dual' ? 'dng-dual' : 'decoder';
}

/** `decoder` is the default, so switching back deletes the key instead of writing it. */
export function withColorCalibration(d: DecodeSettings, mode: ColorCalibrationMode): DecodeSettings {
  const { colorCalibration: _cleared, ...rest } = d;
  return mode === 'dng-dual' ? { ...rest, colorCalibration: 'dng-dual' } : rest;
}

export function cameraProfileOf(d: Pick<DecodeSettings, 'cameraProfile'>): CameraProfileSetting | undefined {
  return decodeCameraProfile(d.cameraProfile);
}

/** `null` clears the profile, which writes no key. */
export function withCameraProfile(d: DecodeSettings, setting: CameraProfileSetting | null): DecodeSettings {
  const { cameraProfile: _cleared, ...rest } = d;
  const next = decodeCameraProfile(setting);
  return next ? { ...rest, cameraProfile: next } : rest;
}

/** The DNG's own profile on/off; turning it off clears the setting. */
export function withEmbeddedProfile(d: DecodeSettings, on: boolean): DecodeSettings {
  return withCameraProfile(d, on ? { source: 'embedded' } : null);
}

export function profileFilePath(d: Pick<DecodeSettings, 'cameraProfile'>): string | undefined {
  return cameraProfilePath(decodeCameraProfile(d.cameraProfile));
}

/** Whether this file carries a profile of its own (design §7.1 `metadata.profile`). */
export function embeddedProfileAvailable(metadata: FileMetadata | null | undefined): boolean {
  const profile = metadata?.profile;
  return profile?.present === true && profile.source === 'embedded';
}

/** The host's own reason when it gave one, else the generic explanation. */
export function embeddedProfileReason(metadata: FileMetadata | null | undefined): string {
  const reason = metadata?.profile?.reason;
  if (!reason) return t('negativeTab.thisFileHasNoEmbeddedProfile');
  const key = EMBEDDED_REASON_KEYS[reason];
  return key ? t(key) : hostMessage(reason);
}

/**
 * What the host did with the chosen profile, as the caption's suffix: `applied`, its own
 * failure reason, or nothing while the first decode with it is still on its way.
 */
export function cameraProfileStatus(
  metadata: FileMetadata | null | undefined,
  setting: CameraProfileSetting | undefined,
): string {
  if (!setting) return '';
  const profile = metadata?.profile;
  if (profile?.applied) return t('negativeTab.cameraProfileApplied');
  if (!profile?.reason) return '';
  const key = PROFILE_REASON_KEYS[profile.reason];
  return key ? t(key) : hostMessage(profile.reason);
}

/** Whether this file can be interpolated at all (design §3.1: two sets of matrices). */
export function dualIlluminantAvailable(metadata: FileMetadata | null | undefined): boolean {
  return metadata?.color_calibration?.available === true;
}

/** The host's own reason when it reported one, else the generic explanation. */
export function dualIlluminantReason(metadata: FileMetadata | null | undefined): string {
  const reason = metadata?.color_calibration?.reason;
  if (!reason) return t('negativeTab.thisFileHasNoDualIlluminantCalibration');
  const key = DUAL_REASON_KEYS[reason];
  return key ? t(key) : hostMessage(reason);
}

/** Pick a `.dcp` with the app's file dialog and store it on the photograph. */
export async function chooseCameraProfile(): Promise<void> {
  const [path] = await platform().pickFiles(t('negativeTab.chooseDcpProfile'), 'all');
  if (!path) return;
  setDecode((d) => withCameraProfile(d, { source: 'file', path }));
}

export function clearCameraProfile(): void {
  setDecode((d) => withCameraProfile(d, null));
}
