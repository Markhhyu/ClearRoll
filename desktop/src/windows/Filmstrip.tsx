// Filmstrip.tsx — one cell per frame (`Panels/Filmstrip.swift`). Each shows
// the **whole** photograph, turned and flipped, with the outside of the crop
// under an 82 % mask (Capture One's behaviour; ARCHITECTURE §7.7): the live
// geometry for the open frame, the saved one for the rest.
//
// Click opens (and collapses the picked set); Ctrl/Cmd-click toggles one
// frame in the set and leaves the canvas where it is.

import { memo, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { ChevronLeft, ChevronRight } from '../controls/icons';
import { click, moveFrame, removeFrames, saveFrameOrder, selectRelative, sessionStore, useSession } from '../state/session';
import { installFrameDrag } from './frameDrag';
import { thumbs } from '../state/thumbs';
import { type Geometry, GEOMETRY_DEFAULT } from '@shared/geometry';
import { thumbnailGeometryPlan } from '@shared/surfaces';
import { t, tz } from '../i18n';
import { platform } from '../platform';
import { setColorLabel, setFlag, setRating, useLibrary } from '../state/library';
import { FILMSTRIP_FILTER_DEFAULT, type FilmstripFilter, type FrameMark, frameMatchesMark } from '@shared/filmstripFilter';
import type { ColorLabel, Flag, Rating } from '@shared/catalog';

export function Filmstrip() {
  const frames = useSession((s) => s.frames);
  const selection = useSession((s) => s.selection);
  const picked = useSession((s) => s.picked);
  const live = useSession((s) => s.sidecar.geometry);
  const saved = useSession((s) => s.savedGeometry);
  const batch = useSession((s) => s.batchExporting);
  const strip = useRef<HTMLDivElement>(null);
  const [filter, setFilter] = useState<FilmstripFilter>(FILMSTRIP_FILTER_DEFAULT);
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
  // Windowed rendering: only the visible cells and a small overscan mount.
  // Widths are learned when a cell first draws; an unmeasured cell uses an
  // estimate, so a roll never needs 1,000 canvases to open.
  const [widths, setWidths] = useState(() => new Map<string, number>());
  // Width measurement re-renders the strip; only a selection change may scroll it.
  const scrolledSelection = useRef<string | null>(null);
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
  const [menu, setMenu] = useState<{ path: string; x: number; y: number } | null>(null);
  const menuEl = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(null);
    // Capture, so a press anywhere else closes the menu before it is handled;
    // a press on the menu itself must reach its item.
    const press = (e: PointerEvent) => { if (!menuEl.current?.contains(e.target as Node)) close(); };
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') close(); };
    document.addEventListener('pointerdown', press, true);
    document.addEventListener('keydown', key, true);
    window.addEventListener('blur', close);
    return () => {
      document.removeEventListener('pointerdown', press, true);
      document.removeEventListener('keydown', key, true);
      window.removeEventListener('blur', close);
    };
  }, [menu]);
  // Right-click on a picked frame addresses the whole picked set.
  const targets = menu ? (picked.includes(menu.path) && picked.length > 1 ? picked : [menu.path]) : [];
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
    if (scrolledSelection.current === selection) return;
    scrolledSelection.current = selection;
    const index = shown.findIndex((frame) => frame.path === selection);
    if (index < 0) return;
    const left = offsets[index]!;
    const width = widths.get(selection) ?? ESTIMATED_CELL_W;
    const right = left + width;
    if (left < el.scrollLeft || right > el.scrollLeft + el.clientWidth) {
      el.scrollLeft = Math.max(0, left - Math.max(0, (el.clientWidth - width) / 2));
    }
  }, [selection, shown, offsets, widths]);
  return (
    <div className="filmstrip" data-testid="filmstrip">
      <div className="filmstrip-filter" data-testid="filmstrip-filter">
        <select
          value={filter.ratingMin}
          onChange={(e) => setFilter({ ...filter, ratingMin: Number(e.target.value) as Rating })}
          title={tz('Minimum rating', '最低星级')}
          data-testid="filmstrip-rating-filter"
        >
          {([0, 1, 2, 3, 4, 5] as Rating[]).map((r) => <option key={r} value={r}>{r === 0 ? tz('Any', '不限') : `${r}★+`}</option>)}
        </select>
        <select
          value={filter.flag}
          onChange={(e) => setFilter({ ...filter, flag: e.target.value as Flag | 'all' })}
          title={tz('Flag', '旗标')}
          data-testid="filmstrip-flag-filter"
        >
          <option value="all">{tz('Any flag', '旗标不限')}</option>
          <option value="pick">{tz('Pick', '保留')}</option>
          <option value="reject">{tz('Reject', '废弃')}</option>
          <option value="none">{tz('Unflagged', '无旗标')}</option>
        </select>
        <select
          value={filter.label}
          onChange={(e) => setFilter({ ...filter, label: e.target.value as ColorLabel | 'all' })}
          title={tz('Colour label', '颜色标签')}
          data-testid="filmstrip-label-filter"
        >
          <option value="all">{tz('Any label', '颜色不限')}</option>
          <option value="red">{tz('Red', '红')}</option>
          <option value="yellow">{tz('Yellow', '黄')}</option>
          <option value="green">{tz('Green', '绿')}</option>
          <option value="blue">{tz('Blue', '蓝')}</option>
          <option value="purple">{tz('Purple', '紫')}</option>
          <option value="none">{tz('No label', '无颜色')}</option>
        </select>
      </div>
      <button className="strip-chevron" onClick={() => selectRelative(-1)} disabled={batch} aria-label="Previous">
        <ChevronLeft />
      </button>
      <div className="filmstrip-cells" ref={strip}>
        {/* Real spacer elements, not padding: a box with 12,000 px of padding
            cannot shrink, which would make the strip as wide as the whole roll. */}
        {range.start > 0 && <div style={{ flex: 'none', width: Math.max(0, (offsets[range.start] ?? 0) - CELL_GAP) }} />}

        {frames.length === 0 && <span className="caption">{t('statusEmptyFilmstrip').replace('⌘O', 'Ctrl+O')}</span>}
        {frames.length > 0 && shown.length === 0 && <span className="caption">{tz('No frames match the filmstrip filter.', '没有符合胶片条筛选的照片。')}</span>}
        {visible.map((f) => (
          <div
            key={f.path}
            className={'thumb' + (f.path === selection ? ' open' : '') + (picked.includes(f.path) ? ' picked' : '')}
            onClick={(e) => click(f.path, e.ctrlKey || e.metaKey)}
            onContextMenu={(e) => {
              if (batch) return;
              e.preventDefault();
              const r = e.currentTarget.closest('.filmstrip')?.getBoundingClientRect();
              setMenu({ path: f.path, x: e.clientX - (r?.left ?? 0), y: e.clientY - (r?.top ?? 0) });
            }}
            draggable={false}
            style={{ touchAction: 'none', width: widths.get(f.path) ?? ESTIMATED_CELL_W }}
            title={f.name}
            data-path={f.path}
          >
            <ThumbView
              path={f.path}
              url={thumbs.get(f.path, 'filmstrip')}
              geometry={f.path === selection ? live : (saved[f.path] ?? GEOMETRY_DEFAULT)}
              onSize={recordWidth}
            />
            <MarkBadges mark={marks.get(f.path.toLowerCase())} />
            <span className="thumb-name">{f.name}</span>
          </div>
        ))}
        {range.end < shown.length && (
          <div style={{ flex: 'none', width: Math.max(0, (offsets[shown.length] ?? 0) - (offsets[range.end] ?? 0) - CELL_GAP) }} />
        )}
      </div>
      <button className="strip-chevron" onClick={() => selectRelative(1)} disabled={batch} aria-label="Next">
        <ChevronRight />
      </button>
      {menu && <div ref={menuEl} role="menu" className="menu pair-context filmstrip-menu" style={{ left: menu.x, top: menu.y }} data-testid="filmstrip-menu">
        <div className="menu-row filmstrip-mark-row" role="group" aria-label={tz('Rating', '星级')}>
          {([1, 2, 3, 4, 5] as Rating[]).map((r) => (
            <button key={r} role="menuitem" className="filmstrip-mark" title={tz(`${r} star${r > 1 ? 's' : ''}`, `${r} 星`)}
              data-testid={`filmstrip-rating-${r}`} onClick={() => { void setRating(r, targets); setMenu(null); }}>{'★'.repeat(r)}</button>
          ))}
          <button role="menuitem" className="filmstrip-mark" title={tz('Clear rating', '清除星级')}
            data-testid="filmstrip-rating-0" onClick={() => { void setRating(0, targets); setMenu(null); }}>0</button>
        </div>
        <div className="menu-row filmstrip-mark-row" role="group" aria-label={tz('Flag', '旗标')}>
          {( ['pick', 'reject', 'none'] as Flag[]).map((f) => (
            <button key={f} role="menuitem" className={'filmstrip-mark' + (f === 'pick' ? ' is-pick' : f === 'reject' ? ' is-reject' : '')}
              data-testid={`filmstrip-flag-${f}`} onClick={() => { void setFlag(f, targets); setMenu(null); }}>
              {f === 'pick' ? tz('Pick', '保留') : f === 'reject' ? tz('Reject', '废弃') : tz('Unflag', '无旗标')}
            </button>
          ))}
        </div>
        <div className="menu-row filmstrip-mark-row" role="group" aria-label={tz('Colour label', '颜色标签')}>
          {( ['red', 'yellow', 'green', 'blue', 'purple', 'none'] as ColorLabel[]).map((c) => (
            <button key={c} role="menuitem" className={'filmstrip-mark filmstrip-swatch' + (c === 'none' ? ' is-none' : ` is-${c}`)}
              title={c === 'none' ? tz('No label', '无颜色') : tz(c, { red: '红', yellow: '黄', green: '绿', blue: '蓝', purple: '紫' }[c])}
              data-testid={`filmstrip-label-${c}`} onClick={() => { void setColorLabel(c, targets); setMenu(null); }} />
          ))}
        </div>
        <div className="menu-sep" />
        <button role="menuitem" onClick={() => { void removeFrames(targets); setMenu(null); }}>
          {targets.length > 1 ? tz(`Remove ${targets.length} photos from the roll`, `从工作台移除 ${targets.length} 张照片`) : tz('Remove from the roll', '从工作台移除')}
        </button>
        <button role="menuitem" onClick={() => { void platform().reveal(menu.path); setMenu(null); }}>{tz('Show in folder', '在文件夹中显示')}</button>
      </div>}
    </div>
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
