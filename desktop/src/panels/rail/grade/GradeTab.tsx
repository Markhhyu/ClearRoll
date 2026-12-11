import { useState } from 'react';
import { ScrubSlider, Section, signed } from '../../../controls/controls';
import { t, tz } from '../../../i18n';
import { commitLinearAdjustment, previewLinearAdjustment } from '../../../state/session';
import { commitAdjustments, shownAdjustments, setAdjustments, useSession } from '../../../state/session';
import { PresetSection } from '../../PresetSection';
import { type Adjustments, type ColorZone, type CurveChannel, CURVE_CHANNELS } from '@shared/adjustments';
import { CurveEditor } from '../../CurveEditor';
import { HueWheel } from '../../HueWheel';
import { CHANNEL_LABEL } from '../curveChannels';
import { HslMixerSection } from './HslMixerSection';

export function GradeTab() {
  return (
    <>
      <ExposureSection />
      <WhiteBalanceSection />
      <GradePresets />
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
    onPreview: (value: number, at: number) => previewLinearAdjustment((a) => update(a, value), at),
    onCommit: (value: number) => commitLinearAdjustment((a) => update(a, value)),
  };
}

function WhiteBalanceSection() {
  const a = useSession(shownAdjustments);
  return (
    <Section id="wb2" title={t('sectionWhiteBalance')} help={t('statusRightRailWBScope')} onReset={() => setAdjustments((q) => ({ ...q, temperature: 0, tint: 0 }))} resetHelp={t('helpReset')}>
      <ScrubSlider label={tz('Temp.', '色温偏移')} value={a.temperature} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#5d7de8,#bbb,#e8c04e)" {...gradeSlider((q, v) => ({ ...q, temperature: v }))} />
      <ScrubSlider label={tz('Tint', '色调偏移')} value={a.tint} range={[-100, 100]} snap={5} format={signed(0)} gradient="linear-gradient(90deg,#62c462,#bbb,#d05bd0)" {...gradeSlider((q, v) => ({ ...q, tint: v }))} />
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
      {row(tz('Output exposure (EV)', '成片曝光（EV）'), 'exposure', [-3, 3], 2, 1 / 4)}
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
  const updateZone = (q: Adjustments, patch: Partial<ColorZone>) =>
    ({ ...q, colorBalance: { ...q.colorBalance, [zone]: { ...q.colorBalance[zone], ...patch } } });
  const setZ = (patch: Partial<ColorZone>, coalesce = false) =>
    setAdjustments((q) => updateZone(q, patch), { full: false, ...(coalesce ? { coalesce: true } : {}) });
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
      <HueWheel zone={z} onChange={setZ} onCommit={commitAdjustments} />
      <ScrubSlider label={tz('Hue', '色相')} value={z.hue} range={[0, 360]} snap={15} format={(v) => v.toFixed(0) + '°'} gradient="linear-gradient(90deg,#e8524e,#e8c04e,#62c462,#4ec0e8,#5d7de8,#d05bd0,#e8524e)" {...gradeSlider((q, v) => updateZone(q, { hue: v }))} />
      <ScrubSlider label={t('exposureSaturation')} value={z.saturation} range={[0, 1]} snap={0.05} {...gradeSlider((q, v) => updateZone(q, { saturation: v }))} />
      <ScrubSlider label={tz('Luminance', '亮度')} value={z.luminance} range={[-1, 1]} snap={0.05} format={signed(2)} {...gradeSlider((q, v) => updateZone(q, { luminance: v }))} />
    </Section>
  );
}

const zero: ColorZone = { hue: 0, saturation: 0, luminance: 0 };
