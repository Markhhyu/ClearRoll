import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';

// Span a partial workgroup and include shadow, headroom and alpha values.
const pixelCount = 257;
const globalExposure = 0.25;
const localExposure = -0.75;
const tolerance = 1e-4;

export async function runLayer2Spike(page, hostPath, shaderDir, timeoutMs) {
  if (new URL(page.url()).hostname !== 'tauri.localhost') {
    throw new Error(`Expected the packaged WebView2 page, got ${page.url()}`);
  }

  const params = Buffer.alloc(16);
  params.writeUInt32LE(pixelCount, 0);
  params.writeFloatLE(globalExposure, 4);
  params.writeFloatLE(localExposure, 8);
  const pixels = new Float32Array(pixelCount * 4);
  const masks = new Float32Array(pixelCount);
  const reference = new Float32Array(pixels.length);
  for (let i = 0; i < pixelCount; i += 1) {
    const offset = i * 4;
    pixels.set([(i - 128) / 64, (i % 23) / 8, (i % 13) / 32, (i % 8) / 7], offset);
    masks[i] = ((i % 11) - 1) / 8;
    const gain = 2 ** (globalExposure + localExposure * Math.min(1, Math.max(0, masks[i])));
    for (let channel = 0; channel < 3; channel += 1) reference[offset + channel] = pixels[offset + channel] * gain;
    reference[offset + 3] = pixels[offset + 3];
  }
  const input = Buffer.concat([params, Buffer.from(pixels.buffer), Buffer.from(masks.buffer)]);
  const nativeBytes = execFileSync(resolve(hostPath), ['--layer2-spike', resolve(shaderDir, 'vulkan')], {
    input,
    env: { ...process.env, SPEKTRAFILM_VULKAN_API: '1.2', SPEKTRAFILM_VULKAN_PIPELINE_CACHE: 'off' },
    timeout: timeoutMs,
    maxBuffer: 1024 * 1024,
    windowsHide: true,
  });
  if (nativeBytes.byteLength !== pixels.byteLength) {
    throw new Error(`Unexpected Vulkan readback length ${nativeBytes.byteLength}`);
  }
  const native = Array.from({ length: pixels.length }, (_, i) => nativeBytes.readFloatLE(i * 4));

  const web = await page.evaluate(async ({ wgsl, values, weights, paramBytes, timeout }) => {
    const run = async () => {
      const adapter = await globalThis.navigator.gpu?.requestAdapter({ powerPreference: 'high-performance' });
      if (!adapter || adapter.info.isFallbackAdapter) throw new Error('A hardware WebGPU adapter is required');
      const device = await adapter.requestDevice();
      const usage = globalThis.GPUBufferUsage;
      try {
        const shader = device.createShaderModule({ code: wgsl });
        const errors = (await shader.getCompilationInfo()).messages.filter(message => message.type === 'error');
        if (errors.length) throw new Error(errors.map(error => error.message).join('\n'));
        const pipeline = await device.createComputePipelineAsync({
          layout: 'auto',
          compute: { module: shader, entryPoint: 'main' },
        });
        const arrays = [new Float32Array(values), new Uint8Array(paramBytes), new Float32Array(weights)];
        const buffers = arrays.map(data => {
          const buffer = device.createBuffer({ size: data.byteLength, usage: usage.STORAGE | usage.COPY_DST });
          device.queue.writeBuffer(buffer, 0, data);
          return buffer;
        });
        const size = arrays[0].byteLength;
        const output = device.createBuffer({ size, usage: usage.STORAGE | usage.COPY_SRC });
        const readback = device.createBuffer({ size, usage: usage.MAP_READ | usage.COPY_DST });
        const group = device.createBindGroup({
          layout: pipeline.getBindGroupLayout(0),
          entries: [...buffers, output].map((buffer, binding) => ({ binding, resource: { buffer } })),
        });
        const encoder = device.createCommandEncoder();
        const pass = encoder.beginComputePass();
        pass.setPipeline(pipeline);
        pass.setBindGroup(0, group);
        pass.dispatchWorkgroups(Math.ceil(weights.length / 64));
        pass.end();
        encoder.copyBufferToBuffer(output, 0, readback, 0, size);
        device.queue.submit([encoder.finish()]);
        await readback.mapAsync(globalThis.GPUMapMode.READ);
        const result = Array.from(new Float32Array(readback.getMappedRange()));
        readback.unmap();
        return {
          result,
          adapter: { vendor: adapter.info.vendor, architecture: adapter.info.architecture },
          webView: globalThis.navigator.userAgent,
        };
      } finally {
        device.destroy();
      }
    };

    let timer;
    const deadline = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('WebView2 GPU probe timed out')), timeout);
    });
    return Promise.race([run(), deadline]).finally(() => clearTimeout(timer));
  }, {
    wgsl: readFileSync(join(shaderDir, 'layer2.wgsl'), 'utf8'),
    values: Array.from(pixels),
    weights: Array.from(masks),
    paramBytes: Array.from(params),
    timeout: timeoutMs,
  });

  const peakDelta = (left, right) => {
    if (left.length !== right.length || !left.every(Number.isFinite) || !right.every(Number.isFinite)) {
      throw new Error('Unexpected or non-finite probe output');
    }
    return left.reduce((peak, value, i) => Math.max(peak, Math.abs(value - right[i])), 0);
  };
  const metrics = {
    pixelCount,
    tolerance,
    maxVulkanVsWebGpu: peakDelta(native, web.result),
    maxVulkanVsReference: peakDelta(native, reference),
    maxWebGpuVsReference: peakDelta(web.result, reference),
    preservesHeadroom: native.some((value, i) => i % 4 !== 3 && value > 1),
    preservesAlpha: native.every((value, i) => i % 4 !== 3 || value === pixels[i] && web.result[i] === pixels[i]),
    adapter: web.adapter,
    webView: web.webView,
  };
  if (metrics.maxVulkanVsWebGpu >= tolerance || metrics.maxVulkanVsReference >= tolerance ||
      metrics.maxWebGpuVsReference >= tolerance || !metrics.preservesHeadroom || !metrics.preservesAlpha) {
    throw new Error(`Layer 2 pixel parity failed: ${JSON.stringify(metrics)}`);
  }
  return metrics;
}
