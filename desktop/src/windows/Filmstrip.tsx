// Filmstrip.tsx — one cell per frame (`Panels/Filmstrip.swift`). Each shows
// the **whole** photograph, turned and flipped, with the outside of the crop
// under an 82 % mask (Capture One's behaviour; ARCHITECTURE §7.7): the live
// geometry for the open frame, the saved one for the rest.
//
// Click opens (and collapses the picked set); Ctrl/Cmd-click toggles one
// frame in the set and leaves the canvas where it is.

import { memo, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import * as ContextMenu from '@radix-ui/react-context-menu';
import { ChevronLeft, ChevronRight } from '../controls/icons';
import { click, moveFrame, removeFrames, saveFrameOrder, selectRelative, sessionStore, useSession } from '../state/session';
import { installFrameDrag } from './frameDrag';
import { thumbs } from '../state/thumbs';
import { type Geometry, GEOMETRY_DEFAULT } from '@shared/geometry';
import { thumbnailGeometryPlan } from '@shared/surfaces';
import { localizedName, t } from '../i18n';
import messages from '../../../assets/i18n/groupReview.json';
import { platform } from '../platform';
import { setColorLabel, setFlag, setRating, useLibrary } from '../state/library';
import { flowStore, stripReview, useFlow } from '../state/photoFlow';
import { ReviewControls, ReviewedBadge } from './GroupReview';
import { type FrameMark, frameMatchesMark } from '@shared/filmstripFilter';
import type { ColorLabel, Flag, Rating } from '@shared/catalog';

export function Filmstrip() {
  const frames = useSession((s) => s.frames);
  const selection = useSession((s) => s.selection);
  const picked = useSession((s) => s.picked);
  const live = useSession((s) => s.sidecar.geometry);
  const saved = useSession((s) => s.savedGeometry);
  const batch = useSession((s) => s.batchExporting);
  const strip = useRef<HTMLDivElement>(null);
  const flow = useFlow(s => s);
  const { filter, members } = flow;
  const source = flow.source?.path;
  const setFilter = (next: typeof filter) => flowStore.setState({ filter: next });
  const catalogEntries = useLibrary((s) => s.catalog.entries);
  const marks = useMemo(() => {
    const map = new Map<string, FrameMark>();
    for (const entry of catalogEntries) map.set(entry.path.toLowerCase(), { rating: entry.rating, flag: entry.flag, label: entry.label });
    return map;
  }, [catalogEntries]);
  const shown = useMemo(
    () => frames.filter((f) => frameMatchesMark(marks.get(f.path.toLowerCase()), filter)),
    [frames, marks, filter],
  );
  const markedPaths = useMemo(() => {
    const active = new Set(source ? members : picked);
    return shown.filter(f => active.has(f.path)).map(f => f.path);
  }, [shown, source, members, picked]);
  const marksInView = useMemo(() => new Set(markedPaths), [markedPaths]);
  const review = useMemo(() => flow.source ? stripReview(selection, shown.map(f => f.path), flow) : null,
    [selection, shown, flow]);
  const reviewed = useMemo(() => new Set(review?.done), [review]);
  // Windowed rendering: only the visible cells and a small overscan mount.
  // Widths are learned when a cell first draws; an unmeasured cell uses an
  // estimate, so a roll never needs 1,000 canvases to open.
  const [widths, setWidths] = useState(() => new Map<string, number>());
  // The review panel can take space from the current cell. Recheck it
  // once when the panel appears, never on a mark or thumbnail measurement.
  const reviewing = !!review;
  const scrolledSelection = useRef<{ path: string; reviewing: boolean } | null>(null);
  const [scrollLeft, setScrollLeft] = useState(0);
  const [viewport, setViewport] = useState(0);
  // One subscription serves the whole strip; each cell memoizes on its URL.
  useSyncExternalStore((subscribe) => thumbs.onChange(subscribe), thumbVersion);
  const recordWidth = useCallback((path: string, width: number) => {
    if (!(width > 0)) return;
    setWidths((previous) => {
      const current = previous.get(path);
      if (current !== undefined && Math.abs(current - width) < 0.5) return previous;
      const next = new Map(previous);
      next.set(path, width);
      return next;
    });
  }, []);
  const offsets = useMemo(() => {
    const next = new Array<number>(shown.length + 1);
    next[0] = 0;
    for (let i = 0; i < shown.length; i += 1) {
      next[i + 1] = next[i]! + (widths.get(shown[i]!.path) ?? ESTIMATED_CELL_W) + CELL_GAP;
    }
    return next;
  }, [shown, widths]);
  const range = useMemo(
    () => filmstripWindow(offsets, scrollLeft, viewport, OVERSCAN),
    [offsets, scrollLeft, viewport],
  );
  const visible = useMemo(
    () => shown.slice(range.start, range.end),
    [shown, range.start, range.end],
  );
  useEffect(() => {
    const root = strip.current;
    if (!root) return;
    const wheel = (event: WheelEvent) => {
      if (event.ctrlKey) return; // Leave touchpad pinch gestures alone.
      const delta = Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY;
      if (!delta) return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? root.clientWidth : 1;
      // Browse the roll without opening a frame or letting the page scroll.
      event.preventDefault();
      event.stopPropagation();
      root.scrollLeft += delta * unit;
    };
    root.addEventListener('wheel', wheel, { passive: false });
    return () => root.removeEventListener('wheel', wheel);
  }, []);
  useEffect(() => strip.current ? installFrameDrag(strip.current, {
    enabled: () => !sessionStore.getState().batchExporting,
    reorder: moveFrame,
    save: saveFrameOrder,
  }) : undefined, []);
  // Scroll and width drive the window; the strip never queries the DOM for
  // every cell (an unmeasured one costs only its estimate until it draws).
  useEffect(() => {
    const el = strip.current;
    if (!el) return;
    const sync = () => { setScrollLeft(el.scrollLeft); setViewport(el.clientWidth); };
    sync();
    el.addEventListener('scroll', sync, { passive: true });
    const resize = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(sync) : null;
    resize?.observe(el);
    window.addEventListener('resize', sync);
    return () => {
      el.removeEventListener('scroll', sync);
      resize?.disconnect();
      window.removeEventListener('resize', sync);
    };
  }, []);
  // Declare the visible window as the only eligible filmstrip work, and ask
  // for those thumbnails in the same turn so the first paint has a queue.
  useEffect(() => {
    const paths = visible.map((frame) => frame.path);
    thumbs.setFilmstripPaths(paths);
    for (const path of paths) thumbs.get(path, 'filmstrip');
  }, [visible]);
  useEffect(() => () => thumbs.setFilmstripPaths([]), []);
  useEffect(() => {
    const el = strip.current;
    if (!el || !selection) { scrolledSelection.current = null; return; }
    const previous = scrolledSelection.current;
    scrolledSelection.current = { path: selection, reviewing };
    if (previous?.path === selection && (!reviewing || previous.reviewing)) return;
    const index = shown.findIndex((frame) => frame.path === selection);
    if (index < 0) return;
    const left = offsets[index]!;
    const width = widths.get(selection) ?? ESTIMATED_CELL_W;
    const right = left + width;
    if (left < el.scrollLeft || right > el.scrollLeft + el.clientWidth) {
      el.scrollLeft = Math.max(0, left - Math.max(0, (el.clientWidth - width) / 2));
    }
  }, [selection, shown, offsets, widths, reviewing]);
  return (
    <div className="filmstrip" data-testid="filmstrip">
      <div className="filmstrip-filter" data-testid="filmstrip-filter">
        <select
          value={filter.ratingMin}
          onChange={(e) => setFilter({ ...filter, ratingMin: Number(e.target.value) as Rating })}
          title={t('filmstrip.minimumRating')}
          data-testid="filmstrip-rating-filter"
        >
          {([0, 1, 2, 3, 4, 5] as Rating[]).map((r) => <option key={r} value={r}>{r === 0 ? t('filmstrip.any') : `${r}★+`}</option>)}
        </select>
        <select
          value={filter.flag}
          onChange={(e) => setFilter({ ...filter, flag: e.target.value as Flag | 'all' })}
          title={t('filmstrip.flag')}
          data-testid="filmstrip-flag-filter"
        >
          <option value="all">{t('filmstrip.anyFlag')}</option>
          <option value="pick">{t('filmstrip.pick')}</option>
          <option value="reject">{t('filmstrip.reject')}</option>
          <option value="none">{t('filmstrip.unflagged')}</option>
        </select>
        <select
          value={filter.label}
          onChange={(e) => setFilter({ ...filter, label: e.target.value as ColorLabel | 'all' })}
          title={t('filmstrip.colourLabel')}
          data-testid="filmstrip-label-filter"
        >
          <option value="all">{t('filmstrip.anyLabel')}</option>
          <option value="red">{t('curveRed')}</option>
          <option value="yellow">{t('leftRail.yellow')}</option>
          <option value="green">{t('curveGreen')}</option>
          <option value="blue">{t('curveBlue')}</option>
          <option value="purple">{t('filmstrip.purple')}</option>
          <option value="none">{t('filmstrip.noLabel')}</option>
        </select>
      </div>
      <button className="strip-chevron" onClick={() => selectRelative(-1)} disabled={batch} aria-label="Previous">
        <ChevronLeft />
      </button>
      <div className="filmstrip-cells" ref={strip}>
        {/* Real spacer elements, not padding: a box with 12,000 px of padding
            cannot shrink, which would make the strip as wide as the whole roll. */}
        {range.start > 0 && <div style={{ flex: 'none', width: Math.max(0, (offsets[range.start] ?? 0) - CELL_GAP) }} />}

        {frames.length === 0 && <span className="caption">{t('statusEmptyFilmstrip')}</span>}
        {frames.length > 0 && shown.length === 0 && <span className="caption">{t('filmstrip.noFramesMatchTheFilmstripFilter')}</span>}
        {visible.map((f) => {
          const active = f.path === selection;
          const marked = marksInView.has(f.path);
          const checked = reviewed.has(f.path);
          return (
            <ContextMenu.Root key={f.path} modal={false}>
              <ContextMenu.Trigger asChild disabled={batch}>
                <div
                  className={'thumb' + (active ? ' open' : '') + (marked ? ' picked' : '')}
                  role="button" aria-label={f.name} tabIndex={active ? 0 : -1}
                  onClick={(e) => click(f.path, e.ctrlKey || e.metaKey)}
                  onKeyDown={(e) => {
                    if (e.key !== 'Enter' && e.key !== ' ') return;
                    e.preventDefault();
                    e.stopPropagation();
                    click(f.path, e.ctrlKey || e.metaKey);
                  }}
                  draggable={false}
                  style={{ touchAction: 'none', width: widths.get(f.path) ?? ESTIMATED_CELL_W }}
                  title={checked ? f.name + ' · ' + localizedName(messages.reviewed) : f.name}
                  aria-description={checked ? localizedName(messages.reviewed) : undefined}
                  data-reviewed={checked || undefined}
                  data-path={f.path}
                >
                  <ThumbView
                    path={f.path}
                    url={thumbs.get(f.path, 'filmstrip')}
                    geometry={active ? live : (saved[f.path] ?? GEOMETRY_DEFAULT)}
                    onSize={recordWidth}
                  />
                  <MarkBadges mark={marks.get(f.path.toLowerCase())} />
                  {source === f.path ? <span className="flow-badge">{t('flow.source')}</span>
                    : source && marked && <span className="flow-badge" aria-label={t('flow.target')}>✓</span>}
                  {checked && <ReviewedBadge />}
                  <span className="thumb-name">{f.name}</span>
                </div>
              </ContextMenu.Trigger>
              {!batch && <FilmstripMenu path={f.path} targets={!source && marked ? markedPaths : [f.path]} />}
            </ContextMenu.Root>
          );
        })}
        {range.end < shown.length && (
          <div style={{ flex: 'none', width: Math.max(0, (offsets[shown.length] ?? 0) - (offsets[range.end] ?? 0) - CELL_GAP) }} />
        )}
      </div>
      <button className="strip-chevron" onClick={() => selectRelative(1)} disabled={batch} aria-label="Next">
        <ChevronRight />
      </button>
      {review && <ReviewControls progress={review} />}
    </div>
  );
}

function FilmstripMenu({ path, targets }: { path: string; targets: string[] }) {
  return (
    <ContextMenu.Portal>
      <ContextMenu.Content className="menu photo-context-menu filmstrip-menu" data-testid="filmstrip-menu" sideOffset={4}
        onKeyDown={(event) => event.stopPropagation()}>
        <ContextMenu.Group className="menu-row filmstrip-mark-row" aria-label={t('filmstrip.rating')}>
          {([1, 2, 3, 4, 5] as Rating[]).map((r) => (
            <ContextMenu.Item key={r} className="filmstrip-mark" aria-label={t(r > 1 ? 'filmstrip.stars' : 'filmstrip.oneStar', { rating: r })}
              data-testid={`filmstrip-rating-${r}`} onSelect={() => { void setRating(r, targets); }}>{'★'.repeat(r)}</ContextMenu.Item>
          ))}
          <ContextMenu.Item className="filmstrip-mark" aria-label={t('filmstrip.clearRating')}
            data-testid="filmstrip-rating-0" onSelect={() => { void setRating(0, targets); }}>0</ContextMenu.Item>
        </ContextMenu.Group>
        <ContextMenu.Group className="menu-row filmstrip-mark-row" aria-label={t('filmstrip.flag')}>
          {( ['pick', 'reject', 'none'] as Flag[]).map((f) => (
            <ContextMenu.Item key={f} className={'filmstrip-mark' + (f === 'pick' ? ' is-pick' : f === 'reject' ? ' is-reject' : '')}
              data-testid={`filmstrip-flag-${f}`} onSelect={() => { void setFlag(f, targets); }}>
              {f === 'pick' ? t('filmstrip.pick') : f === 'reject' ? t('filmstrip.reject') : t('filmstrip.unflag')}
            </ContextMenu.Item>
          ))}
        </ContextMenu.Group>
        <ContextMenu.Group className="menu-row filmstrip-mark-row" aria-label={t('filmstrip.colourLabel')}>
          {( ['red', 'yellow', 'green', 'blue', 'purple', 'none'] as ColorLabel[]).map((c) => (
            <ContextMenu.Item key={c} className={'filmstrip-mark filmstrip-swatch' + (c === 'none' ? ' is-none' : ` is-${c}`)}
              aria-label={t(c === 'none' ? 'filmstrip.noLabel' : `filmstrip.color.${c}`)}
              data-testid={`filmstrip-label-${c}`} onSelect={() => { void setColorLabel(c, targets); }} />
          ))}
        </ContextMenu.Group>
        <ContextMenu.Separator className="menu-sep" />
        <ContextMenu.Item className="menu-item" onSelect={() => { void removeFrames(targets); }}>
          {targets.length > 1 ? t('filmstrip.removePhotosFromTheRoll', { value: targets.length }) : t('filmstrip.removeFromTheRoll')}
        </ContextMenu.Item>
        <ContextMenu.Item className="menu-item" onSelect={() => { void platform().reveal(path); }}>{t('exportPage.showInFolder')}</ContextMenu.Item>
      </ContextMenu.Content>
    </ContextMenu.Portal>
  );
}

function MarkBadges({ mark }: { mark?: FrameMark }) {
  if (!mark) return null;
  const stars = mark.rating > 0 ? '★'.repeat(mark.rating) : '';
  if (!stars && mark.flag === 'none' && mark.label === 'none') return null;
  return (
    <span className="thumb-badges">
      {stars && <span className="thumb-badge-stars">{stars}</span>}
      {mark.flag !== 'none' && <span className={`thumb-badge-flag is-${mark.flag}`}>{mark.flag === 'pick' ? '⚑' : '✕'}</span>}
      {mark.label !== 'none' && <span className={`thumb-badge-dot is-${mark.label}`} />}
    </span>
  );
}

let version = 0;
thumbs.onChange(() => version++);
const thumbVersion = () => version;

const CELL_H = 104;
const CELL_GAP = 10;
/** An unmeasured cell's guess. Measured cells report their real width after
 *  the first draw, so the estimate only affects the initial scrollbar. */
const ESTIMATED_CELL_W = 130;
const OVERSCAN = 3;

/** Index window for a variable-width row. `offsets[i]` is the left edge of
 *  cell i; the last entry is the row width plus one trailing gap. Widths of
 *  unmeasured cells are already the estimate, so this is pure arithmetic and
 *  never touches the DOM. */
export function filmstripWindow(
  offsets: readonly number[],
  scrollLeft: number,
  viewport: number,
  overscan: number,
): { start: number; end: number } {
  const count = Math.max(0, offsets.length - 1);
  if (count === 0) return { start: 0, end: 0 };
  const lower = (value: number) => {
    let lo = 0;
    let hi = offsets.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (offsets[mid]! < value) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  };
  const first = Math.max(0, Math.min(count - 1, lower(scrollLeft + 1) - 1));
  const last = Math.max(first + 1, Math.min(count, lower(scrollLeft + Math.max(0, viewport)) + 1));
  return { start: Math.max(0, first - overscan), end: Math.min(count, last + overscan) };
}

/** One cell's picture. Pure: the caller supplies the URL and owns the
 *  subscription, so a strip of N cells has one listener rather than N. */
export const ThumbView = memo(function ThumbView({ path, url, geometry, height = CELL_H, onSize }: {
  path: string; url: string | null; geometry: Geometry; height?: number;
  onSize?: (path: string, width: number) => void;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  useEffect(() => {
    setImg(null);
    if (!url) return;
    const i = new Image();
    i.onload = () => setImg(i);
    i.src = url;
    return () => { i.onload = null; };
  }, [url]);
  useEffect(() => {
    const c = ref.current;
    if (!c || !img) return;
    const plan = thumbnailGeometryPlan(thumbs.isFilmCanvas(path) ? GEOMETRY_DEFAULT : geometry, { width: img.naturalWidth, height: img.naturalHeight }, height);
    c.width = plan.width;
    c.height = plan.height;
    const ctx = c.getContext('2d')!;
    ctx.setTransform(...plan.imageTransform);
    ctx.drawImage(img, 0, 0);
    if (plan.cropPolygon) {
      // Darken outside the crop: whole cell minus the crop polygon.
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.fillStyle = 'rgba(45,45,44,0.82)';
      ctx.beginPath();
      ctx.rect(0, 0, plan.width, plan.height);
      const pts = plan.cropPolygon;
      ctx.moveTo(pts[0]!.x, pts[0]!.y);
      for (const p of pts.slice(1)) ctx.lineTo(p.x, p.y);
      ctx.closePath();
      ctx.fill('evenodd');
    }
    onSize?.(path, plan.width);
  }, [img, geometry, height, path, onSize]);
  if (!url) return <div className="placeholder" />;
  return <canvas ref={ref} data-loaded={img ? '1' : undefined} />;
});

/** A self-subscribing cell for surfaces outside the strip (export grid, collage). */
export function Thumb({ path, geometry, height = CELL_H, source = 'general' }: {
  path: string; geometry: Geometry; height?: number; source?: 'general' | 'filmstrip';
}) {
  useSyncExternalStore((cb) => thumbs.onChange(cb), thumbVersion);
  return <ThumbView path={path} url={thumbs.get(path, source)} geometry={geometry} height={height} />;
}
