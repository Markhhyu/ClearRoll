import { ADJUSTMENTS_DEFAULT } from '@shared/adjustments';
import { GEOMETRY_DEFAULT, type Point, type Size } from '@shared/geometry';
import { isPairPath } from '@shared/pair';
import type { DisplaySpace, HelloResult, ViewportROI } from '@shared/protocol';
import { DEFAULT_PROCESS_VERSION } from '@shared/sidecar';
import { isRawPath } from '@shared/whiteBalance';
import type { HostPort } from '../ports/host';

// Cap each returned tile at 16 MiB of RGBA8. Native open can still decode
// the entire source, so a review never starts one on hover or navigation.
const MAX_EDGE = 2048;

export function supportsReviewDetail(hello: HelloResult | null, path: string): boolean {
  return !isPairPath(path) && hello?.capabilities?.raw_navigation_v2 === true &&
    hello.view_options?.includes('viewport_roi') === true && hello.view_options.includes('no_film') &&
    hello.process_versions?.includes(DEFAULT_PROCESS_VERSION) === true &&
    ['open', 'render_view', 'cancel', 'close'].every(method => hello.methods?.includes(method));
}

/** Both host images have already been turned to camera orientation.
 * Invert object-fit: contain, excluding the empty bars around the preview. */
export function previewPoint(preview: Size, box: Size, click: Point): Point | null {
  const scale = Math.min(box.width / preview.width, box.height / preview.height);
  const x = .5 + (click.x - box.width / 2) / (preview.width * scale);
  const y = .5 + (click.y - box.height / 2) / (preview.height * scale);
  return x >= 0 && x < 1 && y >= 0 && y < 1 ? { x, y } : null;
}

/** viewport is measured in device pixels. The edge of the photo can
 * shift the tile, but can never change the zoom or extend it off-image. */
export function reviewRegion(source: Size, viewport: Size, point: Point): ViewportROI {
  const width = Math.min(source.width, viewport.width, MAX_EDGE);
  const height = Math.min(source.height, viewport.height, MAX_EDGE);
  const origin = (length: number, span: number, position: number) =>
    Math.max(0, Math.min(length - span, Math.round(length * position - span / 2)));
  return { x: origin(source.width, width, point.x), y: origin(source.height, height, point.y), width, height };
}

interface DetailRequest {
  path: string;
  preview: Size;
  point: Point;
  viewport: Size;
  display: DisplaySpace;
  signal: AbortSignal;
  // Session names can be reused after a host restart.
  sameHost: () => boolean;
}

type DetailHost = Pick<HostPort, 'open' | 'renderView' | 'cancel' | 'close'>;
let generation = 0;
let drained = Promise.resolve();

/** Only one temporary decode at a time, even in a six-photo survey.
 * A cancelled request in the queue will never open its source. */
export function readReviewDetail(host: DetailHost, request: DetailRequest) {
  const result = drained.then(() => readTile(host, request));
  drained = result.then(() => {}, () => {});
  return result;
}

async function readTile(host: DetailHost, request: DetailRequest) {
  const { path, preview, point, viewport, display, signal, sameHost } = request;
  if (signal.aborted || !sameHost()) return null;
  const id = ++generation;
  let session = '';
  let progress = 'library-detail-open-' + id;
  const cancel = () => {
    if (sameHost()) void host.cancel(session, progress).catch(() => {});
  };
  signal.addEventListener('abort', cancel, { once: true });
  try {
    // Inspect the original with default decoding, independently of any
    // editor session, unsaved changes, sidecar, film, crop or retouching.
    const opened = await host.open(path, {}, isRawPath(path) ? { half_size: false } : undefined,
      DEFAULT_PROCESS_VERSION, progress);
    session = opened.session;
    if (signal.aborted || !sameHost()) return null;
    if (!session || opened.full_resolution !== true || opened.process_version !== DEFAULT_PROCESS_VERSION ||
        ![opened.width, opened.height].every(n => Number.isSafeInteger(n) && n > 0 && n <= 65536))
      throw new Error('No full-resolution source');
    // An embedded preview can have a different camera crop. Allow rounded
    // thumbnail dimensions, but never infer an unrelated framing.
    if (Math.abs(preview.width * opened.height / (preview.height * opened.width) - 1) > .01)
      throw new Error('Preview and source framing differ');
    const region = reviewRegion(opened, viewport, point);
    progress = 'library-detail-render-' + id;
    const image = await host.renderView(session, 'full', {
      viewport_roi: region, geometry: GEOMETRY_DEFAULT, adjustments: ADJUSTMENTS_DEFAULT,
      no_film: true, display, long_edge: 0, format: 'rgba8', cache_display_frame: false,
      generation: id, progress_id: progress, process_version: DEFAULT_PROCESS_VERSION,
    });
    if (signal.aborted || !sameHost()) return null;
    // Host.renderView also checks the echoed region and generation.
    if (image.tier !== 'full' || image.format !== 'rgba8' ||
        image.nativeSize?.width !== opened.width || image.nativeSize.height !== opened.height ||
        image.width !== region.width || image.height !== region.height || image.data.byteLength !== region.width * region.height * 4)
      throw new Error('Mismatched native tile');
    return { image, region };
  } finally {
    signal.removeEventListener('abort', cancel);
    if (session && sameHost()) await host.close(session);
  }
}
