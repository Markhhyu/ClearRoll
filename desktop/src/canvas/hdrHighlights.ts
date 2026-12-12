import {
  GPU_BUFFER_USAGE, GPU_MAP_MODE, type GpuComputePipelineLike, type GpuDeviceLike, type GpuTextureLike,
} from './webgpuTypes';

// Match the verification bridge's 1% tolerance above reference white.
// Packed codes are integral, so compare against the floor before decoding.
const whiteCode = Math.floor((1.055 * 1.01 ** (1 / 2.4) - 0.055) * 65535 / 2);
const shader = /* wgsl */ `
struct Stats {
  peak: atomic<u32>,
  above: atomic<u32>,
  allAbove: atomic<u32>,
  pixels: atomic<u32>,
}
@group(0) @binding(0) var image: texture_2d<u32>;
@group(0) @binding(1) var<storage, read_write> total: Stats;
var<workgroup> tile: Stats;

@compute @workgroup_size(16, 16)
fn main(@builtin(global_invocation_id) id: vec3<u32>, @builtin(local_invocation_index) index: u32) {
  if (all(id.xy < textureDimensions(image, 0))) {
    let rgb = textureLoad(image, id.xy, 0).rgb;
    let over = rgb > vec3<u32>(${whiteCode}u);
    atomicMax(&tile.peak, max(rgb.r, max(rgb.g, rgb.b)));
    if (any(over)) { atomicAdd(&tile.above, 1u); }
    if (all(over)) { atomicAdd(&tile.allAbove, 1u); }
    atomicAdd(&tile.pixels, 1u);
  }
  workgroupBarrier();
  if (index == 0u) {
    atomicMax(&total.peak, atomicLoad(&tile.peak));
    atomicAdd(&total.above, atomicLoad(&tile.above));
    atomicAdd(&total.allAbove, atomicLoad(&tile.allAbove));
    atomicAdd(&total.pixels, atomicLoad(&tile.pixels));
  }
}
`;

const pipelines = new WeakMap<GpuDeviceLike, GpuComputePipelineLike>();

function meterPipeline(device: GpuDeviceLike) {
  const cached = pipelines.get(device);
  if (cached) return cached;
  if (!device.createComputePipeline) throw new Error('Missing WebGPU compute');
  const pipeline = device.createComputePipeline({
    layout: 'auto', compute: { module: device.createShaderModule({ code: shader }), entryPoint: 'main' },
  });
  pipelines.set(device, pipeline);
  return pipeline;
}

/** On demand only. Read four integers from mip 0, before scaling and display composition. */
export async function readHdrHighlights(device: GpuDeviceLike, texture: GpuTextureLike) {
  const pipeline = meterPipeline(device);
  const layout = pipeline.getBindGroupLayout?.(0);
  const encoder = device.createCommandEncoder();
  if (!layout || !encoder.beginComputePass || !encoder.copyBufferToBuffer) throw new Error('Missing HDR meter support');
  const size = 16;
  const stats = device.createBuffer({ size, usage: GPU_BUFFER_USAGE.STORAGE | GPU_BUFFER_USAGE.COPY_SRC });
  let readback;
  try {
    readback = device.createBuffer({ size, usage: GPU_BUFFER_USAGE.COPY_DST | GPU_BUFFER_USAGE.MAP_READ });
    const group = device.createBindGroup({ layout, entries: [
      { binding: 0, resource: texture.createView({ baseMipLevel: 0, mipLevelCount: 1 }) },
      { binding: 1, resource: { buffer: stats } },
    ] });
    const pass = encoder.beginComputePass();
    pass.setPipeline(pipeline);
    pass.setBindGroup(0, group);
    pass.dispatchWorkgroups(Math.ceil(texture.width / 16), Math.ceil(texture.height / 16));
    pass.end();
    encoder.copyBufferToBuffer(stats, 0, readback, 0, size);
    device.queue.submit([encoder.finish()]);
    await readback.mapAsync(GPU_MAP_MODE.READ);
    const data = new Uint32Array(readback.getMappedRange());
    const pixels = data[3]!;
    if (pixels !== texture.width * texture.height) throw new Error('Incomplete HDR measurement');
    const encoded = data[0]! * 2 / 65535;
    const peakLinear = encoded <= 0.04045 ? encoded / 12.92 : ((encoded + 0.055) / 1.055) ** 2.4;
    return { peakLinear, aboveWhite: data[1]!, allAboveWhite: data[2]!, pixels };
  } finally {
    readback?.destroy();
    stats.destroy();
  }
}
