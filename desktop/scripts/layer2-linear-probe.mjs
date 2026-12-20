import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';

const width = 23;
const height = 19;
const pixelCount = width * height;
const tolerance = 1e-4;
// Must match `layerStride` in engine/src/shaders/shared/layer2_linear.slang.
const layerStride = 128;
const pixels = Float32Array.from({ length: pixelCount * 3 }, (_, i) => ((i % 71) - 25) / 16);
const curves = Float32Array.from({ length: 5 * 256 }, (_, i) => {
  const x = (i % 256) / 255;
  return i >= 256 && i < 512 ? x + 0.1 * x * (1 - x) : x;
});
const masks = new Float32Array([-1, 1, -1, 1, 0, 1, 0, 1]);

function makeLayer(kind, mixed) {
  const values = new Float32Array(layerStride);
  const words = new Uint32Array(values.buffer);
  words[0] = kind;
  if (kind >= 2) {
    words[2] = kind === 2 ? 0 : 4;
    words[3] = 2;
    words[4] = 2;
  }
  values.set([0.25, 0, 0.75, 0, 0.5, 0.5, 0.4, 0.3, 0.25, 1], 5);
  if (kind === 2) values[5] = 0; // no stroke records after the subject SDF
  values[21] = 1;
  // Match LocalLayer defaults. Zero-filled opacity and luma limits would
  // turn the full-weight mask fixtures into a no-op on both backends.
  values[23] = 1;
  values[25] = -0.25;
  values[26] = 1.25;
  if (mixed) {
    words[1] = kind % 2;
    values.set([0.2, 10, -15, 20, 15, 10, -10], 14);
    values[21] = 0.8;
    values[22] = 0.6;
    // WP-3C: 75 % strength, 40 % monochrome, a mid-tone luma window and a
    // 90-degree hue band around 120 degrees.
    values[23] = 0.75;
    values[24] = 0.4;
    values[25] = 0.35;
    values[26] = 0.9;
    values[27] = 0.15;
    values[28] = 120;
    values[29] = 90;
    values[30] = 0.2;
    // Two boolean components: a union ellipse in the upper right, then a
    // subtract ellipse over the centre.
    const component = (index, op, kind, cx, cy, radius) => {
      const at = 32 + index * 24;
      values[at] = kind;            // the shader reads the operator from bits 8+
      values[at + 1] = 0;
      values[at + 5] = 0.5; values[at + 6] = 0.0; values[at + 7] = 0.5; values[at + 8] = 1.0;
      values[at + 9] = cx; values[at + 10] = cy;
      values[at + 11] = radius; values[at + 12] = 0;
      values[at + 13] = 0.25;
      values[at + 21] = 1; values[at + 22] = 0;
      // Operator in the high byte, shape code in the low byte.
      values[at] = op * 256 + kind;
    };
    component(0, 1, 1, 0.75, 0.35, 0.3);
    component(1, 3, 1, 0.35, 0.7, 0.25);
  }
  return Array.from(words);
}

// CUBE file order is red-fastest. Unequal domain intervals and channel
// permutation let the analytic oracle catch axis swaps and clipping.
function lookCases(neutral) {
  const table = [-1, 0, -2, 2, 1, 2];
  for (let b = 0; b < 17; b++) for (let g = 0; g < 17; g++) for (let r = 0; r < 17; r++) {
    table.push(b / 8 - 0.5, r / 16, g / 8);
  }
  return [[0.37, 0, 0], [1, 0, 0], [1, 2, 3], [0.55, 3, 1], [0.7, 1, 2]].map(([strength, input, output]) => {
    const block = [...neutral];
    block.splice(57, 4, strength, 17, input, output);
    return { name: `look ${strength} ${input}->${output}`, settings: block, layers: [], table };
  });
}

function checkLooks(cases, results) {
  const clamp = x => Math.max(0, Math.min(x, 1));
  for (const [index, fixture] of cases.entries()) {
    if (!fixture.table || fixture.settings[59] || fixture.settings[60]) continue;
    const expected = pixels.map((v, i) => {
      const at = i - i % 3;
      const mapped = [2 * clamp((pixels[at + 2] + 2) / 4) - 0.5,
        clamp((pixels[at] + 1) / 3), 2 * clamp(pixels[at + 1])][i % 3];
      return v + (mapped - v) * fixture.settings[57];
    });
    checkPixels(results[index].global, expected, fixture.name + ' analytic RGB');
  }
}

function fixtures() {
  // One Layer 2 settings block, the same 64 floats the kernel reads: 0…31 the
  // pre-WP-3D settings, 32…55 the WP-3D hue mixer (`32 + band * 3 + {0,1,2}` =
  // hue, sat, lum, each / 100), 56 the colour-balance balance (`/ 100`) and
  // 57…60 LUT controls, 61…63 reserved zeros. Must match `layer2Settings()` in
  // desktop/src/shared/adjustments.ts.
  const settings = values => [...values, ...Array(64 - values.length).fill(0)];
  const neutral = settings([1, 1, 1, 1, 1, 0, 0, 1]);
  const exposure = [...neutral];
  exposure[4] = 0.5;
  const combined = settings([1, 1.1, 0.95, 1.05, 0.8, 0.4, 0.2, 1.2, 0.2, -0.1, 0.03, -0.05,
    0, -0.2, 0.5, 1, 0.01, -0.01, 0.02, 0.03, -0.01, 0.02, 0.01, 0.02,
    0.03, 0.04, 0.01, -0.02, -0.01, 0.03, 0.02, 0.01]);
  // WP-3D band isolation: changing one band's chroma and another's hue, with
  // every other band zero, so a value landing on the wrong band — or a mixer
  // that does not run at all — moves a pixel this case would otherwise leave
  // alone. Green is `HSL_BANDS[3]`, orange `HSL_BANDS[1]`.
  const hsl = [...neutral];
  hsl[32 + 3 * 3 + 1] = -1; // green saturation -100 %
  hsl[32 + 1 * 3 + 0] = 0.5; // orange hue +50 %
  // WP-3D colour balance: `settings[56]` moves the tonePosition split the
  // shadow / midtone / highlight wheels grade through. A `neutral` block would
  // hide it — every wheel is zero there, so the shifted split multiplies zeros
  // — so the base block carries the shadows wheel's luminance at +100 %
  // (`settings[29] = 0.25`, `cbLum[1]` in adjustments.ts) and only slot 56
  // changes: 0 is the pre-slider split, ±1 the two ends of the slider.
  const balanced = [...neutral];
  balanced[29] = 0.25;
  const withBalance = balance => {
    const block = [...balanced];
    block[56] = balance;
    return block;
  };
  return [
    { name: 'neutral', settings: neutral, layers: [] },
    { name: 'exposure', settings: exposure, layers: [] },
    ...['linear', 'radial', 'subject', 'brush'].map((name, kind) => ({
      name,
      settings: neutral,
      layers: makeLayer(kind, false),
    })),
    { name: 'combined', settings: combined, layers: [0, 1, 2, 3].flatMap(kind => makeLayer(kind, true)) },
    { name: 'hsl', settings: hsl, layers: [] },
    // The balance fixtures are a triple: without the 0 case the two ends could
    // both be ignored (or both land on the same wrong split) and still agree
    // across tiers, which is what `checkBalanceMoved` below rules out.
    { name: 'balance 0', settings: withBalance(0), layers: [] },
    { name: 'balance +100', settings: withBalance(1), layers: [] },
    { name: 'balance -100', settings: withBalance(-1), layers: [] },
    ...lookCases(neutral),
  ];
}

function checkPixels(left, right, label) {
  if (left.length !== right.length || left.some(value => !Number.isFinite(value)) ||
      right.some(value => !Number.isFinite(value))) {
    throw new Error(`Invalid float output for ${label}`);
  }
  const error = left.reduce((peak, value, i) => Math.max(peak, Math.abs(value - right[i])), 0);
  if (error >= tolerance) throw new Error(`${label} max delta ${error} >= ${tolerance}`);
  return error;
}

// A balance fixture is only evidence if slot 56 actually reaches a pixel: the
// 1.0-vs-1.2 gate below would be equally green for a kernel that ignored the
// slot. Each end is measured against the *same* block at balance 0, so the
// shadows wheel lift cancels and only the moved split is left. The floor is
// 100 of 65535 codes — measured deltas are in the thousands (see the printed
// lines), so this catches a dead slot without being float-noise sensitive.
const balanceFloorCodes = 100;
const balanceCases = ['balance -100', 'balance +100'];

function checkBalanceMoved(cases, results, label) {
  const indexOf = name => {
    const index = cases.findIndex(fixture => fixture.name === name);
    if (index < 0) throw new Error(`${label}: the ${name} fixture is missing`);
    return index;
  };
  const zero = indexOf('balance 0');
  return balanceCases.map((name) => {
    const end = indexOf(name);
    let peak = 0;
    for (const stage of ['global', 'local']) {
      const left = results[zero][stage];
      const right = results[end][stage];
      if (left.length !== right.length) throw new Error(`${label}: ${name} ${stage} length differs`);
      for (let i = 0; i < left.length; i++) peak = Math.max(peak, Math.abs(left[i] - right[i]));
    }
    const maxCodes = peak * 65535;
    if (!(maxCodes >= balanceFloorCodes)) {
      throw new Error(`${label}: ${name} moved ${maxCodes.toFixed(1)} of 65535 codes against balance 0, ` +
        `expected at least ${balanceFloorCodes} (settings[56] is not reaching the kernel)`);
    }
    return { name, maxCodes };
  });
}

function runNative(host, shaders, version, cases, timeout) {
  const results = cases.map(({ settings, layers, table }) => {
    const buffers = [
      new Uint32Array([width, height, layers.length / layerStride, masks.length]),
      pixels,
      new Float32Array(settings),
      table ? new Float32Array([...curves, ...table]) : curves,
      new Uint32Array(layers),
      masks,
    ];
    const bytes = execFileSync(resolve(host), ['--layer2-linear-probe', shaders], {
      input: Buffer.concat(buffers.map(buffer => Buffer.from(buffer.buffer))),
      env: { ...process.env, SPEKTRAFILM_VULKAN_API: version, SPEKTRAFILM_VULKAN_PIPELINE_CACHE: 'off' },
      timeout,
      maxBuffer: 1024 * 1024,
      windowsHide: true,
    });
    if (bytes.length !== pixels.byteLength * 2) throw new Error(`Unexpected Vulkan ${version} output length`);
    const result = Array.from({ length: pixels.length * 2 }, (_, i) => bytes.readFloatLE(i * 4));
    return { global: result.slice(0, pixels.length), local: result.slice(pixels.length) };
  });
  checkLooks(cases, results);
  return results;
}

/**
 * The Vulkan half of the probe only: both API tiers against each other, with no
 * browser involved. Useful on a machine where WebGPU has no hardware adapter
 * (an automated browser profile, a CI runner), and as a quick check after a
 * shader change: the fixtures include the WP-3C range windows, boolean
 * components and local clarity.
 */
export function runVulkanLayer2Probe(host, shaders, timeout = 120_000) {
  const cases = fixtures();
  const runs = ['1.0', '1.2'].map((version) => ({
    version,
    results: runNative(host, resolve(shaders, version === '1.0' ? 'vulkan-1.0' : 'vulkan'), version, cases, timeout),
  }));
  const [legacy, current] = runs;
  const lines = [];
  let worst = 0;
  cases.forEach((testCase, index) => {
    const a = legacy.results[index];
    const b = current.results[index];
    for (const stage of ['global', 'local']) {
      const error = checkPixels(a[stage], b[stage], `${testCase.name} ${stage} (Vulkan 1.0 vs 1.2)`);
      lines.push(`${testCase.name} ${stage}: ${error.toExponential(2)}`);
      worst = Math.max(worst, error);
    }
  });
  // Both tiers have to show the slider moving pixels, by the same peak: the
  // per-case peak is the "not a no-op" evidence the fixture exists for.
  const legacyBalance = checkBalanceMoved(cases, legacy.results, 'Vulkan 1.0');
  const currentBalance = checkBalanceMoved(cases, current.results, 'Vulkan 1.2');
  const balance = legacyBalance.map((entry, index) => {
    const other = currentBalance[index];
    lines.push(`${entry.name} vs balance 0: ${entry.maxCodes.toFixed(1)} / ${other.maxCodes.toFixed(1)}` +
      ' of 65535 codes (Vulkan 1.0 / 1.2)');
    return { name: entry.name, maxCodes: Math.min(entry.maxCodes, other.maxCodes) };
  });
  return { worst, lines, balance };
}
export async function runLinearLayer2Probe(page, host, shaders, timeout) {
  const cases = fixtures();
  const vulkan = ['1.0', '1.2'].map(version => ({
    version,
    results: runNative(host, resolve(shaders, version === '1.0' ? 'vulkan-1.0' : 'vulkan'), version, cases, timeout),
  }));
  const web = await page.evaluate(async (input) => {
    const run = async () => {
      const adapter = await globalThis.navigator.gpu?.requestAdapter({ powerPreference: 'high-performance' });
      if (!adapter || adapter.info.isFallbackAdapter) throw new Error('A hardware WebGPU adapter is required');
      const device = await adapter.requestDevice();
      const usage = globalThis.GPUBufferUsage;
      try {
        const prepare = async (code) => {
          const module = device.createShaderModule({ code });
          const diagnostics = (await module.getCompilationInfo()).messages.filter(item => item.type === 'error');
          if (diagnostics.length) throw new Error(diagnostics.map(item => item.message).join('\n'));
          return device.createComputePipelineAsync({ layout: 'auto', compute: { module, entryPoint: 'main' } });
        };
        const grade = await prepare(input.grade);
        const local = await prepare(input.local);
        const clarity = await prepare(input.clarity);
        const results = [];
        for (const { settings, layers, table } of input.cases) {
          const make = (data) => {
            const buffer = device.createBuffer({ size: data.byteLength, usage: usage.STORAGE | usage.COPY_DST });
            device.queue.writeBuffer(buffer, 0, data);
            return buffer;
          };
          const w = input.width, h = input.height;
          const values = new Float32Array(input.pixels);
          const byteSize = values.byteLength;
          const work = device.createBuffer({ size: byteSize, usage: usage.STORAGE | usage.COPY_SRC });
          const output = device.createBuffer({ size: byteSize * 2, usage: usage.MAP_READ | usage.COPY_DST });
          const encoder = device.createCommandEncoder();
          const dispatch = (pipeline, buffers) => {
            const pass = encoder.beginComputePass();
            pass.setPipeline(pipeline);
            pass.setBindGroup(0, device.createBindGroup({
              layout: pipeline.getBindGroupLayout(0),
              entries: buffers.map((buffer, binding) => ({ binding, resource: { buffer } })),
            }));
            pass.dispatchWorkgroups(1, Math.ceil(w * h / 256));
            pass.end();
          };
          dispatch(grade, [make(values), make(new Float32Array(settings)), make(new Float32Array(table ? [...input.curves, ...table] : input.curves)),
            make(new Uint32Array([w * h, w, h])), work]);
          encoder.copyBufferToBuffer(work, 0, output, 0, byteSize);
          if (layers.length) {
            // Local clarity: the same three-step plane the renderer builds.
            const stride = input.layerStride;
            let wantClarity = false;
            for (let layer = 0; (layer + 1) * stride <= layers.length; layer++) {
              if (layers[layer * stride + 31] !== 0) wantClarity = true;
            }
            let gridWidth = 0, gridHeight = 0;
            let grid = make(new Float32Array(1));
            if (wantClarity) {
              const longEdge = Math.max(w, h);
              const gridLong = Math.min(1024, longEdge);
              const gridScale = gridLong / longEdge;
              gridWidth = Math.max(1, Math.round(w * gridScale));
              gridHeight = Math.max(1, Math.round(h * gridScale));
              const sigma = Math.max(0.75, 0.0015 * gridLong);
              const radius = Math.ceil(3 * sigma);
              const sigmaBits = new Uint32Array(new Float32Array([sigma]).buffer)[0];
              const planeA = device.createBuffer({ size: gridWidth * gridHeight * 4, usage: usage.STORAGE | usage.COPY_SRC });
              const planeB = device.createBuffer({ size: gridWidth * gridHeight * 4, usage: usage.STORAGE | usage.COPY_SRC });
              const gridPass = (from, to, sourceWidth, sourceHeight, mode) => {
                const pass = encoder.beginComputePass();
                pass.setPipeline(clarity);
                pass.setBindGroup(0, device.createBindGroup({
                  layout: clarity.getBindGroupLayout(0),
                  entries: [
                    { binding: 0, resource: { buffer: from } },
                    { binding: 1, resource: { buffer: make(new Uint32Array([sourceWidth, sourceHeight, gridWidth, gridHeight, mode, radius, sigmaBits, 0])) } },
                    { binding: 2, resource: { buffer: to } },
                  ],
                }));
                pass.dispatchWorkgroups(Math.ceil(gridWidth * gridHeight / 256));
                pass.end();
              };
              gridPass(work, planeA, w, h, 0);
              gridPass(planeA, planeB, gridWidth, gridHeight, 1);
              gridPass(planeB, planeA, gridWidth, gridHeight, 2);
              grid = planeA;
            }
            dispatch(local, [work, make(new Uint32Array([w, h, layers.length / stride, gridWidth, gridHeight])),
              make(new Uint32Array(layers)), make(new Float32Array(input.masks)), grid]);
          }
          encoder.copyBufferToBuffer(work, 0, output, byteSize, byteSize);
          device.queue.submit([encoder.finish()]);
          await output.mapAsync(globalThis.GPUMapMode.READ);
          const valuesOut = new Float32Array(output.getMappedRange());
          results.push({ global: Array.from(valuesOut.subarray(0, values.length)),
            local: Array.from(valuesOut.subarray(values.length)) });
          output.unmap();
          output.destroy();
          work.destroy();
        }
        return results;
      } finally {
        device.destroy();
      }
    };
    let timer;
    const deadline = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('WebGPU linear Layer 2 timed out')), input.timeout);
    });
    return Promise.race([run(), deadline]).finally(() => clearTimeout(timer));
  }, {
    cases,
    grade: readFileSync(join(shaders, 'spk_view_grade_linear.wgsl'), 'utf8'),
    local: readFileSync(join(shaders, 'spk_view_local_linear.wgsl'), 'utf8'),
    clarity: readFileSync(join(shaders, 'spk_clarity_grid.wgsl'), 'utf8'),
    pixels: Array.from(pixels),
    curves: Array.from(curves),
    masks: Array.from(masks),
    width,
    height,
    layerStride,
    timeout,
  });

  checkLooks(cases, web);
  checkPixels(web[0].local, pixels, 'neutral controls');
  checkPixels(web[1].global, pixels.map(value => 0.5 * value), 'linear one-stop recovery');
  const bottomRight = (pixelCount - 1) * 3;
  const centre = (Math.floor(height / 2) * width + Math.floor(width / 2)) * 3;
  for (const [name, fullWeightPixel, zeroWeightPixel] of [
    ['linear', bottomRight, 0],
    ['radial', centre, bottomRight],
    ['subject', bottomRight, 0],
    ['brush', bottomRight, 0],
  ]) {
    const index = cases.findIndex(fixture => fixture.name === name);
    const expected = (offset, gain) => pixels.subarray(offset, offset + 3).map(value => value * gain);
    checkPixels(web[index].local.slice(fullWeightPixel, fullWeightPixel + 3), expected(fullWeightPixel, 2),
      `${name} mask at full weight`);
    checkPixels(web[index].local.slice(zeroWeightPixel, zeroWeightPixel + 3), expected(zeroWeightPixel, 1),
      `${name} mask at zero weight`);
  }

  return {
    pixelCount,
    tolerance,
    balance: checkBalanceMoved(cases, web, 'WebGPU'),
    cases: cases.map(({ name }, i) => ({
      name,
      vulkan: vulkan.map(({ version, results }) => ({
        version,
        maxGlobalDelta: checkPixels(results[i].global, web[i].global, `Vulkan ${version}, ${name} global`),
        maxLocalDelta: checkPixels(results[i].local, web[i].local, `Vulkan ${version}, ${name} local`),
      })),
    })),
  };
}
