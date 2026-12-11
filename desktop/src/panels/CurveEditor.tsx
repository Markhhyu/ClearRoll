// CurveEditor.tsx — `Controls/CurveEditor.swift`: click to add a point, drag
// to move it, double-click (or drag off the plot) to remove it. The output
// histogram sits behind the curve.
//
// It edits Layer 2's curves by default (`value`/`onChange` omitted). The Decode
// curve (Imaging path) reuses the same drawing with its own five curves and no
// histogram, so both curves are one component and one arithmetic.
//
// Performance contract: hover pointermove updates the numeric readout via DOM
// ref (zero React re-renders) using a cached bounding rect; drag updates are
// coalesced to at most one store commit per animation frame and flushed on up.

import { useEffect, useMemo, useRef } from 'react';
import { type Curve, type CurveChannel, clearParametric, evaluateCurve, insertPoint, movePoint, removePoint } from '@shared/adjustments';
import { beginGesture, commitAdjustments, setAdjustments, shownAdjustments, useSession } from '../state/session';
import { useHistogram } from '../canvas/output';
import { t } from '../i18n';

const S = 200;
const STROKE: Record<CurveChannel, string> = {
  rgb: 'var(--text)',
  luma: 'var(--hist-y)',
  red: 'var(--hist-r)',
  green: 'var(--hist-g)',
  blue: 'var(--hist-b)',
};

interface CachedRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

const GRID_LINES = [0.25, 0.5, 0.75];

export function CurveEditor({ channel, value, onChange, histogram = true, guides }: {
  channel: CurveChannel;
  /** Controlled mode: the curve to draw (the Decode curve's). Omit for Layer 2. */
  value?: Curve;
  onChange?: (c: Curve) => void;
  /** Draw the output histogram behind the plot (Layer 2 only). */
  histogram?: boolean;
  /**
   * Vertical partition markers, in curve-x (`0…1`). The parametric tone panel
   * passes its three zone boundaries so the four sliders line up with the plot;
   * the point editor passes nothing and keeps the plain grid.
   */
  guides?: readonly number[];
}) {
  const sessionCurve = useSession((s) => shownAdjustments(s).curves[channel]);
  const curve = value ?? sessionCurve;
  const sharedHist = useHistogram();

  const ref = useRef<SVGSVGElement>(null);
  const readoutRef = useRef<HTMLDivElement>(null);
  const rectRef = useRef<CachedRect | null>(null);
  const drag = useRef<number | null>(null);
  const rafRef = useRef<number | null>(null);
  const pendingMoveRef = useRef<{ index: number; x: number; y: number } | null>(null);

  const curveRef = useRef(curve);
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    curveRef.current = curve;
    onChangeRef.current = onChange;
  }, [curve, onChange]);

  const ensureRect = (): CachedRect => {
    if (!rectRef.current && ref.current) {
      const r = ref.current.getBoundingClientRect();
      rectRef.current = {
        left: r.left,
        top: r.top,
        width: Math.max(1, r.width),
        height: Math.max(1, r.height),
      };
    }
    return rectRef.current ?? { left: 0, top: 0, width: S, height: S };
  };

  const at = (e: React.PointerEvent) => {
    const r = ensureRect();
    return { x: (e.clientX - r.left) / r.width, y: 1 - (e.clientY - r.top) / r.height };
  };

  const commit = (fn: (c: Curve) => Curve, coalesce = false, full = false) => {
    if (onChangeRef.current) {
      const next = fn(curveRef.current);
      curveRef.current = next;
      onChangeRef.current(next);
      return;
    }
    setAdjustments(
      (a) => {
        const curves = { ...a.curves, [channel]: fn(a.curves[channel]) };
        // The four parametric sliders are a record of the luma points they
        // generated. A manual luma edit makes that record describe a shape the
        // curve no longer has, so zero it: reopening then shows neutral sliders
        // beside the dragged curve instead of positions that would re-derive
        // over it. Other channels never feed the sliders, so they keep it.
        return { ...a, curves: channel === 'luma' ? clearParametric(curves) : curves };
      },
      { ...(coalesce ? { coalesce: true } : {}), full },
    );
  };

  const flushPendingMove = () => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    const pending = pendingMoveRef.current;
    if (!pending) return;
    pendingMoveRef.current = null;
    commit((c) => movePoint(c, pending.index, pending.x, pending.y), true, false);
  };

  useEffect(() => () => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
  }, []);

  const near = (p: { x: number; y: number }) => {
    let best = -1;
    let bd = 10 / S;
    curveRef.current.points.forEach(([x, y], i) => {
      const d = Math.hypot(x - p.x, y - p.y);
      if (d <= bd) {
        bd = d;
        best = i;
      }
    });
    return best;
  };

  const updateReadout = (p: { x: number; y: number }) => {
    const node = readoutRef.current;
    if (!node) return;
    const clampedX = Math.min(Math.max(p.x, 0), 1);
    node.textContent = `${t('curveInput')}: ${Math.round(clampedX * 255)}  ${t('curveOutput')}: ${Math.round(evaluateCurve(curveRef.current, clampedX) * 255)}`;
  };

  const hist = useMemo(() => {
    if (!sharedHist || !histogram) return '';
    const bins = channel === 'red' ? sharedHist.r : channel === 'green' ? sharedHist.g : channel === 'blue' ? sharedHist.b : sharedHist.y;
    const peak = Math.max(1, ...Array.from(bins).sort((a, b) => a - b).slice(-3, -2));
    return `M0 ${S}` + Array.from(bins, (v, i) => ` L${(i / 255) * S} ${S - (Math.min(v, peak) / peak) * S * 0.9}`).join('') + ` L${S} ${S} Z`;
  }, [sharedHist, histogram, channel]);

  const line = useMemo(() => (
    Array.from({ length: 101 }, (_, i) => {
      const x = i / 100;
      return `${i ? 'L' : 'M'}${x * S} ${S - evaluateCurve(curve, x) * S}`;
    }).join(' ')
  ), [curve]);

  return (
    <div>
      <svg
        ref={ref}
        className="plot"
        viewBox={`0 0 ${S} ${S}`}
        style={{ aspectRatio: '1', cursor: 'crosshair', touchAction: 'none' }}
        data-testid="curve-editor"
        onPointerEnter={() => { rectRef.current = null; }}
        onPointerLeave={() => {
          if (drag.current == null) {
            rectRef.current = null;
            if (readoutRef.current) readoutRef.current.textContent = '\u00A0';
          }
        }}
        onPointerDown={(e) => {
          rectRef.current = null;
          (e.target as Element).setPointerCapture?.(e.pointerId);
          const p = at(e);
          beginGesture();
          let i = near(p);
          if (i < 0) {
            const r = insertPoint(curveRef.current, p.x, p.y);
            curveRef.current = r.curve;
            commit(() => r.curve, false, false);
            i = r.index;
          }
          drag.current = i;
          updateReadout(p);
        }}
        onPointerMove={(e) => {
          const p = at(e);
          updateReadout(p);
          const i = drag.current;
          if (i == null) return;
          pendingMoveRef.current = { index: i, x: p.x, y: p.y };
          if (rafRef.current === null) {
            rafRef.current = requestAnimationFrame(() => {
              rafRef.current = null;
              const pending = pendingMoveRef.current;
              if (!pending) return;
              pendingMoveRef.current = null;
              commit((c) => movePoint(c, pending.index, pending.x, pending.y), true);
            });
          }
        }}
        onPointerUp={(e) => {
          const p = at(e);
          const i = drag.current;
          drag.current = null;
          rectRef.current = null;
          // Dragged well off the plot: remove the point instead of committing the out-of-bounds move.
          if (i != null && (p.y < -0.1 || p.y > 1.1)) {
            if (rafRef.current !== null) {
              cancelAnimationFrame(rafRef.current);
              rafRef.current = null;
            }
            pendingMoveRef.current = null;
            commit((c) => removePoint(c, i), false, true);
            if (!onChangeRef.current) commitAdjustments();
            return;
          }
          flushPendingMove();
          if (!onChangeRef.current) commitAdjustments();
        }}
        onLostPointerCapture={() => {
          const wasDragging = drag.current !== null;
          drag.current = null;
          rectRef.current = null;
          flushPendingMove();
          if (wasDragging && !onChangeRef.current) commitAdjustments();
        }}
        onDoubleClick={(e) => {
          rectRef.current = null;
          const i = near(at(e as unknown as React.PointerEvent));
          if (i >= 0) {
            beginGesture();
            commit((c) => removePoint(c, i), false, true);
          }
        }}
      >
        {GRID_LINES.map((g) => (
          <g key={g} stroke="var(--plot-grid)" strokeWidth={0.5}>
            <line x1={g * S} y1={0} x2={g * S} y2={S} />
            <line x1={0} y1={g * S} x2={S} y2={g * S} />
          </g>
        ))}
        {hist && <path d={hist} fill={STROKE[channel]} fillOpacity={0.15} />}
        {guides?.map((g) => (
          <line
            key={`guide-${g}`}
            data-testid="curve-guide"
            x1={g * S}
            y1={0}
            x2={g * S}
            y2={S}
            stroke="var(--dim)"
            strokeWidth={0.8}
            strokeDasharray="3 3"
          />
        ))}
        <line x1={0} y1={S} x2={S} y2={0} stroke="var(--plot-mid-grey)" strokeWidth={0.5} />
        <path d={line} fill="none" stroke={STROKE[channel]} strokeWidth={1.4} />
        {curve.points.map(([x, y], i) => (
          <circle key={i} cx={x * S} cy={S - y * S} r={3.5} fill="var(--card)" stroke={STROKE[channel]} strokeWidth={1.2} />
        ))}
      </svg>
      <div ref={readoutRef} className="caption num" data-testid="curve-readout">{'\u00A0'}</div>
    </div>
  );
}
