import { tz } from '../i18n';
import {
  clipCombination,
  histogramAreaPath,
  histogramPeak,
  histogramStats,
  smoothBinsGaussian,
  type ClipChannelCombo,
  type Histogram,
} from './histogram-core';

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

const CLIP_BADGE_STYLE: Record<Exclude<ClipChannelCombo, 'none'>, { fill: string; label: string }> = {
  r: { fill: '#e05252', label: 'R' },
  g: { fill: '#4db36b', label: 'G' },
  b: { fill: '#4f88e8', label: 'B' },
  rg: { fill: '#e0be46', label: 'RG' },
  rb: { fill: '#cc68cc', label: 'RB' },
  gb: { fill: '#45b8c2', label: 'GB' },
  rgb: { fill: '#f2f2f2', label: 'RGB' },
};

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
  const stats = histogramStats(h, CLIP_THRESHOLD);
  const axisY = PLOT_HEIGHT - 0.5;

  const lowCombo = clipCombination(stats.lowChannels);
  const highCombo = clipCombination(stats.highChannels);
  const clipLow = lowCombo !== 'none';
  const clipHigh = highCombo !== 'none';
  const lowPct = (stats.lowChannels.any * 100).toFixed(1);
  const highPct = (stats.highChannels.any * 100).toFixed(1);
  const lowStyle = lowCombo !== 'none' ? CLIP_BADGE_STYLE[lowCombo] : null;
  const highStyle = highCombo !== 'none' ? CLIP_BADGE_STYLE[highCombo] : null;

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

        {/* Per-channel clipping warning wedges (colour + text cue for accessibility) */}
        {clipLow && lowStyle && (
          <g className="hist-clip-group" data-testid="histogram-clip-low" data-clip-channels={lowCombo}>
            <title>
              {tz(
                `Shadow clipping (${lowStyle.label}): ${lowPct}% · preview sample`,
                `暗部裁切（${lowStyle.label}）：${lowPct}% · 预览采样`,
              )}
            </title>
            <path
              className="hist-clip"
              d="M1 1 L9 1 L1 9 Z"
              style={{ fill: lowStyle.fill, stroke: 'rgba(0,0,0,0.45)', strokeWidth: 0.6 }}
            />
            <text
              x={10.5}
              y={8.5}
              fontSize={6.5}
              fontWeight={600}
              fill={lowStyle.fill}
              aria-hidden="true"
            >
              {lowStyle.label}
            </text>
          </g>
        )}
        {clipHigh && highStyle && (
          <g className="hist-clip-group" data-testid="histogram-clip-high" data-clip-channels={highCombo}>
            <title>
              {tz(
                `Highlight clipping (${highStyle.label}): ${highPct}% · preview sample`,
                `高光裁切（${highStyle.label}）：${highPct}% · 预览采样`,
              )}
            </title>
            <path
              className="hist-clip"
              d={`M${PLOT_WIDTH - 1} 1 L${PLOT_WIDTH - 9} 1 L${PLOT_WIDTH - 1} 9 Z`}
              style={{ fill: highStyle.fill, stroke: 'rgba(0,0,0,0.45)', strokeWidth: 0.6 }}
            />
            <text
              x={PLOT_WIDTH - 10.5}
              y={8.5}
              textAnchor="end"
              fontSize={6.5}
              fontWeight={600}
              fill={highStyle.fill}
              aria-hidden="true"
            >
              {highStyle.label}
            </text>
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
