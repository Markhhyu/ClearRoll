import { useState } from 'react';
import { ScrubSlider, Section, signed } from '../../../controls/controls';
import { t } from '../../../i18n';
import {
  commitLinearAdjustment, gradeDragGuard, layer2NeutralBlockedReason, previewLinearAdjustment, setTool, startLayer2NeutralPick,
} from '../../../state/session';
import { shownAdjustments, setAdjustments, useSession } from '../../../state/session';
import { PresetSection } from '../../PresetSection';
import {
  type Adjustments,
  type CurveChannel,
  type ParametricCurves,
  CURVE_CHANNELS,
  PARAMETRIC_RANGE,
  PARAMETRIC_SPLITS,
  clearParametric,
  decodeParametric,
  parametricNeutral,
  withParametricLuma,
} from '@shared/adjustments';
import { CurveEditor } from '../../CurveEditor';
import { CHANNEL_LABEL } from '../curveChannels';
import { ColorBalanceSection } from './ColorBalanceSection';
import { LookLutSection } from './LookLutSection';
import { HslMixerSection } from './HslMixerSection';
import { PortraitLightSection } from './PortraitLightSection';

export function GradeTab() {
  return (
    <>
      <PortraitLightSection />
      <ExposureSection />
      <WhiteBalanceSection />
      <GradePresets />
      <LookLutSection />
      <CurveSection />
      <ColorBalanceSection />
      <HslMixerSection />
    </>
  );
}

function GradePresets() {
  return <PresetSection id="right-presets" />;
}

function gradeSlider(update: (a: Adjustments, value: number) => Adjustments) {
  return {
    onChange: (value: number) => setAdjustments((a) => update(a, value), { full: false }),
    dragGuard: () => gradeDragGuard(),
    onPreview: (value: number, at: number) => previewLinearAdjustment((a) => update(a, value), at),
    onCommit: (value: number) => commitLinearAdjustment((a) => update(a, value)),
  };
}

function WhiteBalanceSection() {
  const a = useSession(shownAdjustments);
  const tool = useSession((s) => s.tool);
  const note = useSession((s) => s.layer2NeutralNote);
  // Read at render time: the host's methods and the photograph's process
  // version both decide whether the sample RPC exists at all.
  const pickBlocked = useSession(() => layer2NeutralBlockedReason());
  const picking = tool === 'layer2-neutral';
  return (
    <Section id="wb2" title={t('sectionWhiteBalance')} help={t('statusRightRailWBScope')} onReset={() => setAdjustments((q) => ({ ...q, temperature: 0, tint: 0 }))} resetHelp={t('helpReset')}>
      <ScrubSlider label={t('gradeTab.temp')} value={a.temperature} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#5d7de8,#bbb,#e8c04e)" {...gradeSlider((q, v) => ({ ...q, temperature: v }))} />
      <ScrubSlider label={t('gradeTab.tint')} value={a.tint} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#62c462,#bbb,#d05bd0)" {...gradeSlider((q, v) => ({ ...q, tint: v }))} />
      {/* The cancel action stays live while the tool reports a stale block
          (a frame switch mid-pick), so the crosshair can never get stuck. */}
      <button
        className="pill"
        disabled={!picking && pickBlocked !== null}
        title={!picking && pickBlocked !== null ? pickBlocked : undefined}
        aria-pressed={picking}
        data-testid="layer2-neutral-pick"
        onClick={() => { if (picking) setTool('select'); else startLayer2NeutralPick(); }}
      >
        {picking ? t('gradeTab.layer2NeutralCancel') : t('gradeTab.layer2NeutralPick')}
      </button>
      {note && <p className="caption" data-testid="layer2-neutral-note">{note}</p>}
    </Section>
  );
}

function ExposureSection() {
  const a = useSession(shownAdjustments);
  const row = (label: string, key: 'exposure' | 'contrast' | 'brightness' | 'saturation' | 'highlights' | 'shadows' | 'blackPoint' | 'whitePoint', range: [number, number], digits: number, snap: number) => (
    <ScrubSlider key={key} label={label} value={a[key]} range={range} snap={snap} format={signed(digits)} {...gradeSlider((q, v) => ({ ...q, [key]: v }))} testId={'adj-' + key} />
  );
  return (
    <Section
      id="exposure2"
      title={t('sectionExposure')}
      onReset={() => setAdjustments((q) => ({ ...q, exposure: 0, contrast: 0, brightness: 0, saturation: 0, highlights: 0, shadows: 0, blackPoint: 0, whitePoint: 0, vignette: { ...q.vignette, amount: 0 } }))}
      resetHelp={t('helpReset')}
    >
      {row(t('gradeTab.outputExposureEv'), 'exposure', [-3, 3], 2, 1 / 4)}
      {row(t('exposureContrast'), 'contrast', [-50, 50], 0, 5)}
      {row(t('exposureBrightness'), 'brightness', [-50, 50], 0, 5)}
      {row(t('exposureSaturation'), 'saturation', [-100, 100], 0, 5)}
      {row(t('exposureHighlights'), 'highlights', [-100, 100], 0, 5)}
      {row(t('exposureShadows'), 'shadows', [-100, 100], 0, 5)}
      {row(t('exposureBlackPoint'), 'blackPoint', [0, 50], 0, 1)}
      {row(t('exposureWhitePoint'), 'whitePoint', [0, 50], 0, 1)}
      <ScrubSlider label={t('cameraVignetting')} value={a.vignette.amount} range={[-100, 100]} snap={5} format={signed(0)} {...gradeSlider((q, v) => ({ ...q, vignette: { ...q.vignette, amount: v } }))} />
    </Section>
  );
}

// Two ways to shape the Luma curve, side by side. The four parametric sliders
// are a deterministic *generator* for `curves.luma.points`, not a second pixel
// path (`withParametricLuma` in `@shared/adjustments`), so whichever editor is
// on screen, the host keeps reading the one curve table: preview and export
// stay identical for free.
//
// The mode is view state only. Switching it never touches the document, so the
// curve keeps its shape: entering Parametric on a manual curve shows neutral
// sliders beside that curve, and moving one then takes the Luma curve over.
// After a manual point edit `clearParametric` zeroes the slider record (see
// CurveEditor), so a reopen shows what is really on screen instead of
// re-deriving a stale slider position over the dragged curve.
type CurveMode = 'parametric' | 'points';

const CURVE_MODES = [
  { value: 'parametric', label: 'curveModeParametric' },
  { value: 'points', label: 'curveModePoints' },
] as const;

/** The fixed zone boundaries as plot guides: three lines, four zones. */
const PARAMETRIC_GUIDES = PARAMETRIC_SPLITS.slice(1, -1);

/** Top to bottom, matching the tonal zones (highlights down to shadows). */
const PARAMETRIC_SLIDERS = [
  { key: 'highlights', label: 'curveParamHighlights' },
  { key: 'lights', label: 'curveParamLights' },
  { key: 'darks', label: 'curveParamDarks' },
  { key: 'shadows', label: 'curveParamShadows' },
] as const;

/** One slider write: the record and the luma points it derives change together. */
function parametricEdit(key: keyof ParametricCurves, value: number) {
  return (a: Adjustments) => withParametricLuma(a, { ...a.curves.parametric, [key]: value });
}

export function CurveSection() {
  const [mode, setMode] = useState<CurveMode>('parametric');
  // Points mode starts on the curve the sliders were shaping; the other
  // channels stay one click away.
  const [ch, setCh] = useState<CurveChannel>('luma');
  const parametric = decodeParametric(useSession((s) => shownAdjustments(s).curves.parametric));

  const reset = () => setAdjustments((q) => {
    if (mode === 'parametric') return withParametricLuma(q, parametricNeutral());
    const curves = { ...q.curves, [ch]: { points: [[0, 0], [1, 1]] } };
    // Resetting luma discards the shape the parametric sliders generated, so
    // their record goes back to neutral as on any other manual edit.
    return { ...q, curves: ch === 'luma' ? clearParametric(curves) : curves };
  });

  return (
    <Section
      id="curve"
      title={t('sectionCurve')}
      onReset={reset}
      resetHelp={t('helpReset')}
      menu={[{
        label: t('helpResetChannels'),
        onSelect: () => setAdjustments((q) => ({
          ...q,
          curves: {
            rgb: { points: [[0, 0], [1, 1]] },
            luma: { points: [[0, 0], [1, 1]] },
            red: { points: [[0, 0], [1, 1]] },
            green: { points: [[0, 0], [1, 1]] },
            blue: { points: [[0, 0], [1, 1]] },
            parametric: parametricNeutral(),
          },
        })),
      }]}
    >
      <div className="row" style={{ gap: 4 }} data-testid="curve-mode" role="group" aria-label={t('sectionCurve')}>
        {CURVE_MODES.map((m) => (
          <button
            key={m.value}
            type="button"
            className={'btn' + (m.value === mode ? ' primary' : '')}
            style={{ height: 18, padding: '0 8px', fontSize: 'var(--fs-small)' }}
            aria-pressed={m.value === mode}
            data-mode={m.value}
            data-testid={`curve-mode-${m.value}`}
            onClick={() => setMode(m.value)}
          >
            {t(m.label)}
          </button>
        ))}
      </div>
      {mode === 'points' && (
        <div className="row" style={{ gap: 4 }}>
          {CURVE_CHANNELS.map((c) => (
            <button key={c} className={'btn' + (c === ch ? ' primary' : '')} style={{ height: 18, padding: '0 8px', fontSize: 'var(--fs-small)' }} aria-pressed={c === ch} data-testid="curve-channel" data-channel={c} onClick={() => setCh(c)}>
              {CHANNEL_LABEL[c]()}
            </button>
          ))}
        </div>
      )}
      <CurveEditor
        channel={mode === 'parametric' ? 'luma' : ch}
        guides={mode === 'parametric' ? PARAMETRIC_GUIDES : undefined}
      />
      {mode === 'parametric' && (
        <>
          <div className="caption" data-testid="curve-param-help">{t('curveParamHelp')}</div>
          {PARAMETRIC_SLIDERS.map((s) => (
            <ScrubSlider
              key={s.key}
              label={t(s.label)}
              value={parametric[s.key]}
              range={[-PARAMETRIC_RANGE, PARAMETRIC_RANGE]}
              snap={5}
              format={signed(0)}
              testId={`param-${s.key}`}
              // The same door as every other Grade slider: the drag preview
              // draws on the canvas without a store write, and the coalesced
              // onChange keeps the interaction frame at the visible size.
              onChange={(v) => setAdjustments(parametricEdit(s.key, v), { full: false })}
              onPreview={(v, at) => previewLinearAdjustment(parametricEdit(s.key, v), at)}
              onCommit={(v) => commitLinearAdjustment(parametricEdit(s.key, v))}
            />
          ))}
        </>
      )}
    </Section>
  );
}
