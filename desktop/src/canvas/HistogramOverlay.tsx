// HistogramOverlay.tsx — refined darkroom RGB + luma HUD overlay.
// Keeps the exact `[data-testid="histogram"] :is(.hist-luma, .hist-channel)`
// 4-path contract asserted by E2E tests (`preview-switch.spec.ts`).

import { useId } from 'react';
import { tz } from '../i18n';
import { histogramCurvePaths, histogramPeak, histogramStats, type Histogram } from './histogram-core';

const CLIP_THRESHOLD = 0.0005;

export interface HistogramOverlayProps {
  h: Histogram;
  width?: number;
  height?: number;
  onHide?: () => void;
}

export function HistogramOverlay({ h, width = 216, height = 74, onHide }: HistogramOverlayProps) {
  const uid = useId().replace(/:/g, '');
  const peak = histogramPeak([...h.r, ...h.g, ...h.b], 0.995);
  const stats = histogramStats(h);
  const grid = [0.25, 0.5, 0.75];
  const axisY = height - 0.5;

  const yPaths = histogramCurvePaths(h.y, peak, width, height, 7);
  const rPaths = histogramCurvePaths(h.r, peak, width, height, 7);
  const gPaths = histogramCurvePaths(h.g, peak, width, height, 7);
  const bPaths = histogramCurvePaths(h.b, peak, width, height, 7);

  const gradY = `hist-gy-${uid}`;
  const gradR = `hist-gr-${uid}`;
  const gradG = `hist-gg-${uid}`;
  const gradB = `hist-gb-${uid}`;

  const clipLow = stats.clippedLow > CLIP_THRESHOLD;
  const clipHigh = stats.clippedHigh > CLIP_THRESHOLD;
  const lowPct = (stats.clippedLow * 100).toFixed(1);
  const highPct = (stats.clippedHigh * 100).toFixed(1);

  return (
    <div className="histogram-card">
      <svg
        className="histogram"
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        data-testid="histogram"
      >
        <defs>
          <linearGradient id={gradY} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--hist-y)" stopOpacity="0.42" />
            <stop offset="100%" stopColor="var(--hist-y)" stopOpacity="0.08" />
          </linearGradient>
          <linearGradient id={gradR} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--hist-r)" stopOpacity="0.42" />
            <stop offset="100%" stopColor="var(--hist-r)" stopOpacity="0.06" />
          </linearGradient>
          <linearGradient id={gradG} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--hist-g)" stopOpacity="0.42" />
            <stop offset="100%" stopColor="var(--hist-g)" stopOpacity="0.06" />
          </linearGradient>
          <linearGradient id={gradB} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--hist-b)" stopOpacity="0.42" />
            <stop offset="100%" stopColor="var(--hist-b)" stopOpacity="0.06" />
          </linearGradient>
        </defs>

        {grid.map((f) => (
          <line
            key={f}
            className={f === 0.5 ? 'hist-grid is-mid' : 'hist-grid'}
            x1={f * width}
            x2={f * width}
            y1={2}
            y2={axisY}
          />
        ))}
        <line className="hist-axis" x1={0} x2={width} y1={axisY} y2={axisY} />

        {/* 4 filled curves: keep exact `.hist-luma` + 3 `.hist-channel` count */}
        <path d={yPaths.area} fill={`url(#${gradY})`} className="hist-luma" />
        <path d={rPaths.area} fill={`url(#${gradR})`} className="hist-channel" />
        <path d={gPaths.area} fill={`url(#${gradG})`} className="hist-channel" />
        <path d={bPaths.area} fill={`url(#${gradB})`} className="hist-channel" />

        {/* Crisp anti-aliased channel contours */}
        <path d={rPaths.stroke} className="hist-edge hist-edge-r" />
        <path d={gPaths.stroke} className="hist-edge hist-edge-g" />
        <path d={bPaths.stroke} className="hist-edge hist-edge-b" />
        <path d={yPaths.stroke} className="hist-edge hist-edge-y" />

        {/* Subtle clipping warning wedges */}
        {clipLow && (
          <g className="hist-clip-group" data-testid="histogram-clip-low">
            <title>{tz(`Shadow clipping: ${lowPct}%`, `暗部裁切：${lowPct}%`)}</title>
            <path className="hist-clip" d="M1 1 L8 1 L1 8 Z" />
          </g>
        )}
        {clipHigh && (
          <g className="hist-clip-group" data-testid="histogram-clip-high">
            <title>{tz(`Highlight clipping: ${highPct}%`, `高光裁切：${highPct}%`)}</title>
            <path className="hist-clip" d={`M${width - 1} 1 L${width - 8} 1 L${width - 1} 8 Z`} />
          </g>
        )}
      </svg>

      {onHide && (
        <button
          type="button"
          className="histogram-hide"
          data-testid="histogram-hide"
          title={tz('Hide histogram', '收起直方图')}
          aria-label={tz('Hide histogram', '收起直方图')}
          onClick={onHide}
        >
          ×
        </button>
      )}
    </div>
  );
}
