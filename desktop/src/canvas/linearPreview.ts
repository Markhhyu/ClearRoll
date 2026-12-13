import { type Adjustments, LAYER2_SETTINGS_FLOATS, curveTables, layer2Settings } from '@shared/adjustments';
import type { DisplaySpace } from '@shared/protocol';
import type { LinearPreviewInput, LinearSize as Size } from '@shared/linearViewport';
import type { PackLut } from '../ports/packs';
import { readHdrHighlights } from './hdrHighlights';
import { Lut3DNode } from './lookLut';
import gamutShader from './shaders/spk_view_gamut_linear.wgsl?raw';
import clarityShader from './shaders/spk_clarity_grid.wgsl?raw';
import geometryShader from './shaders/spk_view_geometry_linear.wgsl?raw';
import resizeShader from './shaders/spk_view_resize.wgsl?raw';
import { previewResizeTaps } from './previewResize';
import { mipLevelCount, mipPixelCount, WebGPUMipmaps } from './webgpuMipmaps';
import gradeShader from './shaders/spk_view_grade_linear.wgsl?raw';
import localShader from './shaders/spk_view_local_linear.wgsl?raw';
import {
  GPU_BUFFER_USAGE, GPU_MAP_MODE, GPU_TEXTURE_USAGE,
  type GpuBindGroupLike, type GpuBufferLike, type GpuCommandEncoderLike,
  type GpuComputePipelineLike, type GpuDeviceLike, type GpuTextureLike, type GpuTextureViewLike,
} from './webgpuTypes';

const HDR_LINEAR_LIMIT = 4;
// Share the actual integer endpoint with the clipping overlay. Reference
// white is inside the extended range, and 65535 is beyond its packed peak.
export const HDR_PREVIEW_MAX_CODE = Math.round((1.055 * HDR_LINEAR_LIMIT ** (1 / 2.4) - 0.055) * 65535 / 2);

// Extended drafts reserve half of each integer channel for values above
// reference white. Keep transfer-encoded mip filtering and the same 8 B/px.
// Specialize once, without another dispatch or per-frame settings upload.
const packShader = (extended: boolean) => /* wgsl */ `
@group(0) @binding(0) var<storage, read> source: array<f32>;
@group(0) @binding(1) var<storage, read> shape: array<u32>;
@group(0) @binding(2) var outputImage: texture_storage_2d<rgba16uint, write>;

fn encode(value: f32) -> u32 {
  ${extended ? `if (value >= ${HDR_LINEAR_LIMIT}.0) { return ${HDR_PREVIEW_MAX_CODE}u; }` : ''}
  var encoded = value * 12.92;
  if value > 0.0031308 {
    encoded = 1.055 * pow(value, 1.0 / 2.4) - 0.055;
  }
  return u32(floor(clamp(${extended ? 'encoded * 0.5' : 'encoded'}, 0.0, 1.0) * 65535.0 + 0.5));
}

@compute @workgroup_size(256)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
  let i = id.x;
  if i >= shape[0] * shape[1] { return; }
  let base = i * 3;
  textureStore(outputImage, vec2<u32>(i % shape[0], i / shape[0]),
    vec4<u32>(encode(source[base]), encode(source[base + 1]), encode(source[base + 2]), 65535u));
}
`;

/** Raw extended draft codes, before mip filtering and window composition. */
export function draftHighlights(data: Uint8Array) {
  if (!data.length || data.length % 8) throw new Error('Invalid extended draft');
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
  const threshold = (1.055 * 1.01 ** (1 / 2.4) - 0.055) * 65535 / 2;
  let peak = 0, aboveWhite = 0, allAboveWhite = 0;
  for (let i = 0; i < data.length; i += 8) {
    const r = view.getUint16(i, true), g = view.getUint16(i + 2, true), b = view.getUint16(i + 4, true);
    const high = Math.max(r, g, b);
    peak = Math.max(peak, high);
    if (high > threshold) aboveWhite++;
    if (Math.min(r, g, b) > threshold) allAboveWhite++;
  }
  const encoded = peak * 2 / 65535;
  const peakLinear = encoded <= 0.04045 ? encoded / 12.92 : ((encoded + 0.055) / 1.055) ** 2.4;
  return { peakLinear, aboveWhite, allAboveWhite };
}

interface Dispatch {
  pipeline: GpuComputePipelineLike;
  bindings: GpuBindGroupLike;
  groups: number;
}

/** Resident RGB32F inputs and intermediate planes for a single live viewport. */
export class LinearPreview {
  readonly texture: GpuTextureLike;
  readonly display: DisplaySpace;
  readonly allocatedBytes: number;
  private readonly settings: GpuBufferLike;
  private readonly curves: GpuBufferLike;
  private readonly look?: Lut3DNode;
  private readonly mipmaps?: WebGPUMipmaps;
  private readonly passes: Dispatch[] = [];
  private readonly buffers: GpuBufferLike[] = [];
  private curveSource: Adjustments['curves'] | undefined;

  private constructor(private readonly device: GpuDeviceLike, input: LinearPreviewInput, table: PackLut | undefined, readonly extended: boolean) {
    const largest = 12 * Math.max(input.width * input.height, ...input.geometry.map((s) => s.width * s.height));
    const final = input.geometry.at(-1) ?? input;
    const bindingLimit = device.limits.maxStorageBufferBindingSize ?? 128 * 1024 * 1024;
    const bufferLimit = Math.min(bindingLimit, device.limits.maxBufferSize ?? bindingLimit);
    if (input.pixels.byteLength !== 12 * input.width * input.height ||
        largest <= 0 || largest > bufferLimit ||
        final.width > device.limits.maxTextureDimension2D || final.height > device.limits.maxTextureDimension2D) {
      throw new Error('Linear preview exceeds WebGPU image limits');
    }
    const levels = mipLevelCount(final.width, final.height);
    this.display = input.target.display;
    this.texture = device.createTexture({
      size: { width: final.width, height: final.height },
      format: 'rgba16uint',
      mipLevelCount: levels,
      usage: GPU_TEXTURE_USAGE.STORAGE_BINDING | GPU_TEXTURE_USAGE.TEXTURE_BINDING | GPU_TEXTURE_USAGE.COPY_SRC,
    });
    let bytes = mipPixelCount(final.width, final.height) * 8;
    const buffer = (value: number | ArrayBufferView) => {
      const size = typeof value === 'number' ? value : value.byteLength;
      if (!size || size % 4 || size > bufferLimit) throw new Error('Invalid linear preview buffer size');
      const gpu = device.createBuffer({ size, usage: GPU_BUFFER_USAGE.STORAGE | GPU_BUFFER_USAGE.COPY_DST });
      this.buffers.push(gpu);
      if (typeof value !== 'number') device.queue.writeBuffer(gpu, 0, value);
      bytes += size;
      return gpu;
    };
    try {
      const source = buffer(input.pixels);
      const scratch = [buffer(largest), buffer(largest)];
      const floats = (values: readonly number[]) => buffer(new Float32Array(values));
      const uints = (values: readonly number[]) => buffer(new Uint32Array(values));
      const dispatch = (code: string, size: Size, buffers: Record<number, GpuBufferLike>, texture?: GpuTextureViewLike) => {
        const module = device.createShaderModule({ code });
        const pipeline = device.createComputePipeline!({ layout: 'auto', compute: { module, entryPoint: 'main' } });
        const layout = pipeline.getBindGroupLayout?.(0);
        if (!layout) throw new Error('WebGPU compute pipeline has no bind group layout');
        const entries: Array<{ binding: number; resource: { buffer: GpuBufferLike } | GpuTextureViewLike }> =
          Object.entries(buffers).map(([binding, gpu]) => ({ binding: Number(binding), resource: { buffer: gpu } }));
        if (texture) entries.push({ binding: 2, resource: texture });
        this.passes.push({
          pipeline,
          bindings: device.createBindGroup({ layout, entries }),
          groups: Math.ceil(size.width * size.height / 256),
        });
      };
      // The block is `layer2Settings`' to size: never allocate a byte count
      // here, or a kernel that grows the layout would silently overrun it.
      this.settings = buffer(LAYER2_SETTINGS_FLOATS * 4);
      const curveBytes = 5 * 256 * 4;
      if (table) this.look = new Lut3DNode(table);
      this.curves = buffer(curveBytes + (this.look?.suffix.byteLength ?? 0));
      if (this.look) device.queue.writeBuffer(this.curves, curveBytes, this.look.suffix);
      const { width, height } = input;
      dispatch(gradeShader, input, {
        0: source, 1: this.settings, 2: this.curves, 3: uints([width * height, width, height]), 4: scratch[0]!,
      });
      let index = 0;
      let previous: Size = input;
      const resize = (size: Size, horizontal: boolean) => {
        const sourceSize = horizontal ? previous.width : previous.height;
        const targetSize = horizontal ? size.width : size.height;
        if (sourceSize === targetSize) return;
        const taps = previewResizeTaps(sourceSize, targetSize);
        dispatch(resizeShader, size, {
          0: scratch[index]!, 1: uints([previous.width, size.width, size.height, +horizontal]),
          2: buffer(taps.ranges), 3: buffer(taps.weights), 4: scratch[1 - index]!,
        });
        index = 1 - index;
        previous = size;
      };
      for (const step of input.geometry) {
        if (step.resize_filter === 'mitchell') {
          resize({ width: step.width, height: previous.height }, true);
          resize(step, false);
          continue;
        }
        dispatch(geometryShader, step, {
          0: scratch[index]!, 1: floats(step.parameters),
          2: uints([previous.width, previous.height, step.width, step.height, step.turns, step.flips]),
          3: scratch[1 - index]!,
        });
        index = 1 - index;
        previous = step;
      }
      if (input.local) {
        // Local clarity reads a blurred luma plane. Build it exactly like the
        // engine does: box downsample to a grid at most 1024 px on the long
        // edge, then a separable Gaussian whose sigma is 0.15 % of the grid, so
        // a drag and a full export see the same neighbourhood.
        const layers = new Float32Array(input.local.layers.buffer, input.local.layers.byteOffset,
          input.local.layers.byteLength / 4);
        const layerStride = 128;
        let wantClarity = false;
        for (let layer = 0; layer * layerStride + 31 < layers.length; layer++) {
          if (layers[layer * layerStride + 31] !== 0) wantClarity = true;
        }
        let gridWidth = 0, gridHeight = 0, grid: GpuBufferLike | undefined;
        if (wantClarity) {
          const longEdge = Math.max(final.width, final.height);
          const gridLong = Math.min(1024, longEdge);
          const scale = gridLong / longEdge;
          gridWidth = Math.max(1, Math.round(final.width * scale));
          gridHeight = Math.max(1, Math.round(final.height * scale));
          const sigma = Math.max(0.75, 0.0015 * gridLong);
          const radius = Math.ceil(3 * sigma);
          const sigmaBits = new Uint32Array(new Float32Array([sigma]).buffer)[0]!;
          const planeA = buffer(Math.max(4, gridWidth * gridHeight * 4));
          const planeB = buffer(Math.max(4, gridWidth * gridHeight * 4));
          const pass = (source: GpuBufferLike, target: GpuBufferLike, sourceWidth: number, sourceHeight: number, mode: number) =>
            dispatch(clarityShader, { width: gridWidth, height: gridHeight }, {
              0: source,
              1: uints([sourceWidth, sourceHeight, gridWidth, gridHeight, mode, radius, sigmaBits, 0]),
              2: target,
            });
          pass(scratch[index]!, planeA, final.width, final.height, 0);
          pass(planeA, planeB, gridWidth, gridHeight, 1);
          pass(planeB, planeA, gridWidth, gridHeight, 2);
          grid = planeA;
        }
        if (!grid) grid = buffer(new Float32Array(1));
        dispatch(localShader, final, {
          0: scratch[index]!, 1: uints([final.width, final.height, input.local.count, gridWidth, gridHeight]),
          2: buffer(input.local.layers), 3: buffer(input.local.masks), 4: grid,
        });
      }
      const t = input.target;
      const matrix = t.matrix;
      const transpose = [matrix[0]!, matrix[3]!, matrix[6]!, matrix[1]!, matrix[4]!, matrix[7]!, matrix[2]!, matrix[5]!, matrix[8]!];
      // The SDR lightness shoulder would compress the highlights before
      // packing. Keep CAM16 chroma mapping and the host target primaries.
      dispatch(gamutShader, final, {
        0: scratch[index]!, 1: floats(t.toXyz), 2: floats(t.toRgb), 3: buffer(t.cmax),
        4: floats(t.constants), 5: uints([final.width * final.height, t.rows, t.columns, +(!extended && t.lightness)]),
        6: scratch[1 - index]!, 7: floats(transpose),
      });
      dispatch(packShader(extended), final, { 0: scratch[1 - index]!, 1: uints([final.width, final.height]) }, this.texture.createView({ baseMipLevel: 0, mipLevelCount: 1 }));
      if (levels > 1) this.mipmaps = new WebGPUMipmaps(device, this.texture, 'rgba16uint', levels);
      this.allocatedBytes = bytes;
    } catch (error) {
      this.destroy();
      throw error;
    }
  }

  static async create(device: GpuDeviceLike, input: LinearPreviewInput, table?: PackLut, extended = false): Promise<LinearPreview> {
    if (!device.createComputePipeline || !device.pushErrorScope || !device.popErrorScope) {
      throw new Error('WebGPU compute is unavailable');
    }
    device.pushErrorScope('out-of-memory');
    device.pushErrorScope('validation');
    let result: LinearPreview | undefined;
    let failure: unknown;
    try {
      result = new LinearPreview(device, input, table, extended);
    } catch (error) {
      failure = error;
    }
    const [validation, memory] = await Promise.all([device.popErrorScope(), device.popErrorScope()]);
    const error = validation ?? memory;
    if (error) {
      result?.destroy();
      throw new Error(error.message);
    }
    if (!result) throw failure;
    return result;
  }

  encode(encoder: GpuCommandEncoderLike, adjustments: Adjustments, strength = 0): void {
    if (!encoder.beginComputePass) throw new Error('WebGPU compute pass is unavailable');
    const settings = layer2Settings(adjustments, 0.18);
    if (strength !== 0 && !this.look) throw new Error('Missing LUT for linear preview');
    this.look?.bind(settings, strength);
    this.device.queue.writeBuffer(this.settings, 0, settings);
    if (this.curveSource !== adjustments.curves) {
      this.device.queue.writeBuffer(this.curves, 0, curveTables(adjustments.curves));
      this.curveSource = adjustments.curves;
    }
    const pass = encoder.beginComputePass();
    for (const { pipeline, bindings, groups } of this.passes) {
      pass.setPipeline(pipeline);
      pass.setBindGroup(0, bindings);
      pass.dispatchWorkgroups(groups);
    }
    pass.end();
    this.mipmaps?.encode(encoder);
  }

  measureHighlights() {
    if (!this.extended) throw new Error('HDR preview required');
    return readHdrHighlights(this.device, this.texture);
  }

  /** Called by the native verification bridge after the drag measurement. */
  async readPixels(): Promise<Uint8Array> {
    const { width, height } = this.texture;
    const row = width * 8;
    const stride = Math.ceil(row / 256) * 256;
    const buffer = this.device.createBuffer({ size: stride * height, usage: GPU_BUFFER_USAGE.COPY_DST | GPU_BUFFER_USAGE.MAP_READ });
    try {
      const encoder = this.device.createCommandEncoder();
      encoder.copyTextureToBuffer({ texture: this.texture }, { buffer, bytesPerRow: stride }, {
        width, height, depthOrArrayLayers: 1,
      });
      this.device.queue.submit([encoder.finish()]);
      await buffer.mapAsync(GPU_MAP_MODE.READ);
      const mapped = new Uint8Array(buffer.getMappedRange());
      const result = new Uint8Array(row * height);
      for (let y = 0; y < height; y++) result.set(mapped.subarray(y * stride, y * stride + row), y * row);
      return result;
    } finally {
      buffer.destroy();
    }
  }

  destroy(): void {
    for (const buffer of this.buffers) buffer.destroy();
    this.buffers.length = 0;
    this.texture.destroy();
  }
}
