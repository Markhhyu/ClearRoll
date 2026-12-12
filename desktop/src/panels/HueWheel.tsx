// HueWheel.tsx — hue/saturation disc for Color Balance zones.
// Static 36-wedge wheel geometry is precomputed once and shared by every wheel
// instance; drag updates move the knob immediately via DOM attributes using a
// cached bounding rect and coalesce store writes to one per animation frame
// inside a single undo gesture.
//
// Double-click resets the zone (hue = 0, saturation = 0). The reset rides in the
// first click's undo boundary instead of opening a new one, so one Ctrl+Z takes
// the whole double-click back to the value it replaced. Chromium reports
// `detail = 0` on `pointerdown`, so the second click is recognised from the
// previous pointerup's time and position rather than from a click count.

import { memo, useEffect, useId, useRef } from 'react';
import type { ColorZone } from '@shared/adjustments';
import { beginGesture } from '../state/session';

/** Radius of the disc, in px. Three of the 78 px boxes fit the default rail. */
export const HUE_WHEEL_R = 36;

/** A click this soon after the previous release, this close to it, is the
 *  second half of a double-click (Windows' default interval is 500 ms). */
const DOUBLE_CLICK_MS = 500;
const DOUBLE_CLICK_SLOP = 6;

interface CachedRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** The wheel's static wedges, exposed so the contrast test checks the real
 *  fills instead of a copy of the hue list. */
export const HUE_WEDGES = Array.from({ length: 36 }, (_, i) => {
  const a0 = (i * 10 * Math.PI) / 180;
  const a1 = ((i + 1) * 10 * Math.PI) / 180;
  return {
    d: `M0 0 L${(HUE_WHEEL_R * Math.cos(a0)).toFixed(2)} ${(-HUE_WHEEL_R * Math.sin(a0)).toFixed(2)} A${HUE_WHEEL_R} ${HUE_WHEEL_R} 0 0 0 ${(HUE_WHEEL_R * Math.cos(a1)).toFixed(2)} ${(-HUE_WHEEL_R * Math.sin(a1)).toFixed(2)} Z`,
    fill: `hsl(${i * 10 + 5} 55% 50%)`,
  };
});

interface HueWheelProps {
  zone: ColorZone;
  /** Accessible name, already translated by the caller. */
  label: string;
  /** Stable hook for tests; also the prefix of the knob's own test id. */
  testId?: string;
  onChange: (z: Partial<ColorZone>, coalesce?: boolean) => void;
  onCommit?: () => void;
}

export const HueWheel = memo(function HueWheel({ zone, label, testId = 'hue-wheel', onChange, onCommit }: HueWheelProps) {
  const ref = useRef<SVGSVGElement>(null);
  const knobRef = useRef<SVGGElement>(null);
  const rectRef = useRef<CachedRect | null>(null);
  const draggingRef = useRef(false);
  const rafRef = useRef<number | null>(null);
  const pendingRef = useRef<{ hue: number; saturation: number } | null>(null);
  /** The first click of a double-click pair opened the undo boundary; the
   *  reset must not open another one. */
  const undoBoundaryRef = useRef(false);
  const lastUpRef = useRef<{ t: number; x: number; y: number } | null>(null);
  const onChangeRef = useRef(onChange);
  const onCommitRef = useRef(onCommit);
  useEffect(() => {
    onChangeRef.current = onChange;
    onCommitRef.current = onCommit;
  }, [onChange, onCommit]);

  // SVG paints by id, and duplicate ids across three wheels on one screen
  // would make every disc borrow the first wheel's fade.
  const fadeId = `wheel-fade-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;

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
    return rectRef.current ?? { left: 0, top: 0, width: HUE_WHEEL_R * 2 + 6, height: HUE_WHEEL_R * 2 + 6 };
  };

  const sample = (e: React.PointerEvent) => {
    const r = ensureRect();
    const dx = e.clientX - (r.left + r.width / 2);
    const dy = e.clientY - (r.top + r.height / 2);
    const sat = Math.min(1, Math.hypot(dx, dy) / HUE_WHEEL_R);
    const hue = ((Math.atan2(-dy, dx) * 180) / Math.PI + 360) % 360;
    return { hue, saturation: sat };
  };

  const moveKnobDom = (hue: number, saturation: number) => {
    const knob = knobRef.current;
    if (!knob) return;
    const rad = (hue * Math.PI) / 180;
    knob.setAttribute('transform',
      `translate(${saturation * HUE_WHEEL_R * Math.cos(rad)} ${-saturation * HUE_WHEEL_R * Math.sin(rad)})`);
  };

  const flushPending = () => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    const pending = pendingRef.current;
    if (!pending) return;
    pendingRef.current = null;
    onChangeRef.current(pending, true);
  };

  useEffect(() => () => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
  }, []);

  const a = (zone.hue * Math.PI) / 180;
  const knobX = zone.saturation * HUE_WHEEL_R * Math.cos(a);
  const knobY = -zone.saturation * HUE_WHEEL_R * Math.sin(a);

  return (
    <div className="row" style={{ justifyContent: 'center' }}>
      <svg
        ref={ref}
        data-testid={testId}
        role="img"
        aria-label={label}
        width={HUE_WHEEL_R * 2 + 6}
        height={HUE_WHEEL_R * 2 + 6}
        viewBox={`${-HUE_WHEEL_R - 3} ${-HUE_WHEEL_R - 3} ${HUE_WHEEL_R * 2 + 6} ${HUE_WHEEL_R * 2 + 6}`}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          const prior = lastUpRef.current;
          // A second click inside the double-click window continues the first
          // click's undo boundary: the reset that follows replaces that edit
          // instead of stacking another undo step on top of it.
          const continuesDoubleClick = !!prior &&
            performance.now() - prior.t < DOUBLE_CLICK_MS &&
            Math.hypot(e.clientX - prior.x, e.clientY - prior.y) <= DOUBLE_CLICK_SLOP;
          rectRef.current = null;
          draggingRef.current = true;
          (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
          if (!continuesDoubleClick) {
            beginGesture();
            undoBoundaryRef.current = true;
          }
          const next = sample(e);
          moveKnobDom(next.hue, next.saturation);
          onChangeRef.current(next, false);
        }}
        onPointerMove={(e) => {
          if (!draggingRef.current && !e.buttons) return;
          const next = sample(e);
          moveKnobDom(next.hue, next.saturation);
          pendingRef.current = next;
          if (rafRef.current === null) {
            rafRef.current = requestAnimationFrame(() => {
              rafRef.current = null;
              const pending = pendingRef.current;
              if (!pending) return;
              pendingRef.current = null;
              onChangeRef.current(pending, true);
            });
          }
        }}
        onPointerUp={(e) => {
          if (!draggingRef.current) return;
          draggingRef.current = false;
          lastUpRef.current = { t: performance.now(), x: e.clientX, y: e.clientY };
          rectRef.current = null;
          flushPending();
          onCommitRef.current?.();
        }}
        onLostPointerCapture={() => {
          const wasDragging = draggingRef.current;
          draggingRef.current = false;
          rectRef.current = null;
          flushPending();
          if (wasDragging) onCommitRef.current?.();
        }}
        onDoubleClick={() => {
          // A programmatic dblclick (or a platform whose clicks did not pair)
          // still has to be one undoable edit.
          if (!undoBoundaryRef.current) beginGesture();
          undoBoundaryRef.current = false;
          moveKnobDom(0, 0);
          // Ride the first click's undo boundary: the page may have spent
          // seconds rendering between that click and this dblclick, so a
          // non-coalesced write would open a second undo step of its own.
          onChangeRef.current({ hue: 0, saturation: 0 }, true);
          onCommitRef.current?.();
        }}
        style={{ cursor: 'crosshair', touchAction: 'none' }}
      >
        <defs>
          <radialGradient id={fadeId}>
            <stop offset="0" stopColor="#2d2d2c" stopOpacity="1" />
            <stop offset="1" stopColor="#2d2d2c" stopOpacity="0" />
          </radialGradient>
        </defs>
        {HUE_WEDGES.map((w, i) => (
          <path key={i} d={w.d} fill={w.fill} />
        ))}
        <circle r={HUE_WHEEL_R} fill={`url(#${fadeId})`} />
        <g ref={knobRef} data-testid={`${testId}-knob`} transform={`translate(${knobX} ${knobY})`}>
          {/* The outline is what the light knob meets, so the 3:1 boundary is
              theme-independent even on the wheel's brightest wedge. */}
          <circle data-testid={`${testId}-knob-outline`} r={4} fill="none" stroke="var(--wheel-knob-outline)" strokeWidth={3.2} />
          <circle r={4} fill="none" stroke="var(--knob)" strokeWidth={1.4} />
        </g>
      </svg>
    </div>
  );
});
