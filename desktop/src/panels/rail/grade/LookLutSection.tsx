import { useEffect, useRef, useState } from 'react';
import type { Adjustments, LookPin } from '@shared/adjustments';
import { sidecarProcessVersion } from '@shared/sidecar';
import { PillMenu, ScrubSlider, Section } from '../../../controls/controls';
import { t } from '../../../i18n';
import { packPort, type InstalledPack } from '../../../ports/packs';
import {
  commitLinearAdjustment, previewLinearAdjustment, sessionStore, setAdjustments, useSession,
} from '../../../state/session';

const keyOf = (pin: Pick<LookPin, 'id' | 'version'>) => pin.id + '@' + pin.version;

function choices(packs: InstalledPack[]) {
  return packs.flatMap((pack) => {
    if (pack.kind !== 'lut' || !pack.active || pack.disabled || pack.blocked || pack.outOfRange) return [];
    return (pack.installed ?? []).filter((v) => v.source?.kind === 'repository').map(({ version }) => ({
      id: pack.id, version, label: (pack.name || pack.id) + ' · ' + version,
    }));
  });
}

function strength(a: Adjustments, value: number): Adjustments {
  return a.lookLut ? { ...a, lookLut: { ...a.lookLut, strength: Math.round(value) } } : a;
}

export function LookLutSection() {
  const eligible = useSession((s) => !!s.selection && (!s.pair || s.pairLayer === 'film') &&
    sidecarProcessVersion(s.sidecar) === 2);
  const settings = useSession((s) => s.settingsOpen);
  const pin = useSession((s) => s.sidecar.adjustments.lookLut);
  const [items, setItems] = useState<ReturnType<typeof choices> | null>(null);
  const [error, setError] = useState(false);
  const [pending, setPending] = useState(false);
  const turn = useRef(0);
  const invalidate = () => { turn.current++; };
  const selection = useSession((s) => s.selection);
  useEffect(() => {
    let live = true;
    setItems(null);
    setError(false);
    setPending(false);
    if (eligible && !settings) {
      void packPort().list().then(({ packs }) => {
        if (live) setItems(choices(packs));
      }).catch(() => {
        if (live) { setItems([]); setError(true); }
      });
    }
    return () => { live = false; invalidate(); };
  }, [eligible, settings, selection]);

  if (!eligible || !items) return null;
  const value = pin ? keyOf(pin) : '';
  const missing = pin && !items.some((item) => keyOf(item) === value);
  const clear = () => {
    invalidate();
    setPending(false);
    setError(false);
    setAdjustments((a) => ({ ...a, lookLut: undefined }));
  };
  const choose = async (key: string) => {
    if (!key) return clear();
    const item = items.find((p) => keyOf(p) === key);
    if (!item) return;
    const token = ++turn.current;
    const { id, version } = item;
    const before = sessionStore.getState().sidecar;
    setPending(true);
    setError(false);
    try {
      const table = await packPort().lut({ id, version });
      if (turn.current !== token || sessionStore.getState().sidecar !== before) return;
      if ([table.input, table.output].some((space) => space === 'cineon' || space === 'log3')) {
        setError(true);
        return;
      }
      setAdjustments((a) => ({ ...a, lookLut: { id, version, strength: a.lookLut?.strength ?? 100 } }));
    } catch {
      if (turn.current === token) setError(true);
    } finally {
      if (turn.current === token) setPending(false);
    }
  };

  return (
    <Section id="look-lut" title={t('gradeTab.lookTitle')} onReset={clear} resetHelp={t('helpReset')} resetEnabled={!!pin}>
      <PillMenu fill scrollable value={value} testId="look-lut-select"
        disabled={pending || (!items.length && !pin)}
        options={[{ value: '', label: t('gradeTab.lookNone') },
          ...items.map((item) => ({ value: keyOf(item), label: item.label }))]}
        onChange={(key) => void choose(key)} />
      {error || missing
        ? <p className="caption" role="alert">{t('gradeTab.lookUnavailable')}</p>
        : !items.length && <p className="caption">{t('gradeTab.lookInstall')}</p>}
      {pin && <ScrubSlider label={t('gradeTab.lookStrength')} testId="look-lut-strength"
        value={pin.strength} range={[0, 100]} snap={1} format={(v) => Math.round(v) + '%'}
        onChange={(v) => setAdjustments((a) => strength(a, v), { full: false })}
        onPreview={(v, at) => previewLinearAdjustment((a) => strength(a, v), at)}
        onCommit={(v) => commitLinearAdjustment((a) => strength(a, v))} />}
    </Section>
  );
}
