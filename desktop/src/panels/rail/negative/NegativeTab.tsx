import { useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { Checkbox, NumberField, PillMenu, ScrubSlider, Section, ToggleRow, signed } from '../../../controls/controls';
import { isChinese, t } from '../../../i18n';
import { hostMessage } from '../../../i18n/hostMessages';
import {
  cameraParams,
  cameraExposureBaseline,
  cameraExposureTotal,
  setCameraMetering,
  setCameraExposureTotal,
  resetCameraExposure,
  pairFocus,
  shownDecode as selectedDecode,
  updatePair,
  canPickNeutral,
  currentPlacementWindow,
  hostRedecodes,
  placeScene,
  placementReady,
  resetScenePlacement,
  sessionStore,
  setDecode,
  setParams,
  startNeutralPick,
  useSession,
} from '../../../state/session';
import { RetouchSection } from '../../RetouchSection';
import {
  type AEMethod,
  CAMERA_FILTERS,
  cameraFilterLabel,
  LENS_BLUR_RANGE,
  CAMERA_SSF_PROFILES,
  cameraSsfProfileLabel,
  DIFFUSION_FILTER_FAMILIES,
  DIFFUSION_FILTER_DEFAULT,
  diffusionFilterLabel,
  LENS_CHARACTER_DEFAULT,
  LENS_CURVATURE_RANGE,
  LENS_ASTIGMATISM_RANGE,
  LENS_COMA_RANGE,
  LENS_CA_RANGE,
  LENS_LOCA_RANGE,
  LENS_GLOW_RANGE,
  locaSignLabel,
  DECODE_CURVE_IDENTITY,
  encodeSceneCurve,
  aeMethodOf,
} from '@shared/params';
import { type CurveChannel, CURVE_CHANNELS, curveTables } from '@shared/adjustments';
import {
  type AsShot,
  TEMPERATURE_RANGE,
  TINT_RANGE,
  WB_MODES,
  applyBoxes,
  boxesOf,
  isRawPath,
  modeOf,
  shownDecode,
  withPreset,
  withTemperature,
  withTint,
} from '@shared/whiteBalance';
import { CurveEditor } from '../../CurveEditor';
import { LatitudeSection } from '../../LatitudeSection';
import { unsupportedReason } from '../../gate';
import { type PlacementSide, placementMessage } from '@shared/latitude';
import { INPUT_COLOR_SPACE_OVERRIDES, type InputColorSpaceOverride, type InputProfileInfo } from '@shared/protocol';
import { CHANNEL_LABEL } from '../curveChannels';

export function NegativeTab() {
  return (
    <>
      <LatitudeSection />
      <CameraSection />
      <ScenePlacementSection />
      <DecodeCurveSection />
      <LensSection />
      <RetouchSection />
    </>
  );
}

function CameraSection() {
  const tool = useSession((s) => s.tool);
  const pickerReady = useSession(() => canPickNeutral());
  const slice = useSession(useShallow((s) => ({
    pair: s.pair,
    pairLayer: s.pairLayer,
    pairInfo: s.pairInfo,
    metadata: s.metadata,
    params: s.sidecar.params,
    decode: s.sidecar.decode,
    geometry: s.sidecar.geometry,
    noFilm: s.sidecar.noFilm,
    gate: s.gate,
    engineSession: s.engineSession,
    selection: s.selection,
    frameKind: s.frameKind,
    inputProfile: s.inputProfile,
    redecoding: s.redecoding,
    exposureReadings: s.exposureReadings,
    helloMethods: s.hello?.methods,
    batchExporting: s.batchExporting,
  })));
  const state = sessionStore.getState();
  const p = cameraParams(state), focus = pairFocus(state), hole = focus ? slice.pair?.[focus] : null;
  const ae = aeMethodOf(p);
  const baseline = cameraExposureBaseline(state), total = cameraExposureTotal(state);
  // Keep the track fixed while ordinary values move. Expand only for an
  // existing exposure outside the normal range; the baseline itself moves.
  const span = Math.max(hole ? 5 : 8, Math.ceil(Math.abs(total ?? 0)));
  const lens = (focus ? slice.pairInfo?.[focus]?.metadata : slice.metadata)?.lens_correction;
  const lensReady = lens?.available === true && !!slice.helloMethods?.includes(slice.pair ? 'update_pair' : 'redecode') && !slice.batchExporting;
  const lensReason = lens?.reason ? hostMessage(lens.reason) : t('negativeTab.noMatchingLensProfileIsAvailableFor');
  const lensParts = lens ? [lens.distortion && t('negativeTab.distortion'), lens.tca && t('negativeTab.colourFringing'), lens.vignetting && t('negativeTab.vignetting')].filter(Boolean).join(' · ') : '';
  const wb = useWhiteBalance();
  const options: { value: AEMethod; label: string; disabled?: boolean }[] = [
    { value: 'custom', label: t('meteringCustom'), disabled: baseline === null },
    { value: 'balanced', label: t('meteringBalanced') },
    { value: 'center', label: t('meteringCenter') },
    { value: 'protect_highlights', label: t('meteringProtectHighlights') },
    { value: 'protect_shadows', label: t('meteringProtectShadows') },
  ];
  if (ae === 'legacy') options.push({ value: 'legacy', label: t('meteringCenterWeightedLegacy') });
  const asShot = !p.autoExposure && p.exposureCompensationEV === 0 && p.exposureBaselineEV === 0;
  return (
    <Section
      id="camera"
      title={t('sectionCamera')}
      help={t('negativeTab.solveSuggestsAMeteringExposureEvAnd')}
      onReset={() => { resetCameraExposure(); setParams((q) => ({ ...q, cameraSsfProfile: 'off' })); }}
      resetHelp={t('helpResetFilmExposure')}
      menu={[
        { label: t('helpResetFilmExposure'), onSelect: resetCameraExposure },
        // The presets keep their English names, as on the Mac.
        ...WB_MODES.filter((m) => m !== 'Custom').map((m) => ({
          label: `${t('helpWhiteBalancePreset')}: ${m}`,
          checked: wb.mode === m,
          disabled: !!wb.reason,
          onSelect: () => setDecode((d) => withPreset(d, wb.asShot, m)),
        })),
      ]}
    >
      <PillMenu label={t('cameraMetering')} value={ae} options={options} fill onChange={setCameraMetering} testId="metering" />
      {hole && focus && <PillMenu label={t('negativeTab.exposureScope')} value={hole.exposureScope}
        options={[{ value: 'frame', label: t('leftRail.frame2') }, { value: 'film', label: t('leftRail.film') }]}
        onChange={(v) => updatePair((p) => ({ ...p, [focus]: { ...p[focus]!, exposureScope: v } }))} />}
      <ScrubSlider
        label={t('cameraFilmExposure')}
        sublabel={
          <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
            {t('cameraFilmExposureAsShot')}
            <Checkbox on={asShot} label={t('cameraFilmExposureAsShot')} onChange={resetCameraExposure} />
          </span>
        }
        value={total ?? p.exposureCompensationEV}
        range={[Math.max(-span, p.exposureCompensationEV - 64), Math.min(span, p.exposureCompensationEV + 64)]}
        disabled={total === null}
        reason={t('negativeTab.waitingForThisPhotographSExposureReading')}
        snap={1 / 3}
        format={signed(1)}
        onChange={setCameraExposureTotal}
        testId="film-exposure"
      />
      {p.autoExposure && <div className="caption num" data-testid="automatic-exposure">
        {baseline === null ? t('negativeTab.metering') : t('negativeTab.autoEvSliderShowsTotal', { value: signed(2)(baseline) })}
      </div>}
      <div className="row" data-testid="exposure-time">
        <span className="row-label">{t('negativeTab.shutterS')}</span>
        <NumberField
          value={p.exposureTimeS}
          decimals={3}
          disabled={!!state.pair}
          onCommit={(v) => setParams((q) => ({ ...q, exposureTimeS: Math.min(3600, Math.max(0, v)) }))}
        />
        <span className="caption">
          {p.exposureTimeS > 0
            ? t('negativeTab.simulatesStockReciprocityFailureShadowLossColour')
            : t('negativeTab.0Unknown')}
        </span>
      </div>
      <ScrubSlider
        label={t('cameraTemperature')}
        sublabel={<AsShotLine on={wb.boxes.temp} enabled={!!wb.asShot && !wb.reason} onChange={(v) => setDecode((d) => applyBoxes(d, wb.asShot, { temp: v }))} />}
        value={wb.shown.temperature}
        range={TEMPERATURE_RANGE}
        zero={wb.asShot?.temperature ?? 5500}
        snap={100}
        format={(v) => v.toFixed(0)}
        onChange={(v) => setDecode((d) => withTemperature(d, wb.asShot, v))}
        disabled={!!wb.reason}
        reason={wb.reason ?? undefined}
        gradient="linear-gradient(90deg,#005982,#8FA83C,#FFF100)"
        testId="wb-temperature"
      />
      <ScrubSlider
        label={t('cameraTint')}
        sublabel={<AsShotLine on={wb.boxes.tint} enabled={!!wb.asShot && !wb.reason} onChange={(v) => setDecode((d) => applyBoxes(d, wb.asShot, { tint: v }))} />}
        value={wb.shown.tint}
        range={TINT_RANGE}
        zero={wb.asShot?.tint ?? 0}
        snap={5}
        format={signed(1)}
        onChange={(v) => setDecode((d) => withTint(d, wb.asShot, v))}
        disabled={!!wb.reason}
        reason={wb.reason ?? undefined}
        gradient="linear-gradient(90deg,#00A93A,#8AA45E,#E4007F)"
        testId="wb-tint"
      />
      <button className="pill" disabled={!pickerReady} onClick={startNeutralPick} aria-pressed={tool === 'neutral'} data-testid="pick-neutral">
        {tool === 'neutral' ? t('negativeTab.cancelNeutralPicker') : t('negativeTab.pickNeutralWhiteBalance')}
      </button>
      <ToggleRow label={t('cameraLensCorrection')} on={selectedDecode(state).lensCorrection} onChange={(v) => setDecode((d) => ({ ...d, lensCorrection: v }))} disabled={!lensReady} reason={!lensReady ? lensReason : undefined} testId="lens-correction" />
      <PillMenu
        label={t('negativeTab.cameraSsf')}
        value={p.cameraSsfProfile}
        scrollable
        options={CAMERA_SSF_PROFILES.map((v) => ({ value: v, label: cameraSsfProfileLabel(v) }))}
        onChange={(v) => setParams((q) => ({ ...q, cameraSsfProfile: v }))}
        display={cameraSsfProfileLabel(p.cameraSsfProfile)}
        testId="camera-ssf-profile"
      />
      {!slice.pair && slice.frameKind && slice.frameKind !== 'raw' && (
        <>
          <PillMenu
            label={t('negativeTab.inputColourProfile')}
            value={(slice.decode.inputColorSpaceOverride ?? 'auto') as InputColorSpaceOverride}
            options={INPUT_COLOR_SPACE_OVERRIDES.map((v) => ({ value: v, label: inputColorSpaceOverrideLabel(v) }))}
            onChange={(v) => setDecode((d) => ({ ...d, inputColorSpaceOverride: v === 'auto' ? undefined : v }))}
            disabled={!slice.helloMethods?.includes('redecode') || slice.batchExporting || slice.frameKind === 'exr' || slice.frameKind === 'heic'}
            testId="input-color-space-override"
          />
          {slice.inputProfile && (
            <p className="caption" data-testid="input-profile-source">
              {inputProfileSourceLabel(slice.inputProfile)}
            </p>
          )}
        </>
      )}
      <p className="caption" data-testid="lens-profile">{lensReady ? `${lens?.profile ?? ''}${lensParts ? ` · ${lensParts}` : ''}` : lensReason}</p>
    </Section>
  );
}

function inputColorSpaceOverrideLabel(v: InputColorSpaceOverride): string {
  switch (v) {
    case 'auto': return t('negativeTab.autoIccFormat');
    case 'srgb': return 'sRGB';
    case 'display-p3': return 'Display P3';
    case 'adobe-rgb': return 'Adobe RGB (1998)';
    case 'linear-prophoto': return t('negativeTab.linearProphotoRgb');
  }
}

function inputProfileSourceLabel(info: InputProfileInfo): string {
  const name = info.profile_name ? ` · ${info.profile_name}` : '';
  switch (info.source) {
    case 'embedded-icc': return t('negativeTab.sourceEmbeddedIcc', { name });
    case 'assumed-linear-prophoto': return t('negativeTab.sourceAssumedLinearProphotoUntagged16Bit');
    case 'assumed-srgb': return t('negativeTab.sourceAssumedSrgbUntagged8Bit');
    case 'user-override': return t('negativeTab.sourceManualOverride', { name });
  }
}

function AsShotLine({ on, enabled, onChange }: { on: boolean; enabled: boolean; onChange: (v: boolean) => void }) {
  return (
    <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
      {t('cameraFilmExposureAsShot')}
      <Checkbox on={on} label={t('cameraFilmExposureAsShot')} disabled={!enabled} onChange={onChange} />
    </span>
  );
}

function useWhiteBalance() {
  const decode = useSession(selectedDecode);
  const shot = useSession((s) => { const side = pairFocus(s); return side ? s.pairInfo?.[side]?.metadata?.as_shot : s.metadata?.as_shot; });
  const selection = useSession((s) => s.selection);
  const kind = useSession((s) => { const side = pairFocus(s); return side ? s.pairInfo?.[side]?.kind : s.frameKind; });
  const methods = useSession((s) => s.hello?.methods);
  const asShot: AsShot | null = shot ? { temperature: shot.temperature_k, tint: shot.tint } : null;
  const isRaw = kind ? kind === 'raw' : !!selection && isRawPath(selection);
  let reason: string | null = null;
  if (selection && !isRaw) reason = t('reasonDecodeWBDisabled');
  else if (!hostRedecodes(methods))
    reason = t('negativeTab.thisEngineHostCannotChangeWhiteBalance');
  return { mode: modeOf(decode), shown: shownDecode(decode, asShot), boxes: boxesOf(decode, asShot), asShot, reason };
}

function ScenePlacementSection() {
  const s = useSession(useShallow((st) => ({
    params: st.sidecar.params,
    noFilm: st.sidecar.noFilm,
    latitude: st.latitude,
    gateSceneLatitude: st.gate.sceneLatitude,
    batchExporting: st.batchExporting,
    redecoding: st.redecoding,
    engineSession: st.engineSession,
    selection: st.selection,
  })));
  const sl = s.params.sceneLatitude, l = s.latitude;
  const unsupported = unsupportedReason('scene_latitude_mapping', s.gateSceneLatitude);
  const ready = placementReady();
  const reason = unsupported ?? (s.noFilm ? t('negativeTab.scenePlacementIsUnavailableWhileFilmSimulation') : s.params.digitalIntermediate && !s.params.scanFilm
    ? t('negativeTab.scenePlacementIsUnavailableInDigitalIntermediate')
    : ready ? null : l.failure ?? t('negativeTab.waitingForTheSceneLatitudeMeasurement'));
  const row = (side: PlacementSide) => {
    const window = currentPlacementWindow(side);
    const why = placementMessage(l.refusal ?? (window?.span === null ? window.below : null), side, l.reply, isChinese());
    return <div key={side}>
      <ScrubSlider label={side === 'highlight' ? t('placementHighlight') : t('placementShadow')}
        value={side === 'highlight' ? sl.highlightPullBack : sl.shadowPullBack} range={[0, 8]} snap={0.25}
        format={(v) => v.toFixed(2)} onChange={(v) => placeScene(side, v)} disabled={!ready}
        reason={reason ?? undefined} usable={window?.span ? [window.span] : []} testId={`placement-${side}`} />
      {why && <div className="caption" data-testid={`placement-${side}-reason`}>{why}</div>}
    </div>;
  };
  return (
    <Section id="scenePlacement" title={t('sectionScenePlacement')} unsupported={unsupported} onReset={resetScenePlacement} resetHelp={t('helpResetPlacement')} resetEnabled={s.gateSceneLatitude && (sl.active || sl.highlightPullBack > 0 || sl.shadowPullBack > 0)}>
      {reason && !unsupported && <p className="caption">{reason}</p>}
      {row('highlight')}{row('shadow')}
    </Section>
  );
}

function DecodeCurveSection() {
  const p = useSession((s) => s.sidecar.params);
  const [ch, setCh] = useState<CurveChannel>('rgb');
  const set = (curves: typeof DECODE_CURVE_IDENTITY) =>
    setParams((q) => ({ ...q, decodeCurve: curves, decodeCurveText: encodeSceneCurve(curveTables(curves, 33)) }));
  return (
    <Section
      id="decodecurve"
      title={t('negativeTab.decodeCurve')}
      help={t('negativeTab.aToneCurveOnTheSceneBefore')}
      onReset={() => set(DECODE_CURVE_IDENTITY)}
      resetHelp={t('negativeTab.backToTheIdentityTheSceneAs')}
    >
      <div className="row" style={{ gap: 4 }}>
        {CURVE_CHANNELS.map((c) => (
          <button
            key={c}
            className={'btn' + (c === ch ? ' primary' : '')}
            style={{ height: 18, padding: '0 8px', fontSize: 'var(--fs-small)' }}
            onClick={() => setCh(c)}
            data-testid={'decode-curve-' + c}
          >
            {CHANNEL_LABEL[c]()}
          </button>
        ))}
      </div>
      <CurveEditor
        channel={ch}
        value={p.decodeCurve[ch]}
        onChange={(c) => set({ ...p.decodeCurve, [ch]: c })}
        histogram={false}
      />
    </Section>
  );
}

function diffusionStrengthLabel(v: number): string {
  if (v <= 0) return '0';
  if (Math.abs(v - 0.125) < 1e-9) return '1/8';
  if (Math.abs(v - 0.25) < 1e-9) return '1/4';
  if (Math.abs(v - 0.5) < 1e-9) return '1/2';
  return v.toFixed(3).replace(/0+$/, '').replace(/\.$/, '');
}

function LensSection() {
  const p = useSession((s) => s.sidecar.params);
  const set = (patch: Partial<typeof p>) => setParams((q) => ({ ...q, ...patch }));
  return (
    <Section
      id="takingLens"
      title={t('negativeTab.takingLens')}
      help={t('negativeTab.judgeLensBlurOnAFullRender')}
      onReset={() => set({ cameraFilter: '', lensBlurUm: 0, diffusionFilter: DIFFUSION_FILTER_DEFAULT, lensCharacter: LENS_CHARACTER_DEFAULT })}
      resetHelp={t('helpReset')}
    >
      <PillMenu
        label={t('negativeTab.cameraFilter')}
        value={p.cameraFilter}
        options={CAMERA_FILTERS.map((v) => ({ value: v, label: cameraFilterLabel(v) }))}
        onChange={(v) => set({ cameraFilter: v })}
        display={cameraFilterLabel(p.cameraFilter)}
        testId="camera-filter"
      />
      <ToggleRow
        label={t('negativeTab.diffusionFilter')}
        on={p.diffusionFilter.active}
        onChange={(v) => set({ diffusionFilter: { ...p.diffusionFilter, active: v } })}
        testId="diffusion-active"
      />
      <PillMenu
        label={t('negativeTab.diffusionFamily')}
        value={p.diffusionFilter.family}
        options={DIFFUSION_FILTER_FAMILIES.map((v) => ({ value: v, label: diffusionFilterLabel(v) }))}
        onChange={(v) => set({ diffusionFilter: { ...p.diffusionFilter, family: v } })}
        display={diffusionFilterLabel(p.diffusionFilter.family)}
        disabled={!p.diffusionFilter.active}
        reason={t('negativeTab.turnTheDiffusionFilterOnFirst')}
        testId="diffusion-family"
      />
      <ScrubSlider
        label={t('negativeTab.diffusionStrength')}
        value={p.diffusionFilter.strength}
        range={[0, 2]}
        snap={0.125}
        format={diffusionStrengthLabel}
        disabled={!p.diffusionFilter.active}
        reason={t('negativeTab.turnTheDiffusionFilterOnFirst')}
        onChange={(v) => set({ diffusionFilter: { ...p.diffusionFilter, strength: v } })}
        testId="diffusion-strength"
      />
      <p className="caption">{t('negativeTab.lensCharacter')}</p>
      <ToggleRow
        label={t('negativeTab.lensAberrations')}
        on={p.lensCharacter.active}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, active: v } })}
        testId="lens-character-active"
      />
      <ScrubSlider
        label={t('negativeTab.fieldCurvature')}
        value={p.lensCharacter.fieldCurvatureUm}
        range={[...LENS_CURVATURE_RANGE] as [number, number]}
        snap={1}
        format={(v) => v.toFixed(0) + ' µm'}
        disabled={!p.lensCharacter.active}
        reason={t('negativeTab.turnTheLensAberrationsOnFirst')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, fieldCurvatureUm: v } })}
        testId="lens-curvature"
      />
      <ScrubSlider
        label={t('negativeTab.astigmatism')}
        value={p.lensCharacter.astigmatismUm}
        range={[...LENS_ASTIGMATISM_RANGE] as [number, number]}
        zero={0}
        snap={1}
        format={(v) => v.toFixed(0) + ' µm'}
        disabled={!p.lensCharacter.active}
        reason={t('negativeTab.turnTheLensAberrationsOnFirst')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, astigmatismUm: v } })}
        testId="lens-astigmatism"
      />
      <ScrubSlider
        label={t('negativeTab.coma')}
        value={p.lensCharacter.comaUm}
        range={[...LENS_COMA_RANGE] as [number, number]}
        zero={0}
        snap={1}
        format={(v) => v.toFixed(0) + ' µm'}
        disabled={!p.lensCharacter.active}
        reason={t('negativeTab.turnTheLensAberrationsOnFirst')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, comaUm: v } })}
        testId="lens-coma"
      />
      <ScrubSlider
        label={t('negativeTab.lateralCaRed')}
        value={p.lensCharacter.lateralCaR}
        range={[...LENS_CA_RANGE] as [number, number]}
        zero={0}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        disabled={!p.lensCharacter.active}
        reason={t('negativeTab.turnTheLensAberrationsOnFirst')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, lateralCaR: v } })}
        testId="lens-ca-r"
      />
      <ScrubSlider
        label={t('negativeTab.lateralCaBlue')}
        value={p.lensCharacter.lateralCaB}
        range={[...LENS_CA_RANGE] as [number, number]}
        zero={0}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        disabled={!p.lensCharacter.active}
        reason={t('negativeTab.turnTheLensAberrationsOnFirst')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, lateralCaB: v } })}
        testId="lens-ca-b"
      />
      <ScrubSlider
        label={t('negativeTab.longitudinalCa')}
        value={p.lensCharacter.locaUm}
        range={[...LENS_LOCA_RANGE] as [number, number]}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' µm'}
        disabled={!p.lensCharacter.active}
        reason={t('negativeTab.turnTheLensAberrationsOnFirst')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, locaUm: v } })}
        testId="lens-loca"
      />
      <PillMenu
        label={t('negativeTab.locaSoftSide')}
        value={p.lensCharacter.locaSign}
        options={[
          { value: 'purple', label: locaSignLabel('purple') },
          { value: 'green', label: locaSignLabel('green') },
        ]}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, locaSign: v } })}
        display={locaSignLabel(p.lensCharacter.locaSign)}
        disabled={!p.lensCharacter.active}
        reason={t('negativeTab.turnTheLensAberrationsOnFirst')}
        testId="lens-loca-sign"
      />
      <ScrubSlider
        label={t('negativeTab.sphericalGlow')}
        value={p.lensCharacter.sphericalAmount}
        range={[...LENS_GLOW_RANGE] as [number, number]}
        snap={0.01}
        format={(v) => v.toFixed(2)}
        disabled={!p.lensCharacter.active}
        reason={t('negativeTab.turnTheLensAberrationsOnFirst')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, sphericalAmount: v } })}
        testId="lens-glow"
      />
      <ScrubSlider
        label={t('negativeTab.lensDiffraction')}
        value={p.lensBlurUm}
        range={[...LENS_BLUR_RANGE] as [number, number]}
        snap={1}
        format={(v) => v.toFixed(0) + ' µm'}
        onChange={(v) => set({ lensBlurUm: v })}
        testId="lens-blur"
      />
    </Section>
  );
}
