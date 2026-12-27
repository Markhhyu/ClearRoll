import { type MouseEvent, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { CatalogEntry } from '@shared/catalog';
import type { ViewportROI } from '@shared/protocol';
import { isRawPath } from '@shared/whiteBalance';
import { paintOutput } from '../image/colorSpace';
import { t } from '../i18n';
import { hostPort, type HostImage } from '../ports/host';
import { useLibrary } from '../state/library';
import { sessionStore, useSession } from '../state/session';
import { previewPoint, readReviewDetail, supportsReviewDetail } from './reviewDetail';

const REVIEW_EDGE = 1600;

type Detail = { image: HostImage; region: ViewportROI; ratio: number; left: number; top: number };

export function LibraryReviewPreview({ entry }: { entry: CatalogEntry }) {
  // The catalog can replace a file under the same path during review.
  return <ReviewPicture key={JSON.stringify([entry.path, entry.size, entry.mtimeMs])} entry={entry} />;
}

function ReviewPicture({ entry }: { entry: CatalogEntry }) {
  const thumb = useLibrary((state) => state.thumbs[entry.path]);
  const hello = useSession((s) => s.hostState.phase === 'ready' ? s.hostState.hello : null);
  const display = useSession((s) => s.displaySpace);
  const blocked = useSession((s) => s.batchExporting || s.exportOpen || s.developing || s.redecoding ||
    s.subjectDetecting || s.retouchBusy);
  const plane = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [preview, setPreview] = useState<HostImage>();
  const [unavailable, setUnavailable] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [detail, setDetail] = useState<Detail | 'pending' | 'failed' | null>(null);
  const active = useRef<AbortController | null>(null);
  const lastPoint = useRef({ x: .5, y: .5 });
  const native = detail && typeof detail === 'object' ? detail : null;
  const pending = detail === 'pending';
  const supported = supportsReviewDetail(hello, entry.path);
  const image = native?.image ?? preview;

  useEffect(() => {
    let current = true;
    // Use the grid thumbnail immediately and coalesce fast arrow navigation.
    const timer = window.setTimeout(() => {
      void hostPort().thumbnail(entry.path, REVIEW_EDGE, isRawPath(entry.path)).then(
        (image) => { if (current) setPreview(image); },
        () => { if (current) setUnavailable(true); },
      );
    }, 70);
    return () => { current = false; window.clearTimeout(timer); };
  }, [entry.path, attempt]);

  useLayoutEffect(() => {
    if (!image || !canvas.current) return;
    try {
      if (paintOutput(canvas.current, image)) return;
    } catch { /* An invalid colour tag or payload must not leave a stale 100% label. */ }
    if (native) setDetail('failed');
    else { setPreview(undefined); setUnavailable(true); }
  }, [image, native]);

  function fit() {
    active.current?.abort();
    active.current = null;
    setDetail(null);
  }

  useLayoutEffect(() => {
    fit();
    return () => active.current?.abort();
  }, [hello, display, blocked]);

  // A device-pixel tile cannot follow a new panel size or display scale
  // by CSS stretching. Return to fit without scheduling another decode.
  useLayoutEffect(() => {
    const view = plane.current;
    if ((!pending && !native) || !view) return;
    const initial = view.getBoundingClientRect();
    const ratio = window.devicePixelRatio;
    const changed = () => {
      const rect = view.getBoundingClientRect();
      if (ratio !== window.devicePixelRatio || initial.width !== rect.width || initial.height !== rect.height) fit();
    };
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(changed);
    observer?.observe(view);
    const scale = window.matchMedia?.('(resolution: ' + ratio + 'dppx)');
    scale?.addEventListener('change', changed);
    window.addEventListener('resize', changed);
    return () => {
      observer?.disconnect();
      scale?.removeEventListener('change', changed);
      window.removeEventListener('resize', changed);
    };
  }, [pending, native]);

  function inspect(event?: MouseEvent<HTMLCanvasElement>) {
    if (native || pending) { fit(); return; }
    if (!preview || !plane.current || !supported || blocked || active.current) return;
    const rect = plane.current.getBoundingClientRect();
    const point = event ? previewPoint(preview, rect, { x: event.clientX - rect.left, y: event.clientY - rect.top })
      : detail === 'failed' ? lastPoint.current : { x: .5, y: .5 };
    const ratio = window.devicePixelRatio;
    const viewport = { width: Math.floor(rect.width * ratio), height: Math.floor(rect.height * ratio) };
    if (!point || viewport.width < 1 || viewport.height < 1) return;
    const controller = new AbortController();
    const sameHost = () => {
      const state = sessionStore.getState().hostState;
      return state.phase === 'ready' && state.hello === hello;
    };
    lastPoint.current = point;
    active.current = controller;
    setDetail('pending');
    void readReviewDetail(hostPort(), {
      path: entry.path, preview: { width: preview.width, height: preview.height },
      point, viewport, display, signal: controller.signal, sameHost,
    }).then((result) => {
      if (controller.signal.aborted || !result || !sameHost()) return;
      // A resize may precede its observer callback or a render may resolve before pending mounts.
      const current = plane.current?.getBoundingClientRect();
      if (!current || ratio !== window.devicePixelRatio || current.width !== rect.width || current.height !== rect.height) {
        fit();
        return;
      }
      // Align the tile origin as well as its dimensions to physical pixels.
      const left = Math.round((current.left + current.width / 2) * ratio - result.region.width / 2) / ratio - current.left;
      const top = Math.round((current.top + current.height / 2) * ratio - result.region.height / 2) / ratio - current.top;
      setDetail({ ...result, ratio, left, top });
    }).catch(() => {
      if (!controller.signal.aborted) setDetail('failed');
    }).finally(() => {
      if (active.current === controller) active.current = null;
    });
  }

  const action = native ? t('helpFit') : pending ? t('canvas.cancel')
    : detail === 'failed' ? t('libraryView.retry') : t('exportPage.originalSize');
  const label = native ? t('exportPage.originalSize') + ' · 100%'
    : !preview ? t(unavailable ? 'libraryReviewPreview.previewUnavailable' : 'libraryReviewPreview.loadingPreview')
    : pending ? t('dialogs.preview') + ' · ' + t('exportPage.rendering') + '…'
    : detail === 'failed' ? t('dialogs.preview') + ' · ' + t('exportPage.originalSize') + ' · ' + t('packCards.unavailable')
    : t('dialogs.preview') + ' · ' + preview.width + ' × ' + preview.height;

  return (
    <div className="library-review-picture" data-testid="library-review-preview"
      data-quality={native ? 'native' : preview ? 'preview' : thumb ? 'cached' : 'empty'} aria-busy={pending}>
      <div className="library-review-plane" ref={plane}>
        {!preview && thumb && <img src={thumb} alt={entry.name} draggable={false} />}
        <canvas key={image?.colorSpace} ref={canvas} aria-label={entry.name} role="img" hidden={!image}
          data-region={native ? [native.region.x, native.region.y, native.region.width, native.region.height].join(',') : undefined}
          className={native ? 'inspect-fit' : pending ? 'inspect-wait' : supported && !blocked ? 'inspect-original' : undefined}
          style={native ? { left: native.left, top: native.top, width: native.region.width / native.ratio, height: native.region.height / native.ratio } : undefined}
          onClick={inspect} />
      </div>
      <div className="library-review-controls">
        <span role="status" title={label}>{label}</span>
        {supported && preview && <button type="button" className="library-btn" disabled={blocked}
          data-testid="library-review-zoom" onClick={() => inspect()}>{action}</button>}
        {unavailable && <button type="button" className="library-btn"
          onClick={() => { setUnavailable(false); setAttempt((n) => n + 1); }}>{t('libraryView.retry')}</button>}
      </div>
    </div>
  );
}
