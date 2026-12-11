// HslMixerSection.tsx — the eight-band HSL mixer in the Grade rail.
//
// The mixer is a Layer 2 grade: every band carries a hue rotation, a saturation
// and a lightness offset in percent. Band order, the ±100 range and the uniform
// slots belong to the wire contract in `@shared/adjustments`; this file only
// edits the three arrays, and it does it through the same door every other
// Grade slider uses (`setAdjustments` + `commitLinearAdjustment`). That is what
// gives one gesture one undo step and one saved sidecar, with no extra plumbing.

import { useState } from 'react';
import { HSL_BANDS, HSL_RANGE, hslNeutral, normalizeHsl, type Adjustments, type HslBand } from '@shared/adjustments';
import { clamp } from '@shared/params';
import { ScrubSlider, Section, signed } from '../../../controls/controls';
import { t, tz } from '../../../i18n';
import { commitLinearAdjustment, previewLinearAdjustment, setAdjustments, shownAdjustments, useSession } from '../../../state/session';

type HslChannel = 'hue' | 'sat' | 'lum';

const BAND_LABEL: Record<HslBand, readonly [english: string, chinese: string]> = {
  red: ['Red', '红'],
  orange: ['Orange', '橙'],
  yellow: ['Yellow', '黄'],
  green: ['Green', '绿'],
  cyan: ['Cyan', '青'],
  blue: ['Blue', '蓝'],
  purple: ['Purple', '紫'],
  magenta: ['Magenta', '品红'],
};

/** A band's own swatch, so the selector reads as a hue ring, not eight words. */
const BAND_SWATCH: Record<HslBand, string> = {
  red: '#e8524e',
  orange: '#e8894e',
  yellow: '#e8c04e',
  green: '#62c462',
  cyan: '#4ec0c8',
  blue: '#5d7de8',
  purple: '#8b5be8',
  magenta: '#d05bd0',
};

/**
 * Write one value into one channel of one band, leaving the other 23 slots
 * exactly as they were. `normalizeHsl` supplies the full eight slots first, so
 * a short or absent wire array can never shift a band into another hue, and the
 * clamp keeps a preset or a typed value inside the wire range.
 */
export function hslBandEdit(a: Adjustments, band: HslBand, channel: HslChannel, value: number): Adjustments {
  const hsl = normalizeHsl(a.hsl);
  hsl[channel][HSL_BANDS.indexOf(band)] = clamp(value, -HSL_RANGE, HSL_RANGE);
  return { ...a, hsl };
}

export function HslMixerSection() {
  const a = useSession(shownAdjustments);
  const [band, setBand] = useState<HslBand>('red');
  const mixer = normalizeHsl(a.hsl);
  const index = HSL_BANDS.indexOf(band);
  const value = (channel: HslChannel) => mixer[channel][index] ?? 0;
  const slider = (channel: HslChannel) => ({
    onChange: (v: number) => setAdjustments((q) => hslBandEdit(q, band, channel, v), { full: false }),
    onPreview: (v: number, at: number) => previewLinearAdjustment((q) => hslBandEdit(q, band, channel, v), at),
    onCommit: (v: number) => commitLinearAdjustment((q) => hslBandEdit(q, band, channel, v)),
  });

  return (
    <Section
      id="hslMixer"
      title={tz('HSL Mixer', 'HSL 混色')}
      help={tz('Eight hue bands; all zeros is the bypass.', '八段色相带；全零即绕过。')}
      onReset={() => setAdjustments((q) => ({ ...q, hsl: hslNeutral() }))}
      resetHelp={t('helpReset')}
    >
      <div className="row" style={{ gap: 4, flexWrap: 'wrap' }}>
        {HSL_BANDS.map((b) => (
          <button
            key={b}
            type="button"
            className={'btn' + (b === band ? ' primary' : '')}
            style={{ height: 18, padding: '0 8px', fontSize: 'var(--fs-small)', display: 'inline-flex', alignItems: 'center', gap: 4 }}
            aria-pressed={b === band}
            data-testid="hsl-band-select"
            data-band={b}
            onClick={() => setBand(b)}
          >
            <span aria-hidden="true" style={{ width: 8, height: 8, borderRadius: 4, background: BAND_SWATCH[b] }} />
            {tz(BAND_LABEL[b][0], BAND_LABEL[b][1])}
          </button>
        ))}
      </div>
      <ScrubSlider label={tz('Hue', '色相')} value={value('hue')} range={[-HSL_RANGE, HSL_RANGE]} snap={5} format={signed(0)} testId="hsl-hue" {...slider('hue')} />
      <ScrubSlider label={t('exposureSaturation')} value={value('sat')} range={[-HSL_RANGE, HSL_RANGE]} snap={5} format={signed(0)} testId="hsl-sat" {...slider('sat')} />
      <ScrubSlider label={tz('Lightness', '明度')} value={value('lum')} range={[-HSL_RANGE, HSL_RANGE]} snap={5} format={signed(0)} testId="hsl-lum" {...slider('lum')} />
    </Section>
  );
}
