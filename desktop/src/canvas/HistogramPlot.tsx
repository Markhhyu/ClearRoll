import { tz } from '../i18n';
import { histogramAreaPath, histogramPeak, histogramStats, smoothBinsGaussian, type Histogram } from './histogram-core';

const CLIP_THRESHOLD = 0.0005;
const PLOT_WIDTH = 216;
const PLOT_HEIGHT = 74;
const TONE_DIVIDERS = [0.2, 0.4, 0.6, 0.8];

const CHANNEL_PIGMENTS = {
  r: '#aa6065',
  g: '#66946b',
  b: '#6a82b5',
  rg: '#ad9962',
  rb: '#98699f',
  gb: '#639a9e',
} as const;

function overlap(a: readonly number[], b: readonly number[]): number[] {
  return a.map((value, index) => Math.min(value, b[index] ?? 0));
}

interface HistogramPlotProps {
  h: Histogram;
  onHide?: () => void;
}

export function HistogramPlot({ h, onHide }: HistogramPlotProps) {
  const r = smoothBinsGaussian(h.r);
  const g = smoothBinsGaussian(h.g);
  const b = smoothBinsGaussian(h.b);
  const peak = histogramPeak([...r, ...g, ...b]);
  const rg = overlap(r, g);
  // The pair fills cover the single-channel overlaps, then neutral covers all three.
  const layers = [
    ['r', r], ['g', g], ['b', b],
    ['rg', rg], ['rb', overlap(r, b)], ['gb', overlap(g, b)],
    ['rgb', overlap(rg, b)],
  ] as const;
  const stats = histogramStats(h);
  const axisY = PLOT_HEIGHT - 0.5;

  const clipLow = stats.clippedLow > CLIP_THRESHOLD;
  const clipHigh = stats.clippedHigh > CLIP_THRESHOLD;
  const lowPct = (stats.clippedLow * 100).toFixed(1);
  const highPct = (stats.clippedHigh * 100).toFixed(1);

  return (
    <div className="histogram-card">
      <svg
        className="histogram"
        width={PLOT_WIDTH}
        height={PLOT_HEIGHT}
        viewBox={`0 0 ${PLOT_WIDTH} ${PLOT_HEIGHT}`}
        role="img"
        aria-label={tz('Output RGB histogram', '成片 RGB 直方图')}
        data-testid="histogram"
      >
        {TONE_DIVIDERS.map((fraction) => (
          <line
            key={fraction}
            className="hist-grid"
            x1={fraction * PLOT_WIDTH}
            x2={fraction * PLOT_WIDTH}
            y1={2}
            y2={axisY}
          />
        ))}
        <line className="hist-axis" x1={0} x2={PLOT_WIDTH} y1={axisY} y2={axisY} />

        <g>
          {layers.map(([channel, bins]) => (
            <path
              key={channel}
              data-rgb={channel}
              className={channel.length === 1 ? 'hist-channel' : undefined}
              fill={channel === 'rgb'
                ? 'var(--hist-neutral)'
                : `color-mix(in srgb, var(--hist-tint), ${CHANNEL_PIGMENTS[channel]})`}
              d={histogramAreaPath(bins, peak, PLOT_WIDTH, PLOT_HEIGHT)}
            />
          ))}
        </g>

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
            <path className="hist-clip" d={`M${PLOT_WIDTH - 1} 1 L${PLOT_WIDTH - 8} 1 L${PLOT_WIDTH - 1} 8 Z`} />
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
