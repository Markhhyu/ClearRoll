// RetouchOverlay.tsx — low-latency 2D canvas object removal brush overlay in source coordinates.
//
// Painting stays entirely off the React/Zustand hot path: pointermove updates
// the GPU-composited cursor ring via direct DOM transform and draws only the
// incremental segment onto an opaque-ink canvas (with CSS opacity on the canvas
// element so overlapping strokes stay uniform and erasers use destination-out).
// The decimated stroke is committed to sessionStore once on pointerup.

import { useEffect, useLayoutEffect, useRef } from 'react';
import { outputSize, type Geometry, type Size } from '@shared/geometry';
import { canvasNormToSourceNorm, isSampledRetouch, sourceNormToCanvasNorm, type RetouchStroke } from '@shared/retouch';
import { clamp } from '@shared/params';
import {
  applyRetouchDraft,
  commitRetouchDraftStroke,
  sessionStore,
  updateRetouchDraft,
  useSession,
} from '../state/session';
import { libraryStore } from '../state/library';
import { useI18n } from '../i18n';

const MAX_CANVAS_BACKING_EDGE = 4096;

interface ActiveStroke {
  points: [number, number][];
  lastCanvasX: number;
  lastCanvasY: number;
  radius: number;
  erase: boolean;
  strokeWidthPx: number;
}

function drawStrokeOnCtx(
  ctx: CanvasRenderingContext2D,
  points: readonly [number, number][],
  strokeWidthPx: number,
  erase: boolean,
  inkColor: string,
  geometry: Geometry,
  sourceSize: Size,
  width: number,
  height: number,
): void {
  if (!points.length) return;
  ctx.save();
  ctx.globalCompositeOperation = erase ? 'destination-out' : 'source-over';
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.lineWidth = strokeWidthPx;
  ctx.strokeStyle = erase ? '#000000' : inkColor;
  ctx.fillStyle = erase ? '#000000' : inkColor;
  if (points.length === 1) {
    const c = sourceNormToCanvasNorm({ x: points[0]![0], y: points[0]![1] }, geometry, sourceSize);
    ctx.beginPath();
    ctx.arc(c.x * width, c.y * height, strokeWidthPx * 0.5, 0, Math.PI * 2);
    ctx.fill();
  } else {
    ctx.beginPath();
    for (let j = 0; j < points.length; j++) {
      const c = sourceNormToCanvasNorm({ x: points[j]![0], y: points[j]![1] }, geometry, sourceSize);
      const px = c.x * width;
      const py = c.y * height;
      if (j === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.stroke();
  }
  ctx.restore();
}

export function RetouchOverlay({
  left,
  top,
  width,
  height,
  viewportWidth,
  viewportHeight,
  geometry,
  sourceSize,
}: {
  left: number;
  top: number;
  width: number;
  height: number;
  viewportWidth?: number;
  viewportHeight?: number;
  geometry: Geometry;
  sourceSize: Size;
}) {
  const { t } = useI18n();
  const draft = useSession((s) => s.retouchDraft);
  const busy = useSession((s) => s.retouchBusy);
  const highlightId = useSession((s) => s.retouchHighlightId);
  const committedOps = useSession((s) => s.sidecar.retouch);

  const rootRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const cursorRef = useRef<HTMLDivElement>(null);
  const rectRef = useRef<{ left: number; top: number; width: number; height: number } | null>(null);
  const lastPointerRef = useRef<{ x: number; y: number } | null>(null);
  const activeRef = useRef<ActiveStroke | null>(null);

  const outPx = outputSize(geometry, sourceSize);
  const canvasToSrcScale = width / Math.max(1, outPx.width);
  const shortSideSrc = Math.min(sourceSize.width, sourceSize.height);
  const strokeWidthPx = (radius: number) => Math.max(3, radius * shortSideSrc * canvasToSrcScale * 2);

  // Clip the 2D backing canvas to the visible viewport intersection so 400% zoom
  // never allocates a 24000x16000 backing store (which fails Chromium's surface cap).
  const vw = viewportWidth != null && viewportWidth > 0 ? viewportWidth : width;
  const vh = viewportHeight != null && viewportHeight > 0 ? viewportHeight : height;
  const visLeft = Math.max(0, left);
  const visTop = Math.max(0, top);
  const visRight = Math.min(vw, left + width);
  const visBottom = Math.min(vh, top + height);
  const canvasOffsetX = visLeft - left;
  const canvasOffsetY = visTop - top;
  const canvasCssW = Math.max(1, visRight - visLeft);
  const canvasCssH = Math.max(1, visBottom - visTop);

  const backingMetrics = () => {
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const rawW = canvasCssW * dpr;
    const rawH = canvasCssH * dpr;
    const capScale = Math.min(1, MAX_CANVAS_BACKING_EDGE / Math.max(1, rawW, rawH));
    const cw = Math.max(1, Math.round(rawW * capScale));
    const ch = Math.max(1, Math.round(rawH * capScale));
    return { cw, ch, scaleX: cw / canvasCssW, scaleY: ch / canvasCssH };
  };

  const cursorRadiusPx = Math.max(2, strokeWidthPx(draft.radius) / 2);
  const highlightedOp = highlightId ? committedOps?.find((o) => o.id === highlightId) : null;
  const isSmart = draft.mode === 'smart';
  const sampled = isSampledRetouch(draft.mode);
  const pickingSource = sampled && (draft.pickSource || !draft.source);
  const anchor = sampled && draft.source
    ? sourceNormToCanvasNorm({ x: draft.source[0], y: draft.source[1] }, geometry, sourceSize)
    : null;
  const inkSolidColor = isSmart ? '#a855f7' : '#ef4444';
  const inkOpacity = isSmart ? 0.52 : 0.55;
  const cursorColor = isSmart ? 'rgba(192, 132, 252, 0.95)' : 'rgba(248, 113, 113, 0.95)';
  const positiveStrokes = draft.strokes.filter((s) => !s.erase).length;
  const modeLabel = pickingSource
    ? t('retouchOverlay.clickToPickSource')
    : sampled ? t(draft.mode === 'heal' ? 'retouchOverlay.healBrush' : 'retouchOverlay.cloneBrush')
      : isSmart ? t('retouchOverlay.smartErase') : t('retouchOverlay.fastErase');
  const countLabel = positiveStrokes > 0
    ? ` · ${t(positiveStrokes === 1 ? 'retouchOverlay.oneStroke' : 'retouchOverlay.strokes', { strokes: positiveStrokes })}`
    : '';
  const eraserLabel = draft.erase ? ` · ${t('retouchOverlay.eraser')}` : '';

  const positionCursor = (x: number, y: number, radiusPx: number) => {
    const el = cursorRef.current;
    if (!el) return;
    el.style.opacity = '1';
    el.style.transform = `translate3d(${(x - radiusPx).toFixed(1)}px, ${(y - radiusPx).toFixed(1)}px, 0)`;
  };

  // Invalidate cached bounding rect whenever overlay layout changes.
  useLayoutEffect(() => {
    rectRef.current = null;
  }, [left, top, width, height]);

  // Keep cursor circle centred immediately if radius changes via `[` / `]` or slider.
  useLayoutEffect(() => {
    const pos = lastPointerRef.current;
    if (pos) positionCursor(pos.x, pos.y, cursorRadiusPx);
  }, [cursorRadiusPx]);

  // Redraw committed draft strokes onto the viewport-clipped DPR-scaled 2D canvas
  // whenever committed strokes, geometry, mode tint, or visible rect changes.
  const redrawCommitted = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const { cw, ch, scaleX, scaleY } = backingMetrics();
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, cw, ch);
    ctx.setTransform(scaleX, 0, 0, scaleY, -canvasOffsetX * scaleX, -canvasOffsetY * scaleY);
    for (const stroke of draft.strokes) {
      drawStrokeOnCtx(
        ctx,
        stroke.points,
        strokeWidthPx(stroke.radius),
        !!stroke.erase,
        inkSolidColor,
        geometry,
        sourceSize,
        width,
        height,
      );
    }
  };

  useLayoutEffect(() => {
    redrawCommitted();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft.strokes, inkSolidColor, geometry, sourceSize, width, height, canvasOffsetX, canvasOffsetY, canvasCssW, canvasCssH]);

  // Register retouch-specific shortcuts (`[`, `]`, `Enter`); `Escape` is owned
  // by windows/keys.ts so open dialogs always dismiss before retouch draft.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (libraryStore.getState().open) return;
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)) return;
      const state = sessionStore.getState();
      if (state.exportOpen || state.settingsOpen || state.aboutOpen || state.shortcutsOpen || state.historyOpen || state.batchExporting) return;
      const d = state.retouchDraft;
      if (e.key === '[') {
        e.preventDefault();
        updateRetouchDraft({ radius: clamp(d.radius - 0.005, 0.005, 0.2) });
      } else if (e.key === ']') {
        e.preventDefault();
        updateRetouchDraft({ radius: clamp(d.radius + 0.005, 0.005, 0.2) });
      } else if (e.key === 'Enter' && !state.retouchBusy && d.strokes.some((s) => !s.erase)) {
        e.preventDefault();
        void applyRetouchDraft();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const readRect = (el: HTMLDivElement) => {
    if (!rectRef.current) {
      const r = el.getBoundingClientRect();
      rectRef.current = { left: r.left, top: r.top, width: Math.max(1, r.width), height: Math.max(1, r.height) };
    }
    return rectRef.current;
  };

  const clientToCanvas = (clientX: number, clientY: number, el: HTMLDivElement) => {
    const rect = readRect(el);
    return {
      x: clamp(clientX - rect.left, 0, width),
      y: clamp(clientY - rect.top, 0, height),
      rect,
    };
  };

  const canvasToSource = (x: number, y: number, rectW: number, rectH: number): [number, number] => {
    const mapped = canvasNormToSourceNorm(
      { x: clamp(x / Math.max(1, rectW), 0, 1), y: clamp(y / Math.max(1, rectH), 0, 1) },
      geometry,
      sourceSize,
    );
    return [mapped.x, mapped.y];
  };

  const drawSegment = (x0: number, y0: number, x1: number, y1: number, stroke: ActiveStroke, isDot = false) => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!ctx) return;
    const { scaleX, scaleY } = backingMetrics();
    ctx.save();
    ctx.setTransform(scaleX, 0, 0, scaleY, -canvasOffsetX * scaleX, -canvasOffsetY * scaleY);
    ctx.globalCompositeOperation = stroke.erase ? 'destination-out' : 'source-over';
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.lineWidth = stroke.strokeWidthPx;
    ctx.strokeStyle = stroke.erase ? '#000000' : inkSolidColor;
    ctx.fillStyle = stroke.erase ? '#000000' : inkSolidColor;
    if (isDot) {
      ctx.beginPath();
      ctx.arc(x0, y0, stroke.strokeWidthPx * 0.5, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.moveTo(x0, y0);
      ctx.lineTo(x1, y1);
      ctx.stroke();
    }
    ctx.restore();
  };

  const appendSample = (clientX: number, clientY: number, el: HTMLDivElement, force = false) => {
    const active = activeRef.current;
    if (!active) return;
    const { x, y, rect } = clientToCanvas(clientX, clientY, el);
    const minDist = Math.max(2, Math.min(6, active.strokeWidthPx * 0.12));
    const dx = x - active.lastCanvasX;
    const dy = y - active.lastCanvasY;
    const dist2 = dx * dx + dy * dy;
    if (!force && dist2 < minDist * minDist) return;
    if (dist2 > 0.01) {
      drawSegment(active.lastCanvasX, active.lastCanvasY, x, y, active);
      active.lastCanvasX = x;
      active.lastCanvasY = y;
      active.points.push(canvasToSource(x, y, rect.width, rect.height));
    }
  };

  const toHighlightPathD = (points: [number, number][]) =>
    points
      .map(([sx, sy], j) => {
        const c = sourceNormToCanvasNorm({ x: sx, y: sy }, geometry, sourceSize);
        return `${j ? 'L' : 'M'}${(c.x * width).toFixed(1)} ${(c.y * height).toFixed(1)}`;
      })
      .join(' ');

  return (
    <div
      ref={rootRef}
      data-testid="retouch-overlay"
      aria-label={t('retouchOverlay.retouchBrushCanvasOverlay')}
      style={{
        position: 'absolute',
        left,
        top,
        width,
        height,
        cursor: pickingSource ? 'crosshair' : 'none',
        pointerEvents: busy ? 'none' : 'auto',
        touchAction: 'none',
      }}
      onPointerEnter={(event) => {
        rectRef.current = null;
        const { x, y } = clientToCanvas(event.clientX, event.clientY, event.currentTarget);
        lastPointerRef.current = { x, y };
        positionCursor(x, y, cursorRadiusPx);
      }}
      onPointerDown={(event) => {
        if (event.button !== 0 || busy) return;
        event.stopPropagation();
        rectRef.current = null;
        const { x, y, rect } = clientToCanvas(event.clientX, event.clientY, event.currentTarget);
        lastPointerRef.current = { x, y };
        positionCursor(x, y, cursorRadiusPx);
        const startPt = canvasToSource(x, y, rect.width, rect.height);
        if (pickingSource) {
          updateRetouchDraft({ source: startPt, pickSource: false });
          return;
        }
        event.currentTarget.setPointerCapture?.(event.pointerId);
        const sw = strokeWidthPx(draft.radius);
        const stroke: ActiveStroke = {
          points: [startPt],
          lastCanvasX: x,
          lastCanvasY: y,
          radius: draft.radius,
          erase: draft.erase,
          strokeWidthPx: sw,
        };
        activeRef.current = stroke;
        drawSegment(x, y, x, y, stroke, true);
      }}
      onPointerMove={(event) => {
        const el = event.currentTarget;
        const { x, y } = clientToCanvas(event.clientX, event.clientY, el);
        lastPointerRef.current = { x, y };
        positionCursor(x, y, cursorRadiusPx);
        if (!activeRef.current || busy) return;
        event.stopPropagation();
        const coalesced = typeof event.nativeEvent.getCoalescedEvents === 'function'
          ? event.nativeEvent.getCoalescedEvents()
          : null;
        if (coalesced && coalesced.length > 0) {
          for (const sample of coalesced) {
            appendSample(sample.clientX, sample.clientY, el, false);
          }
        } else {
          appendSample(event.clientX, event.clientY, el, false);
        }
      }}
      onPointerUp={(event) => {
        const active = activeRef.current;
        if (!active) return;
        event.stopPropagation();
        appendSample(event.clientX, event.clientY, event.currentTarget, true);
        activeRef.current = null;
        const committed: RetouchStroke = {
          points: active.points,
          radius: active.radius,
          ...(active.erase ? { erase: true } : {}),
        };
        commitRetouchDraftStroke(committed);
      }}
      onPointerLeave={() => {
        lastPointerRef.current = null;
        if (cursorRef.current) cursorRef.current.style.opacity = '0';
      }}
      onPointerCancel={() => {
        if (!activeRef.current) return;
        activeRef.current = null;
        redrawCommitted();
      }}
      onLostPointerCapture={() => {
        const active = activeRef.current;
        if (!active) return;
        activeRef.current = null;
        if (active.points.length > 0) {
          commitRetouchDraftStroke({
            points: active.points,
            radius: active.radius,
            ...(active.erase ? { erase: true } : {}),
          });
        } else {
          redrawCommitted();
        }
      }}
    >
      <div
        data-testid="retouch-mode-badge"
        className={`retouch-mode-badge ${isSmart ? 'is-smart' : 'is-fast'}`}
      >
        {`${modeLabel}${countLabel}${eraserLabel}`}
      </div>
      <canvas
        ref={canvasRef}
        data-testid="retouch-canvas"
        aria-hidden="true"
        style={{
          position: 'absolute',
          left: canvasOffsetX,
          top: canvasOffsetY,
          width: canvasCssW,
          height: canvasCssH,
          pointerEvents: 'none',
          opacity: inkOpacity,
        }}
      />
      {anchor && anchor.x >= 0 && anchor.x <= 1 && anchor.y >= 0 && anchor.y <= 1 && (
        <span
          data-testid="retouch-source-anchor"
          aria-hidden="true"
          style={{
            position: 'absolute',
            left: anchor.x * width,
            top: anchor.y * height,
            transform: 'translate(-50%, -50%)',
            color: 'white',
            textShadow: '0 0 3px black, 0 0 3px black',
            pointerEvents: 'none',
          }}
        >
          ⊕
        </span>
      )}
      {highlightedOp && (
        <svg width="100%" height="100%" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} aria-hidden="true">
          {highlightedOp.strokes.map((stroke, i) => {
            if (!stroke.points.length || stroke.erase) return null;
            return (
              <path
                key={`hl-${i}`}
                d={toHighlightPathD(stroke.points)}
                fill="none"
                stroke="rgba(251, 191, 36, 0.72)"
                strokeWidth={strokeWidthPx(stroke.radius)}
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeDasharray="6 4"
              />
            );
          })}
        </svg>
      )}
      <div
        ref={cursorRef}
        data-testid="retouch-cursor"
        aria-hidden="true"
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          width: cursorRadiusPx * 2,
          height: cursorRadiusPx * 2,
          borderRadius: '50%',
          border: `1.5px ${draft.erase ? 'dashed #ffffff' : `solid ${cursorColor}`}`,
          boxSizing: 'border-box',
          pointerEvents: 'none',
          opacity: 0,
          visibility: pickingSource ? 'hidden' : undefined,
          willChange: 'transform',
        }}
      />
    </div>
  );
}
