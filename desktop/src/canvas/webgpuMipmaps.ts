import type { GpuBindGroupLike, GpuCommandEncoderLike, GpuComputePipelineLike, GpuDeviceLike, GpuTextureLike } from './webgpuTypes';

export function mipLevelCount(width: number, height: number): number {
  return Math.floor(Math.log2(Math.max(width, height))) + 1;
}

export function mipPixelCount(width: number, height: number): number {
  let pixels = width * height;
  for (let level = 1; level < mipLevelCount(width, height); level++) {
    pixels += Math.max(1, width >> level) * Math.max(1, height >> level);
  }
  return pixels;
}

type MipFormat = 'rgba8unorm' | 'rgba16uint';

export function mipShader(format: MipFormat): string {
  const wide = format === 'rgba16uint';
  return /* wgsl */ `
@group(0) @binding(0) var input: texture_2d<${wide ? 'u32' : 'f32'}>;
@group(0) @binding(1) var output: texture_storage_2d<${format}, write>;

@compute @workgroup_size(8, 8)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
  let targetSize = textureDimensions(output);
  if (any(id.xy >= targetSize)) { return; }
  let size = textureDimensions(input);
  let span = vec2<f32>(size) / vec2<f32>(targetSize);
  let first = vec2<f32>(id.xy) * span;
  let last = first + span;
  let origin = vec2<i32>(floor(first));
  var sum = vec4<f32>(0.0);
  // An odd source size contributes fractional coverage at the level's edges.
  for (var y = 0; y < 3; y++) {
    for (var x = 0; x < 3; x++) {
      let tap = origin + vec2<i32>(x, y);
      let weight = max(vec2<f32>(0.0), min(last, vec2<f32>(tap + 1)) - max(first, vec2<f32>(tap)));
      sum += vec4<f32>(textureLoad(input, min(tap, vec2<i32>(size) - 1), 0)) * weight.x * weight.y;
    }
  }
  let average = sum / (span.x * span.y);
  textureStore(output, id.xy, ${wide ? 'vec4<u32>(floor(average + 0.5))' : 'average'});
}
`;
}

interface MipPass {
  bindings: GpuBindGroupLike;
  x: number;
  y: number;
}

const pipelines = new WeakMap<GpuDeviceLike, Map<MipFormat, GpuComputePipelineLike>>();

export class WebGPUMipmaps {
  private readonly pipeline: GpuComputePipelineLike;
  private readonly passes: MipPass[] = [];

  constructor(device: GpuDeviceLike, texture: GpuTextureLike, format: MipFormat, levels: number) {
    let byFormat = pipelines.get(device);
    if (!byFormat) {
      byFormat = new Map();
      pipelines.set(device, byFormat);
    }
    let pipeline = byFormat.get(format);
    if (!pipeline) {
      const module = device.createShaderModule({ code: mipShader(format) });
      pipeline = device.createComputePipeline!({ layout: 'auto', compute: { module, entryPoint: 'main' } });
      byFormat.set(format, pipeline);
    }
    this.pipeline = pipeline;
    const layout = pipeline.getBindGroupLayout?.(0);
    if (!layout) throw new Error('WebGPU mip pipeline has no bind group layout');
    for (let level = 1; level < levels; level++) {
      this.passes.push({
        bindings: device.createBindGroup({
          layout,
          entries: [
            { binding: 0, resource: texture.createView({ baseMipLevel: level - 1, mipLevelCount: 1 }) },
            { binding: 1, resource: texture.createView({ baseMipLevel: level, mipLevelCount: 1 }) },
          ],
        }),
        x: Math.ceil(Math.max(1, texture.width >> level) / 8),
        y: Math.ceil(Math.max(1, texture.height >> level) / 8),
      });
    }
  }

  encode(encoder: GpuCommandEncoderLike): void {
    for (const { bindings, x, y } of this.passes) {
      // The previous write becomes this pass's sampled input.
      const pass = encoder.beginComputePass!();
      pass.setPipeline(this.pipeline);
      pass.setBindGroup(0, bindings);
      pass.dispatchWorkgroups(x, y);
      pass.end();
    }
  }
}
