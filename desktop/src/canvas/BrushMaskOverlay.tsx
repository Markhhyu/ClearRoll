// BrushMaskOverlay.tsx -- draw brush strokes over the canvas frame.
import { useRef } from 'react';
import { beginGesture, setAdjustments } from '../state/session';
import type { LocalAdjustment } from '@shared/localAdjust';

export function BrushMaskOverlay({ layer, left, top, width, height }: {
  layer: LocalAdjustment; left: number; top: number; width: number; height: number;
}) {
  const drawing = useRef(false);
  const strokeIndex = useRef(-1);

  const point = (event: React.PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return [
      Math.min(1, Math.max(0, (event.clientX - rect.left) / Math.max(1, rect.width))),
      Math.min(1, Math.max(0, (event.clientY - rect.top) / Math.max(1, rect.height))),
    ] as [number, number];
  };

  const append = (p: [number, number], coalesce: boolean) => {
    const index = strokeIndex.current;
    if (index < 0) return;
    setAdjustments((a) => ({
      ...a,
      local: (a.local ?? []).map((l) => l.id !== layer.id ? l : {
        ...l,
        strokes: (l.strokes ?? []).map((s, i) => i === index ? { ...s, points: [...s.points, p] } : s),
      }),
    }), coalesce ? { coalesce: true, full: false } : { full: false });
  };

  return (
    <div
      data-testid="brush-overlay"
      style={{ position: 'absolute', left, top, width, height, cursor: 'crosshair', pointerEvents: 'auto' }}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        event.stopPropagation();
        event.currentTarget.setPointerCapture?.(event.pointerId);
        beginGesture();
        const p = point(event);
        const stroke = {
          points: [p],
          radius: Math.min(0.5, Math.max(0.002, layer.radius ?? 0.04)),
          feather: Math.min(1, Math.max(0.01, layer.feather ?? 0.5)),
          ...(layer.brushErase ? { erase: true } : {}),
        };
        drawing.current = true;
        strokeIndex.current = (layer.strokes ?? []).length;
        setAdjustments((a) => ({
          ...a,
          local: (a.local ?? []).map((l) => l.id !== layer.id ? l : { ...l, strokes: [...(l.strokes ?? []), stroke] }),
        }), { full: false });
      }}
      onPointerMove={(event) => {
        if (!drawing.current) return;
        event.stopPropagation();
        append(point(event), true);
      }}
      onPointerUp={(event) => {
        if (!drawing.current) return;
        event.stopPropagation();
        drawing.current = false;
        strokeIndex.current = -1;
        append(point(event), false);
      }}
      onPointerCancel={() => { drawing.current = false; strokeIndex.current = -1; }}
    >
      <svg width="100%" height="100%" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} aria-hidden="true">
        {(layer.strokes ?? []).map((stroke, i) => {
          const pts = stroke.points;
          if (!pts.length) return null;
          const d = pts.map(([x, y], j) => `${j ? 'L' : 'M'}${x * width} ${y * height}`).join(' ');
          const sw = Math.max(1, stroke.radius * width * 2);
          return <path key={i} d={d} fill="none" stroke={stroke.erase ? 'white' : 'var(--accent)'}
            strokeOpacity={stroke.erase ? 0.8 : 0.6} strokeWidth={sw} strokeLinecap="round" strokeLinejoin="round"
            strokeDasharray={stroke.erase ? '6 4' : undefined} />;
        })}
      </svg>
    </div>
  );
}
