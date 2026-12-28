// Translate known engine messages and pass through unfamiliar ones verbatim.

import english from '../../../assets/i18n/en.json';
import { isChinese, t, type StringKey } from './index';

const EXACT_KEYS = [
  'hostMessage.exact.cameraProfileWasNotMatchedUniquely',
  'hostMessage.exact.lensProfileWasNotMatchedUniquely',
  'hostMessage.exact.manuallySelectedCameraIsNotInTheLensDatabase',
  'hostMessage.exact.manuallySelectedLensIsNotInTheLensDatabase',
  'hostMessage.exact.cameraLensOrFocalLengthMetadataIs',
  'hostMessage.exact.imageIsTooSmallForLensCorrection',
  'hostMessage.exact.profileHasNoCalibrationAtThisFocal',
  'hostMessage.exact.lensDatabaseIsNotConfigured',
  'hostMessage.exact.bundledLensDatabaseCannotBeLoaded',
  'hostMessage.exact.cameraColourMatrixIsSingularTcaCorrection',
  'hostMessage.exact.lensCorrectionRequiresAThreeColourRaw',
  'hostMessage.exact.lensProfileReturnedAnInvalidAutomaticCrop',
  'hostMessage.exact.lensCorrectionAppliesToRawSourcesOnly',
  'hostMessage.exact.whiteBalanceAtDecodeAppliesToRaw',
  'hostMessage.exact.embeddedOnlyThumbnailsRequireARawFile',
  'hostMessage.exact.rawThumbnailNoUsableEmbeddedPreview',
  'hostMessage.exact.rawThumbnailDecodeFailed',
  'hostMessage.exact.rawCompatible16NoSupportedThreeChannelCamera',
  'hostMessage.exact.tiffTooLarge',
  'hostMessage.exact.heicInvalidFileSize',
  'hostMessage.exact.unsupportedHeicTransferFunctionHdrPqHlg',
  'hostMessage.exact.neutralPickingRequiresARawSource',
  'hostMessage.exact.operationCancelled',
  'hostMessage.exact.cancelledBeforeItStarted',
] as const satisfies readonly StringKey[];

// Map keys are host-provided strings, including arbitrary file names.
const EXACT = new Map<string, StringKey>(EXACT_KEYS.map((key) => [english[key], key]));

const PREFIX_KEYS = [
  'hostMessage.prefix.notFound',
  'hostMessage.prefix.unrecognisedFileType',
  'hostMessage.prefix.destinationExists',
  'hostMessage.prefix.cannotReadHalfFramePair',
  'hostMessage.prefix.theEngineDidNotStart',
  'hostMessage.prefix.lensCorrection',
] as const satisfies readonly StringKey[];

export function hostMessage(text: string): string {
  if (!isChinese()) return text;
  const exact = EXACT.get(text);
  if (exact !== undefined) return t(exact);
  for (const key of PREFIX_KEYS) {
    const prefix = english[key];
    if (text.startsWith(prefix)) return t(key) + hostMessage(text.slice(prefix.length));
  }
  return text;
}
