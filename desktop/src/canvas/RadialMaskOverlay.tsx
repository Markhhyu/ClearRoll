import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { clamp } from '@shared/params';
import type { LocalAdjustment } from '@shared/localAdjust';
import { patchMaskLayer, type MaskLayer, type MaskTarget } from '../state/masks';
import { setAdjustments } from '../state/session';

type Shape = Pick<LocalAdjustment, 'cx' | 'cy' | 'radius' | 'radiusY' | 'angle'>;
type Action = 'draw' | 'move' | 'width' | 'height' | 'rotate';

function wrapAngleDeg(deg: number): number {
  const wrapped = ((((deg + 180) % 360) + 360) % 360) - 180;
  return wrapped === -180 ? 180 : wrapped === 0 ? 0 : wrapped;
}

export function RadialMaskOverlay({ layer, left, top, width, height, target = 'local' }: {
  layer: MaskLayer; left: number; top: number; width: number; height: number;
  /** Which list the drag commits into: a local grade or a print-side dodge/burn layer. */
  target?: MaskTarget;
}) {
  // A drag keeps the rectangle it started in. The overlay is re-laid out when
  // the canvas fits or resizes (a preview arrives, the window changes size);
  // re-reading the rect on every pointer move would turn that resize into a
  // change of the mask's shape. It also keeps the gesture stable when CI's
  // software renderer lays out more slowly than the mouse.
  const drag = useRef<{
    id: number; x: number; y: number; action: Action; original: Shape;
    startPointerAngle: number;
    rect: { left: number; top: number; width: number; height: number };
  } | null>(null);
  const [draft, setDraft] = useState<Shape | null>(null);
  const [activeAction, setActiveAction] = useState<Action | null>(null);
  const rafRef = useRef<number | null>(null);
  const pendingDraftRef = useRef<Shape | null>(null);
  const cancelDraftRaf = () => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    pendingDraftRef.current = null;
  };
  useEffect(() => () => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
  }, []);
  const shape = draft ?? layer;
  const cx = shape.cx * width, cy = shape.cy * height;
  const rx = shape.radius * width, ry = (shape.radiusY ?? shape.radius * height / width) * height;
  const angle = shape.angle ?? 0;
  const inner = 1 - layer.feather / 2;

  const point = (event: PointerEvent<SVGSVGElement>,
    rect: { left: number; top: number; width: number; height: number }) => {
    const rw = Math.max(rect.width, 1);
    const rh = Math.max(rect.height, 1);
    return { x: (event.clientX - rect.left) / rw, y: (event.clientY - rect.top) / rh };
  };
  const geometry = (event: PointerEvent<SVGSVGElement>): Shape | null => {
    const gesture = drag.current;
    if (!gesture || gesture.id !== event.pointerId) return null;
    const { x, y } = point(event, gesture.rect);
    const { original, action } = gesture;
    const rw = Math.max(gesture.rect.width, 1);
    const rh = Math.max(gesture.rect.height, 1);
    const theta = ((original.angle ?? 0) * Math.PI) / 180;
    const cos = Math.cos(theta);
    const sin = Math.sin(theta);
    const dxPx = (x - original.cx) * rw;
    const dyPx = (y - original.cy) * rh;
    if (action === 'move') {
      return { ...original, cx: clamp(original.cx + x - gesture.x, -1, 2), cy: clamp(original.cy + y - gesture.y, -1, 2) };
    }
    if (action === 'width') {
      const projX = dxPx * cos + dyPx * sin;
      return {
        ...original,
        radius: clamp(Math.abs(projX) / rw, 0.02, 2),
        radiusY: original.radiusY ?? clamp(original.radius * rh / rw, 0.02, 2),
      };
    }
    if (action === 'height') {
      const projY = -dxPx * sin + dyPx * cos;
      return { ...original, radiusY: clamp(Math.abs(projY) / rh, 0.02, 2) };
    }
    if (action === 'rotate') {
      const curAngle = Math.atan2(dyPx, dxPx);
      const deltaDeg = ((curAngle - gesture.startPointerAngle) * 180) / Math.PI;
      const raw = (original.angle ?? 0) + deltaDeg;
      const snapped = event.shiftKey ? Math.round(raw / 15) * 15 : Math.round(raw);
      return { ...original, angle: clamp(wrapAngleDeg(snapped), -180, 180) };
    }
    if (Math.hypot((x - gesture.x) * rw, (y - gesture.y) * rh) < 3) return null;
    return {
      cx: gesture.x,
      cy: gesture.y,
      radius: clamp(Math.abs(x - gesture.x), 0.02, 2),
      radiusY: clamp(Math.abs(y - gesture.y), 0.02, 2),
      angle: 0,
    };
  };

  return <svg data-testid="radial-mask-overlay" aria-hidden="true"
    style={{ position: 'absolute', left, top, width, height, cursor: 'crosshair', touchAction: 'none' }}
    onPointerDown={(event) => {
      if (event.button !== 0 || drag.current) return;
      event.stopPropagation();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      const domRect = event.currentTarget.getBoundingClientRect();
      const rect = domRect.width > 0 && domRect.height > 0
        ? { left: domRect.left, top: domRect.top, width: domRect.width, height: domRect.height }
        : { left: domRect.left, top: domRect.top, width: Math.max(width, 1), height: Math.max(height, 1) };
      const { x, y } = point(event, rect);
      const action = ((event.target as SVGElement).getAttribute('data-action') as Action | null) ?? 'draw';
      const original: Shape = {
        cx: layer.cx, cy: layer.cy, radius: layer.radius, radiusY: layer.radiusY, angle: layer.angle,
      };
      const startPointerAngle = Math.atan2((y - original.cy) * rect.height, (x - original.cx) * rect.width);
      drag.current = { id: event.pointerId, x, y, action, original, startPointerAngle, rect };
      setActiveAction(action);
    }}
    onPointerMove={(event) => {
      if (!drag.current) return;
      event.stopPropagation();
      pendingDraftRef.current = geometry(event);
      if (rafRef.current === null) {
        rafRef.current = requestAnimationFrame(() => {
          rafRef.current = null;
          setDraft(pendingDraftRef.current);
        });
      }
    }}
    onPointerUp={(event) => {
      if (drag.current?.id !== event.pointerId) return;
      event.stopPropagation();
      cancelDraftRaf();
      const next = geometry(event);
      drag.current = null;
      setDraft(null);
      setActiveAction(null);
      // One store write per gesture, on release: the drag itself only moves the
      // local draft, so 60 Hz pointer moves never touch the session store.
      if (next) setAdjustments((a) => patchMaskLayer(a, target, layer.id, next));
    }}
    onLostPointerCapture={() => { cancelDraftRaf(); drag.current = null; setDraft(null); setActiveAction(null); }}>
    <g transform={`translate(${cx}, ${cy}) rotate(${angle})`}>
      <ellipse data-action="move" cx={0} cy={0} rx={rx} ry={ry} fill="transparent" style={{ cursor: 'move' }} />
      <ellipse data-action="rotate" cx={0} cy={0} rx={rx + 10} ry={ry + 10} fill="none" stroke="transparent" strokeWidth={14} style={{ cursor: 'grab' }} />
      <ellipse cx={0} cy={0} rx={rx} ry={ry} fill="none" stroke="#161616" strokeWidth={3} pointerEvents="none" />
      <ellipse cx={0} cy={0} rx={rx} ry={ry} fill="none" stroke="white" strokeWidth={1.2} pointerEvents="none" />
      <ellipse cx={0} cy={0} rx={rx * inner} ry={ry * inner} fill="none" stroke="white" strokeDasharray="4 4" pointerEvents="none" />
      <line x1={0} y1={-ry} x2={0} y2={-ry - 24} stroke="#161616" strokeWidth={2.5} pointerEvents="none" />
      <line x1={0} y1={-ry} x2={0} y2={-ry - 24} stroke="white" strokeWidth={1.2} pointerEvents="none" />
      <circle data-action="rotate" cx={0} cy={-ry - 24} r={11} fill="transparent" style={{ cursor: 'grab' }} />
      <circle data-testid="radial-rotate-handle" data-action="rotate" cx={0} cy={-ry - 24} r={5.5} fill="#181818" stroke="#e3a961" strokeWidth={2} style={{ cursor: 'grab' }} />
      <circle data-action="move" cx={0} cy={0} r={10} fill="transparent" style={{ cursor: 'move' }} />
      <circle data-action="move" cx={0} cy={0} r={6} fill="white" stroke="#333" style={{ cursor: 'move' }} />
      <circle data-action="width" cx={rx} cy={0} r={10} fill="transparent" style={{ cursor: 'ew-resize' }} />
      <circle data-action="width" cx={rx} cy={0} r={5} fill="white" stroke="#333" style={{ cursor: 'ew-resize' }} />
      <circle data-action="width" cx={-rx} cy={0} r={10} fill="transparent" style={{ cursor: 'ew-resize' }} />
      <circle data-action="width" cx={-rx} cy={0} r={5} fill="white" stroke="#333" style={{ cursor: 'ew-resize' }} />
      <circle data-action="height" cx={0} cy={ry} r={10} fill="transparent" style={{ cursor: 'ns-resize' }} />
      <circle data-action="height" cx={0} cy={ry} r={5} fill="white" stroke="#333" style={{ cursor: 'ns-resize' }} />
      <circle data-action="height" cx={0} cy={-ry} r={10} fill="transparent" style={{ cursor: 'ns-resize' }} />
      <circle data-action="height" cx={0} cy={-ry} r={5} fill="white" stroke="#333" style={{ cursor: 'ns-resize' }} />
    </g>
    {activeAction === 'rotate' && (
      <g transform={`translate(${cx}, ${cy - 22})`} pointerEvents="none">
        <rect x={-24} y={-11} width={48} height={20} rx={10} fill="rgba(18, 18, 22, 0.85)" stroke="rgba(227, 169, 97, 0.7)" strokeWidth={1} />
        <text x={0} y={3} textAnchor="middle" fill="#f3c88d" fontSize={11} fontWeight={600}>{`${Math.round(angle)}°`}</text>
      </g>
    )}
  </svg>;
}
