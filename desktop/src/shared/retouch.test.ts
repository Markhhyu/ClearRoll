import { describe, expect, it } from 'vitest';
import { GEOMETRY_DEFAULT } from './geometry';
import { decodeSidecar, encodeSidecar, newSidecar } from './sidecar';
import {
  canvasNormToSourceNorm,
  createRetouchOp,
  decodeRetouchOps,
  encodeRetouchOps,
  sourceNormToCanvasNorm,
  wireRetouchOps,
} from './retouch';

describe('retouch shared model & coordinate mapping', () => {
  it('clamps and round-trips retouch ops cleanly', () => {
    const op = createRetouchOp({
      id: 'spot-1',
      mode: 'fast',
      feather: 1.5,
      seed: -5,
      protectSubject: true,
      strokes: [
        { points: [[-0.2, 0.5], [1.4, 0.8]], radius: 0.9 },
        { points: [[0.5, 0.5]], radius: 0.0001, erase: true },
      ],
    });
    expect(op.feather).toBe(1);
    expect(op.seed).toBe(0);
    expect(op.strokes[0]!.radius).toBe(0.35);
    expect(op.strokes[0]!.points).toEqual([[0, 0.5], [1, 0.8]]);
    expect(op.strokes[1]!.radius).toBe(0.002);

    const decoded = decodeRetouchOps([op]);
    expect(decoded).toEqual([op]);
    expect(encodeRetouchOps(decoded)).toEqual([op]);
    expect(wireRetouchOps(decoded)).toHaveLength(1);
  });

  it.each(['clone', 'heal'] as const)('keeps a normalized %s anchor in the recipe and host request', (mode) => {
    const op = createRetouchOp({
      id: 'clone-1',
      mode,
      source: [0.25, 0.75],
      strokes: [{ points: [[0.5, 0.5]], radius: 0.03 }],
    });
    const decoded = decodeSidecar(encodeSidecar({ ...newSidecar(), retouch: [op] }));
    expect(decoded.retouch).toEqual([op]);
    expect(wireRetouchOps(decoded.retouch)[0]).toMatchObject({ mode, source: [0.25, 0.75] });
    expect(decodeRetouchOps([{ ...op, source: undefined }])).toBeUndefined();
    expect(decodeRetouchOps([{ ...op, source: [1.2, 0] }])).toBeUndefined();
  });

  it('keeps retouch omitted in newSidecar and round-trips non-empty retouch in Sidecar JSON', () => {
    const empty = newSidecar();
    expect(empty.retouch).toBeUndefined();
    expect('retouch' in empty).toBe(false);

    const op = createRetouchOp({
      id: 'spot-2',
      strokes: [{ points: [[0.2, 0.3], [0.3, 0.4]], radius: 0.03 }],
    });
    const encoded = encodeSidecar({ ...empty, retouch: [op] });
    expect(Array.isArray(encoded.retouch)).toBe(true);
    const decoded = decodeSidecar(encoded);
    expect(decoded.retouch).toEqual([op]);
  });

  it('inverts canvas <-> source normalised coordinates accurately across crop and rotation', () => {
    const geom = {
      ...GEOMETRY_DEFAULT,
      crop: { x: 0.1, y: 0.2, width: 0.6, height: 0.5 },
      quarterTurns: 1,
      angle: 7.5,
      flipH: true,
    };
    const size = { width: 6000, height: 4000 };
    const canvasPt = { x: 0.42, y: 0.63 };
    const srcPt = canvasNormToSourceNorm(canvasPt, geom, size);
    const back = sourceNormToCanvasNorm(srcPt, geom, size);
    expect(back.x).toBeCloseTo(canvasPt.x, 5);
    expect(back.y).toBeCloseTo(canvasPt.y, 5);
  });

  it('round-trips optional AI model provenance on RetouchOp without leaking it to engine wire', () => {
    const op = createRetouchOp({
      id: 'spot-model-1',
      mode: 'fast',
      model: {
        id: 'app.clearroll.model.big-lama-fp16',
        version: '1.0.0',
        sha256: 'ABCDEF0123456789'.repeat(4),
      },
      strokes: [{ points: [[0.1, 0.2], [0.2, 0.3]], radius: 0.03 }],
    });
    expect(op.model).toEqual({
      id: 'app.clearroll.model.big-lama-fp16',
      version: '1.0.0',
      sha256: 'abcdef0123456789'.repeat(4),
    });

    const encoded = encodeSidecar({ ...newSidecar(), retouch: [op] });
    const decoded = decodeSidecar(JSON.parse(JSON.stringify(encoded)));
    expect(decoded.retouch?.[0]?.model).toEqual(op.model);

    const wired = wireRetouchOps(decoded.retouch);
    expect(wired).toHaveLength(1);
    expect('model' in wired[0]!).toBe(false);
  });
});
