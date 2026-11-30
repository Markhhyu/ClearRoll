// autoLevel.test.ts — synthetic frames only: no host, no canvas, no DOM.
// A horizon is a row-quantised step edge, which is exactly the case where a
// per-pixel gradient-direction histogram would call a 3 deg tilt level; the
// detector has to find it from where the edge positions line up.
import { describe, expect, it } from 'vitest';
import { detectLevelAngle, quarterDirection, type LevelAngle } from './autoLevel';
import { straightenAngle } from './geometry';

type Format = 'rgba8' | 'rgba16';
interface Frame {
  width: number;
  height: number;
  data: Uint8Array;
  format: Format;
}

const byte = (v: number) => Math.max(0, Math.min(255, Math.round(v)));

function frame(width: number, height: number, format: Format, shade: (x: number, y: number) => number): Frame {
  const channels = format === 'rgba16' ? 8 : 4;
  const data = new Uint8Array(width * height * channels);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const v = byte(shade(x, y));
      const o = (y * width + x) * channels;
      if (format === 'rgba16') {
        // Little-endian UNORM16: v/255 scaled by 65535.
        const u = v * 257;
        data[o] = u & 255; data[o + 1] = (u >> 8) & 255;
        data[o + 2] = u & 255; data[o + 3] = (u >> 8) & 255;
        data[o + 4] = u & 255; data[o + 5] = (u >> 8) & 255;
        data[o + 6] = 255; data[o + 7] = 255;
      } else {
        data[o] = v; data[o + 1] = v; data[o + 2] = v; data[o + 3] = 255;
      }
    }
  }
  return { width, height, data, format };
}

/** Dark above, bright below, boundary tilted by `tilt` degrees. */
function horizonFrame(width = 640, height = 480, tilt = 3, format: Format = 'rgba8'): Frame {
  const k = Math.tan((tilt * Math.PI) / 180);
  return frame(width, height, format, (x, y) => (y < height / 2 + k * (x - width / 2) ? 40 : 200));
}

/** A vertical boundary leaning right as it goes down by `tilt` degrees. */
function verticalFrame(width = 640, height = 480, tilt = 2, format: Format = 'rgba8'): Frame {
  const k = Math.tan((tilt * Math.PI) / 180);
  return frame(width, height, format, (x, y) => (x < width / 2 + k * (y - height / 2) ? 40 : 200));
}

function noiseFrame(width = 640, height = 480, format: Format = 'rgba8'): Frame {
  let s = 0x2545f491;
  const rand = () => ((s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 4294967296);
  return frame(width, height, format, () => 20 + rand() * 215);
}

/** Concentric rings: strong edges in every direction, none of them a line. */
function ringsFrame(width = 640, height = 480): Frame {
  const cx = width / 2, cy = height / 2;
  return frame(width, height, 'rgba8', (x, y) => 128 + 80 * Math.sin(0.25 * Math.hypot(x - cx, y - cy)));
}

function found(image: Frame): LevelAngle {
  const result = detectLevelAngle(image);
  expect(result).not.toBeNull();
  return result!;
}

describe('detectLevelAngle', () => {
  it('finds a 3 degree horizon', () => {
    const result = found(horizonFrame());
    expect(result.kind).toBe('horizontal');
    expect(Math.abs(result.angle - 3)).toBeLessThan(0.4);
    expect(result.confidence).toBeGreaterThan(0.5);
  });

  it('finds a level horizon at 0 degrees', () => {
    const result = found(horizonFrame(640, 480, 0));
    expect(result.kind).toBe('horizontal');
    expect(Math.abs(result.angle)).toBeLessThan(0.2);
  });

  it('finds a tilted vertical and reports it as vertical', () => {
    const result = found(verticalFrame());
    expect(result.kind).toBe('vertical');
    expect(Math.abs(result.angle + 2)).toBeLessThan(0.4);
  });

  it('uses the same sign as straightenAngle', () => {
    const image = horizonFrame();
    const angle = found(image).angle;
    const k = Math.tan((3 * Math.PI) / 180);
    // Two points on the horizon the detector just measured, in source uv.
    const left = { x: 0, y: (image.height / 2 - (k * image.width) / 2) / image.height };
    const right = { x: 1, y: (image.height / 2 + (k * image.width) / 2) / image.height };
    const drawn = straightenAngle(left, right, { width: image.width, height: image.height });
    expect(drawn).not.toBeNull();
    expect(Math.sign(angle)).toBe(Math.sign(drawn!));
    expect(Math.abs(angle - drawn!)).toBeLessThan(0.4);
  });

  it('reads an rgba16 frame', () => {
    const result = found(horizonFrame(640, 480, 3, 'rgba16'));
    expect(result.kind).toBe('horizontal');
    expect(Math.abs(result.angle - 3)).toBeLessThan(0.4);
  });

  it('refuses noise', () => {
    expect(detectLevelAngle(noiseFrame())).toBeNull();
  });

  it('refuses a symmetric texture', () => {
    expect(detectLevelAngle(ringsFrame())).toBeNull();
  });

  it('refuses a flat frame', () => {
    expect(detectLevelAngle(frame(640, 480, 'rgba8', () => 128))).toBeNull();
  });

  it('refuses a line beyond the search limit', () => {
    expect(detectLevelAngle(horizonFrame(640, 480, 30))).toBeNull();
  });

  it('is fast enough for the crop tool', () => {
    const started = performance.now();
    detectLevelAngle(horizonFrame(1600, 1200, 3));
    expect(performance.now() - started).toBeLessThan(500);
  });
});

describe('quarterDirection', () => {
  it('folds a line direction exactly as straightenAngle does', () => {
    const image = { width: 100, height: 100 };
    for (let deg = -140; deg <= 140; deg += 5) {
      const rad = (deg * Math.PI) / 180;
      const a = { x: 0.5, y: 0.5 };
      const b = { x: 0.5 + Math.cos(rad), y: 0.5 + Math.sin(rad) };
      const drawn = straightenAngle(a, b, image);
      expect(drawn).not.toBeNull();
      expect(quarterDirection(deg)).toBeCloseTo(drawn!, 6);
    }
  });
});
