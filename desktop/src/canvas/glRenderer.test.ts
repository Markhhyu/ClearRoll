import { describe, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT } from '@shared/adjustments';
import { GEOMETRY_DEFAULT, sourcePoint, type Geometry } from '@shared/geometry';
import { GLRenderer, processedImageMap } from './glRenderer';

const native = { width: 7028, height: 4688 };
const mapped = (m: Float32Array, p: { x: number; y: number }) => ({
  x: m[0]! * p.x + m[3]! * p.y + m[6]!,
  y: m[1]! * p.x + m[4]! * p.y + m[7]!,
});

describe('backend processed preview geometry', () => {
  it('does not crop, rotate, or flip a processed frame twice', () => {
    for (let turns = 0; turns < 4; ++turns) {
      for (let flips = 0; flips < 4; ++flips) {
        const g: Geometry = { ...GEOMETRY_DEFAULT, crop: { x: 0.17, y: 0.11, width: 0.61, height: 0.72 },
          angle: 7.5, quarterTurns: turns, flipH: !!(flips & 1), flipV: !!(flips & 2) };
        const matrix = processedImageMap(g, native);
        for (const output of [{ x: 0.01, y: 0.99 }, { x: 0.8, y: 0.2 }, { x: 0.5, y: 0.5 }]) {
          const sample = mapped(matrix, sourcePoint(g, output, native));
          expect(sample.x).toBeCloseTo(output.x, 5);
          expect(sample.y).toBeCloseTo(output.y, 5);
        }
      }
    }
  });

  it('keeps cropped stale frames located in the source while the crop editor opens', () => {
    const g: Geometry = { ...GEOMETRY_DEFAULT, crop: { x: 0.25, y: 0.25, width: 0.5, height: 0.5 } };
    const matrix = processedImageMap(g, native);
    expect(mapped(matrix, { x: 0.25, y: 0.25 })).toEqual({ x: 0, y: 0 });
    expect(mapped(matrix, { x: 0.75, y: 0.75 })).toEqual({ x: 1, y: 1 });
    expect(mapped(matrix, { x: 0.1, y: 0.1 }).x).toBeLessThan(0);
  });

  it('leaves unprocessed original and legacy frames in source coordinates', () => {
    expect(mapped(processedImageMap(undefined, native), { x: 0.3, y: 0.7 })).toEqual({ x: 0.3, y: 0.7 });
  });
});

interface MockHandle {
  kind: string;
  gen: number;
  id: number;
}

function createFakeWebGL2Canvas() {
  let gen = 0;
  let lost = false;
  let nextId = 1;
  let lastError = 0;
  let drawCalls = 0;
  const listeners = new Map<string, Set<(e: Event) => void>>();

  const makeHandle = (kind: string): MockHandle => ({ kind, gen, id: nextId++ });
  const checkHandle = (h: unknown, kind: string) => {
    if (!h || typeof h !== 'object' || (h as MockHandle).kind !== kind || (h as MockHandle).gen !== gen) {
      lastError = 1282; // GL_INVALID_OPERATION
    }
  };

  const gl = {
    NO_ERROR: 0,
    MAX_TEXTURE_SIZE: 0x0d33,
    VERTEX_SHADER: 0x8b31,
    FRAGMENT_SHADER: 0x8b30,
    COMPILE_STATUS: 0x8b81,
    LINK_STATUS: 0x8b82,
    ARRAY_BUFFER: 0x8892,
    STATIC_DRAW: 0x88e4,
    FLOAT: 0x1406,
    TEXTURE_2D: 0x0de1,
    TEXTURE_MIN_FILTER: 0x2801,
    TEXTURE_MAG_FILTER: 0x2800,
    TEXTURE_WRAP_S: 0x2802,
    TEXTURE_WRAP_T: 0x2803,
    LINEAR: 0x2601,
    NEAREST: 0x2600,
    CLAMP_TO_EDGE: 0x812f,
    RGBA8: 0x8058,
    RGBA16UI: 0x8d76,
    R16F: 0x822d,
    RED: 0x1903,
    RGBA: 0x1908,
    RGBA_INTEGER: 0x8d99,
    UNSIGNED_BYTE: 0x1401,
    UNSIGNED_SHORT: 0x1403,
    UNPACK_ALIGNMENT: 0x0cf5,
    TEXTURE0: 0x84c0,
    TEXTURE1: 0x84c1,
    TEXTURE2: 0x84c2,
    TEXTURE3: 0x84c3,
    TEXTURE4: 0x84c4,
    FRAMEBUFFER: 0x8d40,
    COLOR_ATTACHMENT0: 0x8ce0,
    COLOR_BUFFER_BIT: 0x4000,
    TRIANGLES: 0x0004,
    isContextLost: () => lost,
    getExtension: () => null,
    getParameter: () => 4096,
    getError: () => {
      const err = lastError;
      lastError = 0;
      return err;
    },
    createShader: () => makeHandle('shader'),
    shaderSource: () => {},
    compileShader: () => {},
    getShaderParameter: () => true,
    getShaderInfoLog: () => '',
    createProgram: () => makeHandle('program'),
    attachShader: (p: unknown, s: unknown) => { checkHandle(p, 'program'); checkHandle(s, 'shader'); },
    linkProgram: (p: unknown) => { checkHandle(p, 'program'); },
    getProgramParameter: () => true,
    getProgramInfoLog: () => '',
    createBuffer: () => makeHandle('buffer'),
    bindBuffer: (_t: number, b: unknown) => { if (b) checkHandle(b, 'buffer'); },
    bufferData: () => {},
    createVertexArray: () => makeHandle('vao'),
    bindVertexArray: (v: unknown) => { if (v) checkHandle(v, 'vao'); },
    getAttribLocation: (p: unknown) => { checkHandle(p, 'program'); return 0; },
    enableVertexAttribArray: () => {},
    vertexAttribPointer: () => {},
    createTexture: () => makeHandle('texture'),
    bindTexture: (_t: number, tex: unknown) => { if (tex) checkHandle(tex, 'texture'); },
    texParameteri: () => {},
    texImage2D: () => {},
    pixelStorei: () => {},
    getUniformLocation: (p: unknown, name: string) => {
      checkHandle(p, 'program');
      return { kind: 'uniform', gen, id: name };
    },
    useProgram: (p: unknown) => { checkHandle(p, 'program'); },
    activeTexture: () => {},
    uniform1i: (loc: unknown) => { if (loc) checkHandle(loc, 'uniform'); },
    uniform1f: (loc: unknown) => { if (loc) checkHandle(loc, 'uniform'); },
    uniform2f: (loc: unknown) => { if (loc) checkHandle(loc, 'uniform'); },
    uniform3f: (loc: unknown) => { if (loc) checkHandle(loc, 'uniform'); },
    uniform4f: (loc: unknown) => { if (loc) checkHandle(loc, 'uniform'); },
    uniformMatrix3fv: (loc: unknown) => { if (loc) checkHandle(loc, 'uniform'); },
    createFramebuffer: () => makeHandle('fbo'),
    bindFramebuffer: (_t: number, fbo: unknown) => { if (fbo) checkHandle(fbo, 'fbo'); },
    framebufferTexture2D: () => {},
    viewport: () => {},
    clearColor: () => {},
    clear: () => {},
    drawArrays: () => { drawCalls++; },
    readPixels: () => {},
    deleteFramebuffer: () => {},
    deleteTexture: () => {},
    deleteBuffer: () => {},
    deleteVertexArray: () => {},
    deleteProgram: () => {},
  };

  const canvas = {
    getContext: (kind: string) => (kind === 'webgl2' ? gl : null),
    addEventListener: (type: string, fn: (e: Event) => void) => {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(fn);
    },
    removeEventListener: (type: string, fn: (e: Event) => void) => {
      listeners.get(type)?.delete(fn);
    },
  } as unknown as HTMLCanvasElement;

  const loseContext = () => {
    lost = true;
    const evt = { preventDefault: vi.fn() } as unknown as Event;
    for (const fn of listeners.get('webglcontextlost') ?? []) fn(evt);
    return evt;
  };
  const restoreContext = () => {
    lost = false;
    gen += 1;
    const evt = {} as Event;
    for (const fn of listeners.get('webglcontextrestored') ?? []) fn(evt);
  };

  return { canvas, gl, loseContext, restoreContext, getDrawCalls: () => drawCalls };
}

describe('GLRenderer display gamut', () => {
  it('keeps a read-only sRGB buffer usable during probing and switching', () => {
    const { canvas, gl } = createFakeWebGL2Canvas();
    Object.defineProperty(gl, 'drawingBufferColorSpace', { value: 'srgb' });
    const renderer = new GLRenderer(canvas);
    expect(renderer.supportsP3()).toBe(false);
    expect(renderer.setDisplaySpace('display-p3')).toBe('srgb');
    renderer.destroy();
  });

  it('keeps shader output matched to P3 if a return to sRGB is rejected', () => {
    const { canvas, gl } = createFakeWebGL2Canvas();
    let actual = 'srgb';
    Object.defineProperty(gl, 'drawingBufferColorSpace', {
      get: () => actual,
      set: (value: string) => {
        if (value === 'srgb') throw new TypeError('immutable after opting into P3');
        actual = value;
      },
    });
    const renderer = new GLRenderer(canvas);
    expect(renderer.supportsP3()).toBe(true);
    expect(renderer.setDisplaySpace('srgb')).toBe('display-p3');
    expect(renderer.displaySpace).toBe(actual);
    renderer.destroy();
  });

  it('restores a writable buffer after probing and observes silent rejection', () => {
    const { canvas, gl } = createFakeWebGL2Canvas();
    let actual = 'srgb';
    let ignore = false;
    Object.defineProperty(gl, 'drawingBufferColorSpace', {
      get: () => actual,
      set: (value: string) => { if (!ignore) actual = value; },
    });
    const renderer = new GLRenderer(canvas);
    expect(renderer.supportsP3()).toBe(true);
    expect(actual).toBe('srgb');
    expect(renderer.setDisplaySpace('display-p3')).toBe('display-p3');
    expect(renderer.setDisplaySpace('srgb')).toBe('srgb');
    ignore = true;
    expect(renderer.supportsP3()).toBe(false);
    expect(renderer.setDisplaySpace('display-p3')).toBe('srgb');
    renderer.destroy();
  });

  it('does not create a fake colour space property on a legacy context', () => {
    const { canvas, gl } = createFakeWebGL2Canvas();
    const renderer = new GLRenderer(canvas);
    expect(renderer.supportsP3()).toBe(false);
    expect(renderer.setDisplaySpace('display-p3')).toBe('srgb');
    expect('drawingBufferColorSpace' in gl).toBe(false);
    renderer.destroy();
  });
});

describe('GLRenderer context loss recovery', () => {
  it('rebuilds program, VAO, textures, and uniform locations on webglcontextrestored without GL errors', () => {
    const mock = createFakeWebGL2Canvas();
    const onLost = vi.fn();
    const onRestored = vi.fn();
    const renderer = new GLRenderer(mock.canvas, onLost, onRestored);
    const drawState = {
      viewport: { width: 16, height: 16 },
      offset: { x: 0, y: 0 },
      outSize: { width: 16, height: 16 },
      display: GEOMETRY_DEFAULT,
      editingCrop: null,
      sourceSize: { width: 2, height: 2 },
      adjustments: ADJUSTMENTS_DEFAULT,
      compare: 0 as const,
      split: 0.5,
      surround: 0x26 / 255,
    };

    renderer.setImage({ width: 1, height: 1, data: new Uint8Array([100, 120, 140, 255]), colorSpace: 'sRGB' });
    expect(renderer.draw(drawState)).toBe(true);
    expect(mock.gl.getError()).toBe(0);

    const lostEvt = mock.loseContext();
    expect(lostEvt.preventDefault).toHaveBeenCalledTimes(1);
    expect(onLost).toHaveBeenCalledTimes(1);
    const beforeLostDraws = mock.getDrawCalls();
    expect(renderer.draw(drawState)).toBe(false);
    expect(mock.getDrawCalls()).toBe(beforeLostDraws);

    mock.restoreContext();
    expect(onRestored).toHaveBeenCalledTimes(1);

    renderer.setImage({ width: 1, height: 1, data: new Uint8Array([100, 120, 140, 255]), colorSpace: 'sRGB' });
    expect(renderer.draw(drawState)).toBe(true);
    expect(mock.getDrawCalls()).toBe(beforeLostDraws + 1);
    expect(mock.gl.getError()).toBe(0);
    renderer.destroy();
  });
});
