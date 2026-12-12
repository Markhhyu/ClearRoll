// BrushMaskOverlay.tsx -- draw local-adjustment brush strokes over the canvas frame.
// Painting stays off the React/Zustand hot path: pointermove updates the brush
// cursor via direct DOM transform and draws incrementally onto a 2D <canvas>;
// the decimated stroke is committed to sessionStore once on pointerup.
import { useCallback, useEffect, useRef } from 'react';
import { beginGesture, setAdjustments } from '../state/session';
import { patchMaskLayer, type MaskBrushLayer, type MaskTarget } from '../state/masks';
import type { BrushStroke } from '@shared/localAdjust';

interface CachedRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

const DEFAULT_ACCENT = '#e3a961';
const SUBJECT_ERASE_INK = '#e05c5c';
const MAX_CANVAS_BACKING_EDGE = 4096;
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

export function BrushMaskOverlay({ layer, left, top, width, height, viewportWidth, viewportHeight, target = 'local', erase }: {
  layer: MaskBrushLayer; left: number; top: number; width: number; height: number;
  viewportWidth?: number; viewportHeight?: number;
  /** Which list a finished stroke commits into: a local grade or a dodge/burn layer. */
  target?: MaskTarget;
  /** Add/Subtract for a print-side dodge/burn layer, which stores no `brushErase`. */
  erase?: boolean;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const cursorRef = useRef<HTMLDivElement | null>(null);
  const rectRef = useRef<CachedRect | null>(null);
  const accentRef = useRef<string>(DEFAULT_ACCENT);

  const drawingRef = useRef(false);
  const pointerIdRef = useRef<number | null>(null);
  const activeStrokeRef = useRef<BrushStroke | null>(null);
  const lastCanvasPtRef = useRef<{ x: number; y: number } | null>(null);
  const lastCursorRef = useRef<{ x: number; y: number } | null>(null);

  const isSubjectRefine = layer.kind === 'subject';
  const radius = Math.min(
    0.5,
    Math.max(0.0005, isSubjectRefine ? (layer.brushRadius ?? 0.015) : (layer.radius ?? 0.03)),
  );
  const feather = Math.min(
    1,
    Math.max(0.01, isSubjectRefine ? (layer.brushFeather ?? 0.5) : (layer.feather ?? 0.5)),
  );
  const erasing = erase ?? !!layer.brushErase;
  const cursorDiameterPx = Math.max(4, radius * width * 2);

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

  const readAccent = useCallback(() => {
    const el = containerRef.current;
    if (!el || typeof window === 'undefined' || !window.getComputedStyle) return DEFAULT_ACCENT;
    const v = window.getComputedStyle(el).getPropertyValue('--accent').trim();
    return v || DEFAULT_ACCENT;
  }, []);

  const strokeWidthPx = useCallback(
    (r: number) => Math.max(1.5, r * width * 2),
    [width],
  );

  const ensureRect = useCallback((el: HTMLDivElement): CachedRect => {
    if (!rectRef.current) {
      const r = el.getBoundingClientRect();
      rectRef.current = {
        left: r.left,
        top: r.top,
        width: Math.max(1, r.width),
        height: Math.max(1, r.height),
      };
    }
    return rectRef.current;
  }, []);

  const invalidateRect = useCallback(() => {
    rectRef.current = null;
  }, []);

  const positionCursor = useCallback((x: number, y: number, visible: boolean) => {
    const node = cursorRef.current;
    if (!node) return;
    if (!visible) {
      node.style.opacity = '0';
      return;
    }
    const r = cursorDiameterPx / 2;
    node.style.opacity = '1';
    node.style.transform = `translate3d(${(x - r).toFixed(1)}px, ${(y - r).toFixed(1)}px, 0)`;
  }, [cursorDiameterPx]);

  const drawStrokeOnCtx = useCallback(
    (ctx: CanvasRenderingContext2D, stroke: BrushStroke, ink: string) => {
      if (!stroke.points.length) return;
      const sw = strokeWidthPx(stroke.radius);
      ctx.save();
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.lineWidth = sw;
      if (stroke.erase) {
        if (isSubjectRefine) {
          // On a subject mask, users often erase directly over AI-selected regions
          // where no prior add stroke exists; paint a distinct crimson stroke so
          // erased areas stay clearly visible while refining.
          ctx.globalCompositeOperation = 'source-over';
          ctx.strokeStyle = SUBJECT_ERASE_INK;
          ctx.fillStyle = SUBJECT_ERASE_INK;
        } else {
          ctx.globalCompositeOperation = 'destination-out';
          ctx.strokeStyle = 'rgba(0,0,0,1)';
          ctx.fillStyle = 'rgba(0,0,0,1)';
        }
      } else {
        ctx.globalCompositeOperation = 'source-over';
        ctx.strokeStyle = ink;
        ctx.fillStyle = ink;
      }
      const first = stroke.points[0];
      if (!first) {
        ctx.restore();
        return;
      }
      const [x0, y0] = first;
      if (stroke.points.length === 1) {
        ctx.beginPath();
        ctx.arc(x0 * width, y0 * height, sw / 2, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.beginPath();
        ctx.moveTo(x0 * width, y0 * height);
        for (let i = 1; i < stroke.points.length; i += 1) {
          const pt = stroke.points[i];
          if (pt) ctx.lineTo(pt[0] * width, pt[1] * height);
        }
        ctx.stroke();
      }
      ctx.restore();
    },
    [height, isSubjectRefine, strokeWidthPx, width],
  );

  const backingMetrics = useCallback(() => {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rawW = canvasCssW * dpr;
    const rawH = canvasCssH * dpr;
    const capScale = Math.min(1, MAX_CANVAS_BACKING_EDGE / Math.max(1, rawW, rawH));
    const pw = Math.max(1, Math.round(rawW * capScale));
    const ph = Math.max(1, Math.round(rawH * capScale));
    return { pw, ph, scaleX: pw / canvasCssW, scaleY: ph / canvasCssH };
  }, [canvasCssH, canvasCssW]);

  const redrawAll = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const { pw, ph, scaleX, scaleY } = backingMetrics();
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, pw, ph);
    ctx.setTransform(scaleX, 0, 0, scaleY, -canvasOffsetX * scaleX, -canvasOffsetY * scaleY);

    const ink = readAccent();
    accentRef.current = ink;
    for (const s of layer.strokes ?? []) {
      drawStrokeOnCtx(ctx, s, ink);
    }
    if (activeStrokeRef.current) {
      drawStrokeOnCtx(ctx, activeStrokeRef.current, ink);
    }
  }, [backingMetrics, canvasOffsetX, canvasOffsetY, drawStrokeOnCtx, layer.strokes, readAccent]);

  const drawSegmentIncremental = useCallback(
    (from: { x: number; y: number }, to: { x: number; y: number }, stroke: BrushStroke) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;

      const { scaleX, scaleY } = backingMetrics();
      const sw = strokeWidthPx(stroke.radius);
      ctx.save();
      ctx.setTransform(scaleX, 0, 0, scaleY, -canvasOffsetX * scaleX, -canvasOffsetY * scaleY);
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.lineWidth = sw;
      if (stroke.erase) {
        if (isSubjectRefine) {
          ctx.globalCompositeOperation = 'source-over';
          ctx.strokeStyle = SUBJECT_ERASE_INK;
          ctx.fillStyle = SUBJECT_ERASE_INK;
        } else {
          ctx.globalCompositeOperation = 'destination-out';
          ctx.strokeStyle = 'rgba(0,0,0,1)';
          ctx.fillStyle = 'rgba(0,0,0,1)';
        }
      } else {
        ctx.globalCompositeOperation = 'source-over';
        ctx.strokeStyle = accentRef.current;
        ctx.fillStyle = accentRef.current;
      }
      if (from.x === to.x && from.y === to.y) {
        ctx.beginPath();
        ctx.arc(to.x, to.y, sw / 2, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.beginPath();
        ctx.moveTo(from.x, from.y);
        ctx.lineTo(to.x, to.y);
        ctx.stroke();
      }
      ctx.restore();
    },
    [backingMetrics, canvasOffsetX, canvasOffsetY, isSubjectRefine, strokeWidthPx],
  );

  useEffect(() => {
    invalidateRect();
    redrawAll();
  }, [invalidateRect, redrawAll, left, top, width, height, canvasOffsetX, canvasOffsetY, canvasCssW, canvasCssH]);

  useEffect(() => {
    if (lastCursorRef.current) {
      positionCursor(lastCursorRef.current.x, lastCursorRef.current.y, true);
    }
  }, [cursorDiameterPx, positionCursor]);

  const toCanvasAndNorm = (clientX: number, clientY: number, el: HTMLDivElement) => {
    const r = ensureRect(el);
    const nx = clamp((clientX - r.left) / r.width, 0, 1);
    const ny = clamp((clientY - r.top) / r.height, 0, 1);
    return {
      cx: nx * width,
      cy: ny * height,
      norm: [nx, ny] as [number, number],
    };
  };

  const pushSample = (clientX: number, clientY: number, el: HTMLDivElement, force = false) => {
    const stroke = activeStrokeRef.current;
    if (!stroke) return;
    const { cx, cy, norm } = toCanvasAndNorm(clientX, clientY, el);
    const prev = lastCanvasPtRef.current;
    if (prev && !force) {
      const minDist = clamp(strokeWidthPx(stroke.radius) * 0.12, 1.5, 5);
      const dx = cx - prev.x;
      const dy = cy - prev.y;
      if (dx * dx + dy * dy < minDist * minDist) return;
    }
    stroke.points.push(norm);
    drawSegmentIncremental(prev ?? { x: cx, y: cy }, { x: cx, y: cy }, stroke);
    lastCanvasPtRef.current = { x: cx, y: cy };
  };

  const finishStroke = (commit: boolean, finalEvent?: React.PointerEvent<HTMLDivElement>) => {
    if (!drawingRef.current) return;
    const stroke = activeStrokeRef.current;
    if (commit && stroke && finalEvent) {
      pushSample(finalEvent.clientX, finalEvent.clientY, finalEvent.currentTarget, true);
    }
    drawingRef.current = false;
    pointerIdRef.current = null;
    activeStrokeRef.current = null;
    lastCanvasPtRef.current = null;

    if (commit && stroke && stroke.points.length > 0) {
      beginGesture();
      const committed: BrushStroke = {
        points: stroke.points,
        radius: stroke.radius,
        feather: stroke.feather,
        ...(stroke.erase ? { erase: true } : {}),
      };
      setAdjustments(
        (a) => patchMaskLayer(a, target, layer.id, (current) => ({
          strokes: [...(current.strokes ?? []), committed],
        })),
        { full: false },
      );
    } else {
      redrawAll();
    }
  };

  return (
    <div
      ref={containerRef}
      data-testid="brush-overlay"
      style={{
        position: 'absolute',
        left,
        top,
        width,
        height,
        cursor: 'none',
        pointerEvents: 'auto',
        touchAction: 'none',
      }}
      onPointerEnter={(event) => {
        invalidateRect();
        accentRef.current = readAccent();
        const { cx, cy } = toCanvasAndNorm(event.clientX, event.clientY, event.currentTarget);
        lastCursorRef.current = { x: cx, y: cy };
        positionCursor(cx, cy, true);
      }}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        event.stopPropagation();
        invalidateRect();
        accentRef.current = readAccent();
        event.currentTarget.setPointerCapture?.(event.pointerId);
        const { cx, cy, norm } = toCanvasAndNorm(event.clientX, event.clientY, event.currentTarget);
        lastCursorRef.current = { x: cx, y: cy };
        positionCursor(cx, cy, true);

        const stroke: BrushStroke = {
          points: [norm],
          radius,
          feather,
          ...(erasing ? { erase: true } : {}),
        };
        drawingRef.current = true;
        pointerIdRef.current = event.pointerId;
        activeStrokeRef.current = stroke;
        lastCanvasPtRef.current = { x: cx, y: cy };
        drawSegmentIncremental({ x: cx, y: cy }, { x: cx, y: cy }, stroke);
      }}
      onPointerMove={(event) => {
        const el = event.currentTarget;
        const { cx, cy } = toCanvasAndNorm(event.clientX, event.clientY, el);
        lastCursorRef.current = { x: cx, y: cy };
        positionCursor(cx, cy, true);
        if (!drawingRef.current || pointerIdRef.current !== event.pointerId) return;
        event.stopPropagation();
        const nativeEvt = event.nativeEvent as PointerEvent | undefined;
        const coalesced = typeof nativeEvt?.getCoalescedEvents === 'function'
          ? nativeEvt.getCoalescedEvents()
          : [];
        if (coalesced.length > 0) {
          for (const sample of coalesced) {
            pushSample(sample.clientX, sample.clientY, el);
          }
        } else {
          pushSample(event.clientX, event.clientY, el);
        }
      }}
      onPointerUp={(event) => {
        if (!drawingRef.current || pointerIdRef.current !== event.pointerId) return;
        event.stopPropagation();
        finishStroke(true, event);
      }}
      onPointerCancel={() => finishStroke(false)}
      onLostPointerCapture={() => {
        if (drawingRef.current) finishStroke(true);
      }}
      onPointerLeave={() => {
        lastCursorRef.current = null;
        positionCursor(0, 0, false);
        invalidateRect();
      }}
    >
      <canvas
        ref={canvasRef}
        data-testid="brush-canvas"
        aria-hidden="true"
        style={{
          position: 'absolute',
          left: canvasOffsetX,
          top: canvasOffsetY,
          width: canvasCssW,
          height: canvasCssH,
          opacity: isSubjectRefine ? 0.42 : 0.58,
          pointerEvents: 'none',
        }}
      />
      <div
        ref={cursorRef}
        data-testid="brush-cursor"
        aria-hidden="true"
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          width: cursorDiameterPx,
          height: cursorDiameterPx,
          borderRadius: '50%',
          border: erasing
            ? (isSubjectRefine ? `1.5px dashed ${SUBJECT_ERASE_INK}` : '1.5px dashed rgba(255,255,255,0.92)')
            : '1.5px solid var(--accent)',
          boxShadow: '0 0 0 1px rgba(0,0,0,0.45)',
          opacity: 0,
          pointerEvents: 'none',
          willChange: 'transform',
        }}
      />
    </div>
  );
}
