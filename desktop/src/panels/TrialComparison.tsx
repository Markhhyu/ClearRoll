import { useLayoutEffect, useRef, useState, type MouseEvent, type PointerEvent, type ReactNode } from 'react';
import type { Point, Size } from '@shared/geometry';
import { clamp } from '@shared/params';
import type { ViewportROI } from '@shared/protocol';
import { t } from '../i18n';
import { paintOutput } from '../image/colorSpace';
import { trialPoint, trialRegion, type Tiles, type TrialPair, type TrialSample } from './trialDetail';
import './trialDetail.css';

export function TrialImage({ sample, inspection }: { sample?: TrialSample; inspection?: Point | null }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    if (ref.current && sample && !('error' in sample)) paintOutput(ref.current, sample);
  }, [sample]);
  if (!sample) return <span role="status">{t('filmTrials.preparing')}</span>;
  if ('error' in sample) return <span className="trial-error" title={sample.error}>{sample.error}</span>;
  return <canvas ref={ref} style={inspection ? {
    transform: 'scale(2)',
    transformOrigin: inspection.x * 100 + '% ' + inspection.y * 100 + '%',
  } : undefined} />;
}

function measure(stage: HTMLElement) {
  const [left, right] = stage.querySelectorAll<HTMLElement>('.trial-image');
  if (!left || !right) return null;
  const a = left.getBoundingClientRect(), b = right.getBoundingClientRect();
  const ratio = window.devicePixelRatio;
  const width = Math.floor(Math.min(a.width, b.width) * ratio);
  const height = Math.floor(Math.min(a.height, b.height) * ratio);
  return width > 0 && height > 0 ? { width, height, ratio } : null;
}

export interface TrialDetail {
  pair: TrialPair;
  point: Point;
  viewport: Size & { ratio: number };
  region: ViewportROI;
  result: 'pending' | 'failed' | Tiles;
}

interface Panel {
  sample?: TrialSample;
  label: string;
}

export function TrialComparison({ panels, pair, detail, change, children }: {
  panels: [Panel, Panel];
  pair: TrialPair | null;
  detail: TrialDetail | null;
  change: (value: TrialDetail | null) => void;
  children: ReactNode;
}) {
  const stage = useRef<HTMLDivElement>(null);
  const [inspection, inspect] = useState<Point | null>(null);
  const pending = detail?.result === 'pending';
  const failed = detail?.result === 'failed';
  const native = detail && typeof detail.result === 'object';

  useLayoutEffect(() => {
    const node = stage.current;
    if (!node || !detail || detail.result === 'failed') return;
    const { viewport, result, region } = detail;
    const { ratio } = viewport;
    const layout = () => {
      const size = measure(node);
      if (!size || size.ratio !== ratio || size.width !== viewport.width || size.height !== viewport.height) {
        change(null);
        return false;
      }
      return true;
    };
    if (!layout()) return;
    // Paint both canvases in one layout pass. If either fails, restore both
    // live previews before the browser displays the new status.
    if (result !== 'pending') {
      try {
        const canvases = node.querySelectorAll('canvas');
        for (const index of [0, 1] as const) {
          const canvas = canvases[index]!;
          const box = canvas.parentElement!.getBoundingClientRect();
          const left = Math.round((box.left + box.width / 2) * ratio - region.width / 2) / ratio;
          const top = Math.round((box.top + box.height / 2) * ratio - region.height / 2) / ratio;
          canvas.style.left = left - box.left + 'px';
          canvas.style.top = top - box.top + 'px';
          if (!paintOutput(canvas, result[index])) throw Error('Trial canvas unavailable');
        }
      } catch {
        change({ ...detail, result: 'failed' });
        return;
      }
    }
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(layout);
    node.querySelectorAll('.trial-image').forEach(panel => observer?.observe(panel));
    const scale = window.matchMedia?.('(resolution: ' + ratio + 'dppx)');
    scale?.addEventListener('change', layout);
    window.addEventListener('resize', layout);
    return () => {
      observer?.disconnect();
      scale?.removeEventListener('change', layout);
      window.removeEventListener('resize', layout);
    };
  }, [detail, change]);

  function toggle(event?: MouseEvent<HTMLDivElement>) {
    if (pending || native) { change(null); return; }
    if (!pair || !stage.current) return;
    const viewport = measure(stage.current);
    if (!viewport) return;
    const rect = event?.currentTarget.querySelector('canvas')?.getBoundingClientRect();
    const point = event ? rect && trialPoint(rect, event.clientX, event.clientY)
      : detail?.point ?? inspection ?? { x: .5, y: .5 };
    if (!point) return;
    inspect(null);
    change({ pair, point, viewport, region: trialRegion(pair.geometry, pair.source, viewport, point), result: 'pending' });
  }

  function moveInspection(event: PointerEvent<HTMLDivElement>) {
    if (!inspection) return;
    const viewport = event.currentTarget.getBoundingClientRect();
    const canvas = event.currentTarget.querySelector('canvas');
    if (!canvas?.clientWidth || !canvas.clientHeight) return;
    const x = event.clientX - viewport.left - (viewport.width - canvas.clientWidth) / 2;
    const y = event.clientY - viewport.top - (viewport.height - canvas.clientHeight) / 2;
    inspect({ x: clamp(x / canvas.clientWidth, 0, 1), y: clamp(y / canvas.clientHeight, 0, 1) });
  }

  const status = native ? t('exportPage.originalSize') + ' · 100%'
    : pending ? t('dialogs.preview') + ' · ' + t('exportPage.rendering') + '…'
    : failed ? t('dialogs.preview') + ' · ' + t('exportPage.originalSize') + ' · ' + t('packCards.unavailable')
    : t('dialogs.preview') + (inspection ? ' · 2×' : '');
  const action = native ? t('helpFit') : pending ? t('canvas.cancel') : failed ? t('libraryView.retry') : t('exportPage.originalSize');
  return <>
    <div className="trial-compare" ref={stage} data-quality={native ? 'native' : 'preview'} aria-busy={pending}>
      {panels.map(({ sample, label }, index) => <figure key={index}>
        <div className="trial-image" onPointerMove={moveInspection} onClick={pair ? toggle : undefined}
          data-inspect={native ? 'fit' : pending ? 'wait' : pair ? 'detail' : undefined}>
          {native && detail ? <canvas role="img" aria-label={label}
            data-region={[detail.region.x, detail.region.y, detail.region.width, detail.region.height].join(',')}
            style={{ width: detail.region.width / detail.viewport.ratio, height: detail.region.height / detail.viewport.ratio }} />
            : <TrialImage sample={sample} inspection={inspection} />}
        </div>
        <figcaption>{index ? 'B' : 'A'} · {label}</figcaption>
      </figure>)}
    </div>
    <div className="trial-tools trial-view-tools">
      {children}
      <span role="status" data-testid="film-trials-quality" className="trial-quality">{status}</span>
      <button type="button" className="btn" aria-pressed={inspection !== null}
        onClick={() => { change(null); inspect(inspection ? null : { x: .5, y: .5 }); }}>
        {t('filmTrials.inspectAt2')}
      </button>
      {pair && <button type="button" className="btn" data-testid="film-trials-detail" onClick={() => toggle()}
        title={detail ? action : t('filmTab.inspectGrainAt100')}>{action}</button>}
    </div>
  </>;
}
