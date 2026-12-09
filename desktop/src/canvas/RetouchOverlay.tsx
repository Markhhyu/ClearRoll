// RetouchOverlay.tsx — low-latency 2D canvas object removal brush overlay in source coordinates.
//
// Painting stays entirely off the React/Zustand hot path: pointermove updates
// the GPU-composited cursor ring via direct DOM transform and draws only the
// incremental segment onto an opaque-ink canvas (with CSS opacity on the canvas
// element so overlapping strokes stay uniform and erasers use destination-out).
// The decimated stroke is committed to sessionStore once on pointerup.

import { useEffect, useLayoutEffect, useRef } from 'react';
import { outputSize, type Geometry, type Size } from '@shared/geometry';
import { canvasNormToSourceNorm, sourceNormToCanvasNorm, type RetouchStroke } from '@shared/retouch';
import { clamp } from '@shared/params';
import {
  applyRetouchDraft,
  clearRetouchDraft,
  commitRetouchDraftStroke,
  sessionStore,
  setRetouchActive,
  updateRetouchDraft,
  useSession,
} from '../state/session';
import { useI18n } from '../i18n';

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
  geometry,
  sourceSize,
}: {
  left: number;
  top: number;
  width: number;
  height: number;
  geometry: Geometry;
  sourceSize: Size;
}) {
  const { tz } = useI18n();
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

  const cursorRadiusPx = Math.max(2, strokeWidthPx(draft.radius) / 2);
  const highlightedOp = highlightId ? committedOps?.find((o) => o.id === highlightId) : null;
  const isSmart = draft.mode === 'smart';
  const inkSolidColor = isSmart ? '#a855f7' : '#ef4444';
  const inkOpacity = isSmart ? 0.52 : 0.55;
  const cursorColor = isSmart ? 'rgba(192, 132, 252, 0.95)' : 'rgba(248, 113, 113, 0.95)';
  const positiveStrokes = draft.strokes.filter((s) => !s.erase).length;
  const modeLabel = isSmart ? tz('Smart erase', '智能移除') : tz('Fast erase', '快速移除');
  const countLabel = positiveStrokes > 0
    ? ` · ${positiveStrokes} ${tz(positiveStrokes === 1 ? 'stroke' : 'strokes', '笔')}`
    : '';
  const eraserLabel = draft.erase ? ` · ${tz('Eraser', '橡皮擦')}` : '';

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

  // Redraw committed draft strokes onto the DPR-scaled 2D canvas whenever
  // committed strokes, geometry, mode tint, or viewport size changes.
  const redrawCommitted = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const cw = Math.max(1, Math.round(width * dpr));
    const ch = Math.max(1, Math.round(height * dpr));
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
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
  }, [draft.strokes, inkSolidColor, geometry, sourceSize, width, height]);

  // Register keyboard shortcuts once; read latest state from sessionStore on keypress.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return;
      const state = sessionStore.getState();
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
      } else if (e.key === 'Escape' && !state.retouchBusy) {
        e.preventDefault();
        if (d.strokes.length > 0) clearRetouchDraft();
        else setRetouchActive(false);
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
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.save();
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
      aria-label={tz('Retouch brush canvas overlay', '涂抹消除画布')}
      style={{
        position: 'absolute',
        left,
        top,
        width,
        height,
        cursor: 'none',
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
        event.currentTarget.setPointerCapture?.(event.pointerId);
        rectRef.current = null;
        const { x, y, rect } = clientToCanvas(event.clientX, event.clientY, event.currentTarget);
        lastPointerRef.current = { x, y };
        positionCursor(x, y, cursorRadiusPx);
        const startPt = canvasToSource(x, y, rect.width, rect.height);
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
    >
      <div
        data-testid="retouch-mode-badge"
        className={`retouch-mode-badge ${isSmart ? 'is-smart' : 'is-fast'}`}
      >
        {`${modeLabel}${countLabel}${eraserLabel}`}
      </div>
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        style={{
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          pointerEvents: 'none',
          opacity: inkOpacity,
        }}
      />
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
          willChange: 'transform',
        }}
      />
    </div>
  );
}
