// LensCorrectionRows.tsx — the WP-3I lens group of the camera section: the
// Lensfun master switch, the manual camera/lens pick (§6.2), the three
// per-correction switches (§6.3) and the DNG opcode switch (§2.1-3).
//
// Every rule here is the frozen design's, not a new one:
//  - a sub-switch is missing = on, so an untouched sidecar keeps HEAD's pixels;
//  - the sub-switches only subtract; the host still skips what the profile has
//    no calibration for;
//  - Lensfun correction and DNG opcodes are mutually exclusive (two geometric
//    corrections would stack), so opening one greys the other with the reason;
//  - one `setDecode()` per change, no touching the rest of the sidecar.

import { useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import type { FileMetadata } from '@shared/protocol';
import { LENS_EFFECT_KEYS } from '@shared/sidecar';
import { ToggleRow } from '../../../controls/controls';
import { t, type StringKey } from '../../../i18n';
import { hostMessage } from '../../../i18n/hostMessages';
import {
  cameraCandidates,
  effectiveLensEffects,
  lensCandidates,
  lensOpcodesOf,
  lensSelectionOf,
  noteRecentLensSelection,
  recentLensSelections,
  withLensEffect,
  withLensOpcodes,
  withLensSelection,
} from '../../../state/lens';
import { pairFocus, setDecode, shownDecode, useSession } from '../../../state/session';
import { LensPicker, type PickerRow } from './LensPicker';

const EFFECT_LABEL: Record<(typeof LENS_EFFECT_KEYS)[number], StringKey> = {
  distortion: 'negativeTab.lensDistortion',
  tca: 'negativeTab.lensChromaticAberration',
  vignetting: 'negativeTab.lensVignetting',
};

const CANDIDATE_SOURCE: Record<'exif' | 'profile' | 'recent', StringKey> = {
  exif: 'negativeTab.fromThisFile',
  profile: 'negativeTab.matchedProfile',
  recent: 'negativeTab.recentPick',
};

/** Detail line of a candidate row: which camera it belongs to and where the row came from. */
function rowDetail(camera: string | undefined, source: 'exif' | 'profile' | 'recent', extra: readonly string[] = []): string {
  return [camera, ...extra, t(CANDIDATE_SOURCE[source])].filter(Boolean).join(' · ');
}

export function LensCorrectionRows() {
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
  // A camera can be pinned before its lens; the lens field carries the pair, so hold the
  // camera locally until then instead of writing a selection without a lens.
  const [draftCamera, setDraftCamera] = useState<string | null>(null);

  const lens = slice.metadata?.lens_correction;
  const hostApplies = !!slice.helloMethods?.includes(slice.pair ? 'update_pair' : 'redecode') && !slice.batchExporting;
  const ready = lens?.available === true && hostApplies;
  const lensReason = lens?.reason ? hostMessage(lens.reason) : t('negativeTab.noMatchingLensProfileIsAvailableFor');
  const blocked = !hostApplies && !slice.batchExporting ? t('negativeTab.thisEngineHostCannotChangeLensCorrection') : undefined;
  const selection = lensSelectionOf(decode);
  const cameraValue = selection?.camera ?? draftCamera;
  const opcodes = lensOpcodesOf(decode);
  const opcodesOn = opcodes === 'apply';
  const effects = effectiveLensEffects(decode);
  const effectsBlock = !decode.lensCorrection ? t('negativeTab.turnLensCorrectionOnFirst') : blocked;
  const effectsDisabled = !!effectsBlock;

  const pickLens = (value: string) => {
    const next = { lens: value, ...(cameraValue ? { camera: cameraValue } : {}) };
    setDecode((d) => withLensSelection(d, next));
    noteRecentLensSelection(next);
    setDraftCamera(null);
  };
  const pickCamera = (value: string) => {
    setDraftCamera(value);
    if (selection) setDecode((d) => withLensSelection(d, { ...selection, camera: value }));
    if (selection) noteRecentLensSelection({ ...selection, camera: value });
  };
  const clearCamera = () => {
    setDraftCamera(null);
    if (selection) setDecode((d) => withLensSelection(d, { lens: selection.lens }));
  };
  const clearLens = () => {
    setDraftCamera(null);
    setDecode((d) => withLensSelection(d, null));
  };

  const history = recentLensSelections();
  const lensRows: PickerRow[] = lensCandidates(slice.metadata, history).map((c) => ({
    value: c.lens,
    label: c.lens,
    detail: rowDetail(c.camera, c.source, [
      ...(typeof c.focalMm === 'number' ? [`${Math.round(c.focalMm)} mm`] : []),
      ...(typeof c.aperture === 'number' ? [`f/${c.aperture}`] : []),
    ]),
    selected: selection?.lens === c.lens,
  }));
  const cameraRows: PickerRow[] = cameraCandidates(slice.metadata, history).map((c) => ({
    value: c.camera,
    label: c.camera,
    detail: rowDetail(undefined, c.source),
    selected: cameraValue === c.camera,
  }));

  const parts = lens
    ? [lens.distortion && t('negativeTab.distortion'), lens.tca && t('negativeTab.colourFringing'), lens.vignetting && t('negativeTab.vignetting')]
      .filter(Boolean).join(' · ')
    : '';
  // The host reports how it chose the profile (§7.1); before its first reply the
  // sidecar's own request is the only truth, so the marker shows up immediately.
  const manual = lens?.selection === 'manual' || (lens?.selection === undefined && !!selection);
  const markers = [manual ? t('negativeTab.manual') : '', opcodesOn ? t('negativeTab.embeddedOpcodes') : ''].filter(Boolean);
  const availableText = [lens?.profile ?? '', parts, ...markers].filter(Boolean).join(' · ');

  return (
    <>
      <ToggleRow
        label={t('cameraLensCorrection')}
        on={decode.lensCorrection}
        onChange={(v) => setDecode((d) => ({ ...d, lensCorrection: v }))}
        disabled={!decode.lensCorrection && (opcodesOn || !ready)}
        reason={opcodesOn ? t('negativeTab.lensCorrectionAndEmbeddedOpcodesCannotBeCombined') : (!ready ? lensReason : undefined)}
        testId="lens-correction"
      />
      {LENS_EFFECT_KEYS.map((key) => (
        <ToggleRow
          key={key}
          label={t(EFFECT_LABEL[key])}
          on={effects[key]}
          onChange={(v) => setDecode((d) => withLensEffect(d, key, v))}
          disabled={effectsDisabled}
          reason={effectsBlock}
          testId={`lens-effect-${key}`}
        />
      ))}
      <LensPicker
        label={t('negativeTab.manualCameraProfile')}
        testId="lens-manual-camera"
        rows={cameraRows}
        current={cameraValue ?? null}
        onPick={pickCamera}
        onClear={clearCamera}
        disabled={!hostApplies}
        reason={blocked}
      />
      <LensPicker
        label={t('negativeTab.manualLensProfile')}
        testId="lens-manual-profile"
        rows={lensRows}
        current={selection?.lens ?? null}
        onPick={pickLens}
        onClear={clearLens}
        disabled={!hostApplies}
        reason={blocked}
      />
      <ToggleRow
        label={t('negativeTab.embeddedLensOpcodes')}
        on={opcodesOn}
        onChange={(v) => setDecode((d) => withLensOpcodes(d, v ? 'apply' : 'ignore'))}
        disabled={!opcodesOn && (decode.lensCorrection || !hostApplies)}
        reason={decode.lensCorrection ? t('negativeTab.lensCorrectionAndEmbeddedOpcodesCannotBeCombined') : blocked}
        testId="lens-opcodes"
      />
      <p className="caption" data-testid="lens-profile">
        {ready ? availableText || lensReason : [lensReason, ...markers].filter(Boolean).join(' · ')}
      </p>
    </>
  );
}
