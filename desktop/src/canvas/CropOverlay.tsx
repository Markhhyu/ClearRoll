import { CROP_HANDLES, handlePosition, isCorner, outputPoint, rotated, type Geometry, type Point } from '@shared/geometry';
import type { Layout } from './layout';

export function CropOverlay({ layout, geometry, dpr, line }: { layout: Layout; geometry: Geometry; dpr: number; line: { from: Point; to: Point } | null }) {
  const toView = (s: Point) => {
    const o = outputPoint(layout.display, s, layout.native);
    return { x: (layout.offset.x + o.x * layout.outSize.width) / dpr, y: (layout.offset.y + o.y * layout.outSize.height) / dpr };
  };
  const g = geometry;
  const at = (fx: number, fy: number) => toView(rotated(g, { x: g.crop.x + g.crop.width * fx, y: g.crop.y + g.crop.height * fy }, layout.native));
  const corners = [at(0, 0), at(1, 0), at(1, 1), at(0, 1)];
  // Everything outside the frame falls back: an even-odd path fills the canvas
  // minus the (possibly rotated) crop quad, so the eye keeps the picture inside
  // it. The grid, handles and straighten line stay on top.
  const hole = corners.map((p, i) => (i === 0 ? 'M' : 'L') + p.x + ' ' + p.y).join('') + 'Z';
  const dim = 'M0 0H' + layout.viewport.width / dpr + 'V' + layout.viewport.height / dpr + 'H0Z' + hole;
  const lines: [Point, Point][] = [];
  for (const t of [1 / 3, 2 / 3]) {
    lines.push([at(t, 0), at(t, 1)], [at(0, t), at(1, t)]);
  }
  const guide = line ? [toView(line.from), toView(line.to)] as const : null;
  return (
    <svg className="crop-overlay" width="100%" height="100%">
      <path d={dim} fillRule="evenodd" fill="#000" fillOpacity={0.55} />
      <polygon points={corners.map((p) => `${p.x},${p.y}`).join(' ')} fill="none" stroke="var(--selection-frame)" strokeWidth={1.5} />
      {lines.map(([a, b], i) => (
        <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="#ffffff" strokeOpacity={0.6} strokeWidth={1.25} />
      ))}
      {CROP_HANDLES.map((h) => {
        const pos = handlePosition(h);
        const p = at(pos.x, pos.y);
        const horiz = pos.y !== 0.5 && !isCorner(h);
        const w = isCorner(h) ? 11 : horiz ? 22 : 4;
        const hh = isCorner(h) ? 11 : horiz ? 4 : 22;
        return <rect key={h} x={p.x - w / 2} y={p.y - hh / 2} width={w} height={hh} fill="var(--selection-frame)" />;
      })}
      {guide && <g data-testid="straighten-line" stroke="var(--accent)" strokeWidth={1.5}>
        <line x1={guide[0].x} y1={guide[0].y} x2={guide[1].x} y2={guide[1].y} />
        {guide.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r={3} fill="var(--card)" />)}
      </g>}
    </svg>
  );
}
