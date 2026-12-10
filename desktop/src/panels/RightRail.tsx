// RightRail.tsx — "Parameters" (`Panels/RightPanel.swift`):
//   Pre-Dev:  Latitude · Input / Camera · Film Format · Scene Placement
//   Post-Dev: White Balance · Exposure · Curve · Color Balance (Layer 2)

import { type ReactNode, useEffect, useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { Checkbox, NumberField, PillMenu, ScrubSlider, Section, SegmentedSwitch, ToggleRow, signed } from '../controls/controls';
import { HelpTip } from '../controls/HelpTip';
import { INSTANT_PAPER_GROUPS, instantFrameFamily, instantPaperStyle } from '@shared/instantFrame';
import { usePaperStyles } from '../state/borders';
import { isChinese, t, tz } from '../i18n';
import { hostMessage } from '../i18n/hostMessages';
import { commitAdjustments, editRadialMask, editBrushMask, cameraParams, cameraExposureBaseline, cameraExposureTotal, setCameraMetering, setCameraExposureTotal, resetCameraExposure, pairFocus, shownAdjustments, shownDecode as selectedDecode, updatePair, canPickNeutral, currentPlacementWindow, hostRedecodes, placeScene, placementReady, resetScenePlacement, sessionStore, setAdjustments, setDecode, setFrameBorder, setFilmFrame, setFilmSide, setPages, setParams, setSideLengthMM, startNeutralPick, zoomTo, useSession } from '../state/session';
import { settingsStore, useSettings } from '../state/settings';
import { InstantCaptionEditor } from './InstantCaptionEditor';
import { InstantPrintFit } from './InstantPrintFit';
import { PresetSection } from './PresetSection';
import { RetouchSection } from './RetouchSection';
import {
  type AEMethod,
  CONTRAST_MASK_DEFAULT,
  CONTRAST_MASK_SCALE,
  DEVELOPMENT_DEFAULT,
  supportsTriXD76,
  TRIX_D76_TIMES,
  DEVELOPMENT_PUSH_RANGE,
  DEVELOPMENT_TEMPERATURE_RANGE,
  EFFECTS_DEFAULT,
  EFFECT_RANGES,
  FILM_FRAMES,
  FILM_FRAME_CUSTOM,
  ILLUMINANTS,
  illuminantLabel,
  CAMERA_FILTERS,
  cameraFilterLabel,
  OVERSCAN_CARRIERS,
  carrierLabel,
  LENS_BLUR_RANGE,
  ENLARGER_BLUR_RANGE,
  ENLARGER_DICHROICS,
  enlargerDichroicsLabel,
  PAPER_SURFACES,
  paperSurfaceLabel,
  GLARE_MODELS,
  glareModelLabel,
  HALATION_BASE_MATERIALS,
  halationBaseMaterialLabel,
  PRINT_GRAIN_RANGE,
  ENLARGER_CALLIER_Q_RANGE,
  BW_SILVER_TONES,
  bwSilverToneLabel,
  CAMERA_SSF_PROFILES,
  cameraSsfProfileLabel,
  FUJI_FOURTH_LAYER_MODES,
  fujiFourthLayerLabel,
  GRAIN_MODELS,
  grainModelLabel,
  SCANNER_MODELS,
  SCANNER_AMOUNT_RANGE,
  type ScannerModel,
  scannerModelLabel,
  SCANNER_BLUR_RANGE,
  DENSITY_GAMMA_RANGE,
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
  SIDE_UNIT_DECIMALS,
  SIDE_UNIT_PER_MM,
  type SideUnit,
  aeMethodOf,
} from '@shared/params';
import { type ColorZone, type CurveChannel, CURVE_CHANNELS, curveTables, isNeutral } from '@shared/adjustments';
import {
  brushSliderToRadius,
  createLocalAdjustment,
  formatBrushRadius,
  LOCAL_GRADE_RANGE,
  parseBrushRadiusToSlider,
  radiusToBrushSlider,
  type LocalAdjustment,
  type LocalMaskKind,
} from '@shared/localAdjust';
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
import { CurveEditor } from './CurveEditor';
import { HueWheel } from './HueWheel';
import { unsupportedReason } from './gate';
import { type LatitudeReply, type PlacementSide, placementMessage } from '@shared/latitude';
import { edgeEffective, edgeFormat } from '@shared/filmEdge';

export function RightRail() {
  const tab = useSettings((s) => s.parametersTab);
  const edited = useSession((s) => shownAdjustments(s).enabled && !isNeutral(shownAdjustments(s)));
  return (
    <aside className="rail right" data-testid="right-rail">
      <div className="rail-header">
        {t('railParameters')}
        <HelpTip
          text={tz(
            'Pre-Dev adjusts exposure, white balance and lens feeding the film simulation.\nPost-Dev adjusts tone, colour, local masks and curves on the finished image.',
            '显影前：调整送入胶片模拟的曝光、白平衡与镜头。\n显影后：调整成片明暗、色彩、局部蒙版与曲线。',
          )}
        />
      </div>
      <SegmentedSwitch
        value={tab}
        onChange={(v) => settingsStore.getState().set('parametersTab', v)}
        options={[
          { value: 'preDev', label: t('tabPreDev') },
          { value: 'postDev', label: t('tabPostDev'), marked: edited, markHelp: tz('Output adjustments applied', '已应用成片调整') },
        ]}
      />
      <div className="hairline" />
      <div className="rail-scroll">
        {tab === 'preDev' ? (
          <>
            <LatitudeSection />
            <CameraSection />
            <FilmFormatSection />
            <DevelopmentSection />
            <LightingSection />
            <ImagingSection />
            <ScenePlacementSection />
            <DecodeCurveSection />
          </>
        ) : (
          <>
            <ExposureSection />
            <WhiteBalanceSection />
            <RetouchSection />
            <LocalAdjustmentsSection />
            <PresetSection id="right-presets" />
            <ScanSection />
            <CurveSection />
            <ColorBalanceSection />
            <ToneMaskSection />
          </>
        )}
      </div>
    </aside>
  );
}

// ------------------------------------------------------------------ Latitude

function LatitudeSection() {
  const noFilm = useSession((s) => s.sidecar.noFilm);
  const film = useSession((s) => s.sidecar.params.filmStock);
  const paper = useSession((s) => s.sidecar.params.printStock);
  const catalog = useSession((s) => s.catalog);
  const { reply, failure } = useSession((s) => s.latitude);
  const name = (id: string) => catalog.stock(id)?.name.replace(/^(Kodak|Fujifilm) (Professional )?/, '') ?? id;
  return (
    <Section id="latitude" title={t('sectionLatitude')} trailing={`${name(film)} · ${name(paper)}`} unsupported={noFilm ? tz('Film simulation is bypassed.', '当前不应用胶片模拟。') : failure}>
      <LatitudePlot reply={reply} />
      {reply?.suggested?.valid && (reply.suggested.highlight_pull_back > 0 || reply.suggested.shadow_pull_back > 0) && (
        <button
          className="btn latitude-suggest"
          data-testid="apply-suggested-placement"
          onClick={() => {
            if (reply.suggested.highlight_pull_back > 0) placeScene('highlight', reply.suggested.highlight_pull_back);
            if (reply.suggested.shadow_pull_back > 0) placeScene('shadow', reply.suggested.shadow_pull_back);
          }}
        >
          {tz('Apply suggested placement', '应用建议置位')}
          <span className="num"> (+{reply.suggested.highlight_pull_back.toFixed(1)} / +{reply.suggested.shadow_pull_back.toFixed(1)} EV)</span>
        </button>
      )}
    </Section>
  );
}

function LatitudePlot({ reply }: { reply: LatitudeReply | null }) {
  const W = 260;
  const H = 96;
  if (!reply) return <svg className="plot" viewBox={`0 0 ${W} ${H}`} height={H} data-testid="latitude-plot" />;
  const h = reply.scene.histogram;
  const placed = h.placed_fractions ?? h.fractions;
  const n = placed.length;
  const smooth = (series: number[], radius = 2) => series.map((_, i) => {
    let sum = 0;
    let count = 0;
    for (let j = Math.max(0, i - radius); j <= Math.min(n - 1, i + radius); j++) { sum += series[j] ?? 0; count++; }
    return sum / count;
  });
  const smoothPlaced = smooth(placed);
  const sortedPeak = [...smoothPlaced].sort((a, b) => a - b);
  const peak = Math.max(1e-9, sortedPeak[Math.floor(sortedPeak.length * 0.995)] ?? Math.max(...smoothPlaced));
  const x = (ev: number) => ((ev - h.lo_ev) / (h.hi_ev - h.lo_ev)) * W;
  const yOf = (v: number) => H - 12 - (Math.min(v, peak) / peak) * (H - 20);
  const lo = reply.medium.shadow_ev;
  const hi = reply.medium.highlight_ev;
  let below = 0;
  let above = 0;
  let total = 0;
  placed.forEach((v, i) => {
    const c = h.lo_ev + ((i + 0.5) * (h.hi_ev - h.lo_ev)) / n;
    total += v;
    if (c < lo) below += v;
    else if (c > hi) above += v;
  });
  const pct = (v: number) => ((v / (total || 1)) * 100).toFixed(1);
  // A smooth area for the placed distribution, plus a faint outline of the
  // measurement before scene placement when the two differ.
  const area = smoothPlaced.map((v, i) => {
    const cx = (i / Math.max(1, n - 1)) * W;
    return `${i === 0 ? 'M' : 'L'}${cx.toFixed(1)} ${yOf(v).toFixed(1)}`;
  }).join(' ') + ` L${W} ${H - 12} L0 ${H - 12} Z`;
  const outline = smooth(h.fractions).map((v, i) => {
    const cx = (i / Math.max(1, n - 1)) * W;
    return `${i === 0 ? 'M' : 'L'}${cx.toFixed(1)} ${yOf(v).toFixed(1)}`;
  }).join(' ');
  // Five EV ticks, kept on round values when the range allows it.
  const tickStep = Math.max(1, Math.pow(10, Math.floor(Math.log10(Math.max(1, (h.hi_ev - h.lo_ev) / 4)))));
  const ticks: number[] = [];
  for (let ev = Math.ceil(h.lo_ev / tickStep) * tickStep; ev <= h.hi_ev + 1e-9; ev += tickStep) ticks.push(Number(ev.toFixed(2)));
  const tickLabel = (ev: number) => (ev > 0 ? '+' : '') + ev.toFixed(0);
  return (
    <>
      <div className="latitude-plot-wrap">
        <svg className="plot" viewBox={`0 0 ${W} ${H}`} height={H} data-testid="latitude-plot">
          <defs>
            <linearGradient id="latitude-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--latitude-inside-edge)" stopOpacity="0.55" />
              <stop offset="100%" stopColor="var(--latitude-inside-edge)" stopOpacity="0.08" />
            </linearGradient>
          </defs>
          <rect x={x(lo)} y={0} width={Math.max(0, x(hi) - x(lo))} height={H - 12} fill="var(--latitude-inside)" fillOpacity="0.16" />
          <rect x={0} y={0} width={Math.max(0, x(lo))} height={H - 12} fill="var(--latitude-beyond)" fillOpacity="0.30" />
          <rect x={x(hi)} y={0} width={Math.max(0, W - x(hi))} height={H - 12} fill="var(--latitude-beyond)" fillOpacity="0.30" />
          <path d={area} fill="url(#latitude-fill)" />
          {placed !== h.fractions && <path d={outline} fill="none" stroke="var(--dim)" strokeOpacity="0.45" strokeWidth="1" strokeDasharray="2 2" />}
          {ticks.map((ev) => (
            <g key={ev}>
              <line x1={x(ev)} x2={x(ev)} y1={H - 12} y2={H - 8} stroke="var(--plot-grid)" />
              <text x={x(ev)} y={H - 1} textAnchor="middle" className="latitude-tick">{tickLabel(ev)}</text>
            </g>
          ))}
          <line x1={x(lo)} x2={x(lo)} y1={0} y2={H - 12} stroke="var(--latitude-inside-edge)" strokeWidth="1" strokeDasharray="3 2" />
          <line x1={x(hi)} x2={x(hi)} y1={0} y2={H - 12} stroke="var(--latitude-inside-edge)" strokeWidth="1" strokeDasharray="3 2" />
          <text x={Math.max(2, x(lo) - 4)} y={10} textAnchor="end" className="latitude-bound">{lo.toFixed(1)} EV</text>
          <text x={Math.min(W - 2, x(hi) + 4)} y={10} textAnchor="start" className="latitude-bound">+{hi.toFixed(1)} EV</text>
        </svg>
      </div>
      <div className="latitude-stats num">
        <span className="latitude-stat latitude-stat-value">{reply.medium.latitude_stops.toFixed(2)} {t('latitudeHeld')}</span>
        <span className="latitude-stat">{t('latitudeBelow')} {pct(below)} %</span>
        <span className="latitude-stat latitude-stat-in">{t('latitudeWithin')} {pct(total - below - above)} %</span>
        <span className="latitude-stat">{t('latitudeAbove')} {pct(above)} %</span>
      </div>
      <div className="caption latitude-color-note" data-testid="latitude-color-note">
        {tz('The bars are tonal latitude. Colour is narrower: about 4.2–4.4 stops, and below about −3.5 EV the film keeps no usable colour, so shadows recover as grey.',
            '上面的条是色调宽容度。色彩更窄：约 4.2–4.4 档；低于约 −3.5 EV 时负片已没有可用色彩，提亮后仍是灰的。')}
      </div>
    </>
  );
}

// -------------------------------------------------------------------- Camera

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
      <p className="caption" data-testid="lens-profile">{lensReady ? `${lens?.profile ?? ''}${lensParts ? ` · ${lensParts}` : ''}` : lensReason}</p>
    </Section>
  );
}

/** "As Shot ☐" — the second line under Temperature and Tint (`AsShotLine`). */
function AsShotLine({ on, enabled, onChange }: { on: boolean; enabled: boolean; onChange: (v: boolean) => void }) {
  return (
    <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
      {t('cameraFilmExposureAsShot')}
      <Checkbox on={on} label={t('cameraFilmExposureAsShot')} disabled={!enabled} onChange={onChange} />
    </span>
  );
}

/**
 * The decode white balance as the rows read it (`WhiteBalanceRows.swift`):
 * RAW only, and only on a host that can re-decode (R2's `redecode`).
 */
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

// --------------------------------------------------------------- Film Format

function FilmFormatSection() {
  const p = useSession((s) => s.sidecar.params);
  const gate = useSession((s) => s.gate);
  const noFilm = useSession((s) => s.sidecar.noFilm);
  const monochrome = useSession((s) => s.catalog.isMonochrome(s.sidecar.params.filmStock));
  // CineStill 800T: no layer to put back, and the engine reads its own tag whatever the switch says.
  const noLayer = useSession((s) => s.catalog.hasNoAntihalationLayer(s.sidecar.params.filmStock));
  const unit = useSettings((s) => s.sideUnit);
  const decouple = useSettings((s) => s.decoupleEffects);
  const cardVisible = useSettings((s) => s.instantCardVisible);
  const development = useSettings((s) => s.instantDevelopment);
  const gloss = useSettings((s) => s.instantGloss);
  const setting = useSettings((s) => s.instantPaper);
  const frameBorder = useSession((s) => s.sidecar.border);
  const paper = frameBorder ?? setting;
  const paperStyles = usePaperStyles((s) => s.styles);
  const developmentRun = useSettings((s) => s.instantDevelopmentRun);
  const instant = instantFrameFamily(p.filmStock);
  const isCustom = p.filmFrame === FILM_FRAME_CUSTOM.id;
  const heldFrame = edgeEffective(p.filmEdge, gate) ? edgeFormat(p.filmEdge.format) : undefined;
  const heldReason = heldFrame ? tz(
    `Set by Film Edge: ${heldFrame.label} (${heldFrame.long} × ${heldFrame.short} mm). Switch Film Edge off to choose a frame here.`,
    `由片边设定：${heldFrame.label}（${heldFrame.long} × ${heldFrame.short} mm）。关闭片边后可在此选择画幅。`,
  ) : undefined;
  const cardHeldReason = noFilm
    ? tz('Film simulation is bypassed.', '当前不应用胶片模拟。')
    : heldFrame ? tz('Film Edge replaces the card.', '片边模式会替代相纸卡片。') : undefined;
  const captionHeldReason = !cardVisible
    ? tz('Turn the print card on first.', '请先打开相纸卡片。')
    : cardHeldReason;
  const lengthDisabled = !!heldFrame || !isCustom;
  const e = p.effects;
  const setE = (patch: Partial<typeof e>) => setParams((q) => ({ ...q, effects: { ...q.effects, ...patch } }));
  const strength = (label: string, key: 'grain' | 'halation' | 'scatter' | 'couplers' | 'glare', enabled: boolean, sublabel?: ReactNode) => (
    <ScrubSlider label={label} sublabel={sublabel} value={e[key]} range={[...EFFECT_RANGES[key]] as [number, number]} zero={1} snap={0.25} format={(v) => v.toFixed(2)} disabled={!enabled} reason={t('reasonEffectOff')} onChange={(v) => setE({ [key]: v })} />
  );
  return (
    <Section
      id="filmFormat"
      title={t('filmFormat')}
      help={instant
        ? tz(
            'Shows the paper card around the picture while editing; the export switch decides whether the file carries it.',
            '编辑时在画面外显示相纸卡片；导出文件是否带卡由导出页开关决定。',
          )
        : undefined}
      onReset={() => {
        // The gate overrides the physical frame without replacing its saved
        // controls. An effects reset must leave that held choice intact too.
        if (!heldFrame) {
          setFilmFrame('135');
          setFilmSide('short');
        }
        setParams((q) => ({
          ...q,
          grainActive: true,
          halationActive: true,
          glareActive: true,
          glareModel: 'veiling_psf',
          halationBaseMaterial: 'auto',
          grainModel: 'physical_layers',
          fujiFourthLayer: 'auto',
          effects: EFFECTS_DEFAULT,
        }));
      }}
      resetHelp={t('helpResetFilmFormat')}
      menu={[
        { label: t('helpAllEffectsOn'), onSelect: () => setParams((q) => ({ ...q, grainActive: true, halationActive: true, glareActive: true })) },
        { label: t('helpAllEffectsOff'), onSelect: () => setParams((q) => ({ ...q, grainActive: false, halationActive: false, glareActive: false })) },
        { label: t('helpResetEffectStrengths'), onSelect: () => setParams((q) => ({ ...q, effects: EFFECTS_DEFAULT })) },
        { label: monochrome ? tz('Single-layer grain (black-and-white film)', '单层颗粒（黑白胶片）') : t('helpSubLayerGrain'),
          checked: monochrome || e.grainLayered, disabled: !p.grainActive || monochrome, onSelect: () => setE({ grainLayered: !e.grainLayered }) },
      ]}
    >
      <PillMenu
        label={t('filmFormatSize')}
        value={p.filmFrame}
        options={FILM_FRAMES.map((f) => ({ value: f.id, label: f.id, badge: f.isCine ? 'CINE' : undefined }))}
        onChange={(v) => setFilmFrame(v)}
        display={heldFrame?.label}
        disabled={!!heldFrame}
        reason={heldReason}
        testId="film-format-size"
      />
      <PillMenu
        label={t('filmFormatSide')}
        value={p.filmSide}
        options={[
          { value: 'short', label: t('filmFormatShort') },
          { value: 'long', label: t('filmFormatLong') },
        ]}
        onChange={(v) => setFilmSide(v)}
        disabled={!!heldFrame}
        reason={heldReason}
        testId="film-format-side"
      />
      <div className={'row' + (lengthDisabled ? ' disabled' : '')} title={heldReason ?? (isCustom ? undefined : t('reasonNonCustomSideLength'))}>
        <span className="row-label">{t('filmFormatSideLength')}</span>
        <NumberField
          value={p.sideLengthMM / SIDE_UNIT_PER_MM[unit]}
          decimals={SIDE_UNIT_DECIMALS[unit]}
          label={t('filmFormatSideLength')}
          onCommit={(v) => setSideLengthMM(v * SIDE_UNIT_PER_MM[unit])}
          disabled={lengthDisabled}
        />
        <PillMenu<SideUnit>
          value={unit}
          options={[
            { value: 'mm', label: 'mm' },
            { value: 'cm', label: 'cm' },
            { value: 'inch', label: 'inch' },
          ]}
          onChange={(v) => settingsStore.getState().set('sideUnit', v)}
          disabled={!!heldFrame}
          reason={heldReason}
          testId="film-format-unit"
        />
      </div>
      {instant && (
        <>
          <ToggleRow
            label={tz('Instant print card', '拍立得相纸卡片')}
            on={cardVisible}
            disabled={!!cardHeldReason}
            reason={cardHeldReason}
            onChange={(v) => settingsStore.getState().set('instantCardVisible', v)}
            testId="instant-card-toggle"
          />
          <InstantPrintFit compact />
          <InstantCaptionEditor compact disabled={!!captionHeldReason} reason={captionHeldReason} />
          <PillMenu
            label={tz('Paper border', '相纸边框')}
            value={paper}
            scrollable
            options={paperStyles.map((style) => ({
              value: style.id,
              label: tz(style.name.en, style.name.zh),
              group: tz(INSTANT_PAPER_GROUPS.find((g) => g.id === style.group)?.name.en ?? 'Classic',
                INSTANT_PAPER_GROUPS.find((g) => g.id === style.group)?.name.zh ?? '经典'),
            }))}
            onChange={(v) => { setFrameBorder(v); if (!instantPaperStyle(v).pack) settingsStore.getState().set('instantPaper', v); }}
            testId="instant-paper"
            disabled={!!cardHeldReason}
            reason={cardHeldReason}
          />
          <ScrubSlider
            label={tz('Development', '显影')}
            value={Math.round(development * 100)}
            range={[0, 100]}
            zero={100}
            snap={1}
            format={(v) => `${Math.round(v)}%`}
            onChange={(v) => settingsStore.getState().set('instantDevelopment', Math.max(0, Math.min(1, v / 100)))}
            testId="instant-development"
          />
          <button
            className="btn"
            data-testid="instant-develop-again"
            onClick={() => settingsStore.getState().set('instantDevelopmentRun', developmentRun + 1)}
          >
            {tz('Develop again', '重新显影')}
          </button>
          <ScrubSlider
            label={tz('Surface gloss', '表面光泽')}
            value={Math.round(gloss * 100)}
            range={[0, 100]}
            zero={35}
            snap={1}
            format={(v) => `${Math.round(v)}%`}
            onChange={(v) => settingsStore.getState().set('instantGloss', Math.max(0, Math.min(1, v / 100)))}
            testId="instant-gloss"
          />
        </>
      )}
      <ToggleRow label={t('filmGrain')} on={p.grainActive} onChange={(v) => setParams((q) => ({ ...q, grainActive: v }))} testId="grain-toggle" />
      <button className="btn" onClick={() => zoomTo(1)}>{tz('Inspect grain at 100%', '100% 查看颗粒')}</button>
      {decouple && strength(t('filmGrainStrength'), 'grain', p.grainActive)}
      {decouple && (
        <PillMenu
          label={tz('Grain model', '颗粒模型')}
          value={p.grainModel}
          options={GRAIN_MODELS.map((v) => ({ value: v, label: grainModelLabel(v) }))}
          onChange={(v) => setParams((q) => ({ ...q, grainModel: v }))}
          display={grainModelLabel(p.grainModel)}
          disabled={!p.grainActive}
          reason={t('reasonEffectOff')}
          testId="grain-model"
        />
      )}
      {decouple && !monochrome && (
        <PillMenu
          label={tz('Fuji 4th layer', '富士第四感色层')}
          value={p.fujiFourthLayer}
          options={FUJI_FOURTH_LAYER_MODES.map((v) => ({ value: v, label: fujiFourthLayerLabel(v) }))}
          onChange={(v) => setParams((q) => ({ ...q, fujiFourthLayer: v }))}
          display={fujiFourthLayerLabel(p.fujiFourthLayer)}
          testId="fuji-fourth-layer"
        />
      )}
      <ToggleRow label={t('filmHalation')} on={p.halationActive} onChange={(v) => setParams((q) => ({ ...q, halationActive: v }))} />
      {noLayer ? (
        <ToggleRow label={t('filmAntihalationLayer')} on={false} disabled reason={t('reasonNoAntihalationLayer')} onChange={() => {}} testId="antihalation-toggle" />
      ) : (
        <ToggleRow label={t('filmAntihalationLayer')} on={!e.antihalationRemoved} disabled={!p.halationActive} reason={t('reasonEffectOff')} onChange={(v) => setE({ antihalationRemoved: !v })} testId="antihalation-toggle" />
      )}
      {/* 1.3.4: offered on a film with no anti-halation layer only (the one film whose halo the
          engine draws from it), in both layouts, under the layer it belongs to. */}
      {noLayer && (
        <ScrubSlider label={t('filmHighlightHeadroom')} value={e.highlightHeadroom} range={[...EFFECT_RANGES.highlightHeadroom] as [number, number]} zero={4} snap={0.5} format={(v) => v.toFixed(1)} disabled={!p.halationActive} reason={t('reasonEffectOff')} onChange={(v) => setE({ highlightHeadroom: v })} testId="headroom-slider" />
      )}
      {decouple && (
        <>
          {strength(t('filmHalationStrength'), 'halation', p.halationActive)}
          {strength(t('filmScatterStrength'), 'scatter', p.halationActive)}
          <PillMenu
            label={tz('Base material', '片基材质')}
            value={p.halationBaseMaterial}
            options={HALATION_BASE_MATERIALS.map((v) => ({ value: v, label: halationBaseMaterialLabel(v) }))}
            onChange={(v) => setParams((q) => ({ ...q, halationBaseMaterial: v }))}
            display={halationBaseMaterialLabel(p.halationBaseMaterial)}
            disabled={!p.halationActive}
            reason={t('reasonEffectOff')}
            testId="halation-base-material"
          />
          <ScrubSlider label={t('filmHighlightBoost')} value={e.highlightBoost} range={[0, 8]} snap={0.5} format={(v) => v.toFixed(1)} disabled={!p.halationActive} onChange={(v) => setE({ highlightBoost: v })} />
          <ToggleRow label={t('filmCouplers')} on={e.couplersActive} onChange={(v) => setE({ couplersActive: v })} />
          {strength(t('filmCouplersStrength'), 'couplers', e.couplersActive,
            e.couplers > 1.4
              ? tz('The slider stops at 1.5; the engine accepts up to 1.7, where the monotone guard may trim the applied amount.',
                  '滑块止于 1.5；引擎接受至 1.7，越接近上限越可能被单调守卫压缩实际耦合量。')
              : undefined)}
        </>
      )}
      <ToggleRow label={t('filmGlare')} on={p.glareActive} disabled={!p.printEffects} reason={t('reasonPrintEffectsOff')} onChange={(v) => setParams((q) => ({ ...q, glareActive: v }))} />
      {decouple && (
        <>
          {strength(t('filmGlareStrength'), 'glare', p.glareActive && p.printEffects)}
          <PillMenu
            label={tz('Glare model', '眩光光学模型')}
            value={p.glareModel}
            options={GLARE_MODELS.map((v) => ({ value: v, label: glareModelLabel(v) }))}
            onChange={(v) => setParams((q) => ({ ...q, glareModel: v }))}
            display={glareModelLabel(p.glareModel)}
            disabled={!p.glareActive || !p.printEffects}
            reason={t('reasonPrintEffectsOff')}
            testId="glare-model"
          />
        </>
      )}
    </Section>
  );
}

// -------------------------------------------------------------- Development

/** P1-7: push/pull and developer temperature, for film already exposed and
 *  developed. The engine folds temperature into an equivalent push, so this is
 *  one continuous control with a separate temperature trim. */
function DevelopmentSection() {
  const p = useSession((s) => s.sidecar.params);
  const d = p.development;
  const gate = useSession((s) => s.gate);
  const eligible = supportsTriXD76(p, gate);
  const minutes = d.trixD76Minutes ?? 0;
  const measured = eligible && minutes !== 0;
  const setD = (patch: Partial<typeof d>) => setParams((q) => ({ ...q, development: { ...q.development, ...patch } }));
  return (
    <Section
      id="development"
      title={tz('Development', '显影')}
      onReset={() => setD(DEVELOPMENT_DEFAULT)}
      resetHelp={tz('Restore the stock development settings.', '恢复片种默认显影设置。')}
    >
      {eligible && (
        <PillMenu
          label={tz('D-76 · 35 mm, large tank', 'D-76 · 35 mm 大罐')}
          value={minutes}
          options={TRIX_D76_TIMES.map((minutes) => ({
            value: minutes,
            label: minutes === 0 ? tz('Stock profile', '原片种曲线')
              : tz(`${minutes} min · 20 °C`, `${minutes} 分钟 · 20 °C`),
          }))}
          onChange={(trixD76Minutes) => setD({ trixD76Minutes })}
          testId="trix-d76-minutes"
        />
      )}
      <ToggleRow
        disabled={measured}
        reason={tz('D-76 uses the selected time at 20 °C, with agitation every minute.', 'D-76 按所选时间、20 °C、每分钟搅动显影。')}
        label={tz('Push / pull', '推拉显影')}
        on={d.active && !measured}
        onChange={(v) => setD({ active: v })}
        testId="development-toggle"
      />
      <ScrubSlider
        label={tz('Push stops', '推拉档位')}
        value={d.pushStops}
        range={[...DEVELOPMENT_PUSH_RANGE] as [number, number]}
        zero={0}
        snap={1 / 3}
        format={(v) => (v > 0 ? '+' : '') + v.toFixed(2)}
        disabled={!d.active || measured}
        reason={measured ? tz('The measured D-76 process uses a fixed temperature and time.', '原厂 D-76 曲线使用指定温度与时间。')
          : tz('Enable push/pull first.', '请先启用推拉显影。')}
        onChange={(v) => setD({ pushStops: v })}
        testId="development-push"
      />
      <ScrubSlider
        label={tz('Developer temperature', '显影温度')}
        value={d.temperatureC}
        range={[...DEVELOPMENT_TEMPERATURE_RANGE] as [number, number]}
        zero={20}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' °C'}
        disabled={!d.active || measured}
        reason={measured ? tz('The measured D-76 process uses a fixed temperature and time.', '原厂 D-76 曲线使用指定温度与时间。')
          : tz('Enable push/pull first.', '请先启用推拉显影。')}
        onChange={(v) => setD({ temperatureC: v })}
        testId="development-temperature"
      />
      <ScrubSlider
        label={tz('Grain seed', '颗粒种子')}
        sublabel={tz('0 = a new grain per render', '0 = 每次渲染新颗粒')}
        value={p.filmSeed}
        range={[0, 9999]}
        snap={1}
        format={(v) => (v < 1 ? tz('New', '新') : String(Math.round(v)))}
        onChange={(v) => setParams((q) => ({ ...q, filmSeed: Math.round(v) }))}
        testId="grain-seed"
      />
    </Section>
  );
}

// ---------------------------------------------------------------- Lighting

/** P1-8: the lights the print is read and viewed under. Both default to the
 *  print stock's own viewing illuminant, which is the pre-P1-8 colour path. */
function LightingSection() {
  const p = useSession((s) => s.sidecar.params);
  const set = (patch: Partial<typeof p>) => setParams((q) => ({ ...q, ...patch }));
  const stockDefault = tz('Stock default', '片基默认');
  const sameAsScan = tz('Same as scan', '同扫描光源');
  const scanOptions = ILLUMINANTS.map((v) => ({ value: v, label: v === '' ? stockDefault : illuminantLabel(v) }));
  const viewOptions = [
    { value: '', label: sameAsScan },
    ...ILLUMINANTS.filter((v) => v !== '').map((v) => ({ value: v, label: illuminantLabel(v) })),
  ];
  return (
    <Section
      id="lighting"
      title={tz('Lighting', '光源')}
      onReset={() => set({ scanIlluminant: '', viewingIlluminant: '' })}
      resetHelp={tz('Back to the print stock\'s own light.', '恢复为相纸默认光源。')}
    >
      <PillMenu
        label={tz('Scan light', '扫描光源')}
        value={p.scanIlluminant}
        options={scanOptions}
        onChange={(v) => set({ scanIlluminant: v })}
        display={p.scanIlluminant === '' ? stockDefault : illuminantLabel(p.scanIlluminant)}
        testId="scan-illuminant"
      />
      <PillMenu
        label={tz('View light', '观看光源')}
        value={p.viewingIlluminant}
        options={viewOptions}
        onChange={(v) => set({ viewingIlluminant: v })}
        display={p.viewingIlluminant === '' ? sameAsScan : illuminantLabel(p.viewingIlluminant)}
        testId="viewing-illuminant"
      />
    </Section>
  );
}

// ------------------------------------------------------------ Imaging detail

/** Commercial diffusion-filter stops: 1/8, 1/4, 1/2, 1 and 2 (the wire is 0..2). */
function diffusionStrengthLabel(v: number): string {
  if (v <= 0) return '0';
  if (Math.abs(v - 0.125) < 1e-9) return '1/8';
  if (Math.abs(v - 0.25) < 1e-9) return '1/4';
  if (Math.abs(v - 0.5) < 1e-9) return '1/2';
  return v.toFixed(3).replace(/0+$/, '').replace(/\.$/, '');
}

/** P2-03: the physical detail the stock profiles already imply. The engine has
 *  always had these fields, but no panel reached them, so a dull or soft frame
 *  could not be traced to the film, the taking lens or the scanner. */
function ImagingSection() {
  const p = useSession((s) => s.sidecar.params);
  const catalog = useSession((s) => s.catalog);
  const monochrome = catalog.isMonochrome(p.filmStock);
  const monochromePaper = catalog.isMonochrome(p.printStock);
  // The carrier only decides how the border is drawn around an overscanned frame, so
  // with the film edge off it is inert (a 640px render is byte-identical for none and
  // open). Disable it rather than offer a control that does nothing.
  const carrierLive = useSession((s) => edgeEffective(s.sidecar.params.filmEdge, s.gate));
  const set = (patch: Partial<typeof p>) => setParams((q) => ({ ...q, ...patch }));
  const reset = () => set({
    cameraFilter: '', lensBlurUm: 0, densityCurveGamma: 1,
    diffusionFilter: DIFFUSION_FILTER_DEFAULT,
    lensCharacter: LENS_CHARACTER_DEFAULT,
    scannerWhiteCorrection: false, scannerBlackCorrection: false, scannerLensBlur: 0,
    enlargerLensBlur: 0, enlargerDichroics: 'custom',
    paperSurface: 'off', printGrainAmount: 0, enlargerCallierQ: 1.0, bwSilverTone: 'neutral',
    overscanCarrier: 'none',
  });
  return (
    <Section
      id="imaging"
      title={tz('Imaging path', '成像链细节')}
      help={tz(
        'Previews skip both lens blurs; judge them on a full render or an export.',
        '预览会跳过两处镜头模糊，请在整幅渲染或导出时判断。',
      )}
      onReset={reset}
      resetHelp={tz('Reset the taking lens, the density curve and the scanner.', '重置镜头、密度曲线与扫描设置。')}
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
        onChange={(v) => set({ lensCharacter: { ...p.lensCharacter, lateralCaB: v } })}
        testId="lens-ca-b"
      />
      <ScrubSlider
        label={tz('Longitudinal CA', '纵向色差')}
        value={p.lensCharacter.locaUm}
        range={[...LENS_LOCA_RANGE] as [number, number]}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' µm'}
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
      <ScrubSlider
        label={tz('Density curve gamma', '密度曲线伽马')}
        value={p.densityCurveGamma}
        range={[...DENSITY_GAMMA_RANGE] as [number, number]}
        zero={1}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ densityCurveGamma: v })}
        testId="density-gamma"
      />
      <ToggleRow label={tz('Black point correction', '黑点校正')} on={p.scannerBlackCorrection} onChange={(v) => set({ scannerBlackCorrection: v })} testId="scanner-black" />
      <ToggleRow label={tz('White point correction', '白点校正')} on={p.scannerWhiteCorrection} onChange={(v) => set({ scannerWhiteCorrection: v })} testId="scanner-white" />
      <ScrubSlider
        label={tz('Scanner blur', '扫描镜头模糊')}
        value={p.scannerLensBlur}
        range={[...SCANNER_BLUR_RANGE] as [number, number]}
        snap={0.5}
        format={(v) => v.toFixed(1) + ' µm'}
        onChange={(v) => set({ scannerLensBlur: v })}
        testId="scanner-blur"
      />
      <ScrubSlider
        label={tz('Enlarger blur', '放大机镜头模糊')}
        value={p.enlargerLensBlur}
        range={[...ENLARGER_BLUR_RANGE] as [number, number]}
        snap={0.1}
        format={(v) => v.toFixed(1) + ' px'}
        onChange={(v) => set({ enlargerLensBlur: v })}
        testId="enlarger-blur"
      />
      <PillMenu
        label={tz('Dichroic head', '分色滤光片')}
        value={p.enlargerDichroics}
        options={ENLARGER_DICHROICS.map((v) => ({ value: v, label: enlargerDichroicsLabel(v) }))}
        onChange={(v) => set({ enlargerDichroics: v })}
        display={enlargerDichroicsLabel(p.enlargerDichroics)}
        testId="enlarger-dichroics"
      />
      <PillMenu
        label={tz('Paper surface', '相纸表面光学')}
        value={p.paperSurface}
        options={PAPER_SURFACES.map((v) => ({ value: v, label: paperSurfaceLabel(v) }))}
        onChange={(v) => set({ paperSurface: v })}
        display={paperSurfaceLabel(p.paperSurface)}
        disabled={!p.printEffects || p.scanFilm || p.digitalIntermediate}
        reason={tz('Available for optical paper prints only.', '仅在实体相纸印放模式下可用。')}
        testId="paper-surface"
      />
      <ScrubSlider
        label={tz('Print paper grain', '相纸 / 2383 微颗粒')}
        value={p.printGrainAmount}
        range={[...PRINT_GRAIN_RANGE] as [number, number]}
        zero={0}
        snap={0.1}
        format={(v) => v.toFixed(1)}
        onChange={(v) => set({ printGrainAmount: v })}
        disabled={!p.printEffects || p.scanFilm || p.digitalIntermediate}
        reason={tz('Available for optical print & 2383 print stock.', '仅在相纸或 2383 印片模式下可用。')}
        testId="print-grain-amount"
      />
      <ScrubSlider
        label={tz('Callier Q (condenser)', '聚光 Callier Q 因子')}
        value={p.enlargerCallierQ}
        range={[...ENLARGER_CALLIER_Q_RANGE] as [number, number]}
        zero={1}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ enlargerCallierQ: v })}
        disabled={p.scanFilm || p.digitalIntermediate || !monochrome}
        reason={tz('Available for optical B&W darkroom prints.', '仅在黑白实体暗房印放模式下可用。')}
        testId="enlarger-callier-q"
      />
      <PillMenu
        label={tz('B&W silver tone', '黑白银盐吸收影调')}
        value={p.bwSilverTone}
        options={BW_SILVER_TONES.map((v) => ({ value: v, label: bwSilverToneLabel(v) }))}
        onChange={(v) => set({ bwSilverTone: v })}
        display={bwSilverToneLabel(p.bwSilverTone)}
        disabled={p.scanFilm || p.digitalIntermediate || !monochromePaper}
        reason={tz('Available on B&W silver paper.', '仅在使用黑白银盐相纸时可用。')}
        testId="bw-silver-tone"
      />
      <PillMenu
        label={tz('Film carrier', '片夹')}
        value={p.overscanCarrier}
        options={OVERSCAN_CARRIERS.map((v) => ({ value: v, label: carrierLabel(v) }))}
        onChange={(v) => set({ overscanCarrier: v })}
        display={carrierLabel(p.overscanCarrier)}
        disabled={!carrierLive}
        reason={tz('Needs the film edge: the carrier only frames an overscanned border.', '需要启用胶片边缘：片夹只决定多出的边框如何呈现。')}
        testId="overscan-carrier"
      />
          <ToggleRow
        label={tz('Halation keeps highlights intact', '光晕保留高光')}
        sublabel={tz('Off: the halo adds light without dimming the source.', '关：光晕只加光，不压暗光源。')}
        on={!p.halationRenormalize}
        onChange={(v) => set({ halationRenormalize: !v })}
        testId="halation-keep-highlights"
      />
</Section>
  );
}

// ----------------------------------------------------------- Scene Placement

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

// ---------------------------------------------------------------- Post-Dev

/** The scan's unsharp mask (the audit's M-3). The engine keeps the reference
 *  default (0.7 px / 0.7); the product sends 0 so no hidden sharpening sits on
 *  the film texture, and a person can raise it deliberately. */
function ScanSection() {
  const p = useSession((s) => s.sidecar.params);
  const set = (patch: Partial<typeof p>) => setParams((q) => ({ ...q, ...patch }));
  const off = p.scanUnsharpAmount <= 0;
  const scannerOptions = SCANNER_MODELS.map((m) => ({ value: m, label: scannerModelLabel(m) }));
  return (
    <Section
      id="scan"
      title={tz('Lab scanner & sharpening', '彩扩扫描与锐化')}
      onReset={() => set({ scannerModel: 'off', scannerAmount: 1, scanUnsharpSigma: 0.7, scanUnsharpAmount: 0 })}
      resetHelp={tz('Back to direct optical print with no sharpening.', '恢复为直出光学扩印、无额外锐化。')}
    >
      <PillMenu<ScannerModel>
        label={tz('Lab scanner', '彩扩扫描仪')}
        value={p.scannerModel}
        options={scannerOptions}
        display={scannerModelLabel(p.scannerModel)}
        disabled={p.digitalIntermediate}
        reason={tz('Digital Intermediate bypasses print scanning.', '数字中间片路径跳过印相扫描。')}
        onChange={(v) => set({ scannerModel: v })}
        testId="scanner-model"
      />
      {p.scannerModel !== 'off' && (
        <>
          <ScrubSlider
            label={tz('Scanner intensity', '扫描仪强度')}
            sublabel={tz('0% = direct optical, 100% = full backend', '0% = 光学直出，100% = 全强度建模')}
            value={p.scannerAmount}
            range={SCANNER_AMOUNT_RANGE}
            snap={0.05}
            format={(v) => `${Math.round(v * 100)}%`}
            disabled={p.digitalIntermediate}
            reason={tz('Digital Intermediate bypasses print scanning.', '数字中间片路径跳过印相扫描。')}
            onChange={(v) => set({ scannerAmount: v })}
            testId="scanner-amount"
          />
          <p className="caption">
            {p.scannerModel === 'frontier_sp3000'
              ? tz(
                  'Phase 1 physical model: Frontier SP-3000 Hyper-Tone latitude, lush greens & grain-cored Hyper-Sharpness.',
                  '第一阶段物理建模：模拟富士 SP-3000 的 Hyper-Tone 宽容度映射、鲜润绿/肤色分离与抑噪 Hyper-Sharpness 锐化。',
                )
              : tz(
                  'Phase 1 physical model: Noritsu HS-1800 narrowband LED separation, open shadows & gentle line-CCD acutance.',
                  '第一阶段物理建模：模拟诺日士 HS-1800 窄带 LED 分色、通透暗部与细腻线阵 CCD 锐度。',
                )}
          </p>
        </>
      )}
      <ScrubSlider
        label={tz('Amount', '强度')}
        sublabel={tz('0 = no sharpening', '0 = 不锐化')}
        value={p.scanUnsharpAmount}
        range={[0, 1.5]}
        snap={0.05}
        format={(v) => v.toFixed(2)}
        onChange={(v) => set({ scanUnsharpAmount: v })}
        testId="scan-unsharp-amount"
      />
      <ScrubSlider
        label={tz('Radius', '半径')}
        sublabel={tz('pixels at the full frame', '全画幅像素')}
        value={p.scanUnsharpSigma}
        range={[0, 3]}
        snap={0.1}
        format={(v) => v.toFixed(1)}
        disabled={off}
        reason={tz('Raise the amount first.', '先提高强度。')}
        onChange={(v) => set({ scanUnsharpSigma: v })}
        testId="scan-unsharp-sigma"
      />
    </Section>
  );
}

function WhiteBalanceSection() {
  const a = useSession(shownAdjustments);
  return (
    <Section id="wb2" title={t('sectionWhiteBalance')} help={t('statusRightRailWBScope')} onReset={() => setAdjustments((q) => ({ ...q, temperature: 0, tint: 0 }))} resetHelp={t('helpReset')}>
      <ScrubSlider label={tz('Temp.', '色温偏移')} value={a.temperature} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#5d7de8,#bbb,#e8c04e)" onChange={(v) => setAdjustments((q) => ({ ...q, temperature: v }), { full: false })} onCommit={commitAdjustments} />
      <ScrubSlider label={tz('Tint', '色调偏移')} value={a.tint} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#62c462,#bbb,#d05bd0)" onChange={(v) => setAdjustments((q) => ({ ...q, tint: v }), { full: false })} onCommit={commitAdjustments} />
    </Section>
  );
}

function ExposureSection() {
  const a = useSession(shownAdjustments);
  const row = (label: string, key: 'exposure' | 'contrast' | 'brightness' | 'saturation' | 'highlights' | 'shadows' | 'blackPoint' | 'whitePoint', range: [number, number], digits: number, snap: number) => (
    <ScrubSlider key={key} label={label} value={a[key]} range={range} snap={snap} format={signed(digits)} onChange={(v) => setAdjustments((q) => ({ ...q, [key]: v }), { full: false })} onCommit={commitAdjustments} testId={'adj-' + key} />
  );
  return (
    <Section
      id="exposure2"
      title={t('sectionExposure')}
      onReset={() => setAdjustments((q) => ({ ...q, exposure: 0, contrast: 0, brightness: 0, saturation: 0, highlights: 0, shadows: 0, blackPoint: 0, whitePoint: 0, vignette: { ...q.vignette, amount: 0 } }))}
      resetHelp={t('helpReset')}
    >
      {row(tz('Output exposure (EV)', '成片曝光（EV）'), 'exposure', [-3, 3], 2, 1 / 4)}
      {row(t('exposureContrast'), 'contrast', [-50, 50], 0, 5)}
      {row(t('exposureBrightness'), 'brightness', [-50, 50], 0, 5)}
      {row(t('exposureSaturation'), 'saturation', [-100, 100], 0, 5)}
      {row(t('exposureHighlights'), 'highlights', [-100, 100], 0, 5)}
      {row(t('exposureShadows'), 'shadows', [-100, 100], 0, 5)}
      {row(t('exposureBlackPoint'), 'blackPoint', [0, 50], 0, 1)}
      {row(t('exposureWhitePoint'), 'whitePoint', [0, 50], 0, 1)}
      <ScrubSlider label={t('cameraVignetting')} value={a.vignette.amount} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => setAdjustments((q) => ({ ...q, vignette: { ...q.vignette, amount: v } }), { full: false })} onCommit={commitAdjustments} />
    </Section>
  );
}

const CHANNEL_LABEL: Record<CurveChannel, () => string> = {
  rgb: () => 'RGB',
  luma: () => t('curveLuma'),
  red: () => t('curveRed'),
  green: () => t('curveGreen'),
  blue: () => t('curveBlue'),
};

function CurveSection() {
  const [ch, setCh] = useState<CurveChannel>('rgb');
  return (
    <Section
      id="curve"
      title={t('sectionCurve')}
      onReset={() => setAdjustments((q) => ({ ...q, curves: { ...q.curves, [ch]: { points: [[0, 0], [1, 1]] } } }))}
      resetHelp={t('helpReset')}
      menu={[{ label: t('helpResetChannels'), onSelect: () => setAdjustments((q) => ({ ...q, curves: { rgb: { points: [[0, 0], [1, 1]] }, luma: { points: [[0, 0], [1, 1]] }, red: { points: [[0, 0], [1, 1]] }, green: { points: [[0, 0], [1, 1]] }, blue: { points: [[0, 0], [1, 1]] } } })) }]}
    >
      <div className="row" style={{ gap: 4 }}>
        {CURVE_CHANNELS.map((c) => (
          <button key={c} className={'btn' + (c === ch ? ' primary' : '')} style={{ height: 18, padding: '0 8px', fontSize: 'var(--fs-small)' }} onClick={() => setCh(c)}>
            {CHANNEL_LABEL[c]()}
          </button>
        ))}
      </div>
      <CurveEditor channel={ch} />
    </Section>
  );
}

/** The Decode curve (API-SPEC §17, macOS 2.x): five curves on the scene before
 *  the film, on Scene Latitude's axis (stops about the metered mid-grey), so
 *  placement and the curve compose and Film Exposure moves the scene along it. */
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

const ZONES: { key: 'master' | 'shadows' | 'midtones' | 'highlights'; label: () => string }[] = [
  { key: 'master', label: () => tz('Master', '整体') },
  { key: 'shadows', label: () => t('exposureShadows') },
  { key: 'midtones', label: () => t('balanceMidtones') },
  { key: 'highlights', label: () => t('exposureHighlights') },
];

function ColorBalanceSection() {
  const cb = useSession((s) => shownAdjustments(s).colorBalance);
  const [zone, setZone] = useState<(typeof ZONES)[number]['key']>('master');
  const z = cb[zone];
  const setZ = (patch: Partial<ColorZone>, coalesce = false) =>
    setAdjustments(
      (q) => ({ ...q, colorBalance: { ...q.colorBalance, [zone]: { ...q.colorBalance[zone], ...patch } } }),
      coalesce ? { coalesce: true } : undefined,
    );
  return (
    <Section
      id="colorbalance"
      title={t('sectionColorBalance')}
      onReset={() => setAdjustments((q) => ({ ...q, colorBalance: { master: zero, shadows: zero, midtones: zero, highlights: zero } }))}
      resetHelp={t('helpReset')}
    >
      <div className="row" style={{ gap: 4 }}>
        {ZONES.map((zz) => (
          <button key={zz.key} className={'btn' + (zz.key === zone ? ' primary' : '')} style={{ height: 18, padding: '0 8px', fontSize: 'var(--fs-small)' }} onClick={() => setZone(zz.key)}>
            {zz.label()}
          </button>
        ))}
      </div>
      <HueWheel zone={z} onChange={setZ} />
      <ScrubSlider label={tz('Hue', '色相')} value={z.hue} range={[0, 360]} snap={15} format={(v) => v.toFixed(0) + '°'} gradient="linear-gradient(90deg,#e8524e,#e8c04e,#62c462,#4ec0e8,#5d7de8,#d05bd0,#e8524e)" onChange={(v) => setZ({ hue: v })} />
      <ScrubSlider label={t('exposureSaturation')} value={z.saturation} range={[0, 1]} snap={0.05} onChange={(v) => setZ({ saturation: v })} />
      <ScrubSlider label={tz('Luminance', '亮度')} value={z.luminance} range={[-1, 1]} snap={0.05} format={signed(2)} onChange={(v) => setZ({ luminance: v })} />
    </Section>
  );
}
const zero: ColorZone = { hue: 0, saturation: 0, luminance: 0 };

// -------------------------------------------------------------- Tone Mask

/** P0-1: the Tone Mask is a print-side local contrast node. It is enabled by
 *  the host's `contrast_mask` capability; the engine ignores it unless print
 *  effects are on, so the toggle explains that rather than silently refusing. */
function ToneMaskSection() {
  const p = useSession((s) => s.sidecar.params);
  const gate = useSession((s) => s.gate);
  const reason = unsupportedReason('contrast_mask', gate.contrastMask);
  const m = p.contrastMask;
  const setM = (patch: Partial<typeof m>) => setParams((q) => ({ ...q, contrastMask: { ...q.contrastMask, ...patch } }));
  const printOff = !p.printEffects;
  const disabled = !!reason || printOff;
  const why = printOff ? t('reasonPrintEffectsOff') : (reason ?? undefined);
  const radiusPercent = m.scale * 100;
  return (
    <Section
      id="toneMask"
      title={t('sectionToneMask')}
      help={t('maskCurveCaption')}
      onReset={() => setM(CONTRAST_MASK_DEFAULT)}
      resetHelp={t('helpResetToneMask')}
      unsupported={reason}
    >
      <ToggleRow
        label={t('maskEnable')}
        on={m.active}
        disabled={disabled}
        reason={why}
        onChange={(v) => setM({ active: v })}
        testId="mask-toggle"
      />
      <ScrubSlider
        label={t('maskHighlights')}
        value={m.highlights}
        range={[0, 3]}
        zero={0}
        snap={0.1}
        format={(v) => v.toFixed(2)}
        disabled={!m.active || disabled}
        reason={why}
        onChange={(v) => setM({ highlights: v })}
        testId="mask-highlights"
      />
      <ScrubSlider
        label={t('maskShadows')}
        value={m.shadows}
        range={[0, 3]}
        zero={0}
        snap={0.1}
        format={(v) => v.toFixed(2)}
        disabled={!m.active || disabled}
        reason={why}
        onChange={(v) => setM({ shadows: v })}
        testId="mask-shadows"
      />
      <ScrubSlider
        label={t('maskCore')}
        value={m.core}
        range={[0, 3]}
        zero={1}
        snap={0.1}
        format={(v) => v.toFixed(2)}
        disabled={!m.active || disabled}
        reason={why}
        onChange={(v) => setM({ core: v })}
        testId="mask-core"
      />
      <ScrubSlider
        label={t('maskRadius')}
        value={radiusPercent}
        range={[CONTRAST_MASK_SCALE[0] * 100, CONTRAST_MASK_SCALE[1] * 100]}
        zero={3}
        snap={0.1}
        format={(v) => v.toFixed(1) + ' %'}
        disabled={!m.active || disabled}
        reason={why}
        onChange={(v) => setM({ scale: v / 100 })}
        testId="mask-radius"
      />
    </Section>
  );
}


// ------------------------------------------------------- Local adjustments

/** The list chip names a subject mask Background once it is inverted. */
function localLayerLabel(layer: LocalAdjustment, index: number): string {
  const name =
    layer.kind === 'radial'
      ? tz('Radial', '径向')
      : layer.kind === 'subject'
        ? layer.invert
          ? tz('Background', '背景')
          : tz('Subject', '主体')
        : layer.kind === 'brush'
          ? tz('Brush', '笔刷')
          : tz('Linear', '线性');
  return `${name} ${index + 1}`;
}

function LocalAdjustmentsSection() {
  const adjustments = useSession((s) => shownAdjustments(s));
  const layers = adjustments.local ?? [];
  const activeMask = useSession((s) => s.radialMaskId);
  const activeBrush = useSession((s) => s.brushMaskId);
  const pair = useSession((s) => !!s.pair);
  const modelInstalled = useSession((s) => s.segmentationModelInstalled);
  const subjectDetecting = useSession((s) => s.subjectDetecting);
  const canPlace = useSession((s) => !!s.selection && !!s.engineSession && !s.batchExporting && (!s.pair || s.pairLayer === 'film'));
  const collapsed = useSettings((s) => !!s.collapsedSections.local);
  useEffect(() => () => { editRadialMask(null); editBrushMask(null); }, [collapsed, canPlace]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = layers.find((l) => l.id === selectedId) ?? layers[0];

  const update = (patch: Partial<LocalAdjustment>) => {
    if (!selected) return;
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => (l.id === selected.id ? { ...l, ...patch } : l)),
    }), { full: false });
  };
  // UI-only brush tool settings (size/softness/add-erase mode) change future
  // strokes without altering rendered pixels: skip GPU renders completely.
  const updateTool = (patch: Partial<LocalAdjustment>) => {
    if (!selected) return;
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => (l.id === selected.id ? { ...l, ...patch } : l)),
    }), { coalesce: true, render: false });
  };
  // Subject/background masks are separated by the host from the finished
  // frame: they carry no client-side geometry and never drive the canvas
  // radial handle (`radialMaskId`).
  const add = (kind: LocalMaskKind, invert = false) => {
    if (layers.length >= 16) return;
    const layer = createLocalAdjustment(kind);
    if (kind === 'radial') Object.assign(layer, { radius: 0.13, radiusY: 0.2, feather: 0.9 });
    // The host's subject edge is a short-side distance, so the radial default
    // (0.35 -> a 17.5 % soft band) would halo a cut-out. 0.05 is a crisp edge
    // that still hides the segmentation's stair-stepping.
    if (kind === 'subject') Object.assign(layer, { feather: 0.05, brushRadius: 0.015 });
    if (kind === 'brush') Object.assign(layer, { radius: 0.03, feather: 0.5, strokes: [] });
    if (invert) layer.invert = true;
    // A brand-new subject/background mask has zero grade: keep its initial
    // segmentation on the live tier instead of triggering an extra full render.
    setAdjustments((a) => ({ ...a, local: [...(a.local ?? []), layer] }), kind === 'subject' ? { full: false } : undefined);
    setSelectedId(layer.id);
    editRadialMask(kind === 'radial' && canPlace ? layer.id : null);
    editBrushMask(kind === 'brush' && canPlace ? layer.id : null);
  };
  const remove = (id: string) => {
    setAdjustments((a) => ({ ...a, local: (a.local ?? []).filter((l) => l.id !== id) }));
    if (activeMask === id) editRadialMask(null);
    if (activeBrush === id) editBrushMask(null);
    if (selectedId === id) setSelectedId(null);
  };

  const pct = (v: number) => `${Math.round(v * 100)}%`;

  return (
    <Section
      id="local"
      title={tz('Local Adjustments · Masks', '局部调整 · 蒙版')}
      help={tz(
        'Local adjustments are masked grades applied after printing and never alter film or paper curves. Masks are placed in the cropped frame.',
        '局部调整在印片完成后施加于蒙版区域，不改变负片与相纸曲线。蒙版基于裁剪后的成片定位，调整裁剪会同步移动蒙版。',
      )}
      onReset={() => { editRadialMask(null); editBrushMask(null); setAdjustments((a) => ({ ...a, local: [] })); }}
      resetHelp={tz('Remove all local adjustments', '移除全部局部调整')}
      resetEnabled={layers.length > 0}
    >
      <div className="local-add-row">
        <button className="btn" disabled={layers.length >= 16} data-testid="local-add-linear" onClick={() => add('linear')}>{tz('+ Linear gradient', '＋线性渐变')}</button>
        <button className="btn" disabled={layers.length >= 16} data-testid="local-add-radial" onClick={() => add('radial')}>{tz('+ Radial mask', '＋径向蒙版')}</button>
        <button className="btn" disabled={layers.length >= 16 || pair} data-testid="local-add-brush" onClick={() => add('brush')}>{tz('+ Brush', '＋笔刷')}</button>
      </div>
      <div className="local-add-row">
        <button className="btn" disabled={layers.length >= 16 || pair} data-testid="local-add-subject" title={pair ? tz('Unavailable for a half-frame pair', '半格拼接不适用') : undefined} onClick={() => add('subject')}>{tz('+ Subject mask', '＋主体蒙版')}</button>
        <button className="btn" disabled={layers.length >= 16 || pair} data-testid="local-add-background" title={pair ? tz('Unavailable for a half-frame pair', '半格拼接不适用') : undefined} onClick={() => add('subject', true)}>{tz('+ Background mask', '＋背景蒙版')}</button>
      </div>
      {!pair && !modelInstalled && (
        <div className="inline-action-tip" style={{ marginBottom: 6 }}>
          <button
            className="btn"
            data-testid="local-install-model-pack"
            onClick={() => {
              settingsStore.getState().set('settingsPage', 'packs');
              setPages({ settingsOpen: true, packsAutoCheck: true });
            }}
          >
            {tz('Install model pack', '安装模型包')}
          </button>
          <HelpTip
            text={tz(
              'AI subject segmentation is an optional pack (~88 MB FP16); until installed, subject masks use colour separation.',
              'AI 主体分割为可选内容包（约 88 MB FP16）；安装前将使用颜色分离回退。',
            )}
          />
        </div>
      )}
      {pair && <p className="caption">{tz('Subject/background masks are unavailable for half-frame pairs.', '半格拼接不支持主体/背景蒙版。')}</p>}
      {layers.length > 0 && (
        <>
          <div className="local-list" data-testid="local-list">
            {layers.map((layer, index) => (
              <button
                key={layer.id}
                className={'local-chip' + (layer.id === selected?.id ? ' is-active' : '')}
                data-testid={'local-layer-' + index}
                onClick={() => {
                  setSelectedId(layer.id);
                  editRadialMask(layer.kind === 'radial' && canPlace ? layer.id : null);
                  editBrushMask(layer.kind === 'brush' && canPlace ? layer.id : null);
                }}
              >
                <span className="local-chip-label">{localLayerLabel(layer, index)}</span>
                <span
                  className="local-chip-remove"
                  title={tz('Remove', '移除')}
                  onClick={(e) => { e.stopPropagation(); remove(layer.id); }}
                >✕</span>
              </button>
            ))}
          </div>
          {selected && (
            <>
              {selected.kind === 'radial' && canPlace && (
                <button type="button" className="btn" data-testid="local-place" aria-pressed={activeMask === selected.id}
                  onClick={() => editRadialMask(activeMask === selected.id ? null : selected.id)}>
                  {activeMask === selected.id ? tz('Done placing', '完成定位') : tz('Place on photo', '在照片上定位')}
                </button>
              )}
              {selected.kind === 'subject' && (
                <>
                  {subjectDetecting && (
                    <p className="caption" data-testid="local-subject-detecting">
                      {tz('Detecting subject…', '正在识别主体…')}
                    </p>
                  )}
                  <button
                    type="button"
                    className="btn"
                    data-testid="local-subject-refine"
                    aria-pressed={activeBrush === selected.id}
                    disabled={!canPlace}
                    onClick={() => editBrushMask(activeBrush === selected.id ? null : selected.id)}
                  >
                    {activeBrush === selected.id
                      ? tz('Done refining', '完成修边')
                      : tz('Refine with brush', '笔刷增减修边')}
                  </button>
                  {(activeBrush === selected.id || (selected.strokes?.length ?? 0) > 0) && (
                    <>
                      <div className="local-add-row">
                        <button
                          type="button"
                          className={'btn' + (!selected.brushErase ? ' is-active' : '')}
                          data-testid="local-subject-add"
                          aria-pressed={!selected.brushErase}
                          disabled={!canPlace}
                          onClick={() => {
                            updateTool({ brushErase: false });
                            if (activeBrush !== selected.id && canPlace) editBrushMask(selected.id);
                          }}
                        >
                          {tz('+ Add', '＋补画')}
                        </button>
                        <button
                          type="button"
                          className={'btn' + (selected.brushErase ? ' is-active' : '')}
                          data-testid="local-subject-erase"
                          aria-pressed={!!selected.brushErase}
                          disabled={!canPlace}
                          onClick={() => {
                            updateTool({ brushErase: true });
                            if (activeBrush !== selected.id && canPlace) editBrushMask(selected.id);
                          }}
                        >
                          {tz('- Subtract', '－擦除')}
                        </button>
                      </div>
                      <ScrubSlider
                        label={tz('Brush size', '笔刷大小')}
                        value={radiusToBrushSlider(selected.brushRadius ?? 0.015)}
                        range={[0, 1]}
                        zero={radiusToBrushSlider(0.015)}
                        snap={0.02}
                        format={(t) => formatBrushRadius(brushSliderToRadius(t))}
                        parse={parseBrushRadiusToSlider}
                        onChange={(t) => updateTool({ brushRadius: brushSliderToRadius(t) })}
                        testId="local-subject-brush-size"
                      />
                      <ScrubSlider
                        label={tz('Brush softness', '笔刷柔度')}
                        value={selected.brushFeather ?? 0.5}
                        range={[0.05, 1]}
                        snap={0.05}
                        format={pct}
                        onChange={(v) => updateTool({ brushFeather: v })}
                        testId="local-subject-brush-softness"
                      />
                      {(selected.strokes?.length ?? 0) > 0 && (
                        <div className="local-add-row">
                          <button
                            type="button"
                            className="btn"
                            data-testid="local-subject-undo-stroke"
                            onClick={() => { update({ strokes: (selected.strokes ?? []).slice(0, -1) }); commitAdjustments(); }}
                          >
                            {tz(`Undo stroke (${selected.strokes?.length ?? 0})`, `撤销一笔 (${selected.strokes?.length ?? 0})`)}
                          </button>
                          <button
                            type="button"
                            className="btn"
                            data-testid="local-subject-clear-strokes"
                            onClick={() => { update({ strokes: [] }); commitAdjustments(); }}
                          >
                            {tz('Clear refinements', '清除修边')}
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </>
              )}
              {selected.kind === 'brush' && (
                <>
                  <button type="button" className="btn" data-testid="local-brush-place" aria-pressed={activeBrush === selected.id}
                    disabled={!canPlace}
                    onClick={() => editBrushMask(activeBrush === selected.id ? null : selected.id)}>
                    {activeBrush === selected.id ? tz('Done painting', '完成绘制') : tz('Paint on photo', '在照片上绘制')}
                  </button>
                  <ScrubSlider
                    label={tz('Brush size', '笔刷大小')}
                    value={radiusToBrushSlider(selected.radius)}
                    range={[0, 1]}
                    zero={radiusToBrushSlider(0.03)}
                    snap={0.02}
                    format={(t) => formatBrushRadius(brushSliderToRadius(t))}
                    parse={parseBrushRadiusToSlider}
                    onChange={(t) => updateTool({ radius: brushSliderToRadius(t) })}
                  />
                  <ScrubSlider label={tz('Brush softness', '笔刷柔度')} value={selected.feather} range={[0.05, 1]} snap={0.05} format={pct} onChange={(v) => updateTool({ feather: v })} />
                  <Checkbox on={selected.brushErase === true} label={tz('Erase', '擦除')}
                    onChange={(on) => updateTool({ brushErase: on })} />
                </>
              )}
              <ScrubSlider
                label={tz('Exposure', '曝光')}
                value={selected.exposure}
                range={LOCAL_GRADE_RANGE.exposure}
                snap={0.05}
                format={signed(2)}
                onChange={(v) => update({ exposure: v })}
                onCommit={commitAdjustments}
                testId="local-exposure"
              />
              <ScrubSlider label={tz('Contrast', '对比度')} value={selected.contrast} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => update({ contrast: v })} onCommit={commitAdjustments} testId="local-contrast" />
              <ScrubSlider label={tz('Highlights', '高光')} value={selected.highlights} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => update({ highlights: v })} onCommit={commitAdjustments} testId="local-highlights" />
              <ScrubSlider label={tz('Shadows', '阴影')} value={selected.shadows} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => update({ shadows: v })} onCommit={commitAdjustments} testId="local-shadows" />
              <ScrubSlider label={tz('Saturation', '饱和度')} value={selected.saturation} range={[-100, 100]} snap={5} format={signed(0)} onChange={(v) => update({ saturation: v })} onCommit={commitAdjustments} testId="local-saturation" />
              <ScrubSlider label={tz('Temperature', '色温')} value={selected.temperature} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#5d7de8,#bbb,#e8c04e)" onChange={(v) => update({ temperature: v })} onCommit={commitAdjustments} testId="local-temperature" />
              <ScrubSlider label={tz('Tint', '色调')} value={selected.tint} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#62c462,#bbb,#d05bd0)" onChange={(v) => update({ tint: v })} onCommit={commitAdjustments} testId="local-tint" />
              <ScrubSlider
                label={tz('Feather', '羽化')}
                value={selected.feather * 100}
                range={[0, 100]}
                snap={5}
                format={(v) => `${Math.round(v)}%`}
                onChange={(v) => update({ feather: v / 100 })}
                onCommit={commitAdjustments}
                testId="local-feather"
              />
              <ToggleRow label={tz('Invert mask', '反转蒙版')} on={selected.invert} onChange={(v) => { update({ invert: v }); commitAdjustments(); }} testId="local-invert" />
              {selected.kind === 'linear' && (
                <>
                  <ScrubSlider label={tz('Start X', '起点 X')} value={selected.x0} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ x0: v })} onCommit={commitAdjustments} testId="local-x0" />
                  <ScrubSlider label={tz('Start Y', '起点 Y')} value={selected.y0} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ y0: v })} onCommit={commitAdjustments} testId="local-y0" />
                  <ScrubSlider label={tz('End X', '终点 X')} value={selected.x1} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ x1: v })} onCommit={commitAdjustments} testId="local-x1" />
                  <ScrubSlider label={tz('End Y', '终点 Y')} value={selected.y1} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ y1: v })} onCommit={commitAdjustments} testId="local-y1" />
                </>
              )}
              {selected.kind === 'radial' && (
                <>
                  <ScrubSlider label={tz('Centre X', '中心 X')} value={selected.cx} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ cx: v })} onCommit={commitAdjustments} testId="local-cx" />
                  <ScrubSlider label={tz('Centre Y', '中心 Y')} value={selected.cy} range={[-0.2, 1.2]} snap={0.01} format={pct} onChange={(v) => update({ cy: v })} onCommit={commitAdjustments} testId="local-cy" />
                  <ScrubSlider label={selected.radiusY === undefined ? tz('Radius', '半径') : tz('Horizontal radius', '横向半径')} value={selected.radius * 100} range={[2, 200]} snap={1} format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ radius: v / 100 })} onCommit={commitAdjustments} testId="local-radius" />
                  {selected.radiusY !== undefined && <ScrubSlider label={tz('Vertical radius', '纵向半径')} value={selected.radiusY * 100} range={[2, 200]} snap={1} format={(v) => `${Math.round(v)}%`} onChange={(v) => update({ radiusY: v / 100 })} onCommit={commitAdjustments} testId="local-radius-y" />}
                  <ScrubSlider label={tz('Rotation', '旋转')} value={selected.angle ?? 0} range={[-180, 180]} zero={0} snap={1} format={(v) => `${Math.round(v)}°`} onChange={(v) => update({ angle: v })} onCommit={commitAdjustments} testId="local-angle" />
                </>
              )}
            </>
          )}
        </>
      )}
    </Section>
  );
}
