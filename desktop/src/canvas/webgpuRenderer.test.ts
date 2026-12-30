import { describe, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT } from '@shared/adjustments';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { computeHistogram, histogramStats } from './histogram-core';
import { createCanvasRenderer } from './renderer';
import { draftHighlights } from './linearPreview';
import {
  P3_TO_SRGB,
  SRGB_TO_P3,
  UNIFORM_FLOATS,
  WGSL_HISTOGRAM_SHADER,
  WGSL_SHADER,
  WebGPURenderer,
  packUniforms,
} from './webgpuRenderer';
import type {
  GpuBufferLike,
  GpuCanvasConfigurationLike,
  GpuCanvasContextLike,
  GpuDeviceLike,
  GpuNavigatorLike,
  GpuTextureLike,
} from './webgpuTypes';

interface MockGpuHarness {
  nav: GpuNavigatorLike;
  configs: GpuCanvasConfigurationLike[];
  texturesCreated: Array<{ width: number; height: number; format: string; usage: number }>;
  texturesDestroyed: number;
  bindGroupsCreated: number;
  writeTextureCalls: Array<{ bytesPerRow: number; width: number; height: number; byteLength: number }>;
  bufferWrites: Array<{ data: Float32Array }>;
  drawCounts: number[];
  textureCopyCalls: Array<{ width: number; height: number }>;
  computeDispatches: Array<[number, number, number]>;
  destroyed: boolean;
  canvas: HTMLCanvasElement;
}

function makeMockGpu(opts?: {
  rejectToneMapping?: boolean;
  rejectRgba16Float?: boolean;
  rejectP3?: boolean;
  withCompute?: boolean;
  readbackWidth?: number;
  readbackHeight?: number;
  readbackFill?: (x: number, y: number) => [number, number, number, number];
}): MockGpuHarness {
  const configs: GpuCanvasConfigurationLike[] = [];
  const texturesCreated: Array<{ width: number; height: number; format: string; usage: number }> = [];
  const texturesDestroyed = { value: 0 };
  const bindGroupsCreated = { value: 0 };
  const writeTextureCalls: Array<{ bytesPerRow: number; width: number; height: number; byteLength: number }> = [];
  const bufferWrites: Array<{ data: Float32Array }> = [];
  const drawCounts: number[] = [];
  const textureCopyCalls: Array<{ width: number; height: number }> = [];
  const computeDispatches: Array<[number, number, number]> = [];
  const destroyed = { value: false };
  const histBins = new Uint32Array(1028);
  histBins[10] = 3;
  histBins[256 + 20] = 3;
  histBins[512 + 30] = 3;
  histBins[768 + 19] = 3;
  histBins[1024] = 0;
  histBins[1025] = 0;

  const rbW = opts?.readbackWidth ?? 3;
  const rbH = opts?.readbackHeight ?? 2;
  const bytesPerRow = Math.ceil((rbW * 4) / 256) * 256;
  const stagingData = new Uint8Array(bytesPerRow * rbH);
  if (opts?.readbackFill) {
    for (let y = 0; y < rbH; ++y) {
      for (let x = 0; x < rbW; ++x) {
        const [r, g, b, a] = opts.readbackFill(x, y);
        const off = y * bytesPerRow + x * 4;
        stagingData[off] = r;
        stagingData[off + 1] = g;
        stagingData[off + 2] = b;
        stagingData[off + 3] = a;
      }
    }
  }

  const makeTex = (w: number, h: number): GpuTextureLike => ({
    width: w,
    height: h,
    createView: () => ({}),
    destroy: () => { texturesDestroyed.value++; },
  });

  const makeBuf = (size: number): GpuBufferLike => {
    const ab = size === 4112 && opts?.withCompute
      ? histBins.buffer.slice(0)
      : (stagingData.buffer.byteLength >= size ? stagingData.buffer : new ArrayBuffer(size));
    return {
      mapAsync: async () => {},
      getMappedRange: (_offset = 0, len = size) => ab.slice(0, len),
      unmap: () => {},
      destroy: () => {},
    };
  };

  const device: GpuDeviceLike = {
    limits: { maxTextureDimension2D: 16384 },
    queue: {
      writeBuffer: (_buf, _off, data) => {
        if (data instanceof Float32Array) {
          bufferWrites.push({ data: new Float32Array(data) });
        }
      },
      writeTexture: (_dst, data, layout, size) => {
        const view = ArrayBuffer.isView(data) ? data : new Uint8Array(data);
        writeTextureCalls.push({
          bytesPerRow: layout.bytesPerRow,
          width: size.width,
          height: size.height,
          byteLength: view.byteLength,
        });
      },
      submit: () => {},
    },
    pushErrorScope: () => {},
    popErrorScope: async () => null,
    createShaderModule: () => ({}),
    createBuffer: (desc) => makeBuf(desc.size),
    createTexture: (desc) => {
      texturesCreated.push({
        width: desc.size.width,
        height: desc.size.height,
        format: desc.format,
        usage: desc.usage,
      });
      return makeTex(desc.size.width, desc.size.height);
    },
    createSampler: () => ({}),
    createBindGroupLayout: () => ({}),
    createPipelineLayout: () => ({}),
    createBindGroup: () => { bindGroupsCreated.value++; return {}; },
    createRenderPipeline: () => ({}),
    ...(opts?.withCompute ? { createComputePipeline: () => ({ getBindGroupLayout: () => ({}) }) } : {}),
    createCommandEncoder: () => ({
      beginRenderPass: () => ({
        setPipeline: () => {},
        setBindGroup: () => {},
        draw: (v) => { drawCounts.push(v); },
        end: () => {},
      }),
      ...(opts?.withCompute ? {
        beginComputePass: () => ({
          setPipeline: () => {},
          setBindGroup: () => {},
          dispatchWorkgroups: (x: number, y = 1, z = 1) => { computeDispatches.push([x, y, z]); },
          end: () => {},
        }),
        copyBufferToBuffer: () => {},
        clearBuffer: () => {},
      } : {}),
      copyTextureToBuffer: (_src, _dst, size) => {
        textureCopyCalls.push({ width: size.width, height: size.height });
      },
      finish: () => ({}),
    }),
    destroy: () => { destroyed.value = true; },
  };

  const ctx: GpuCanvasContextLike = {
    configure: (cfg) => {
      if (opts?.rejectP3 && cfg.colorSpace === 'display-p3') {
        throw new TypeError('display-p3 unsupported');
      }
      if (opts?.rejectRgba16Float && cfg.format === 'rgba16float') {
        throw new TypeError('rgba16float unsupported');
      }
      if (opts?.rejectToneMapping && cfg.toneMapping) {
        throw new TypeError('toneMapping unsupported');
      }
      configs.push(cfg);
    },
    unconfigure: () => {},
    getCurrentTexture: () => makeTex(100, 80),
  };

  const nav: GpuNavigatorLike = {
    requestAdapter: async () => ({ requestDevice: async () => device }),
    getPreferredCanvasFormat: () => 'bgra8unorm',
  };

  const canvas = {
    width: 100,
    height: 80,
    getContext: (kind: string) => (kind === 'webgpu' ? ctx : null),
  } as unknown as HTMLCanvasElement;

  return {
    nav,
    configs,
    texturesCreated,
    get texturesDestroyed() { return texturesDestroyed.value; },
    get bindGroupsCreated() { return bindGroupsCreated.value; },
    writeTextureCalls,
    bufferWrites,
    drawCounts,
    textureCopyCalls,
    computeDispatches,
    get destroyed() { return destroyed.value; },
    canvas,
  };
}

describe('opt-in WebGPU HDR linear preview', () => {
  const input = {
    width: 1, height: 1, geometry: [], pixels: new Uint8Array(12),
    target: {
      display: 'srgb' as const, lightness: true, constants: Array(22).fill(0) as number[],
      matrix: [1,0,0,0,1,0,0,0,1], toXyz: [1], toRgb: [1],
      rows: 2, columns: 2, cmax: new Uint8Array(16),
    },
  };
  const state = {
    viewport: { width: 100, height: 80 }, offset: { x: 0, y: 0 }, outSize: { width: 100, height: 80 },
    display: GEOMETRY_DEFAULT, editingCrop: null, sourceSize: { width: 1, height: 1 },
    adjustments: ADJUSTMENTS_DEFAULT, compare: 0 as const, split: 0.5, surround: 0.09,
  };
  it('counts RGB highlights at 1.01 white without treating alpha or a single channel as neutral', () => {
    const words = new Uint16Array([
      0, 0, 0, 65535,
      32768, 32768, 32768, 65535,
      40000, 0, 0, 65535,
      40000, 40000, 40000, 65535,
    ]);
    const stats = draftHighlights(new Uint8Array(words.buffer, 8));
    expect(stats.aboveWhite).toBe(2);
    expect(stats.allAboveWhite).toBe(1);
    expect(stats.peakLinear).toBeCloseTo(1.575, 2);
    expect(draftHighlights(new Uint8Array(words.buffer, 0, 8)).peakLinear).toBe(0);
    expect(() => draftHighlights(new Uint8Array(7))).toThrow();
  });

  async function setup(rejectToneMapping = false) {
    const h = makeMockGpu({ withCompute: true, rejectToneMapping });
    Object.assign(h.canvas.getContext('webgpu')!, { getConfiguration: () => h.configs.at(-1) });
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    if (!r) throw new Error('No renderer');
    r.setHdr(true);
    return { r, h };
  }

  it('keeps SDR by default and reuses the same resources during an extended drag', async () => {
    const { r, h } = await setup();
    const standard = await r.prepareLinearPreview(input);
    const draft = await r.prepareLinearPreview(input, undefined, true);
    expect(standard.extended).toBe(false);
    expect(draft.extended).toBe(true);
    expect(draft.allocatedBytes).toBe(standard.allocatedBytes);
    const count = h.texturesCreated.length;
    for (const exposure of [0, 1, 2]) {
      expect(r.drawLinearPreview(state, draft, { ...ADJUSTMENTS_DEFAULT, exposure }, GEOMETRY_DEFAULT)).toBe(true);
      expect(h.bufferWrites.at(-1)!.data[27]).toBe(1);
    }
    expect(h.texturesCreated.length).toBe(count);
    expect(h.computeDispatches).toHaveLength(9); // grade, gamut and pack per frame
    expect(h.textureCopyCalls).toHaveLength(0);
    expect(r.drawLinearPreview(state, standard, ADJUSTMENTS_DEFAULT, GEOMETRY_DEFAULT)).toBe(true);
    expect(h.bufferWrites.at(-1)!.data[27]).toBe(0);
    r.draw(state);
    expect(h.bufferWrites.at(-1)!.data[27]).toBe(0);
    standard.destroy();
    draft.destroy();
    r.destroy();
  });

  it('refuses stale extended codes after display changes and outside the edit view', async () => {
    const { r, h } = await setup();
    const draft = await r.prepareLinearPreview(input, undefined, true);
    for (const invalid of [{ ...state, compare: 1 as const }, { ...state, editingCrop: GEOMETRY_DEFAULT }]) {
      expect(r.drawLinearPreview(invalid, draft, ADJUSTMENTS_DEFAULT, GEOMETRY_DEFAULT)).toBe(false);
    }
    r.setDisplaySpace('display-p3');
    expect(r.drawLinearPreview(state, draft, ADJUSTMENTS_DEFAULT, GEOMETRY_DEFAULT)).toBe(false);
    const mismatch = await r.prepareLinearPreview(input, undefined, true);
    expect(mismatch.extended).toBe(false);
    r.setDisplaySpace('srgb');
    r.setHdr(false);
    expect(r.drawLinearPreview(state, draft, ADJUSTMENTS_DEFAULT, GEOMETRY_DEFAULT)).toBe(false);
    expect(h.computeDispatches).toHaveLength(0);
    mismatch.destroy();
    draft.destroy();
    r.destroy();
  });

  it('uses ordinary UNORM packing when the floating point context rejects extended mode', async () => {
    const { r, h } = await setup(true);
    const draft = await r.prepareLinearPreview(input, undefined, true);
    expect(draft.extended).toBe(false);
    expect(r.drawLinearPreview(state, draft, ADJUSTMENTS_DEFAULT, GEOMETRY_DEFAULT)).toBe(true);
    expect(h.bufferWrites.at(-1)!.data[27]).toBe(0);
    draft.destroy();
    r.destroy();
  });
});

describe('webgpuRenderer uniform packing and color matrices', () => {
  it('inverts D65 P3 <-> sRGB color matrices accurately', () => {
    for (let r = 0; r < 3; ++r) {
      for (let c = 0; c < 3; ++c) {
        let sum = 0;
        for (let k = 0; k < 3; ++k) {
          sum += P3_TO_SRGB[k * 3 + r]! * SRGB_TO_P3[c * 3 + k]!;
        }
        expect(sum).toBeCloseTo(r === c ? 1 : 0, 6);
      }
    }
  });

  it('packs 21 vec4 uniform slots accurately across draw and offscreen states', () => {
    const out = packUniforms(
      {
        viewport: { width: 1920, height: 1080 },
        offset: { x: 120, y: 40 },
        outSize: { width: 1680, height: 1000 },
        display: { ...GEOMETRY_DEFAULT, quarterTurns: 1, flipH: true },
        editingCrop: { ...GEOMETRY_DEFAULT, crop: { x: 0.1, y: 0.2, width: 0.7, height: 0.6 } },
        sourceSize: { width: 6000, height: 4000 },
        adjustments: { ...ADJUSTMENTS_DEFAULT, exposure: 0.5, contrast: 20 },
        compare: 1,
        split: 0.35,
        surround: 0.09,
      },
      {
        offscreen: false,
        hasImage: true,
        hasOriginal: false,
        imageWide: true,
        originalWide: false,
        imageProcessed: true,
        imageMap: new Float32Array([1, 0, 0, 0, 1, 0, 0.25, 0.5, 1]),
        imageSpace: 'display-p3',
        originalSpace: 'srgb',
        outputSpace: 'display-p3',
        hdrExtended: true,
      },
    );
    expect(out.length).toBe(UNIFORM_FLOATS);
    expect(out[0]).toBe(1920);
    expect(out[1]).toBe(1080);
    expect(out[6]).toBe(0); // offscreen=false
    expect(out[8]).toBe(1); // hasImage
    expect(out[10]).toBe(1); // imageWide
    expect(out[12]).toBe(1); // imageProcessed
    expect(out[13]).toBe(1); // imageSpace=display-p3
    expect(out[15]).toBe(1); // outputSpace=display-p3
    expect(out[16]).toBe(1); // compare=1
    expect(out[17]).toBeCloseTo(0.35, 6);
    expect(out[18]).toBe(1); // editingCrop=true
    expect(out[19]).toBe(1); // hdrExtended=true
    expect(out[28]).toBeCloseTo(0.25, 6);
    expect(out[29]).toBeCloseTo(0.5, 6);
    expect(out[40]).toBe(1); // gTurns
    expect(out[41]).toBe(1); // gFlips

    // Offscreen clears split compare=1 and disables editingCrop + hdrExtended
    const offscreen = packUniforms(
      {
        viewport: { width: 256, height: 170 },
        offset: { x: 0, y: 0 },
        outSize: { width: 256, height: 170 },
        display: GEOMETRY_DEFAULT,
        editingCrop: GEOMETRY_DEFAULT,
        sourceSize: { width: 6000, height: 4000 },
        adjustments: ADJUSTMENTS_DEFAULT,
        compare: 1,
        split: 0.5,
        surround: 0.09,
      },
      {
        offscreen: true,
        hasImage: true,
        hasOriginal: true,
        imageWide: false,
        originalWide: false,
        imageProcessed: false,
        imageMap: new Float32Array([1, 0, 0, 0, 1, 0, 0, 0, 1]),
        imageSpace: 'srgb',
        originalSpace: 'srgb',
        outputSpace: 'srgb',
        hdrExtended: false,
      },
    );
    expect(offscreen[6]).toBe(1);
    expect(offscreen[16]).toBe(0);
    expect(offscreen[18]).toBe(0);
    expect(offscreen[19]).toBe(0);
    expect(WGSL_SHADER).toContain('@fragment');
    expect(WGSL_SHADER).toContain('texture_2d<u32>');
  });
});

describe('WebGPURenderer swapchain, upload, readback, and fallback', () => {
  it('configures rgba16float + extended toneMapping and handles HDR & P3 toggles', async () => {
    const h = makeMockGpu();
    Object.assign(h.canvas.getContext('webgpu')!, { getConfiguration: () => h.configs.at(-1) });
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    expect(r).not.toBeNull();
    expect(r!.backend).toBe('webgpu');
    expect(r!.displayPrecision).toBe('float16');
    expect(r!.hdrMode).toBe('standard');
    expect(r!.supportsP3()).toBe(true);

    r!.setDisplaySpace('display-p3');
    expect(r!.displaySpace).toBe('display-p3');
    expect(h.configs.at(-1)).toMatchObject({
      format: 'rgba16float',
      colorSpace: 'display-p3',
      toneMapping: { mode: 'standard' },
    });

    r!.setHdr(true);
    expect(r!.hdrMode).toBe('extended');
    expect(h.configs.at(-1)).toMatchObject({
      format: 'rgba16float',
      colorSpace: 'display-p3',
      toneMapping: { mode: 'extended' },
    });

    r!.destroy();
    expect(h.destroyed).toBe(true);
  });

  it.each(['standard', 'missing mode', 'null', 'no getter', 'throws'] as const)(
    'keeps the shader in SDR when extended tone mapping cannot be confirmed (%s)', async (response) => {
      const h = makeMockGpu();
      const ctx = h.canvas.getContext('webgpu')!;
      if (response !== 'no getter') {
        Object.assign(ctx, {
          getConfiguration: () => {
            const current = h.configs.at(-1)!;
            if (current.toneMapping?.mode !== 'extended') return current;
            if (response === 'throws') throw new TypeError('configuration unavailable');
            if (response === 'null') return null;
            return { ...current, toneMapping: response === 'standard' ? { mode: 'standard' } : undefined };
          },
        });
      }
      const r = await WebGPURenderer.create(h.canvas, h.nav);
      r!.setDisplaySpace('display-p3');
      r!.setHdr(true);
      expect(r!.hdrMode).toBe('standard');
      expect(r!.displayPrecision).toBe('float16');
      expect(r!.displaySpace).toBe('display-p3');
      expect(h.configs.at(-1)?.toneMapping).toBeUndefined();
      const size = { width: 100, height: 80 };
      r!.draw({ viewport: size, offset: { x: 0, y: 0 }, outSize: size, display: GEOMETRY_DEFAULT,
        editingCrop: null, sourceSize: size, adjustments: ADJUSTMENTS_DEFAULT, compare: 0, split: 0.5, surround: 0 });
      expect(h.bufferWrites.at(-1)!.data[19]).toBe(0);
      r!.destroy();
    },
  );

  it('rechecks extended mode after a gamut change and keeps the original HDR request', async () => {
    const h = makeMockGpu();
    Object.assign(h.canvas.getContext('webgpu')!, {
      getConfiguration: () => {
        const actual = h.configs.at(-1)!;
        return actual.colorSpace === 'display-p3' ? { ...actual, toneMapping: { mode: 'standard' } } : actual;
      },
    });
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    r!.setHdr(true);
    expect(r!.hdrMode).toBe('extended');
    r!.setDisplaySpace('display-p3');
    expect(r!.hdrMode).toBe('standard');
    r!.setDisplaySpace('srgb');
    expect(r!.hdrMode).toBe('extended');
    r!.setHdr(false);
    expect(r!.hdrMode).toBe('standard');
    r!.destroy();
  });

  it('does not use the float pipeline if HDR configuration silently selects an 8-bit canvas', async () => {
    const h = makeMockGpu();
    let force8 = false;
    Object.assign(h.canvas.getContext('webgpu')!, {
      getConfiguration: () => {
        const actual = h.configs.at(-1)!;
        return force8 ? { ...actual, format: 'bgra8unorm' } : actual;
      },
    });
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    force8 = true;
    r!.setHdr(true);
    expect(r!.displayPrecision).toBe('unorm8');
    expect(r!.hdrMode).toBe('standard');
    expect(h.configs.at(-1)?.format).toBe('bgra8unorm');
    r!.destroy();
  });

  it('does not advertise P3 when configure silently keeps the canvas in sRGB', async () => {
    const h = makeMockGpu();
    const read = vi.fn(() => ({ ...h.configs.at(-1), colorSpace: 'srgb' }));
    Object.assign(h.canvas.getContext('webgpu')!, { getConfiguration: read });
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    expect(r!.supportsP3()).toBe(false);
    expect(r!.setDisplaySpace('display-p3')).toBe('srgb');
    expect(r!.displayPrecision).toBe('float16');
    const probes = read.mock.calls.length;
    r!.setDisplaySpace('srgb');
    expect(read).toHaveBeenCalledTimes(probes);
    r!.destroy();
  });

  it('tries the preferred format when only the float canvas ignores P3', async () => {
    const h = makeMockGpu();
    Object.assign(h.canvas.getContext('webgpu')!, {
      getConfiguration: () => {
        const actual = h.configs.at(-1)!;
        return actual.format === 'rgba16float' ? { ...actual, colorSpace: 'srgb' } : actual;
      },
    });
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    expect(r!.supportsP3()).toBe(true);
    expect(r!.setDisplaySpace('display-p3')).toBe('display-p3');
    expect(r!.displayPrecision).toBe('unorm8');
    expect(h.configs.at(-1)).toMatchObject({ format: 'bgra8unorm', colorSpace: 'display-p3' });
    expect(r!.setDisplaySpace('srgb')).toBe('srgb');
    expect(r!.displayPrecision).toBe('float16');
    r!.destroy();
  });

  it('rechecks P3 after a successful probe when the active configuration disappears', async () => {
    const h = makeMockGpu();
    let reject = false;
    Object.assign(h.canvas.getContext('webgpu')!, {
      getConfiguration: () => reject ? null : h.configs.at(-1),
    });
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    expect(r!.setDisplaySpace('display-p3')).toBe('display-p3');
    reject = true;
    r!.setHdr(true);
    expect(r!.displaySpace).toBe('srgb');
    expect(h.configs.at(-1)?.colorSpace).toBe('srgb');
    r!.destroy();
  });

  it('degrades toneMapping first, then rgba16float to preferred 8-bit format cleanly', async () => {
    const noTone = makeMockGpu({ rejectToneMapping: true });
    const r1 = await WebGPURenderer.create(noTone.canvas, noTone.nav);
    expect(r1!.displayPrecision).toBe('float16');
    r1!.setHdr(true);
    expect(r1!.displayPrecision).toBe('float16');
    expect(r1!.hdrMode).toBe('standard');

    const noFloat = makeMockGpu({ rejectRgba16Float: true, rejectP3: true });
    const r2 = await WebGPURenderer.create(noFloat.canvas, noFloat.nav);
    expect(r2!.displayPrecision).toBe('unorm8');
    expect(r2!.hdrMode).toBe('standard');
    expect(r2!.supportsP3()).toBe(false);
    expect(r2!.setDisplaySpace('display-p3')).toBe('srgb');
  });

  it('uploads rgba16 as rgba16uint with bytesPerRow=width*8 and unpacks padded readback rows', async () => {
    const h = makeMockGpu({
      readbackWidth: 3,
      readbackHeight: 2,
      readbackFill: (x, y) => [10 + x, 20 + y, 30 + x + y, 255],
    });
    const r = await WebGPURenderer.create(h.canvas, h.nav);

    const w = 4, ht = 3;
    const data16 = new Uint8Array(w * ht * 8).fill(7);
    r!.setImage({ width: w, height: ht, data: data16, format: 'rgba16', colorSpace: 'display-p3' });
    expect(h.texturesCreated.at(-1)).toMatchObject({ width: w, height: ht, format: 'rgba16uint' });
    expect(h.writeTextureCalls.at(-1)).toMatchObject({ bytesPerRow: w * 8, width: w, height: ht });

    const data8 = new Uint8Array(w * ht * 4).fill(9);
    r!.setOriginal({ width: w, height: ht, data: data8, format: 'rgba8', colorSpace: 'sRGB' });
    expect(h.texturesCreated.at(-1)).toMatchObject({ width: w, height: ht, format: 'rgba8unorm' });
    expect(h.writeTextureCalls.at(-1)).toMatchObject({ bytesPerRow: w * 4, width: w, height: ht });

    const state = {
      viewport: { width: 100, height: 80 },
      offset: { x: 0, y: 0 },
      outSize: { width: 100, height: 80 },
      display: GEOMETRY_DEFAULT,
      editingCrop: null,
      sourceSize: { width: w, height: ht },
      adjustments: ADJUSTMENTS_DEFAULT,
      compare: 0 as const,
      split: 0.5,
      surround: 0.09,
    };
    r!.clear(100, 80, 0.09);
    r!.draw(state);
    expect(h.bufferWrites.at(-1)!.data[19]).toBe(0); // hdrExtended=false until setHdr(true)

    const px = await r!.renderOutput(state, 3, 2);
    expect(px).not.toBeNull();
    expect(px!.byteLength).toBe(3 * 2 * 4);
    expect(Array.from(px!.subarray(0, 8))).toEqual([10, 20, 30, 255, 11, 20, 31, 255]);
    expect(Array.from(px!.subarray(12, 20))).toEqual([10, 21, 31, 255, 11, 21, 32, 255]);
  });

  it('reuses GPUTexture and BindGroup across same-size same-format uploads and recreates on format or size change', async () => {
    const h = makeMockGpu();
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    expect(r).not.toBeNull();
    const state = {
      viewport: { width: 100, height: 80 },
      offset: { x: 0, y: 0 },
      outSize: { width: 100, height: 80 },
      display: GEOMETRY_DEFAULT,
      editingCrop: null,
      sourceSize: { width: 8, height: 6 },
      adjustments: ADJUSTMENTS_DEFAULT,
      compare: 0 as const,
      split: 0.5,
      surround: 0.09,
    };

    const baselineCreated = h.texturesCreated.length;
    const baselineDestroyed = h.texturesDestroyed;
    for (let i = 0; i < 10; i++) {
      r!.setImage({ width: 8, height: 6, data: new Uint8Array(8 * 6 * 4).fill(i), format: 'rgba8', colorSpace: 'sRGB' });
      r!.draw(state);
    }
    expect(h.texturesCreated.length - baselineCreated).toBe(1);
    expect(h.texturesDestroyed - baselineDestroyed).toBe(0);
    expect(h.bindGroupsCreated).toBe(1);

    // Switching format (rgba8 -> rgba16) destroys old texture and allocates an rgba16uint texture.
    r!.setImage({ width: 8, height: 6, data: new Uint8Array(8 * 6 * 8).fill(2), format: 'rgba16', colorSpace: 'display-p3' });
    r!.draw(state);
    expect(h.texturesCreated.length - baselineCreated).toBe(2);
    expect(h.texturesDestroyed - baselineDestroyed).toBe(1);
    expect(h.texturesCreated.at(-1)).toMatchObject({ width: 8, height: 6, format: 'rgba16uint' });

    // Same-size rgba16 upload reuses the rgba16uint texture with zero destroys.
    r!.setImage({ width: 8, height: 6, data: new Uint8Array(8 * 6 * 8).fill(3), format: 'rgba16', colorSpace: 'display-p3' });
    r!.draw(state);
    expect(h.texturesCreated.length - baselineCreated).toBe(2);
    expect(h.texturesDestroyed - baselineDestroyed).toBe(1);

    // Changing dimensions destroys old texture and creates the new size.
    r!.setImage({ width: 12, height: 6, data: new Uint8Array(12 * 6 * 8).fill(4), format: 'rgba16', colorSpace: 'display-p3' });
    expect(h.texturesCreated.length - baselineCreated).toBe(3);
    expect(h.texturesDestroyed - baselineDestroyed).toBe(2);
    expect(h.texturesCreated.at(-1)).toMatchObject({ width: 12, height: 6, format: 'rgba16uint' });
  });

  it('falls back to WebGL2 cleanly when WebGPU is unavailable without calling getContext(webgpu)', async () => {
    const fakeGl = {
      VERTEX_SHADER: 1,
      FRAGMENT_SHADER: 2,
      COMPILE_STATUS: 3,
      LINK_STATUS: 4,
      ARRAY_BUFFER: 5,
      STATIC_DRAW: 6,
      FLOAT: 7,
      TEXTURE_2D: 8,
      LINEAR: 9,
      NEAREST: 10,
      TEXTURE_MIN_FILTER: 11,
      TEXTURE_MAG_FILTER: 12,
      TEXTURE_WRAP_S: 13,
      TEXTURE_WRAP_T: 14,
      CLAMP_TO_EDGE: 15,
      RGBA16UI: 16,
      RGBA8: 17,
      RGBA_INTEGER: 18,
      RGBA: 19,
      UNSIGNED_SHORT: 20,
      UNSIGNED_BYTE: 21,
      MAX_TEXTURE_SIZE: 22,
      createShader: () => ({}),
      shaderSource: () => {},
      compileShader: () => {},
      getShaderParameter: () => true,
      createProgram: () => ({}),
      attachShader: () => {},
      linkProgram: () => {},
      getProgramParameter: () => true,
      getExtension: () => null,
      getParameter: () => 8192,
      createBuffer: () => ({}),
      bindBuffer: () => {},
      bufferData: () => {},
      createVertexArray: () => ({}),
      bindVertexArray: () => {},
      getAttribLocation: () => 0,
      enableVertexAttribArray: () => {},
      vertexAttribPointer: () => {},
      createTexture: () => ({}),
      bindTexture: () => {},
      texParameteri: () => {},
      texImage2D: () => {},
      getUniformLocation: () => ({}),
    };
    const getContext = vi.fn((kind: string) => (kind === 'webgl2' ? fakeGl : null));
    const canvas = { getContext } as unknown as HTMLCanvasElement;

    const renderer = await createCanvasRenderer(canvas);
    expect(renderer.backend).toBe('webgl2');
    expect(getContext).not.toHaveBeenCalledWith('webgpu');
    expect(getContext).toHaveBeenCalledWith('webgl2', expect.any(Object));
  });

  it('computes GPU histogram without pixel staging copy when wantPixels is false', async () => {
    expect(WGSL_HISTOGRAM_SHADER).toContain('@compute @workgroup_size(16, 16)');
    expect(WGSL_HISTOGRAM_SHADER).toContain('localBins');
    expect(WGSL_HISTOGRAM_SHADER).toContain('globalBins');

    const h = makeMockGpu({
      withCompute: true,
      readbackWidth: 32,
      readbackHeight: 16,
      readbackFill: () => [10, 20, 30, 255],
    });
    const r = await WebGPURenderer.create(h.canvas, h.nav);
    expect(r).not.toBeNull();
    r!.setImage({ width: 4, height: 4, data: new Uint8Array(64).fill(1), format: 'rgba8', colorSpace: 'sRGB' });

    const state = {
      viewport: { width: 32, height: 16 },
      offset: { x: 0, y: 0 },
      outSize: { width: 32, height: 16 },
      display: GEOMETRY_DEFAULT,
      editingCrop: null,
      sourceSize: { width: 4, height: 4 },
      adjustments: ADJUSTMENTS_DEFAULT,
      compare: 0 as const,
      split: 0.5,
      surround: 0.09,
    };

    expect(h.computeDispatches.splice(0)).toEqual([[1, 1, 1], [1, 1, 1]]);
    const histOnly = await r!.renderOutputWithHistogram(state, 32, 16, false);
    expect(histOnly.pixels).toBeNull();
    expect(histOnly.histogram).not.toBeNull();
    expect(histOnly.histogram!.r[10]).toBe(3);
    expect(histOnly.histogram!.g[20]).toBe(3);
    expect(histOnly.histogram!.b[30]).toBe(3);
    expect(histOnly.histogram!.y[19]).toBe(3);
    expect(h.computeDispatches).toEqual([[2, 1, 1]]);
    expect(h.textureCopyCalls).toEqual([]);

    const both = await r!.renderOutputWithHistogram(state, 32, 16, true);
    expect(both.pixels).not.toBeNull();
    expect(both.pixels!.byteLength).toBe(32 * 16 * 4);
    expect(both.histogram).not.toBeNull();
    expect(h.textureCopyCalls).toEqual([{ width: 32, height: 16 }]);
  });

  it('matches Worker computeHistogram deduplicated RGB clipping across (255,120,80), (255,255,80), and (255,255,255)', async () => {
    expect(WGSL_HISTOGRAM_SHADER).toContain('atomicAdd(&localBins[1024u], 1u)');
    expect(WGSL_HISTOGRAM_SHADER).toContain('atomicAdd(&localBins[1025u], 1u)');

    const cases: Array<[number, number, number]> = [
      [255, 120, 80],
      [255, 255, 80],
      [255, 255, 255],
    ];
    for (const [rr, gg, bb] of cases) {
      const px = new Uint8Array([rr, gg, bb, 255, 100, 100, 100, 255]);
      const workerHist = computeHistogram(px);
      const workerStats = histogramStats(workerHist);

      // Simulate the WGSL 1028-u32 readback buffer using the exact WGSL indexing rules.
      const gpuBins = new Uint32Array(1028);
      for (let i = 0; i < px.length; i += 4) {
        const r = px[i]!;
        const g = px[i + 1]!;
        const b = px[i + 2]!;
        const y = Math.round(0.2126 * r + 0.7152 * g + 0.0722 * b);
        gpuBins[r]!++;
        gpuBins[256 + g]!++;
        gpuBins[512 + b]!++;
        gpuBins[768 + y]!++;
        if (r === 0 || g === 0 || b === 0) gpuBins[1024]!++;
        if (r === 255 || g === 255 || b === 255) gpuBins[1025]!++;
      }
      const gpuHist = {
        r: gpuBins.slice(0, 256),
        g: gpuBins.slice(256, 512),
        b: gpuBins.slice(512, 768),
        y: gpuBins.slice(768, 1024),
        clippedLowAny: gpuBins[1024]!,
        clippedHighAny: gpuBins[1025]!,
      };
      expect(histogramStats(gpuHist)).toEqual(workerStats);
    }
  });

  it('notifies onLost and halts draws when WebGPU device is lost', async () => {
    let resolveLost!: (info: { reason: string; message: string }) => void;
    const lost = new Promise<{ reason: string; message: string }>((r) => { resolveLost = r; });
    const h = makeMockGpu();
    const origAdapter = h.nav.requestAdapter;
    h.nav.requestAdapter = async (opts) => {
      const adapter = await origAdapter(opts);
      if (!adapter) return null;
      return {
        requestDevice: async () => {
          const dev = await adapter.requestDevice();
          return { ...dev, lost };
        },
      };
    };
    const onLost = vi.fn();
    const r = await WebGPURenderer.create(h.canvas, h.nav, onLost);
    expect(r).not.toBeNull();
    resolveLost({ reason: 'destroyed', message: 'GPU TDR reset' });
    await Promise.resolve();
    await Promise.resolve();
    expect(onLost).toHaveBeenCalledWith('GPU TDR reset');
    const beforeDraws = h.drawCounts.length;
    expect(r!.draw({
      viewport: { width: 100, height: 80 },
      offset: { x: 0, y: 0 },
      outSize: { width: 100, height: 80 },
      display: GEOMETRY_DEFAULT,
      editingCrop: null,
      sourceSize: { width: 4, height: 4 },
      adjustments: ADJUSTMENTS_DEFAULT,
      compare: 0,
      split: 0.5,
      surround: 0.09,
    })).toBe(false);
    expect(h.drawCounts.length).toBe(beforeDraws);
  });

  it('prevents default on webglcontextlost and cleans up listeners on GLRenderer destroy', async () => {
    const listeners = new Map<string, Set<(e: Event) => void>>();
    const fakeGl = {
      VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3, LINK_STATUS: 4,
      ARRAY_BUFFER: 5, STATIC_DRAW: 6, FLOAT: 7, TEXTURE_2D: 8, LINEAR: 9, NEAREST: 10,
      TEXTURE_MIN_FILTER: 11, TEXTURE_MAG_FILTER: 12, TEXTURE_WRAP_S: 13, TEXTURE_WRAP_T: 14,
      CLAMP_TO_EDGE: 15, RGBA16UI: 16, RGBA8: 17, RGBA_INTEGER: 18, RGBA: 19,
      UNSIGNED_SHORT: 20, UNSIGNED_BYTE: 21, MAX_TEXTURE_SIZE: 22,
      createShader: () => ({}), shaderSource: () => {}, compileShader: () => {},
      getShaderParameter: () => true, createProgram: () => ({}), attachShader: () => {},
      linkProgram: () => {}, getProgramParameter: () => true, getExtension: () => null,
      getParameter: () => 8192, createBuffer: () => ({}), bindBuffer: () => {},
      bufferData: () => {}, createVertexArray: () => ({}), bindVertexArray: () => {},
      getAttribLocation: () => 0, enableVertexAttribArray: () => {}, vertexAttribPointer: () => {},
      createTexture: () => ({}), bindTexture: () => {}, texParameteri: () => {},
      texImage2D: () => {}, getUniformLocation: () => ({}),
      deleteTexture: () => {}, deleteBuffer: () => {}, deleteVertexArray: () => {}, deleteProgram: () => {},
    };
    const canvas = {
      getContext: (kind: string) => (kind === 'webgl2' ? fakeGl : null),
      addEventListener: (type: string, cb: (e: Event) => void) => {
        if (!listeners.has(type)) listeners.set(type, new Set());
        listeners.get(type)!.add(cb);
      },
      removeEventListener: (type: string, cb: (e: Event) => void) => {
        listeners.get(type)?.delete(cb);
      },
    } as unknown as HTMLCanvasElement;
    const onLost = vi.fn();
    const renderer = await createCanvasRenderer(canvas, { onLost });
    expect(renderer.backend).toBe('webgl2');
    const preventDefault = vi.fn();
    for (const cb of listeners.get('webglcontextlost') ?? []) cb({ preventDefault } as unknown as Event);
    expect(preventDefault).toHaveBeenCalledTimes(1);
    expect(onLost).toHaveBeenCalledWith('WebGL2 context lost');
    renderer.destroy();
    expect(listeners.get('webglcontextlost')?.size ?? 0).toBe(0);
  });
});
