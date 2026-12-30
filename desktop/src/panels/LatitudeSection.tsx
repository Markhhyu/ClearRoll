// LatitudeSection.tsx — film + paper tonal latitude plot and summary readout.
// Extracted from RightRail.tsx to keep plot geometry, tick selection, and
// layout logic modular and independently unit-testable.

import { memo, useId } from 'react';
import type { LatitudeReply } from '@shared/latitude';
import { Section } from '../controls/controls';
import { t, useI18n } from '../i18n';
import { placeScene, useSession } from '../state/session';

const PLOT_W = 276;
const PLOT_H = 118;
const PLOT_TOP = 24;
const PLOT_BOTTOM = 98;
const PLOT_INNER_H = PLOT_BOTTOM - PLOT_TOP;
const BADGE_W = 48;
const BADGE_H = 15;
const BADGE_Y = 4;
const NICE_EV_STEPS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20];

/** Pick 4–7 well-spaced round EV ticks anchored at 0 EV, dropping ticks too
 *  close to either edge so labels never collide or clip. */
export function chooseLatitudeTicks(loEv: number, hiEv: number): number[] {
  const span = hiEv - loEv;
  if (!(span > 0) || !Number.isFinite(span)) return [];
  const step = NICE_EV_STEPS.find((s) => span / s <= 6.5) ?? Math.ceil(span / 6);
  const margin = span * 0.065;
  const start = Math.ceil((loEv + margin) / step) * step;
  const end = hiEv - margin;
  const ticks: number[] = [];
  for (let ev = start; ev <= end + 1e-9; ev += step) {
    const clean = Math.abs(ev) < 1e-9 ? 0 : Number(ev.toFixed(2));
    ticks.push(clean);
  }
  return ticks;
}

/** Position the shadow and highlight boundary badges inside the top header band
 *  so they stay inside the SVG bounds and never collide with each other. */
export function computeBoundaryBadges(
  loX: number,
  hiX: number,
  width = PLOT_W,
  badgeW = BADGE_W,
): { loBadgeX: number; hiBadgeX: number } {
  const minX = 4;
  const maxX = width - badgeW - 4;
  let loBadgeX = Math.min(maxX, Math.max(minX, loX - badgeW / 2));
  let hiBadgeX = Math.min(maxX, Math.max(minX, hiX - badgeW / 2));
  const minGap = 6;
  const overlap = loBadgeX + badgeW + minGap - hiBadgeX;
  if (overlap > 0) {
    const mid = (loBadgeX + hiBadgeX + badgeW) / 2;
    loBadgeX = mid - badgeW - minGap / 2;
    hiBadgeX = mid + minGap / 2;
    if (loBadgeX < minX) {
      hiBadgeX += minX - loBadgeX;
      loBadgeX = minX;
    }
    if (hiBadgeX > maxX) {
      loBadgeX = Math.max(minX, loBadgeX - (hiBadgeX - maxX));
      hiBadgeX = maxX;
    }
  }
  return { loBadgeX, hiBadgeX };
}

/** Gaussian-weighted 1D smoothing over histogram bins (edge-normalized). */
function smoothSeries(series: number[], radius = 2): number[] {
  const n = series.length;
  if (n === 0) return [];
  const sigma = Math.max(0.8, radius * 0.6);
  const kernel: number[] = [];
  for (let d = -radius; d <= radius; d++) {
    kernel.push(Math.exp(-(d * d) / (2 * sigma * sigma)));
  }
  const out = new Array<number>(n);
  for (let i = 0; i < n; i++) {
    let sum = 0;
    let weight = 0;
    for (let d = -radius; d <= radius; d++) {
      const idx = i + d;
      if (idx >= 0 && idx < n) {
        const w = kernel[d + radius]!;
        sum += (series[idx] ?? 0) * w;
        weight += w;
      }
    }
    out[i] = weight > 0 ? sum / weight : 0;
  }
  return out;
}

/** Build smooth quadratic-midpoint SVG stroke and closed area paths. */
function buildCurvePaths(
  values: number[],
  peak: number,
  width: number,
  topY: number,
  bottomY: number,
  headroom = 6,
): { stroke: string; area: string } {
  const n = values.length;
  if (n === 0) return { stroke: '', area: '' };
  const usableH = Math.max(1, bottomY - topY - headroom);
  const pts = values.map((v, i) => ({
    x: n === 1 ? width / 2 : (i / (n - 1)) * width,
    y: bottomY - (Math.min(Math.max(0, v), peak) / peak) * usableH,
  }));
  let stroke = `M${pts[0]!.x.toFixed(1)} ${pts[0]!.y.toFixed(1)}`;
  if (pts.length === 2) {
    stroke += ` L${pts[1]!.x.toFixed(1)} ${pts[1]!.y.toFixed(1)}`;
  } else {
    for (let i = 1; i < pts.length - 1; i++) {
      const curr = pts[i]!;
      const next = pts[i + 1]!;
      const mx = (curr.x + next.x) / 2;
      const my = (curr.y + next.y) / 2;
      stroke += ` Q${curr.x.toFixed(1)} ${curr.y.toFixed(1)} ${mx.toFixed(1)} ${my.toFixed(1)}`;
    }
    const last = pts[pts.length - 1]!;
    stroke += ` L${last.x.toFixed(1)} ${last.y.toFixed(1)}`;
  }
  const area = `${stroke} L${width} ${bottomY} L0 ${bottomY} Z`;
  return { stroke, area };
}

// Keep the last plot readable while the placement controls await a fresh
// measurement. Repeated exposure changes need not rebuild the same SVG.
export const LatitudeSection = memo(function LatitudeSection({ unavailable }: { unavailable: string | null }) {
  const { t } = useI18n();
  const noFilm = useSession((s) => s.sidecar.noFilm);
  const film = useSession((s) => s.sidecar.params.filmStock);
  const paper = useSession((s) => s.sidecar.params.printStock);
  const catalog = useSession((s) => s.catalog);
  const { reply, failure } = useSession((s) => s.latitude);
  const name = (id: string) => catalog.stock(id)?.name.replace(/^(Kodak|Fujifilm) (Professional )?/, '') ?? id;
  return (
    <Section
      id="latitude"
      title={t('sectionLatitude')}
      trailing={`${name(film)} · ${name(paper)}`}
      unsupported={noFilm ? t('latitudeSection.filmSimulationIsBypassed') : failure}
    >
      <LatitudePlot reply={reply} />
      {reply?.suggested?.valid && (reply.suggested.highlight_pull_back > 0 || reply.suggested.shadow_pull_back > 0) && (
        <button
          type="button"
          className="btn latitude-suggest"
          data-testid="apply-suggested-placement"
          disabled={unavailable !== null}
          title={unavailable ?? undefined}
          onClick={() => {
            if (reply.suggested.highlight_pull_back > 0) placeScene('highlight', reply.suggested.highlight_pull_back);
            if (reply.suggested.shadow_pull_back > 0) placeScene('shadow', reply.suggested.shadow_pull_back);
          }}
        >
          {t('latitudeSection.applySuggestedPlacement')}
          <span className="num"> (+{reply.suggested.highlight_pull_back.toFixed(1)} / +{reply.suggested.shadow_pull_back.toFixed(1)} EV)</span>
        </button>
      )}
    </Section>
  );
});

export function LatitudePlot({ reply }: { reply: LatitudeReply | null }) {
  const uid = useId().replace(/:/g, '');
  if (!reply) {
    return (
      <div className="latitude-plot-wrap latitude-plot-empty">
        <svg className="plot" viewBox={`0 0 ${PLOT_W} ${PLOT_H}`} height={PLOT_H} data-testid="latitude-plot" />
      </div>
    );
  }

  const h = reply.scene.histogram;
  const placed = h.placed_fractions ?? h.fractions;
  const n = placed.length;
  const span = Math.max(1e-6, h.hi_ev - h.lo_ev);
  const x = (ev: number) => ((ev - h.lo_ev) / span) * PLOT_W;

  const smoothPlaced = smoothSeries(placed, 2);
  const sortedPeak = [...smoothPlaced].sort((a, b) => a - b);
  const peak = Math.max(1e-9, sortedPeak[Math.floor(sortedPeak.length * 0.995)] ?? Math.max(...smoothPlaced, 1e-9));

  const lo = reply.medium.shadow_ev;
  const hi = reply.medium.highlight_ev;
  const loX = Math.min(PLOT_W, Math.max(0, x(lo)));
  const hiX = Math.min(PLOT_W, Math.max(0, x(hi)));

  let below = 0;
  let above = 0;
  let total = 0;
  placed.forEach((v, i) => {
    const c = h.lo_ev + ((i + 0.5) * span) / Math.max(1, n);
    total += v;
    if (c < lo) below += v;
    else if (c > hi) above += v;
  });
  const denom = total || 1;
  const belowPct = (below / denom) * 100;
  const abovePct = (above / denom) * 100;
  const withinPct = Math.max(0, Math.min(100, ((total - below - above) / denom) * 100));

  const mainCurve = buildCurvePaths(smoothPlaced, peak, PLOT_W, PLOT_TOP, PLOT_BOTTOM, 6);
  const prePlacement = placed !== h.fractions
    ? buildCurvePaths(smoothSeries(h.fractions, 2), peak, PLOT_W, PLOT_TOP, PLOT_BOTTOM, 6).stroke
    : null;

  const ticks = chooseLatitudeTicks(h.lo_ev, h.hi_ev);
  const tickLabel = (ev: number) => (ev > 0 ? `+${ev.toFixed(0)}` : ev === 0 ? '0' : `${ev.toFixed(0)}`);
  const { loBadgeX, hiBadgeX } = computeBoundaryBadges(loX, hiX);
  const formatBound = (ev: number) => `${ev > 0 ? '+' : ''}${ev.toFixed(1)} EV`;

  const fillInId = `lat-in-${uid}`;
  const fillOutId = `lat-out-${uid}`;
  const clipInId = `lat-clip-in-${uid}`;
  const clipOutId = `lat-clip-out-${uid}`;

  return (
    <>
      <div className="latitude-plot-wrap">
        <svg className="plot latitude-svg" viewBox={`0 0 ${PLOT_W} ${PLOT_H}`} height={PLOT_H} data-testid="latitude-plot">
          <defs>
            <linearGradient id={fillInId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--latitude-inside-edge)" stopOpacity="0.44" />
              <stop offset="100%" stopColor="var(--latitude-inside-edge)" stopOpacity="0.06" />
            </linearGradient>
            <linearGradient id={fillOutId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--latitude-clip)" stopOpacity="0.52" />
              <stop offset="100%" stopColor="var(--latitude-clip)" stopOpacity="0.10" />
            </linearGradient>
            <clipPath id={clipInId}>
              <rect x={loX} y={PLOT_TOP} width={Math.max(0, hiX - loX)} height={PLOT_INNER_H} />
            </clipPath>
            <clipPath id={clipOutId}>
              <rect x={0} y={PLOT_TOP} width={Math.max(0, loX)} height={PLOT_INNER_H} />
              <rect x={hiX} y={PLOT_TOP} width={Math.max(0, PLOT_W - hiX)} height={PLOT_INNER_H} />
            </clipPath>
          </defs>

          {/* Safe latitude window vs out-of-range zones */}
          <rect x={0} y={PLOT_TOP} width={Math.max(0, loX)} height={PLOT_INNER_H} className="latitude-zone-beyond" />
          <rect x={hiX} y={PLOT_TOP} width={Math.max(0, PLOT_W - hiX)} height={PLOT_INNER_H} className="latitude-zone-beyond" />
          <rect x={loX} y={PLOT_TOP} width={Math.max(0, hiX - loX)} height={PLOT_INNER_H} className="latitude-zone-inside" />
          <line x1={loX} x2={hiX} y1={PLOT_TOP + 0.5} y2={PLOT_TOP + 0.5} className="latitude-window-cap" />

          {/* Aligned vertical EV gridlines (0 EV anchored distinctly) */}
          {ticks.map((ev) => {
            const tx = x(ev);
            return (
              <line
                key={`g-${ev}`}
                x1={tx}
                x2={tx}
                y1={PLOT_TOP}
                y2={PLOT_BOTTOM}
                className={ev === 0 ? 'latitude-grid latitude-grid-zero' : 'latitude-grid'}
              />
            );
          })}

          {/* Pre-placement ghost distribution when Scene Placement is active */}
          {prePlacement && <path d={prePlacement} className="latitude-ghost" />}

          {/* Distribution curve split by film latitude window */}
          <g clipPath={`url(#${clipInId})`}>
            <path d={mainCurve.area} fill={`url(#${fillInId})`} />
            <path d={mainCurve.stroke} className="latitude-stroke-in" />
          </g>
          <g clipPath={`url(#${clipOutId})`}>
            <path d={mainCurve.area} fill={`url(#${fillOutId})`} />
            <path d={mainCurve.stroke} className="latitude-stroke-out" />
          </g>

          {/* Boundary guide lines + pill badges */}
          <line x1={loX} x2={loX} y1={BADGE_Y + BADGE_H} y2={PLOT_BOTTOM} className="latitude-bound-line" />
          <line x1={hiX} x2={hiX} y1={BADGE_Y + BADGE_H} y2={PLOT_BOTTOM} className="latitude-bound-line" />

          <g className="latitude-bound-pill">
            <rect x={loBadgeX} y={BADGE_Y} width={BADGE_W} height={BADGE_H} rx={3.5} />
            <text x={loBadgeX + BADGE_W / 2} y={BADGE_Y + 10.5} textAnchor="middle" className="latitude-bound">
              {formatBound(lo)}
            </text>
          </g>
          <g className="latitude-bound-pill">
            <rect x={hiBadgeX} y={BADGE_Y} width={BADGE_W} height={BADGE_H} rx={3.5} />
            <text x={hiBadgeX + BADGE_W / 2} y={BADGE_Y + 10.5} textAnchor="middle" className="latitude-bound">
              {formatBound(hi)}
            </text>
          </g>

          {/* Baseline + crisp non-overlapping EV ticks */}
          <line x1={0} x2={PLOT_W} y1={PLOT_BOTTOM + 0.5} y2={PLOT_BOTTOM + 0.5} className="latitude-axis" />
          {ticks.map((ev) => {
            const tx = x(ev);
            return (
              <g key={`t-${ev}`}>
                <line x1={tx} x2={tx} y1={PLOT_BOTTOM} y2={PLOT_BOTTOM + 3.5} className="latitude-tick-mark" />
                <text
                  x={tx}
                  y={PLOT_H - 4}
                  textAnchor="middle"
                  className={ev === 0 ? 'latitude-tick is-zero' : 'latitude-tick'}
                >
                  {tickLabel(ev)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div className="latitude-summary num">
        <span className="latitude-held">
          <strong>{reply.medium.latitude_stops.toFixed(2)}</strong>
          <span>{t('latitudeHeld')}</span>
        </span>
        <span className="latitude-bar" aria-hidden="true">
          <span className="latitude-bar-seg is-clip" style={{ width: `${belowPct.toFixed(1)}%` }} />
          <span className="latitude-bar-seg is-in" style={{ width: `${withinPct.toFixed(1)}%` }} />
          <span className="latitude-bar-seg is-clip" style={{ width: `${abovePct.toFixed(1)}%` }} />
        </span>
      </div>

      <div className="latitude-stats num">
        <div className={'latitude-stat' + (belowPct >= 0.1 ? ' is-clipped' : '')}>
          <span className="latitude-stat-label">{t('latitudeBelow')}</span>
          <span className="latitude-stat-num">{belowPct.toFixed(1)}%</span>
        </div>
        <div className="latitude-stat latitude-stat-in">
          <span className="latitude-stat-label">{t('latitudeWithin')}</span>
          <span className="latitude-stat-num">{withinPct.toFixed(1)}%</span>
        </div>
        <div className={'latitude-stat' + (abovePct >= 0.1 ? ' is-clipped' : '')}>
          <span className="latitude-stat-label">{t('latitudeAbove')}</span>
          <span className="latitude-stat-num">{abovePct.toFixed(1)}%</span>
        </div>
      </div>

      <div className="caption latitude-color-note" data-testid="latitude-color-note">
        {t('latitudeSection.theBarsAreTonalLatitudeColourIs')}
      </div>
    </>
  );
}
