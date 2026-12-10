import { useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { Checkbox, NumberField, PillMenu, ScrubSlider, Section, ToggleRow, signed } from '../../../controls/controls';
import { isChinese, t, tz } from '../../../i18n';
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
  const lensReason = lens?.reason ? hostMessage(lens.reason) : tz('No matching lens profile is available for this photograph.', '此照片没有匹配的镜头配置文件。');
  const lensParts = lens ? [lens.distortion && tz('distortion', '畸变'), lens.tca && tz('colour fringing', '横向色差'), lens.vignetting && tz('vignetting', '暗角')].filter(Boolean).join(' · ') : '';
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
      help={tz(
        'Solve suggests a metering exposure (EV) and this paper’s neutral filter pack; the slider keeps your own exposure until you drag it.',
        '配光只给出测光 EV 建议与这张相纸的中性滤色片包；曝光滑块仍按你的设置，拖动后才改变。',
      )}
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
      {hole && focus && <PillMenu label={tz('Exposure scope', '曝光范围')} value={hole.exposureScope}
        options={[{ value: 'frame', label: tz('Frame', '这一格') }, { value: 'film', label: tz('+ Film', '+ 胶片') }]}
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
        reason={tz('Waiting for this photograph’s exposure reading.', '正在获取此照片的测光结果。')}
        snap={1 / 3}
        format={signed(1)}
        onChange={setCameraExposureTotal}
        testId="film-exposure"
      />
      {p.autoExposure && <div className="caption num" data-testid="automatic-exposure">
        {baseline === null ? tz('Metering…', '正在测光…') : tz(`Auto ${signed(2)(baseline)} EV · slider shows total`, `自动补偿 ${signed(2)(baseline)} EV · 滑条显示总曝光`)}
      </div>}
      <div className="row" data-testid="exposure-time">
        <span className="row-label">{tz('Shutter (s)', '快门（秒）')}</span>
        <NumberField
          value={p.exposureTimeS}
          decimals={3}
          disabled={!!state.pair}
          onCommit={(v) => setParams((q) => ({ ...q, exposureTimeS: Math.min(3600, Math.max(0, v)) }))}
        />
        <span className="caption">
          {p.exposureTimeS > 0
            ? tz('Simulates stock reciprocity failure (shadow loss & colour shift).', '模拟该片种的长曝光倒易律失效（暗部衰减与色偏）。')
            : tz('0 = unknown', '0 = 未知')}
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
        {tool === 'neutral' ? tz('Cancel neutral picker', '取消中性灰取样') : tz('Pick neutral white balance', '吸取中性灰白平衡')}
      </button>
      <ToggleRow label={t('cameraLensCorrection')} on={selectedDecode(state).lensCorrection} onChange={(v) => setDecode((d) => ({ ...d, lensCorrection: v }))} disabled={!lensReady} reason={!lensReady ? lensReason : undefined} testId="lens-correction" />
      <PillMenu
        label={tz('Camera SSF', '机身光谱校准')}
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
            label={tz('Input colour profile', '输入色彩配置')}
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
    case 'auto': return tz('Auto (ICC / format)', '自动（检测 ICC / 格式）');
    case 'srgb': return 'sRGB';
    case 'display-p3': return 'Display P3';
    case 'adobe-rgb': return 'Adobe RGB (1998)';
    case 'linear-prophoto': return tz('Linear ProPhoto RGB', '线性 ProPhoto RGB');
  }
}

function inputProfileSourceLabel(info: InputProfileInfo): string {
  const name = info.profile_name ? ` · ${info.profile_name}` : '';
  switch (info.source) {
    case 'embedded-icc': return tz(`Source: Embedded ICC${name}`, `来源：内嵌 ICC${name}`);
    case 'assumed-linear-prophoto': return tz('Source: Assumed Linear ProPhoto (untagged 16-bit/float)', '来源：假定线性 ProPhoto（无 ICC 16-bit/浮点）');
    case 'assumed-srgb': return tz('Source: Assumed sRGB (untagged 8-bit)', '来源：假定 sRGB（无 ICC 8-bit）');
    case 'user-override': return tz(`Source: Manual override${name}`, `来源：手动覆盖${name}`);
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
    reason = tz('This engine host cannot change white balance at decode (it has no `redecode`).', '此引擎进程不能在解码时更改白平衡（没有 `redecode`）。');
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
  const reason = unsupported ?? (s.noFilm ? tz('Scene placement is unavailable while film simulation is bypassed.', '不应用胶片模拟时不使用场景置位。') : s.params.digitalIntermediate && !s.params.scanFilm
    ? tz('Scene placement is unavailable in Digital Intermediate mode.', '数字中间片模式不使用场景置位。')
    : ready ? null : l.failure ?? tz('Waiting for the scene latitude measurement…', '正在等待场景宽容度测量…'));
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
      title={tz('Decode curve', '解码曲线')}
      help={tz(
        "A tone curve on the scene before the film, on the latitude plot's axis (stops about mid-grey).",
        '胶片之前的场景色调曲线，横轴与宽容度图一致（相对中灰的档位）。',
      )}
      onReset={() => set(DECODE_CURVE_IDENTITY)}
      resetHelp={tz('Back to the identity: the scene as decoded.', '恢复为恒等：解码后的场景原样。')}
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
      title={tz('Taking lens', '拍摄镜头')}
      help={tz('Judge lens blur on a full render or export.', '请在整幅渲染或导出时判断镜头模糊。')}
      onReset={() => set({ cameraFilter: '', lensBlurUm: 0, diffusionFilter: DIFFUSION_FILTER_DEFAULT, lensCharacter: LENS_CHARACTER_DEFAULT })}
      resetHelp={t('helpReset')}
    >
      <PillMenu
        label={tz('Camera filter', '镜头滤镜')}
        value={p.cameraFilter}
        options={CAMERA_FILTERS.map((v) => ({ value: v, label: cameraFilterLabel(v) }))}
        onChange={(v) => set({ cameraFilter: v })}
        display={cameraFilterLabel(p.cameraFilter)}
        testId="camera-filter"
      />
      <ToggleRow
        label={tz('Diffusion filter', '柔光镜')}
        on={p.diffusionFilter.active}
        onChange={(v) => set({ diffusionFilter: { ...p.diffusionFilter, active: v } })}
        testId="diffusion-active"
      />
      <PillMenu
        label={tz('Diffusion family', '柔光镜类型')}
        value={p.diffusionFilter.family}
        options={DIFFUSION_FILTER_FAMILIES.map((v) => ({ value: v, label: diffusionFilterLabel(v) }))}
        onChange={(v) => set({ diffusionFilter: { ...p.diffusionFilter, family: v } })}
        display={diffusionFilterLabel(p.diffusionFilter.family)}
        disabled={!p.diffusionFilter.active}
        reason={tz('Turn the diffusion filter on first.', '先打开柔光镜。')}
        testId="diffusion-family"
      />
      <ScrubSlider
        label={tz('Diffusion strength', '柔光强度')}
        value={p.diffusionFilter.strength}
        range={[0, 2]}
        snap={0.125}
        format={diffusionStrengthLabel}
        disabled={!p.diffusionFilter.active}
        reason={tz('Turn the diffusion filter on first.', '先打开柔光镜。')}
        onChange={(v) => set({ diffusionFilter: { ...p.diffusionFilter, strength: v } })}
        testId="diffusion-strength"
      />
      <p className="caption">{tz('Lens character', '镜头性格')}</p>
      <ToggleRow
        label={tz('Lens aberrations', '镜头像差')}
        on={p.lensCharacter.active}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, active: v } })}
        testId="lens-character-active"
      />
      <ScrubSlider
        label={tz('Field curvature', '场曲')}
        value={p.lensCharacter.fieldCurvatureUm}
        range={[...LENS_CURVATURE_RANGE] as [number, number]}
        snap={1}
        format={(v) => v.toFixed(0) + ' µm'}
        disabled={!p.lensCharacter.active}
        reason={tz('Turn the lens aberrations on first.', '先打开镜头像差。')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, fieldCurvatureUm: v } })}
        testId="lens-curvature"
      />
      <ScrubSlider
        label={tz('Astigmatism', '像散')}
        value={p.lensCharacter.astigmatismUm}
        range={[...LENS_ASTIGMATISM_RANGE] as [number, number]}
        zero={0}
        snap={1}
        format={(v) => v.toFixed(0) + ' µm'}
        disabled={!p.lensCharacter.active}
        reason={tz('Turn the lens aberrations on first.', '先打开镜头像差。')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, astigmatismUm: v } })}
        testId="lens-astigmatism"
      />
      <ScrubSlider
        label={tz('Coma', '彗差')}
        value={p.lensCharacter.comaUm}
        range={[...LENS_COMA_RANGE] as [number, number]}
        zero={0}
        snap={1}
        format={(v) => v.toFixed(0) + ' µm'}
        disabled={!p.lensCharacter.active}
        reason={tz('Turn the lens aberrations on first.', '先打开镜头像差。')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, comaUm: v } })}
        testId="lens-coma"
      />
      <ScrubSlider
        label={tz('Lateral CA · red', '横向色差 · 红')}
        value={p.lensCharacter.lateralCaR}
        range={[...LENS_CA_RANGE] as [number, number]}
        zero={0}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        disabled={!p.lensCharacter.active}
        reason={tz('Turn the lens aberrations on first.', '先打开镜头像差。')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, lateralCaR: v } })}
        testId="lens-ca-r"
      />
      <ScrubSlider
        label={tz('Lateral CA · blue', '横向色差 · 蓝')}
        value={p.lensCharacter.lateralCaB}
        range={[...LENS_CA_RANGE] as [number, number]}
        zero={0}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        disabled={!p.lensCharacter.active}
        reason={tz('Turn the lens aberrations on first.', '先打开镜头像差。')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, lateralCaB: v } })}
        testId="lens-ca-b"
      />
      <ScrubSlider
        label={tz('Longitudinal CA', '纵向色差')}
        value={p.lensCharacter.locaUm}
        range={[...LENS_LOCA_RANGE] as [number, number]}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' µm'}
        disabled={!p.lensCharacter.active}
        reason={tz('Turn the lens aberrations on first.', '先打开镜头像差。')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, locaUm: v } })}
        testId="lens-loca"
      />
      <PillMenu
        label={tz('LoCA soft side', '纵向色差柔化侧')}
        value={p.lensCharacter.locaSign}
        options={[
          { value: 'purple', label: locaSignLabel('purple') },
          { value: 'green', label: locaSignLabel('green') },
        ]}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, locaSign: v } })}
        display={locaSignLabel(p.lensCharacter.locaSign)}
        disabled={!p.lensCharacter.active}
        reason={tz('Turn the lens aberrations on first.', '先打开镜头像差。')}
        testId="lens-loca-sign"
      />
      <ScrubSlider
        label={tz('Spherical glow', '球面光晕')}
        value={p.lensCharacter.sphericalAmount}
        range={[...LENS_GLOW_RANGE] as [number, number]}
        snap={0.01}
        format={(v) => v.toFixed(2)}
        disabled={!p.lensCharacter.active}
        reason={tz('Turn the lens aberrations on first.', '先打开镜头像差。')}
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, sphericalAmount: v } })}
        testId="lens-glow"
      />
      <ScrubSlider
        label={tz('Lens diffraction', '镜头衍射')}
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
