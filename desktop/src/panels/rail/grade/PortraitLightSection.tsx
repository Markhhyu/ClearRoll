import { useState } from 'react';
import type { DisplayImage } from '@shared/displayImage';
import { faceBox, type Portrait, portraitLayers } from '@shared/portraitLight';
import { ScrubSlider, Section } from '../../../controls/controls';
import { t } from '../../../i18n';
import { PortraitBatchPanel } from './PortraitBatchPanel';
import { previewPortrait } from '../../../state/portraitLight';
import {
  canEditPhotoVariants, previewLiveGrade, sessionStore, type SessionState, setAdjustments, undoBoundary, useSession,
} from '../../../state/session';

type Frame = Pick<SessionState, 'sidecar' | 'selection' | 'engineSession'>;
type Trial = Awaited<ReturnType<typeof previewPortrait>>;
type Preview = Frame & { print: DisplayImage; url: string; result?: Trial; after?: string };
const ready = (s: SessionState) => canEditPhotoVariants(s) && !s.cropSnapshot && !s.comparing && !s.showingOriginal;
const matches = (s: Frame, a: Frame) =>
  s.selection === a.selection && s.engineSession === a.engineSession && s.sidecar === a.sidecar;
const percent = (v: number) => Math.round(v) + '%';
const row = { display: 'flex', gap: 4, flexWrap: 'wrap' } as const;

function thumbnail({ width, height, data }: DisplayImage) {
  const node = document.createElement('canvas');
  node.width = width;
  node.height = height;
  const ctx = node.getContext('2d');
  if (!ctx) throw new Error(t('portrait.error'));
  ctx.putImageData(new ImageData(new Uint8ClampedArray(data), width, height), 0, 0);
  return node.toDataURL();
}

export function PortraitLightSection() {
  const sidecar = useSession(s => s.sidecar);
  const selection = useSession(s => s.selection);
  const engineSession = useSession(s => s.engineSession);
  const active = useSession(ready);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [preview, setPreview] = useState<Preview>();
  const [before, setBefore] = useState(false);
  const [face, setFace] = useState<Portrait>({ x: 50, y: 34, width: 24, style: 'fresh', amount: 70, window: 'protect' });
  const frame = { sidecar, selection, engineSession };
  const current = preview && matches(frame, preview) ? preview : undefined;
  const box = current && faceBox(current.print, face);
  const result = current?.result;
  const disabled = pending || !active || !sidecar.adjustments.enabled;
  function validate() {
    const s = sessionStore.getState();
    if (!ready(s) || !matches(frame, s)) throw new Error(t('portrait.changed'));
  }
  function change(patch: Partial<Portrait>) {
    setFace(f => ({ ...f, ...patch }));
    setError('');
    setPreview(v => v && { ...v, result: undefined, after: undefined });
  }
  const options = { style: face.style, amount: face.amount, window: face.window };
  async function run(apply = false, automatic = false) {
    setPending(true);
    setError('');
    try {
      validate();
      if (automatic) {
        const print = current?.print ?? await previewLiveGrade(sidecar.adjustments);
        validate();
        const trial = await previewPortrait(sidecar.adjustments, print, options, validate);
        validate();
        setPreview({ ...frame, print, url: thumbnail(print), after: thumbnail(trial.image), result: trial });
        setBefore(false);
      } else if (!current) {
        const print = await previewLiveGrade(sidecar.adjustments);
        validate();
        setPreview({ ...frame, print, url: thumbnail(print) });
      } else if (apply && result) {
        undoBoundary();
        setAdjustments(() => result.next);
        setPreview(undefined);
      } else {
        const trial = await previewPortrait(sidecar.adjustments, current.print, face, validate);
        validate();
        setPreview({ ...current, after: thumbnail(trial.image), result: trial });
        setBefore(false);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : t('portrait.error'));
    } finally {
      setPending(false);
    }
  }
  return <Section id="portrait-light" title={t('portrait.title')} help={t('portrait.hint')}>
    <div style={{ display: 'grid', gap: 7, fontSize: 'var(--fs-body)', padding: '0 var(--row-inset) 8px' }}>
      <span>{t('portrait.mode')}</span>
      {current && box && <>
        {!result && <span>{t('portrait.hint')}</span>}
        <button type="button" disabled={disabled} aria-label={t('portrait.hint')} style={{
          position: 'relative', overflow: 'hidden', padding: 0, border: 0, width: '100%', cursor: 'crosshair',
        }} onClick={event => {
          const b = event.currentTarget.getBoundingClientRect();
          if (event.detail && b.width && b.height) change({
            x: Math.round(100 * (event.clientX - b.left) / b.width),
            y: Math.round(100 * (event.clientY - b.top) / b.height),
          });
        }}>
          <img alt="" draggable={false} src={result && !before ? current.after : current.url}
            style={{ display: 'block', width: '100%', height: 'auto' }} />
          {!result && <span style={{
            position: 'absolute', left: face.x + '%', top: face.y + '%', transform: 'translate(-50%,-50%)',
            width: box.rx * 200 + '%', height: box.ry * 200 + '%', borderRadius: '50%',
            border: '1px solid white', boxShadow: '0 0 0 1px #0008', pointerEvents: 'none',
          }} />}
        </button>
      </>}
        <div className="segmented" style={{ gridTemplateColumns: 'repeat(3,minmax(0,1fr))', padding: 0 }}>{(['fresh', 'natural', 'backlight'] as const).map(style =>
          <button type="button" key={style} className={style === face.style ? 'on' : ''}
            aria-pressed={face.style === style} disabled={disabled} onClick={() => change({ style })}>
            {t(`portrait.${style}`)}
          </button>)}</div>
        {current && !result && <ScrubSlider label={t('portrait.width')} range={[6, 95]} value={face.width} format={percent}
          disabled={disabled} onChange={v => change({ width: Math.round(v) })} />}
        <ScrubSlider label={t('portrait.amount')} range={[1, 100]} value={face.amount ?? 70} format={percent}
          disabled={disabled} onChange={v => change({ amount: Math.round(v) })} />
        <label><input type="checkbox" checked={face.window === 'protect'} disabled={disabled}
          onChange={e => change({ window: e.target.checked ? 'protect' : 'keep' })} /> {t('portrait.protect')}</label>
        {!!portraitLayers(sidecar.adjustments).length && <span>{t('portrait.replace')}</span>}
        {result && result.report.amount !== face.amount && <span>{t('portrait.softened')} {percent(result.report.amount)}</span>}
      <div style={row}>
        <button type="button" className="btn primary" disabled={disabled} data-testid="portrait-auto"
          onClick={() => void run(false, true)}>{t('portrait.auto')}</button>
        {result ? <>
          <button type="button" className="btn" onClick={() => setBefore(!before)}>{before ? t('portrait.after') : t('portrait.before')}</button>
          <button type="button" className="btn primary" disabled={disabled} onClick={() => void run(true)}>{t('portrait.apply')}</button>
        </> : <button type="button" className="btn" disabled={disabled} onClick={() => void run()}>
          {pending ? t('portrait.busy') : current ? t('portrait.preview') : t('portrait.load')}
        </button>}
      </div>
      {!sidecar.adjustments.enabled && <span>{t('portrait.disabled')}</span>}
      {error && <span role="alert">{error}</span>}
      <PortraitBatchPanel options={options} disabled={pending || !active} />
    </div>
  </Section>;
}
