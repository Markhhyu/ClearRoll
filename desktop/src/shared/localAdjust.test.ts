// Local adjustments: mask shape, tolerant decode and clamping.

import { describe, expect, it } from 'vitest';
import {
  BRUSH_RADIUS_MIN,
  brushSliderToRadius,
  clampDodgeBurnLayer,
  createDodgeBurnLayer,
  createLocalAdjustment,
  createMaskComponent,
  decodeDodgeBurn,
  DODGE_BURN_EV_RANGE,
  DODGE_BURN_MAX_LAYERS,
  dodgeBurnActive,
  decodeLocalAdjustments,
  formatBrushRadius,
  LOCAL_GRADE_DEFAULT,
  localAdjustmentLabel,
  maskWeight,
  parseBrushRadiusToSlider,
  radiusToBrushSlider,
  type LocalAdjustment,
} from '../shared/localAdjust';

describe('local adjustments', () => {
  it('creates a neutral layer of each kind', () => {
    const linear = createLocalAdjustment('linear');
    const radial = createLocalAdjustment('radial');
    expect(linear.kind).toBe('linear');
    expect(linear.id).not.toBe(radial.id);
    for (const key of Object.keys(LOCAL_GRADE_DEFAULT) as (keyof typeof LOCAL_GRADE_DEFAULT)[]) {
      expect(linear[key]).toBe(0);
      expect(radial[key]).toBe(0);
    }
    expect(linear.invert).toBe(false);
  });

  it('ramps a linear gradient along its axis and stays inside the frame', () => {
    const a = { ...createLocalAdjustment('linear'), x0: 0.25, y0: 0.5, x1: 0.75, y1: 0.5, feather: 0 };
    expect(maskWeight(a, 0.2, 0.5)).toBe(0);
    expect(maskWeight(a, 0.5, 0.5)).toBeCloseTo(0.5, 1);
    expect(maskWeight(a, 0.8, 0.5)).toBe(1);
    // Perpendicular distance does not matter for a linear gradient.
    expect(maskWeight(a, 0.8, 0.05)).toBe(1);
  });

  it('feathers the radial mask edge and honours the frame aspect', () => {
    const a = { ...createLocalAdjustment('radial'), cx: 0.5, cy: 0.5, radius: 0.25, feather: 0.1 };
    expect(maskWeight(a, 0.5, 0.5)).toBe(1);
    expect(maskWeight(a, 0.9, 0.5)).toBe(0);
    // A point 0.25 of the frame height away is inside a circular mask, but
    // outside once the aspect ratio stretches it.
    expect(maskWeight(a, 0.5, 0.75, 1)).toBeLessThan(0.2);
  });

  it('retains the two normalised ellipse axes on reload and preserves legacy radial falloff', () => {
    const legacy = { ...createLocalAdjustment('radial'), radius: 0.1, feather: 0.8 };
    const [ellipse, old] = decodeLocalAdjustments([{ ...legacy, radiusY: 0.3 }, legacy]);
    for (const aspect of [0.5, 2]) {
      expect(maskWeight(ellipse!, 0.5, 0.65, aspect)).toBe(1);
      expect(maskWeight(ellipse!, 0.65, 0.5, aspect)).toBe(0);
      expect(maskWeight(ellipse!, 0.5, 0.74, aspect)).toBeCloseTo(0.5);
    }
    expect(old).not.toHaveProperty('radiusY');
    expect(maskWeight(old!, 0.5, 0.61, 2)).toBe(0);
    expect(maskWeight(old!, 0.5, 0.61, 0.5)).toBe(1);
  });

  it('inverts the mask without changing its edge', () => {
    const a = createLocalAdjustment('radial');
    expect(maskWeight({ ...a, invert: true }, 0.5, 0.5)).toBe(0);
    expect(maskWeight({ ...a, invert: true }, 0.99, 0.99)).toBe(1);
  });

  it('creates subject layers with neutral geometry and an invert-aware label', () => {
    const subject = createLocalAdjustment('subject');
    const linear = createLocalAdjustment('linear');
    expect(subject.kind).toBe('subject');
    expect(subject.invert).toBe(false);
    expect(subject).toMatchObject({ x0: linear.x0, y0: linear.y0, x1: linear.x1, y1: linear.y1 });
    expect(subject.exposure).toBe(0);
    expect(localAdjustmentLabel(subject, 0)).toBe('Subject 1');
    expect(localAdjustmentLabel({ ...subject, invert: true }, 2)).toBe('Background 3');
    expect(localAdjustmentLabel(linear, 1)).toBe('Linear 2');
  });

  it('decodes and clamps subject masks, including the background inversion', () => {
    const decoded = decodeLocalAdjustments([
      { kind: 'subject', invert: true },
      { kind: 'subject', feather: 9, exposure: -9, cx: 99 },
    ]);
    expect(decoded).toHaveLength(2);
    expect(decoded[0]!.kind).toBe('subject');
    expect(decoded[0]!.invert).toBe(true);
    expect(decoded[1]!.feather).toBe(2);
    expect(decoded[1]!.exposure).toBe(-4);
    expect(decoded[1]!.cx).toBe(2);
    expect(decoded[0]).not.toHaveProperty('strokes');
  });

  it('decodes and clamps optional brush add/subtract refinement strokes on subject masks', () => {
    const [refined] = decodeLocalAdjustments([
      {
        kind: 'subject',
        feather: 0.05,
        brushErase: true,
        brushRadius: 9,
        brushFeather: -1,
        strokes: [
          { points: [[0.1, 0.2], [0.3, 0.4]], radius: 0.06, feather: 0.4 },
          { points: [[0.5, 0.5]], radius: 0.05, feather: 0.5, erase: true },
        ],
      },
    ]);
    expect(refined!.kind).toBe('subject');
    expect(refined!.brushErase).toBe(true);
    expect(refined!.brushRadius).toBe(0.3);
    expect(refined!.brushFeather).toBe(0.05);
    expect(refined!.strokes).toHaveLength(2);
    expect(refined!.strokes![0]!.erase).toBeUndefined();
    expect(refined!.strokes![1]!.erase).toBe(true);

    // Ultra-fine brush radius (0.0005) survives decode on both subject and brush layers,
    // and quadratic slider mapping round-trips cleanly with fine display formatting.
    const [fineSubj, fineBrush] = decodeLocalAdjustments([
      { kind: 'subject', brushRadius: 0.0005, strokes: [{ points: [[0.5, 0.5]], radius: 0.0005, feather: 0.3 }] },
      { kind: 'brush', radius: 0.001, strokes: [{ points: [[0.5, 0.5]], radius: 0.001, feather: 0.3 }] },
    ]);
    expect(fineSubj!.brushRadius).toBe(BRUSH_RADIUS_MIN);
    expect(fineSubj!.strokes![0]!.radius).toBe(BRUSH_RADIUS_MIN);
    expect(fineBrush!.radius).toBe(0.001);
    expect(brushSliderToRadius(0)).toBe(BRUSH_RADIUS_MIN);
    expect(brushSliderToRadius(radiusToBrushSlider(0.002))).toBeCloseTo(0.002, 6);
    expect(formatBrushRadius(0.0005)).toBe('0.05%');
    expect(formatBrushRadius(0.015)).toBe('1.5%');
    expect(formatBrushRadius(0.08)).toBe('8%');
    expect(brushSliderToRadius(parseBrushRadiusToSlider('0.25%')!)).toBeCloseTo(0.0025, 6);
  });

  it('leaves subject and background weights to the host and never crashes', () => {
    for (const invert of [false, true]) {
      const a = { ...createLocalAdjustment('subject'), invert, feather: 2 };
      for (const [x, y] of [[0, 0], [0.5, 0.5], [1, 1], [2, -1]] as const) {
        expect(maskWeight(a, x, y)).toBe(1);
        expect(maskWeight(a, x, y, 2)).toBe(1);
      }
    }
  });

  it('decodes sidecars tolerantly and clamps out-of-range values', () => {
    const decoded = decodeLocalAdjustments([
      { kind: 'radial', radius: 99, exposure: 12, feather: -3, invert: true },
      { kind: 'bogus' },
      null,
      { kind: 'linear', x0: 'nope' },
    ]);
    expect(decoded).toHaveLength(2);
    expect(decoded[0]!.radius).toBe(2);
    expect(decoded[0]!.exposure).toBe(4);
    expect(decoded[0]!.feather).toBe(0);
    expect(decoded[1]!.kind).toBe('linear');
    expect(decoded[1]!.x0).toBe(0.5);
    expect(decodeLocalAdjustments(undefined)).toEqual([]);
    expect(decodeLocalAdjustments('nope')).toEqual([]);
  });

  it('paints a brush stroke and subtracts an erase stroke', () => {
    const brush = {
      ...createLocalAdjustment('brush'),
      strokes: [
        { points: [[0.2, 0.5], [0.8, 0.5]] as [number, number][], radius: 0.1, feather: 0.5 },
        { points: [[0.5, 0.5]] as [number, number][], radius: 0.05, feather: 0.5, erase: true },
      ],
    };
    expect(maskWeight(brush, 0.2, 0.5)).toBe(1);
    expect(maskWeight(brush, 0.5, 0.5)).toBeLessThan(0.2);
    expect(maskWeight(brush, 0.2, 0.9)).toBe(0);
    const [decoded] = decodeLocalAdjustments([brush]);
    expect(decoded!.kind).toBe('brush');
    expect(decoded!.strokes).toHaveLength(2);
    expect(localAdjustmentLabel(decoded!, 0)).toBe('Brush 1');
  });

  it('decodes, clamps, and evaluates rotated radial ellipses identically across aspects', () => {
    const legacy = { ...createLocalAdjustment('radial'), radius: 0.25, radiusY: 0.08, feather: 0.2 };
    const [rotated, clamped, old] = decodeLocalAdjustments([
      { ...legacy, angle: 90 },
      { ...legacy, angle: 400 },
      legacy,
    ]);
    expect(rotated!.angle).toBe(90);
    expect(clamped!.angle).toBe(180);
    expect(old).not.toHaveProperty('angle');

    // Aspect = 1.5 (e.g. 180x120): 90 deg rotation moves major radius (0.25 * W = 0.375 * H) vertically.
    expect(maskWeight(rotated!, 0.5, 0.7, 1.5)).toBeGreaterThan(0.9);
    expect(maskWeight(rotated!, 0.7, 0.5, 1.5)).toBeLessThan(0.05);

    // 45 deg diagonal ellipse: along +dx/+dy lies inside major axis, perpendicular lies outside.
    const diag = { ...createLocalAdjustment('radial'), radius: 0.25, radiusY: 0.06, angle: 45, feather: 0.2 };
    expect(maskWeight(diag, 0.6, 0.65, 1.5)).toBeGreaterThan(0.9);
    expect(maskWeight(diag, 0.6, 0.35, 1.5)).toBeLessThan(0.05);
  });

  it('round-trips the WP-3C range controls and clamps them to the host ranges', () => {
    const decoded = decodeLocalAdjustments([{
      kind: 'linear', id: 'local-7',
      opacity: 0.5, grayscale: 60,
      lumaLow: 0.2, lumaHigh: 1.4, lumaFeather: 0.3,
      colorHue: 120, colorTolerance: 45, colorSaturation: 0.4,
    }]);
    expect(decoded[0]).toMatchObject({
      opacity: 0.5, grayscale: 60,
      lumaLow: 0.2, lumaHigh: 1.4, lumaFeather: 0.3,
      colorHue: 120, colorTolerance: 45, colorSaturation: 0.4,
    });
    // Out of range values are clamped, not dropped, and an older sidecar keeps
    // the neutral defaults (no opacity/grayscale/window keys at all).
    const clamped = decodeLocalAdjustments([{
      kind: 'radial', id: 'local-8',
      opacity: 3, grayscale: -20, lumaLow: -9, lumaHigh: 9, lumaFeather: 4,
      colorHue: 400, colorTolerance: 999, colorSaturation: 7,
    }]);
    expect(clamped[0]).toMatchObject({
      opacity: 1, grayscale: 0,
      lumaLow: -0.5, lumaHigh: 1.5, lumaFeather: 0.5,
      colorHue: 360, colorTolerance: 180, colorSaturation: 1,
    });
    const legacy = decodeLocalAdjustments([{ kind: 'linear', id: 'local-9' }]);
    expect(legacy[0]).not.toHaveProperty('opacity');
    expect(legacy[0]).not.toHaveProperty('colorTolerance');
    // The mask weight itself stays geometry-only: the overlay and the grade
    // share it, and a restriction is a pixel test the host owns.
    const plain = createLocalAdjustment('linear');
    const restricted: LocalAdjustment = { ...plain, x0: 0.5, y0: 0, x1: 0.5, y1: 1, opacity: 0.25, lumaLow: 0.9 };
    expect(maskWeight(restricted, 0.5, 0.5))
      .toBeCloseTo(maskWeight(plain, 0.5, 0.5), 6);
  });

  it('folds boolean components into one mask weight and clamps them on the wire', () => {
    // A full-frame gradient (everything selected) plus an ellipse in the middle:
    // union keeps 1, intersect keeps the ellipse, subtract removes it.
    const base = { ...createLocalAdjustment('linear'), x0: -1, y0: 0.5, x1: -1, y1: 0.5, feather: 0.02 };
    const ellipse = { ...createMaskComponent('radial', 'subtract'), cx: 0.5, cy: 0.5, radius: 0.25, feather: 0.05 };
    const inside = (layer: ReturnType<typeof createLocalAdjustment>) => maskWeight(layer, 0.5, 0.5);
    const outside = (layer: ReturnType<typeof createLocalAdjustment>) => maskWeight(layer, 0.95, 0.05);

    const subtract = { ...base, components: [{ ...ellipse, op: 'subtract' as const }] };
    expect(inside(subtract)).toBeLessThan(0.05);
    expect(outside(subtract)).toBeGreaterThan(0.95);
    const intersect = { ...base, components: [{ ...ellipse, op: 'intersect' as const }] };
    expect(inside(intersect)).toBeGreaterThan(0.95);
    expect(outside(intersect)).toBeLessThan(0.05);
    // Intersecting with an ellipse that is nowhere near a pixel drops it.
    const union = { ...base, components: [{ ...ellipse, op: 'union' as const, cx: 0.1, cy: 0.1 }] };
    expect(inside(union)).toBeGreaterThan(0.95);

    const decoded = decodeLocalAdjustments([{
      kind: 'radial', id: 'local-20',
      components: [
        { op: 'union', kind: 'radial', cx: 0.2, cy: 0.3, radius: 0.4, feather: 0.2 },
        { op: 'subtract', kind: 'linear', x0: 0.1, x1: 0.9 },
        { op: 'bogus', kind: 'radial' },
        { op: 'intersect', kind: 'nope' },
      ],
    }]);
    const components = decoded[0]!.components!;
    expect(components).toHaveLength(2);
    expect(components[0]).toMatchObject({ op: 'union', kind: 'radial', cx: 0.2, cy: 0.3, radius: 0.4 });
    expect(components[1]).toMatchObject({ op: 'subtract', kind: 'linear', x0: 0.1, x1: 0.9 });
    // Five components are cut to four, and an out-of-range radius is clamped.
    const many = decodeLocalAdjustments([{
      kind: 'radial', id: 'local-21',
      components: Array.from({ length: 5 }, () => ({ op: 'union', kind: 'radial', radius: 9 })),
    }]);
    expect(many[0]!.components).toHaveLength(4);
    expect(many[0]!.components![0]!.radius).toBe(2);
    // A layer without components keeps no key at all.
    expect(decodeLocalAdjustments([{ kind: 'linear', id: 'local-22' }])[0]).not.toHaveProperty('components');
  });
  it('round-trips local clarity and clamps it to the host range', () => {
    const decoded = decodeLocalAdjustments([{ kind: 'linear', id: 'local-30', clarity: -35 }]);
    expect(decoded[0]!.clarity).toBe(-35);
    const clamped = decodeLocalAdjustments([
      { kind: 'linear', id: 'local-31', clarity: 400 },
      { kind: 'linear', id: 'local-32', clarity: -400 },
    ]);
    expect(clamped[0]!.clarity).toBe(100);
    expect(clamped[1]!.clarity).toBe(-100);
    // An older sidecar keeps no key: the host defaults to no clarity.
    expect(decodeLocalAdjustments([{ kind: 'linear', id: 'local-33' }])[0]).not.toHaveProperty('clarity');
  });
  it('keeps a mask name and its eye across the wire, with the host defaults', () => {
    const decoded = decodeLocalAdjustments([
      { kind: 'radial', id: 'local-a', name: '  Face  ', enabled: false },
      { kind: 'linear', id: 'local-b', name: '   ', enabled: true },
    ]);
    expect(decoded[0]).toMatchObject({ name: 'Face', enabled: false });
    // A blank name falls back to the generated label, and only an explicit
    // `false` hides a layer: an older sidecar has neither key and stays visible.
    expect(decoded[1]).not.toHaveProperty('name');
    expect(decoded[1]).toMatchObject({ enabled: true });
    const legacy = decodeLocalAdjustments([{ kind: 'brush', id: 'local-c' }]);
    expect(legacy[0]).not.toHaveProperty('enabled');
    expect(legacy[0]).not.toHaveProperty('name');
    // Long names are cut to the panel's budget rather than rejected.
    const long = decodeLocalAdjustments([{ kind: 'linear', id: 'local-d', name: 'x'.repeat(90) }]);
    expect(long[0]!.name).toHaveLength(64);
  });
});

describe('print-side optical dodge/burn layers', () => {
  it('creates a layer with the kind geometry and no exposure change', () => {
    const radial = createDodgeBurnLayer('radial');
    const linear = createDodgeBurnLayer('linear');
    expect(radial.kind).toBe('radial');
    expect(radial.id).not.toBe(linear.id);
    expect(radial.ev).toBe(0);
    expect(radial.invert).toBe(false);
    expect(radial.feather).toBe(0.35);
    expect(radial).toMatchObject({ cx: 0.5, cy: 0.5, radius: 0.5 });
    // The layer carries no grade fields at all: EV is the only strength.
    expect(radial).not.toHaveProperty('exposure');
    expect(radial).not.toHaveProperty('opacity');
  });

  it('clamps the paper exposure change and the geometry to the wire ranges', () => {
    const layer = { ...createDodgeBurnLayer('linear'), ev: 9, feather: 4, x0: -3 };
    const clamped = clampDodgeBurnLayer(layer);
    expect(clamped.ev).toBe(DODGE_BURN_EV_RANGE[1]);
    expect(clamped.feather).toBe(2);
    expect(clamped.x0).toBe(-1);
    expect(clampDodgeBurnLayer({ ...layer, ev: -9 }).ev).toBe(DODGE_BURN_EV_RANGE[0]);
  });

  it('decodes tolerantly: unknown kinds dropped, junk forgotten, 16 layers kept', () => {
    const decoded = decodeDodgeBurn([
      { ...createDodgeBurnLayer('radial'), id: 'dodge-a', ev: 1.5 },
      { kind: 'nope' },
      'junk',
      { id: 'dodge-b', kind: 'linear', ev: -2, feather: 0.5 },
    ]);
    expect(decoded.map((layer) => layer.id)).toEqual(['dodge-a', 'dodge-b']);
    expect(decoded[0]!.ev).toBe(1.5);
    expect(decoded[1]).toMatchObject({ kind: 'linear', ev: -2, feather: 0.5 });
    // Missing and junk input is the empty list a pre-WP-3E document has.
    expect(decodeDodgeBurn(undefined)).toEqual([]);
    expect(decodeDodgeBurn({ dodgeBurn: [] })).toEqual([]);
    expect(decodeDodgeBurn('nope')).toEqual([]);
    // A too-long list is cut, not rejected.
    const many = decodeDodgeBurn(Array.from({ length: 20 }, (_, i) => ({ id: `dodge-${i}`, kind: 'radial' })));
    expect(many).toHaveLength(DODGE_BURN_MAX_LAYERS);
    // A layer with no `ev` is a no-op, not an error.
    expect(decodeDodgeBurn([{ id: 'dodge-c', kind: 'radial' }])[0]!.ev).toBe(0);
  });

  it('carries the mask shape and refinement strokes through the decode', () => {
    const [brush, subject] = decodeDodgeBurn([
      { id: 'dodge-brush', kind: 'brush', radius: 0.05, strokes: [{ points: [[0.2, 0.3], [0.4, 0.5]], radius: 0.04 }] },
      { id: 'dodge-subject', kind: 'subject', invert: true, brushErase: true, strokes: [{ points: [[0.1, 0.1]], radius: 0.02 }] },
    ]);
    expect(brush!.radius).toBe(0.05);
    expect(brush!.strokes?.[0]?.points).toEqual([[0.2, 0.3], [0.4, 0.5]]);
    expect(subject!.invert).toBe(true);
    expect(subject!.strokes).toHaveLength(1);
    // Components are shared with the local masks, including their clamp.
    const [withComponent] = decodeDodgeBurn([{
      id: 'dodge-hero', kind: 'radial',
      components: [{ op: 'subtract', kind: 'radial', radius: 9 }],
    }]);
    expect(withComponent!.components?.[0]?.radius).toBe(2);
  });

  it('counts a layer as active only when it can still move the paper exposure', () => {
    expect(dodgeBurnActive([])).toBe(false);
    expect(dodgeBurnActive(undefined)).toBe(false);
    expect(dodgeBurnActive([{ ...createDodgeBurnLayer('radial'), ev: 0 }])).toBe(false);
    expect(dodgeBurnActive([{ ...createDodgeBurnLayer('radial'), ev: 1, enabled: false }])).toBe(false);
    expect(dodgeBurnActive([
      { ...createDodgeBurnLayer('radial'), ev: 0 },
      { ...createDodgeBurnLayer('linear'), ev: -0.5 },
    ])).toBe(true);
  });

  it('shares one mask weight with the local grades, so a shape means one region', () => {
    const shape = { cx: 0.4, cy: 0.6, radius: 0.25, radiusY: 0.35, angle: 20, feather: 0.4 };
    const dodge = { ...createDodgeBurnLayer('radial'), ...shape };
    const local = { ...createLocalAdjustment('radial'), ...shape };
    const probes: [number, number][] = [[0.4, 0.6], [0.5, 0.6], [0.6, 0.7], [0.9, 0.1]];
    for (const [x, y] of probes) {
      expect(maskWeight(dodge, x, y, 1.5)).toBeCloseTo(maskWeight(local, x, y, 1.5), 12);
    }
    // And the invert flag means the same thing in both.
    expect(maskWeight({ ...dodge, invert: true }, 0.4, 0.6, 1.5))
      .toBeCloseTo(1 - maskWeight(dodge, 0.4, 0.6, 1.5), 12);
  });
});
