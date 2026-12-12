// CalibrationRows.tsx — the WP-3I colour-calibration group of the negative/camera
// section: the DNG dual-illuminant switch (§2.1-1) and the camera profile (§2.1-2).
//
// Both are decode-stage opt-ins: an absent sidecar key means HEAD, so the rows write one
// `setDecode()` edit and nothing else. The profile has two sources and one value: a `.dcp`
// file (choose/clear) or the DNG's own embedded profile (a switch). The embedded source is
// greyed with a reason whenever this file carries no profile of its own, and the
// dual-illuminant switch is greyed whenever the file cannot be interpolated — never
// silently ignored.

import { useShallow } from 'zustand/react/shallow';
import type { FileMetadata } from '@shared/protocol';
import { ToggleRow } from '../../../controls/controls';
import { t } from '../../../i18n';
import { baseName } from '../../../platform';
import {
  cameraProfileOf,
  cameraProfileStatus,
  chooseCameraProfile,
  clearCameraProfile,
  colorCalibrationOf,
  dualIlluminantAvailable,
  dualIlluminantReason,
  embeddedProfileAvailable,
  embeddedProfileReason,
  profileFilePath,
  withColorCalibration,
  withEmbeddedProfile,
} from '../../../state/calibration';
import { pairFocus, setDecode, shownDecode, useSession } from '../../../state/session';

export function CalibrationRows() {
  const decode = useSession(shownDecode);
  const slice = useSession(useShallow((s) => {
    const side = pairFocus(s);
    return {
      metadata: ((side ? s.pairInfo?.[side]?.metadata : s.metadata) ?? null) as FileMetadata | null,
      pair: s.pair,
      helloMethods: s.hello?.methods,
      batchExporting: s.batchExporting,
    };
  }));

  const hostApplies = !!slice.helloMethods?.includes(slice.pair ? 'update_pair' : 'redecode') && !slice.batchExporting;
  const dualOn = colorCalibrationOf(decode) === 'dng-dual';
  const available = dualIlluminantAvailable(slice.metadata);
  // Keep it switchable off even if the file later loses its second matrix.
  const dualDisabled = !hostApplies || (!dualOn && !available);
  const dualReason = !available ? dualIlluminantReason(slice.metadata) : undefined;

  const profile = cameraProfileOf(decode);
  const embeddedOn = profile?.source === 'embedded';
  const profilePath = profileFilePath(decode);
  const embedded = embeddedProfileAvailable(slice.metadata);
  const embeddedDisabled = !hostApplies || (!embeddedOn && !embedded);
  const status = cameraProfileStatus(slice.metadata, profile);
  // The row's caption answers "which tables are in play", then the host's verdict.
  const source = embeddedOn
    ? t('negativeTab.embeddedDngProfile')
    : profilePath ? baseName(profilePath) : t('negativeTab.noDcpProfileChosen');

  return (
    <>
      <ToggleRow
        label={t('negativeTab.dualIlluminantCalibration')}
        on={dualOn}
        onChange={(v) => setDecode((d) => withColorCalibration(d, v ? 'dng-dual' : 'decoder'))}
        disabled={dualDisabled}
        reason={dualDisabled ? dualReason : undefined}
        testId="color-calibration"
      />
      <div className="row" data-testid="camera-profile">
        <span className="row-label">{t('negativeTab.cameraProfileFile')}</span>
        <button
          className="pill"
          disabled={!hostApplies}
          onClick={() => void chooseCameraProfile()}
          data-testid="camera-profile-choose"
        >
          {t('negativeTab.chooseDcpProfile')}
        </button>
        {profile && (
          <button
            className="pill"
            disabled={!hostApplies}
            title={t('negativeTab.clearDcpProfile')}
            aria-label={t('negativeTab.clearDcpProfile')}
            onClick={clearCameraProfile}
            data-testid="camera-profile-clear"
          >
            ✕
          </button>
        )}
      </div>
      <ToggleRow
        label={t('negativeTab.embeddedDngProfile')}
        on={embeddedOn}
        onChange={(v) => setDecode((d) => withEmbeddedProfile(d, v))}
        disabled={embeddedDisabled}
        reason={embeddedDisabled ? embeddedProfileReason(slice.metadata) : undefined}
        testId="camera-profile-embedded"
      />
      <p className="caption" data-testid="camera-profile-path" title={profilePath ?? undefined}>
        {status ? `${source} · ${status}` : source}
      </p>
    </>
  );
}
