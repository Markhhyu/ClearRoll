// RetouchOverlay.tsx — multi-stroke object removal brush overlay in source coordinates.
import { useEffect, useRef, useState } from 'react';
import { outputSize, type Geometry, type Size } from '@shared/geometry';
import { canvasNormToSourceNorm, sourceNormToCanvasNorm } from '@shared/retouch';
import { clamp } from '@shared/params';
import {
  appendRetouchDraftPoint,
  applyRetouchDraft,
  clearRetouchDraft,
  setRetouchActive,
  startRetouchDraftStroke,
  updateRetouchDraft,
  useSession,
} from '../state/session';
import { useI18n } from '../i18n';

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

  const drawing = useRef(false);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);

  const outPx = outputSize(geometry, sourceSize);
  const canvasToSrcScale = width / Math.max(1, outPx.width);
  const shortSideSrc = Math.min(sourceSize.width, sourceSize.height);
  const strokeWidthPx = (radius: number) => Math.max(3, radius * shortSideSrc * canvasToSrcScale * 2);

  const toSource = (event: React.PointerEvent<HTMLDivElement>): [number, number] => {
    const rect = event.currentTarget.getBoundingClientRect();
    const cx = clamp((event.clientX - rect.left) / Math.max(1, rect.width), 0, 1);
    const cy = clamp((event.clientY - rect.top) / Math.max(1, rect.height), 0, 1);
    const mapped = canvasNormToSourceNorm({ x: cx, y: cy }, geometry, sourceSize);
    return [mapped.x, mapped.y];
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return;
      if (e.key === '[') {
        e.preventDefault();
        updateRetouchDraft({ radius: clamp(draft.radius - 0.005, 0.005, 0.2) });
      } else if (e.key === ']') {
        e.preventDefault();
        updateRetouchDraft({ radius: clamp(draft.radius + 0.005, 0.005, 0.2) });
      } else if (e.key === 'Enter' && !busy && draft.strokes.some((s) => !s.erase)) {
        e.preventDefault();
        void applyRetouchDraft();
      } else if (e.key === 'Escape' && !busy) {
        e.preventDefault();
        if (draft.strokes.length > 0) clearRetouchDraft();
        else setRetouchActive(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [busy, draft.radius, draft.strokes]);

  const toPathD = (points: [number, number][]) =>
    points
      .map(([sx, sy], j) => {
        const c = sourceNormToCanvasNorm({ x: sx, y: sy }, geometry, sourceSize);
        return `${j ? 'L' : 'M'}${(c.x * width).toFixed(1)} ${(c.y * height).toFixed(1)}`;
      })
      .join(' ');

  const cursorRadiusPx = strokeWidthPx(draft.radius) / 2;
  const highlightedOp = highlightId ? committedOps?.find((o) => o.id === highlightId) : null;
  const isSmart = draft.mode === 'smart';
  const strokeColor = isSmart ? 'rgba(168, 85, 247, 0.52)' : 'rgba(239, 68, 68, 0.55)';
  const cursorColor = isSmart ? 'rgba(192, 132, 252, 0.95)' : 'rgba(248, 113, 113, 0.95)';
  const positiveStrokes = draft.strokes.filter((s) => !s.erase).length;
  const modeLabel = isSmart ? tz('Smart erase', '智能移除') : tz('Fast erase', '快速移除');
  const countLabel = positiveStrokes > 0
    ? ` · ${positiveStrokes} ${tz(positiveStrokes === 1 ? 'stroke' : 'strokes', '笔')}`
    : '';
  const eraserLabel = draft.erase ? ` · ${tz('Eraser', '橡皮擦')}` : '';

  return (
    <div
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
      }}
      onPointerDown={(event) => {
        if (event.button !== 0 || busy) return;
        event.stopPropagation();
        event.currentTarget.setPointerCapture?.(event.pointerId);
        drawing.current = true;
        startRetouchDraftStroke(toSource(event));
      }}
      onPointerMove={(event) => {
        const rect = event.currentTarget.getBoundingClientRect();
        setCursor({
          x: clamp(event.clientX - rect.left, 0, width),
          y: clamp(event.clientY - rect.top, 0, height),
        });
        if (!drawing.current || busy) return;
        event.stopPropagation();
        appendRetouchDraftPoint(toSource(event));
      }}
      onPointerUp={(event) => {
        if (!drawing.current) return;
        event.stopPropagation();
        drawing.current = false;
        appendRetouchDraftPoint(toSource(event));
      }}
      onPointerLeave={() => setCursor(null)}
      onPointerCancel={() => { drawing.current = false; }}
    >
      <div
        data-testid="retouch-mode-badge"
        className={`retouch-mode-badge ${isSmart ? 'is-smart' : 'is-fast'}`}
      >
        {`${modeLabel}${countLabel}${eraserLabel}`}
      </div>
      <svg width="100%" height="100%" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} aria-hidden="true">
        {highlightedOp && highlightedOp.strokes.map((stroke, i) => {
          if (!stroke.points.length || stroke.erase) return null;
          return (
            <path
              key={`hl-${i}`}
              d={toPathD(stroke.points)}
              fill="none"
              stroke="rgba(251, 191, 36, 0.72)"
              strokeWidth={strokeWidthPx(stroke.radius)}
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeDasharray="6 4"
            />
          );
        })}
        {draft.strokes.map((stroke, i) => {
          if (!stroke.points.length) return null;
          return (
            <path
              key={i}
              d={toPathD(stroke.points)}
              fill="none"
              stroke={stroke.erase ? 'rgba(255, 255, 255, 0.85)' : strokeColor}
              strokeWidth={strokeWidthPx(stroke.radius)}
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeDasharray={stroke.erase ? '6 4' : undefined}
            />
          );
        })}
        {cursor && (
          <circle
            cx={cursor.x}
            cy={cursor.y}
            r={Math.max(2, cursorRadiusPx)}
            fill="none"
            stroke={draft.erase ? '#ffffff' : cursorColor}
            strokeWidth={1.5}
            strokeDasharray={draft.erase ? '4 3' : undefined}
          />
        )}
      </svg>
    </div>
  );
}
