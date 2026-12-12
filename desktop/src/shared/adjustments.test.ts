import { describe, expect, it } from 'vitest';
import {
  ADJUSTMENTS_DEFAULT,
  CURVE_IDENTITY,
  CURVES_IDENTITY,
  HSL_BAND_COUNT,
  HSL_BANDS,
  LAYER2_BALANCE_OFFSET,
  LAYER2_HSL_OFFSET,
  LAYER2_RESERVED_OFFSET,
  LAYER2_SETTINGS_FLOATS,
  SRGB_MID_GREY,
  type Adjustments,
  type HslMix,
  applyLayer2,
  decodeAdjustments,
  evaluateCurve,
  hslIsNeutral,
  hslNeutral,
  insertPoint,
  isNeutral,
  layer2Settings,
  layer2Uniforms,
  tonePosition,
  wireAdjustments,
  withDodgeBurn,
} from './adjustments';
import { createDodgeBurnLayer, type DodgeBurnLayer } from './localAdjust';
import { createLocalAdjustment } from './localAdjust';
import { decodeSidecar, encodeSidecar, newSidecar } from './sidecar';

describe('layer 2', () => {
  it('is the identity at its defaults', () => {
    const data = new Float32Array([0.1, 0.5, 0.9, 1, 0.3, 0.3, 0.3, 1]);
    const copy = data.slice();
    applyLayer2(data, 2, 1, ADJUSTMENTS_DEFAULT, SRGB_MID_GREY);
    for (let i = 0; i < data.length; i++) expect(data[i]).toBeCloseTo(copy[i]!, 6);
    expect(isNeutral(ADJUSTMENTS_DEFAULT)).toBe(true);
  });

  it('a stop of exposure brightens mid-grey', () => {
    const data = new Float32Array([SRGB_MID_GREY, SRGB_MID_GREY, SRGB_MID_GREY, 1]);
    applyLayer2(data, 1, 1, { ...ADJUSTMENTS_DEFAULT, exposure: 1 }, SRGB_MID_GREY);
    expect(data[0]).toBeGreaterThan(SRGB_MID_GREY + 0.1);
  });

  it('pivots the tone regions on mid-grey', () => {
    expect(tonePosition(SRGB_MID_GREY, SRGB_MID_GREY)).toBeCloseTo(0.5);
    expect(tonePosition(0, SRGB_MID_GREY)).toBe(0);
    expect(tonePosition(1, SRGB_MID_GREY)).toBeCloseTo(1);
  });

  it('curves: the identity is the identity, a point bends it', () => {
    for (const x of [0, 0.25, 0.5, 1]) expect(evaluateCurve(CURVE_IDENTITY, x)).toBeCloseTo(x, 6);
    const { curve } = insertPoint(CURVE_IDENTITY, 0.5, 0.7);
    expect(evaluateCurve(curve, 0.5)).toBeCloseTo(0.7, 6);
  });

  it('decodes Swift curves (CGPoint as [x, y])', () => {
    const a = decodeAdjustments({ curves: { rgb: { points: [[0, 0], [0.5, 0.6], [1, 1]] } }, exposure: 0.5 });
    expect(a.curves.rgb.points).toHaveLength(3);
    expect(a.exposure).toBe(0.5);
    expect(a.enabled).toBe(true);
  });

  it('puts local layers on the wire under the key the native host parses', () => {
    const layer = { ...createLocalAdjustment('radial'), exposure: 1, feather: 0.5 };
    const wired = wireAdjustments({ ...ADJUSTMENTS_DEFAULT, exposure: 0.5, local: [layer] });
    expect(wired).toMatchObject({ exposure: 0.5 });
    expect(wired.localAdjustments).toEqual([layer]);
    // `local` is the sidecar's key; the host reads `localAdjustments` and
    // ignores anything else, so leaking `local` would be silently inert.
    expect(wired).not.toHaveProperty('local');
  });

  it('sends an empty layer list so the host can take its exact bypass', () => {
    expect(wireAdjustments(ADJUSTMENTS_DEFAULT).localAdjustments).toEqual([]);
  });
});

// One non-default adjustment exercising every pre-WP-3D scalar, a bent curve
// and all four colour-balance zones — the body the legacy block was captured on.
const RICH: Adjustments = {
  ...ADJUSTMENTS_DEFAULT,
  temperature: 23,
  tint: -17,
  exposure: 0.35,
  contrast: 12,
  brightness: -8,
  saturation: 15,
  highlights: -22,
  shadows: 31,
  blackPoint: 4,
  whitePoint: 6,
  curves: { ...CURVES_IDENTITY, rgb: { points: [[0, 0], [0.5, 0.62], [1, 1]] } },
  colorBalance: {
    master: { hue: 30, saturation: 0.2, luminance: 0.1 },
    shadows: { hue: 200, saturation: -0.15, luminance: -0.05 },
    midtones: { hue: 120, saturation: 0.1, luminance: 0.02 },
    highlights: { hue: 60, saturation: 0.05, luminance: 0.03 },
    balance: 0,
  },
  vignette: { amount: -18, midpoint: 42 },
  local: [],
};

// settings[0…31] captured from this file before the mixer existed. Indices
// above 31 are new, so this array staying equal is the whole legacy promise.
const LEGACY_SETTINGS = [
  1, 1.0413999557495117, 1.020400047302246, 0.9585999846458435, 1.274560570716858, 0.11999999731779099,
  -0.07999999821186066, 1.149999976158142, -0.2199999988079071, 0.3100000023841858, 0.03999999910593033,
  0.05999999865889549, 0, -0.18000000715255737, 0.41999998688697815, 1, 0.04330126941204071,
  3.0616169246677665e-18, -0.04330126941204071, 0.03523847460746765, -0.006511806510388851,
  -0.028726667165756226, -0.012500000186264515, 0.02500000037252903, -0.012500000186264515,
  0.0062500000931322575, 0.0062500000931322575, -0.012500000186264515, 0.02500000037252903,
  -0.012500000186264515, 0.004999999888241291, 0.007499999832361937,
];

describe('layer 2 HSL mixer', () => {
  it('names the eight bands in the order the kernel reads them', () => {
    expect(HSL_BANDS).toEqual(['red', 'orange', 'yellow', 'green', 'cyan', 'blue', 'purple', 'magenta']);
    expect(HSL_BAND_COUNT).toBe(8);
  });

  it('is a 64-float block that is all zero from the mixer slot on at its defaults', () => {
    const settings = layer2Settings(ADJUSTMENTS_DEFAULT, SRGB_MID_GREY);
    expect(LAYER2_SETTINGS_FLOATS).toBe(64);
    expect(settings).toHaveLength(64);
    expect(LAYER2_HSL_OFFSET).toBe(32);
    expect(LAYER2_BALANCE_OFFSET).toBe(56);
    expect(LAYER2_RESERVED_OFFSET).toBe(57);
    expect(Array.from(settings.slice(LAYER2_HSL_OFFSET))).toEqual(new Array<number>(32).fill(0));
    expect(Array.from(settings.slice(LAYER2_RESERVED_OFFSET))).toEqual(new Array<number>(7).fill(0));
    expect(layer2Uniforms(ADJUSTMENTS_DEFAULT).hsl).toEqual(new Array<number>(24).fill(0));
  });

  it('clamps out-of-range values and drops non-finite ones', () => {
    const decoded = decodeAdjustments({
      hsl: {
        hue: [150, -150, 100, -100, 0, 12.5, 'x', Infinity],
        sat: [-999, 999],
        lum: [7],
      },
    });
    expect(decoded.hsl.hue).toEqual([100, -100, 100, -100, 0, 12.5, 0, 0]);
    expect(decoded.hsl.sat).toEqual([-100, 100, 0, 0, 0, 0, 0, 0]);
    expect(decoded.hsl.lum).toEqual([7, 0, 0, 0, 0, 0, 0, 0]);
    // The uniform block carries `-1…1`, so the clamp is visible there too.
    // Band-major: hue0, sat0, lum0, hue1, sat1, lum1, hue2, sat2, …
    expect(layer2Uniforms(decoded).hsl.slice(0, 8)).toEqual([1, -1, 7 / 100, -1, 1, 0, 1, 0]);
  });

  it('pads short band lists with zero and truncates long ones', () => {
    const short = decodeAdjustments({ hsl: { hue: [40, -20], sat: [10], lum: [] } });
    expect(short.hsl.hue).toEqual([40, -20, 0, 0, 0, 0, 0, 0]);
    expect(short.hsl.sat).toEqual([10, 0, 0, 0, 0, 0, 0, 0]);
    expect(short.hsl.lum).toEqual(new Array<number>(8).fill(0));
    const long = decodeAdjustments({ hsl: { hue: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], sat: [], lum: [] } });
    expect(long.hsl.hue).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    // Junk at the top level is the same as an absent key: neutral, not a throw.
    expect(decodeAdjustments({ hsl: 'red' }).hsl).toEqual(hslNeutral());
    expect(decodeAdjustments({}).hsl).toEqual(hslNeutral());
  });

  it('packs band `n` at 32 + n * 3 without bleeding into a neighbour', () => {
    const mixer: HslMix = {
      hue: [0, 0, 50, 0, 0, 0, 0, 0],
      sat: [0, 0, 0, 0, 0, 0, 0, -25],
      lum: [0, 0, 0, 0, 0, 0, 75, 0],
    };
    const settings = layer2Settings({ ...ADJUSTMENTS_DEFAULT, hsl: mixer }, SRGB_MID_GREY);
    expect(settings[LAYER2_HSL_OFFSET + 2 * 3]).toBe(0.5);
    expect(settings[LAYER2_HSL_OFFSET + 7 * 3 + 1]).toBe(-0.25);
    expect(settings[LAYER2_HSL_OFFSET + 6 * 3 + 2]).toBe(0.75);
    // Exactly three of the 24 values moved: no band leaks into its neighbours.
    expect(Array.from(settings.slice(LAYER2_HSL_OFFSET, LAYER2_BALANCE_OFFSET)).filter((v) => v !== 0)).toHaveLength(3);
  });

  it('keeps the band order through the host wire and the decode', () => {
    const mixer: HslMix = {
      hue: [10, 20, 30, 40, 50, 60, 70, 80],
      sat: [-10, -20, -30, -40, -50, -60, -70, -80],
      lum: [1, 2, 3, 4, 5, 6, 7, 8],
    };
    const wired = wireAdjustments({ ...ADJUSTMENTS_DEFAULT, hsl: mixer });
    // The host parses `adjustments.hsl` off this exact object.
    expect(wired.hsl).toEqual(mixer);
    const back = decodeAdjustments(wired);
    expect(back.hsl).toEqual(mixer);
    const settings = layer2Settings(back, SRGB_MID_GREY);
    for (let band = 0; band < HSL_BAND_COUNT; band++) {
      expect(settings[LAYER2_HSL_OFFSET + band * 3]).toBeCloseTo(mixer.hue[band]! / 100, 6);
      expect(settings[LAYER2_HSL_OFFSET + band * 3 + 1]).toBeCloseTo(mixer.sat[band]! / 100, 6);
      expect(settings[LAYER2_HSL_OFFSET + band * 3 + 2]).toBeCloseTo(mixer.lum[band]! / 100, 6);
    }
  });

  it('leaves the pre-WP-3D block float-for-float', () => {
    expect(Array.from(layer2Settings(RICH, SRGB_MID_GREY).slice(0, LAYER2_HSL_OFFSET))).toEqual(LEGACY_SETTINGS);
    // A moved mixer must not shift or rescale any earlier slot either.
    const moved: HslMix = { hue: [5, 5, 5, 5, 5, 5, 5, 5], sat: [-5, -5, -5, -5, -5, -5, -5, -5], lum: [9, 9, 9, 9, 9, 9, 9, 9] };
    expect(Array.from(layer2Settings({ ...RICH, hsl: moved }, SRGB_MID_GREY).slice(0, LAYER2_HSL_OFFSET)))
      .toEqual(LEGACY_SETTINGS);
  });

  it('treats a document written before the mixer like an all-zero mixer', () => {
    const oldWire = wireAdjustments(RICH);
    delete oldWire.hsl;
    expect(Array.from(layer2Settings(decodeAdjustments(oldWire), SRGB_MID_GREY)))
      .toEqual(Array.from(layer2Settings(RICH, SRGB_MID_GREY)));
    // A preset applies its stored adjustments wholesale, so `hsl` may be absent.
    const withoutKey: Record<string, unknown> = { ...RICH };
    delete withoutKey.hsl;
    expect(Array.from(layer2Settings(withoutKey as unknown as Adjustments, SRGB_MID_GREY)))
      .toEqual(Array.from(layer2Settings(RICH, SRGB_MID_GREY)));
  });

  it('is neutral at zeros and active as soon as one band moves', () => {
    expect(hslIsNeutral(ADJUSTMENTS_DEFAULT.hsl)).toBe(true);
    expect(hslIsNeutral(undefined)).toBe(true);
    expect(isNeutral(ADJUSTMENTS_DEFAULT)).toBe(true);
    const moved = { ...ADJUSTMENTS_DEFAULT, hsl: { ...hslNeutral(), sat: [0, 0, 0, 0, 0, 0, 0, 5] } };
    expect(hslIsNeutral(moved.hsl)).toBe(false);
    expect(isNeutral(moved)).toBe(false);
  });

});

describe('layer 2 colour balance', () => {
  const withBalance = (balance: number): Adjustments => ({
    ...ADJUSTMENTS_DEFAULT,
    colorBalance: { ...ADJUSTMENTS_DEFAULT.colorBalance, balance },
  });

  it('packs balance alone at slot 56 and leaves the reserved tail at zero', () => {
    const atDefault = layer2Settings(ADJUSTMENTS_DEFAULT, SRGB_MID_GREY);
    expect(atDefault[LAYER2_BALANCE_OFFSET]).toBe(0);
    expect(layer2Settings(withBalance(100), SRGB_MID_GREY)[LAYER2_BALANCE_OFFSET]).toBe(1);
    expect(layer2Settings(withBalance(-100), SRGB_MID_GREY)[LAYER2_BALANCE_OFFSET]).toBe(-1);
    expect(layer2Settings(withBalance(37), SRGB_MID_GREY)[LAYER2_BALANCE_OFFSET]).toBeCloseTo(0.37, 6);
    // Exactly one slot moves: the balance does not shift or rescale the block,
    // and the reserved tail stays zero.
    const moved = [...layer2Settings(withBalance(100), SRGB_MID_GREY)]
      .flatMap((v, i) => (v === atDefault[i] ? [] : [i]));
    expect(moved).toEqual([LAYER2_BALANCE_OFFSET]);
    expect(Array.from(layer2Settings(withBalance(100), SRGB_MID_GREY).slice(LAYER2_RESERVED_OFFSET)))
      .toEqual(new Array<number>(7).fill(0));
  });

  it('clamps to ±100, reads junk as 0 and stays inside the uniform range', () => {
    const decoded = (balance: unknown) => decodeAdjustments({ colorBalance: { balance } }).colorBalance.balance;
    expect(decoded(150)).toBe(100);
    expect(decoded(-150)).toBe(-100);
    expect(decoded(100)).toBe(100);
    expect(decoded(-100)).toBe(-100);
    expect(decoded(Infinity)).toBe(0);
    expect(decoded(NaN)).toBe(0);
    expect(decoded('50')).toBe(0);
    expect(decoded(null)).toBe(0);
    // An absent `colorBalance`, or junk at that level, is the neutral zero.
    expect(decodeAdjustments({}).colorBalance.balance).toBe(0);
    expect(decodeAdjustments({ colorBalance: 'red' }).colorBalance.balance).toBe(0);
    // The uniform clamps even when a caller skips the decode.
    const skipped = withBalance(1000);
    expect(layer2Settings(skipped, SRGB_MID_GREY)[LAYER2_BALANCE_OFFSET]).toBe(1);
  });

  it('keeps a document written before balance at the old settings, bit for bit', () => {
    const oldWire = structuredClone(wireAdjustments(RICH)) as Record<string, unknown>;
    delete (oldWire.colorBalance as Record<string, unknown>).balance;
    const decoded = decodeAdjustments(oldWire);
    expect(decoded.colorBalance.balance).toBe(0);
    expect(Array.from(layer2Settings(decoded, SRGB_MID_GREY)))
      .toEqual(Array.from(layer2Settings(RICH, SRGB_MID_GREY)));
    expect(layer2Settings(RICH, SRGB_MID_GREY)[LAYER2_BALANCE_OFFSET]).toBe(0);
  });

  it('carries the value on the host wire and survives the round trip', () => {
    const wired = wireAdjustments(withBalance(-40));
    expect((wired.colorBalance as { balance: number }).balance).toBe(-40);
    expect(decodeAdjustments(wired).colorBalance.balance).toBe(-40);
  });

  it('is not neutral once balance moves, so the layer runs', () => {
    expect(isNeutral(ADJUSTMENTS_DEFAULT)).toBe(true);
    for (const balance of [1, -1, 100, -100]) expect(isNeutral(withBalance(balance))).toBe(false);
  });
});

describe('print-side optical dodge/burn (WP-3E)', () => {
  const burned: DodgeBurnLayer = { ...createDodgeBurnLayer('radial'), ev: 2 };

  it('decodes an old document to an empty list and clamps what it finds', () => {
    // A sidecar written before WP-3E has no `dodgeBurn` at all.
    expect(decodeAdjustments({}).dodgeBurn).toEqual([]);
    expect(decodeAdjustments({ exposure: 0.5 }).dodgeBurn).toEqual([]);
    const decoded = decodeAdjustments({
      dodgeBurn: [
        { ...burned, ev: 9 },
        { kind: 'no_such_shape', ev: 1 },
        { ...burned, id: 'dodge-b', ev: -1 },
      ],
    });
    // The unknown kind is dropped; the rest keep their order and are clamped.
    expect(decoded.dodgeBurn?.map((layer) => layer.id)).toEqual([burned.id, 'dodge-b']);
    expect(decoded.dodgeBurn?.map((layer) => layer.ev)).toEqual([4, -1]);
  });

  it('sends only a list that can still change a pixel, under the host key', () => {
    // Nothing to inject: the payload is the one a pre-WP-3E document sends.
    const plain = wireAdjustments(ADJUSTMENTS_DEFAULT);
    expect(plain).not.toHaveProperty('opticalDodgeBurn');
    expect(plain.localAdjustments).toEqual([]);
    // A hidden layer and a layer at 0 EV also change no pixel.
    for (const quiet of [{ ...burned, ev: 0 }, { ...burned, enabled: false }]) {
      expect(wireAdjustments({ ...ADJUSTMENTS_DEFAULT, dodgeBurn: [quiet] }))
        .not.toHaveProperty('opticalDodgeBurn');
    }
    const wired = wireAdjustments({ ...ADJUSTMENTS_DEFAULT, dodgeBurn: [burned] });
    expect(wired.opticalDodgeBurn).toEqual([burned]);
    // `dodgeBurn` is the sidecar key; the host reads `opticalDodgeBurn`.
    expect(wired).not.toHaveProperty('dodgeBurn');
  });

  it('is not neutral when the only change is a dodge/burn layer', () => {
    expect(isNeutral(ADJUSTMENTS_DEFAULT)).toBe(true);
    expect(isNeutral({ ...ADJUSTMENTS_DEFAULT, dodgeBurn: [burned] })).toBe(false);
    // Removing the last layer drops the key instead of leaving an empty array,
    // so the document returns to its pre-WP-3E shape.
    const cleared = withDodgeBurn({ ...ADJUSTMENTS_DEFAULT, dodgeBurn: [burned] }, []);
    expect(cleared).not.toHaveProperty('dodgeBurn');
    expect(isNeutral(cleared)).toBe(true);
  });

  it('round-trips through the sidecar without growing an empty key', () => {
    const withLayer = { ...newSidecar(), adjustments: { ...ADJUSTMENTS_DEFAULT, dodgeBurn: [burned] } };
    const back = decodeSidecar(JSON.parse(JSON.stringify(encodeSidecar(withLayer))));
    expect(back.adjustments.dodgeBurn).toEqual([burned]);
    expect(wireAdjustments(back.adjustments).opticalDodgeBurn).toEqual([burned]);

    // A new document never writes the key; an old file keeps its exact shape.
    expect(encodeSidecar(newSidecar()).adjustments).not.toHaveProperty('dodgeBurn');
    const old = decodeSidecar({ adjustments: { exposure: 0.2 } });
    expect(old.adjustments.dodgeBurn).toEqual([]);
    const encoded = encodeSidecar(old).adjustments as Record<string, unknown>;
    expect(encoded).not.toHaveProperty('dodgeBurn');
    expect(encoded.exposure).toBe(0.2);
  });
});
