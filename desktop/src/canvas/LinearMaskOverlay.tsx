import { useEffect, useRef, useState, type PointerEvent } from 'react';
import type { Point } from '@shared/geometry';
import type { LocalAdjustment } from '@shared/localAdjust';
import { clamp } from '@shared/params';
import type { MaskLayer } from '../state/masks';

type Gradient = Pick<LocalAdjustment, 'x0' | 'y0' | 'x1' | 'y1'>;
type Grip = 'draw' | 'start' | 'end' | 'move';

interface Drag {
  pointer: number;
  grip: Grip;
  start: Point;
  original: Gradient;
  rect: DOMRect;
}

const bounded = (x: number) => clamp(x, -1, 2);

function normalized(point: { clientX: number; clientY: number }, rect: DOMRect): Point {
  return { x: (point.clientX - rect.left) / rect.width, y: (point.clientY - rect.top) / rect.height };
}

function moved(gesture: Drag, point: Point): Gradient | null {
  const { original, start, grip, rect } = gesture;
  const dx = point.x - start.x;
  const dy = point.y - start.y;
  if (Math.hypot(dx * rect.width, dy * rect.height) < 2) return null;
  switch (grip) {
    case 'draw': return { x0: bounded(start.x), y0: bounded(start.y), x1: bounded(point.x), y1: bounded(point.y) };
    case 'start': return { ...original, x0: bounded(original.x0 + dx), y0: bounded(original.y0 + dy) };
    case 'end': return { ...original, x1: bounded(original.x1 + dx), y1: bounded(original.y1 + dy) };
    case 'move': {
      const x = clamp(dx, -1 - Math.min(original.x0, original.x1), 2 - Math.max(original.x0, original.x1));
      const y = clamp(dy, -1 - Math.min(original.y0, original.y1), 2 - Math.max(original.y0, original.y1));
      return { x0: original.x0 + x, y0: original.y0 + y, x1: original.x1 + x, y1: original.y1 + y };
    }
  }
}

function gripAt(target: EventTarget): Grip {
  const action = (target as SVGElement).getAttribute('data-grip');
  return action === 'start' || action === 'end' || action === 'move' ? action : 'draw';
}

export function LinearMaskOverlay({ layer, left, top, width, height, onCommit }: {
  layer: MaskLayer;
  left: number;
  top: number;
  width: number;
  height: number;
  onCommit(gradient: Gradient): void;
}) {
  const drag = useRef<Drag | null>(null);
  const pending = useRef<Gradient | null>(null);
  const nextFrame = useRef<number | null>(null);
  const [draft, preview] = useState<Gradient | null>(null);

  const cancelFrame = () => {
    if (nextFrame.current !== null) cancelAnimationFrame(nextFrame.current);
    nextFrame.current = null;
    pending.current = null;
  };
  useEffect(() => () => {
    if (nextFrame.current !== null) cancelAnimationFrame(nextFrame.current);
  }, []);

  const position = (event: PointerEvent<SVGSVGElement>) => {
    const gesture = drag.current;
    if (!gesture || gesture.pointer !== event.pointerId) return null;
    return moved(gesture, normalized(event, gesture.rect));
  };

  const finish = () => {
    cancelFrame();
    drag.current = null;
    preview(null);
  };

  const { x0, y0, x1, y1 } = draft ?? layer;
  const dx = x1 - x0, dy = y1 - y0;
  const band = clamp(layer.feather, .02, 1) / 2;
  // The renderer projects onto the normal in normalized frame coordinates.
  // Project the tangent to screen pixels after computing it in that space.
  const magnitude = Math.max(Math.hypot(dx, dy), 1e-9);
  const tangentX = -dy * width / magnitude * 3;
  const tangentY = dx * height / magnitude * 3;
  const shade = 'var(--ground)';
  const ink = 'var(--selection-frame)';
  const handles = [
    { id: 'start', x: x0, y: y0 },
    { id: 'move', x: (x0 + x1) / 2, y: (y0 + y1) / 2 },
    { id: 'end', x: x1, y: y1 },
  ];

  return (
    <svg aria-hidden="true" data-testid="linear-mask-overlay"
      style={{ position: 'absolute', left, top, width, height, cursor: 'crosshair', touchAction: 'none' }}
      onPointerDown={(event) => {
        if (event.button !== 0 || drag.current) return;
        const rect = event.currentTarget.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        event.stopPropagation();
        event.currentTarget.setPointerCapture?.(event.pointerId);
        const { x0, y0, x1, y1 } = layer;
        drag.current = { rect, pointer: event.pointerId, start: normalized(event, rect), grip: gripAt(event.target), original: { x0, y0, x1, y1 } };
      }}
      onPointerMove={(event) => {
        if (drag.current?.pointer !== event.pointerId) return;
        event.stopPropagation();
        pending.current = position(event);
        if (nextFrame.current === null) nextFrame.current = requestAnimationFrame(() => {
          nextFrame.current = null;
          preview(pending.current);
        });
      }}
      onPointerUp={(event) => {
        const gesture = drag.current;
        if (gesture?.pointer !== event.pointerId) return;
        event.stopPropagation();
        const gradient = position(event);
        finish();
        const original = gesture.original;
        if (gradient && (gradient.x0 !== original.x0 || gradient.y0 !== original.y0
          || gradient.x1 !== original.x1 || gradient.y1 !== original.y1)) onCommit(gradient);
      }}
      onPointerCancel={finish} onLostPointerCapture={finish}
    >
      <line x1={x0 * width} y1={y0 * height} x2={x1 * width} y2={y1 * height} stroke={ink} pointerEvents="none" />
      {[.5 - band, .5, .5 + band].map((t, index) => {
        const x = (x0 + t * dx) * width, y = (y0 + t * dy) * height;
        const line = { x1: x - tangentX, x2: x + tangentX, y1: y - tangentY, y2: y + tangentY };
        return <g key={index} pointerEvents="none">
          <line {...line} stroke={shade} strokeWidth={3} />
          <line {...line} stroke={ink} strokeWidth={1.25} strokeDasharray={index === 1 ? undefined : '5 4'} />
        </g>;
      })}
      {handles.map(({ id, x, y }) => (
        <circle key={id} data-testid={`linear-mask-${id}`} data-grip={id}
          cx={x * width} cy={y * height} r={id === 'move' ? 6 : 5} fill={ink} stroke={shade} strokeWidth={2}
          style={{ cursor: 'move' }} />
      ))}
    </svg>
  );
}
