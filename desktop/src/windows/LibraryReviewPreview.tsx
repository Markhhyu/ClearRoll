import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { CatalogEntry } from '@shared/catalog';
import { isRawPath } from '@shared/whiteBalance';
import { paintOutput } from '../image/colorSpace';
import { t } from '../i18n';
import { hostPort, type HostImage } from '../ports/host';
import { useLibrary } from '../state/library';

const REVIEW_EDGE = 1600;

/** Mount with the entry path as key so selection changes cannot show old pixels. */
export function LibraryReviewPreview({ entry }: { entry: CatalogEntry }) {
  const thumb = useLibrary((state) => state.thumbs[entry.path]);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [preview, setPreview] = useState<HostImage>();
  const [ready, setReady] = useState(false);
  const [unavailable, setUnavailable] = useState(false);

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
  }, [entry.path]);

  useLayoutEffect(() => {
    if (!preview || !canvas.current) return;
    if (paintOutput(canvas.current, preview)) setReady(true);
    else setUnavailable(true);
  }, [preview]);

  return (
    <div className="library-review-picture" data-testid="library-review-preview" data-quality={ready ? 'preview' : thumb ? 'cached' : 'empty'}>
      {!ready && thumb && <img src={thumb} alt={entry.name} draggable={false} />}
      <canvas ref={canvas} aria-label={entry.name} role="img" hidden={!ready} />
      {!thumb && !ready && (
        <span role="status">{unavailable ? t('libraryReviewPreview.previewUnavailable') : t('libraryReviewPreview.loadingPreview')}</span>
      )}
    </div>
  );
}
