// HueWheel.tsx — Hue/saturation disc for Color Balance zones.
// Static 36-wedge wheel geometry is precomputed once; drag updates move the
// knob immediately via DOM attributes using a cached bounding rect and coalesce
// store writes to one per animation frame inside a single undo gesture.

import { useEffect, useRef } from 'react';
import type { ColorZone } from '@shared/adjustments';
import { beginGesture } from '../state/session';

const R = 46;

interface CachedRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

const HUE_WEDGES = Array.from({ length: 36 }, (_, i) => {
  const a0 = (i * 10 * Math.PI) / 180;
  const a1 = ((i + 1) * 10 * Math.PI) / 180;
  return {
    d: `M0 0 L${(R * Math.cos(a0)).toFixed(2)} ${(-R * Math.sin(a0)).toFixed(2)} A${R} ${R} 0 0 0 ${(R * Math.cos(a1)).toFixed(2)} ${(-R * Math.sin(a1)).toFixed(2)} Z`,
    fill: `hsl(${i * 10 + 5} 55% 50%)`,
  };
});

export function HueWheel({ zone, onChange, onCommit }: {
  zone: ColorZone;
  onChange: (z: Partial<ColorZone>, coalesce?: boolean) => void;
  onCommit?: () => void;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const knobRef = useRef<SVGCircleElement>(null);
  const rectRef = useRef<CachedRect | null>(null);
  const draggingRef = useRef(false);
  const rafRef = useRef<number | null>(null);
  const pendingRef = useRef<{ hue: number; saturation: number } | null>(null);
  const onChangeRef = useRef(onChange);
  const onCommitRef = useRef(onCommit);
  useEffect(() => {
    onChangeRef.current = onChange;
    onCommitRef.current = onCommit;
  }, [onChange, onCommit]);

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
    return rectRef.current ?? { left: 0, top: 0, width: R * 2 + 6, height: R * 2 + 6 };
  };

  const sample = (e: React.PointerEvent) => {
    const r = ensureRect();
    const dx = e.clientX - (r.left + r.width / 2);
    const dy = e.clientY - (r.top + r.height / 2);
    const sat = Math.min(1, Math.hypot(dx, dy) / R);
    const hue = ((Math.atan2(-dy, dx) * 180) / Math.PI + 360) % 360;
    return { hue, saturation: sat };
  };

  const moveKnobDom = (hue: number, saturation: number) => {
    const knob = knobRef.current;
    if (!knob) return;
    const rad = (hue * Math.PI) / 180;
    knob.setAttribute('cx', String(saturation * R * Math.cos(rad)));
    knob.setAttribute('cy', String(-saturation * R * Math.sin(rad)));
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

  return (
    <div className="row" style={{ justifyContent: 'center' }}>
      <svg
        ref={ref}
        data-testid="hue-wheel"
        width={R * 2 + 6}
        height={R * 2 + 6}
        viewBox={`${-R - 3} ${-R - 3} ${R * 2 + 6} ${R * 2 + 6}`}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          rectRef.current = null;
          draggingRef.current = true;
          (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
          beginGesture();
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
        onPointerUp={() => {
          if (!draggingRef.current) return;
          draggingRef.current = false;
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
        style={{ cursor: 'crosshair', touchAction: 'none' }}
      >
        <defs>
          <radialGradient id="wheel-fade">
            <stop offset="0" stopColor="#2d2d2c" stopOpacity="1" />
            <stop offset="1" stopColor="#2d2d2c" stopOpacity="0" />
          </radialGradient>
        </defs>
        <circle r={R} fill="none" stroke="url(#hue)" />
        {HUE_WEDGES.map((w, i) => (
          <path key={i} d={w.d} fill={w.fill} />
        ))}
        <circle r={R} fill="url(#wheel-fade)" />
        <circle
          ref={knobRef}
          data-testid="hue-wheel-knob"
          cx={zone.saturation * R * Math.cos(a)}
          cy={-zone.saturation * R * Math.sin(a)}
          r={4}
          fill="none"
          stroke="var(--knob)"
          strokeWidth={1.5}
        />
      </svg>
    </div>
  );
}
