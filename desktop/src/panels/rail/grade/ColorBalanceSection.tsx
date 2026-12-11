// ColorBalanceSection.tsx — WP-3D three-way colour balance in the Grade rail.
//
// The three tonal wheels (shadows / midtones / highlights) sit on one row so a
// grade can be read at a glance; each drag edits only its own zone through the
// same `setAdjustments` + `commitLinearAdjustment` door every other Grade
// control uses, which is what gives one gesture one undo step and one sidecar
// write. `balance` (settings[56]) moves the grey-zone split toward the shadows
// or the highlights; 0 is the identity. The master zone keeps its own group.
//
// The section subscribes to `colorBalance` as a whole, so an edit replaces one
// zone object and leaves the other three untouched; `ToneWheel` is memoised, so
// a drag re-renders the dragged wheel alone while its own per-frame store
// writes are already coalesced by HueWheel.

import { memo } from 'react';
import { type Adjustments, type ColorZone, COLOR_BALANCE_RANGE } from '@shared/adjustments';
import { ScrubSlider, Section, signed } from '../../../controls/controls';
import { t } from '../../../i18n';
import {
  commitAdjustments,
  commitLinearAdjustment,
  previewLinearAdjustment,
  setAdjustments,
  shownAdjustments,
  useSession,
} from '../../../state/session';
import { HueWheel } from '../../HueWheel';

type ToneZone = 'shadows' | 'midtones' | 'highlights';
type ColorZoneKey = 'master' | ToneZone;

const TONE_ZONES: readonly ToneZone[] = ['shadows', 'midtones', 'highlights'];
const ZONE_LABEL: Record<ToneZone, () => string> = {
  shadows: () => t('exposureShadows'),
  midtones: () => t('balanceMidtones'),
  highlights: () => t('exposureHighlights'),
};
const HUE_GRADIENT = 'linear-gradient(90deg,#e8524e,#e8c04e,#62c462,#4ec0e8,#5d7de8,#d05bd0,#e8524e)';

/** Write one zone's patch, leaving the other three zones and `balance` alone. */
function zoneEdit(a: Adjustments, zone: ColorZoneKey, patch: Partial<ColorZone>): Adjustments {
  return { ...a, colorBalance: { ...a.colorBalance, [zone]: { ...a.colorBalance[zone], ...patch } } };
}

function balanceEdit(a: Adjustments, balance: number): Adjustments {
  return { ...a, colorBalance: { ...a.colorBalance, balance } };
}

/** The one slider wiring every Grade control shares: live writes, the linear
 *  viewport preview while dragging, and one commit per gesture. */
function sliderFor(update: (a: Adjustments, value: number) => Adjustments) {
  return {
    onChange: (value: number) => setAdjustments((a) => update(a, value), { full: false }),
    onPreview: (value: number, at: number) => previewLinearAdjustment((a) => update(a, value), at),
    onCommit: (value: number) => commitLinearAdjustment((a) => update(a, value)),
  };
}

function zoneSlider(zone: ColorZoneKey, key: keyof ColorZone) {
  return sliderFor((a, value) => {
    const patch: Partial<ColorZone> = key === 'hue' ? { hue: value }
      : key === 'saturation' ? { saturation: value } : { luminance: value };
    return zoneEdit(a, zone, patch);
  });
}

function neutralBalance() {
  const zone = (): ColorZone => ({ hue: 0, saturation: 0, luminance: 0 });
  return { master: zone(), shadows: zone(), midtones: zone(), highlights: zone(), balance: 0 };
}

const ToneWheel = memo(function ToneWheel({ zone, value, label, wheelLabel }: {
  zone: ToneZone; value: ColorZone; label: string; wheelLabel: string;
}) {
  return (
    <div className="color-balance-wheel" data-zone={zone}>
      <HueWheel
        zone={value}
        testId={`wheel-${zone}`}
        label={wheelLabel}
        onChange={(patch, coalesce) =>
          setAdjustments((a) => zoneEdit(a, zone, patch), { full: false, ...(coalesce ? { coalesce: true } : {}) })}
        onCommit={commitAdjustments}
      />
      <span className="caption">{label}</span>
    </div>
  );
});

export function ColorBalanceSection() {
  const cb = useSession((s) => shownAdjustments(s).colorBalance);
  const zoneCaption = (label: string) => <span className="caption" title={label}>{label}</span>;

  return (
    <Section
      id="colorbalance"
      title={t('sectionColorBalance')}
      help={t('colorBalance.help')}
      onReset={() => setAdjustments((q) => ({ ...q, colorBalance: neutralBalance() }))}
      resetHelp={t('helpReset')}
    >
      <div className="color-balance-wheels" data-testid="color-balance-wheels">
        {TONE_ZONES.map((zone) => {
          // The label is a prop (not read inside the memoised wheel) so a
          // language change re-renders all three captions and aria-labels.
          const label = ZONE_LABEL[zone]();
          return (
            <ToneWheel
              key={zone}
              zone={zone}
              value={cb[zone]}
              label={label}
              wheelLabel={t('colorBalance.wheelLabel', { zone: label })}
            />
          );
        })}
      </div>
      <ScrubSlider
        label={t('colorBalance.balance')}
        value={cb.balance}
        range={[-COLOR_BALANCE_RANGE, COLOR_BALANCE_RANGE]}
        snap={5}
        format={signed(0)}
        testId="wheel-balance"
        {...sliderFor(balanceEdit)}
      />
      <div className="color-balance-grid" data-testid="color-balance-sliders">
        {zoneCaption(t('colorBalance.saturationShort'))}
        {TONE_ZONES.map((zone) => (
          <ScrubSlider
            key={zone}
            label={`${ZONE_LABEL[zone]()} ${t('exposureSaturation')}`}
            value={cb[zone].saturation}
            range={[0, 1]}
            snap={0.05}
            testId={`wheel-${zone}-saturation`}
            {...zoneSlider(zone, 'saturation')}
          />
        ))}
        {zoneCaption(t('colorBalance.luminanceShort'))}
        {TONE_ZONES.map((zone) => (
          <ScrubSlider
            key={zone}
            label={`${ZONE_LABEL[zone]()} ${t('gradeTab.luminance')}`}
            value={cb[zone].luminance}
            range={[-1, 1]}
            snap={0.05}
            format={signed(2)}
            testId={`wheel-${zone}-luminance`}
            {...zoneSlider(zone, 'luminance')}
          />
        ))}
      </div>
      <div className="color-balance-master" data-testid="color-balance-master">
        <span className="caption">{t('gradeTab.master')}</span>
        <div className="color-balance-grid">
          {zoneCaption(t('gradeTab.hue'))}
          <ScrubSlider
            label={`${t('gradeTab.master')} ${t('gradeTab.hue')}`}
            value={cb.master.hue}
            range={[0, 360]}
            snap={15}
            format={(v) => v.toFixed(0) + '°'}
            gradient={HUE_GRADIENT}
            testId="master-hue"
            {...zoneSlider('master', 'hue')}
          />
          {zoneCaption(t('colorBalance.saturationShort'))}
          <ScrubSlider
            label={`${t('gradeTab.master')} ${t('exposureSaturation')}`}
            value={cb.master.saturation}
            range={[0, 1]}
            snap={0.05}
            testId="master-saturation"
            {...zoneSlider('master', 'saturation')}
          />
          {zoneCaption(t('colorBalance.luminanceShort'))}
          <ScrubSlider
            label={`${t('gradeTab.master')} ${t('gradeTab.luminance')}`}
            value={cb.master.luminance}
            range={[-1, 1]}
            snap={0.05}
            format={signed(2)}
            testId="master-luminance"
            {...zoneSlider('master', 'luminance')}
          />
        </div>
      </div>
    </Section>
  );
}
