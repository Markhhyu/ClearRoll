import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

function tiffPixelsAndProfile(path) {
  const file = readFileSync(path);
  if (file.toString('hex', 0, 4) !== '49492a00') throw new Error('Expected a little-endian TIFF');
  const ifd = file.readUInt32LE(4);
  const count = file.readUInt16LE(ifd);
  const tags = new Map();
  for (let i = 0; i < count; i++) {
    const at = ifd + 2 + i * 12;
    tags.set(file.readUInt16LE(at), {
      count: file.readUInt32LE(at + 4), value: file.readUInt32LE(at + 8),
    });
  }
  const start = tags.get(273), size = tags.get(279), icc = tags.get(34675);
  if (tags.get(259)?.value !== 1 || start?.count !== 1 || size?.count !== 1 || !icc?.count) {
    throw new Error('Expected an uncompressed single-strip TIFF with an ICC profile');
  }
  const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
  const profile = Buffer.from(file.subarray(icc.value, icc.value + icc.count));
  // Little CMS timestamps each generated ICC when writing the export.
  profile.fill(0, 24, 36);
  return {
    pixels: sha(file.subarray(start.value, start.value + size.value)),
    icc: sha(profile),
  };
}

const take = (page, dir) => page.evaluate(async (dir) => {
  const bridge = globalThis.__CLEARROLL_TEST__;
  const invoke = globalThis.__TAURI_INTERNALS__.invoke;
  const session = bridge.getState().engineSession;
  const args = { session, tier: 'full', process_version: 2, generation: 1, long_edge: 240,
    proof_long_edge: 240, format: 'tiff16', color_space: 'display-p3', display: 'srgb' };
  const packet = await invoke('host_request', { method: 'render_proof', params: args, timeoutMs: 60_000 });
  const metadata = new DataView(packet);
  const headerLength = metadata.getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(packet, 8, headerLength)));
  const data = packet.slice(8 + headerLength);
  if (!header.ok || data.byteLength !== header.result.image.width * header.result.image.height * 4) {
    throw new Error(`No fixed-target proof payload: ${JSON.stringify(header)}`);
  }
  const hash = await globalThis.crypto.subtle.digest('SHA-256', data);
  const proof = [...new Uint8Array(hash)].map((byte) => byte.toString(16).padStart(2, '0')).join('');
  const tiff = await bridge.exportCurrent({ dir, format: 'tiff', bitDepth: 16, longEdge: 240, colorSpace: 'Display P3' });
  if (tiff.kind !== 'written') throw new Error(`Export failed: ${JSON.stringify(tiff)}`);
  return { proof, path: tiff.path, width: tiff.width, height: tiff.height, display: bridge.getState().print?.colorSpace };
}, dir);

// Read the active drawing surface independently of the host's preview tag.
export async function readCanvasConfiguration() {
  const { renderer } = (await globalThis.__CLEARROLL_TEST__.getTelemetry()).telemetry;
  const canvas = globalThis.document.querySelector('[data-testid="canvas"] canvas.canvas-gl');
  if (!canvas || !renderer) throw new Error('Develop canvas unavailable');
  const { backend, displayPrecision, hdrMode } = renderer;
  const context = canvas.getContext(backend);
  if (!context || context.isContextLost?.()) throw new Error(`Missing active ${backend} context`);
  if (backend === 'webgl2' && !('drawingBufferColorSpace' in context)) {
    return { backend, displayPrecision, colorSpace: 'srgb', legacy: true };
  }
  const config = backend === 'webgpu' ? context.getConfiguration?.() : null;
  const colorSpace = backend === 'webgpu' ? config?.colorSpace : context.drawingBufferColorSpace;
  if (colorSpace !== 'srgb' && colorSpace !== 'display-p3') {
    throw new Error(`Unreadable ${backend} canvas colour space`);
  }
  if (config) {
    const { format } = config;
    const toneMapping = config.toneMapping?.mode ?? 'standard';
    const precision = format === 'rgba16float' ? 'float16' : 'unorm8';
    if (precision !== displayPrecision || hdrMode !== toneMapping ||
        (hdrMode === 'extended' && precision !== 'float16')) {
      throw new Error(`WebGPU canvas ${format}/${toneMapping} disagrees with renderer ${displayPrecision}/${hdrMode}`);
    }
    return { backend, displayPrecision, colorSpace, format, toneMapping };
  }
  return { backend, displayPrecision, colorSpace };
}

// Only classify an unchanged sRGB canvas as a fallback after an independent
// probe. Never reconfigure the photo's own drawing buffer to run this check.
export function supportsP3OnScratchCanvas(backend) {
  const canvas = globalThis.document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const context = canvas.getContext(backend);
  if (!context) throw new Error(`Cannot probe ${backend} display support`);
  if (backend === 'webgl2') {
    try {
      if (!('drawingBufferColorSpace' in context)) return false;
      try { context.drawingBufferColorSpace = 'display-p3'; } catch { /* Read back below. */ }
      if (context.isContextLost() || !['srgb', 'display-p3'].includes(context.drawingBufferColorSpace)) {
        throw new Error('Unreadable WebGL2 probe configuration');
      }
      return context.drawingBufferColorSpace === 'display-p3';
    } finally {
      context.getExtension('WEBGL_lose_context')?.loseContext();
    }
  }

  const active = globalThis.document.querySelector('[data-testid="canvas"] canvas.canvas-gl');
  const { device } = active.getContext('webgpu').getConfiguration();
  try {
    for (const format of ['rgba16float', globalThis.navigator.gpu.getPreferredCanvasFormat()]) {
      try {
        context.configure({ device, format, colorSpace: 'display-p3', alphaMode: 'opaque' });
      } catch (error) {
        if (error instanceof TypeError) continue;
        throw error;
      }
      const actual = context.getConfiguration()?.colorSpace;
      if (actual === 'display-p3') return true;
      if (actual !== 'srgb') throw new Error('Unreadable WebGPU probe configuration');
    }
    return false;
  } finally {
    context.unconfigure();
  }
}

// A change to the Develop buffer must also reach the open export page.
// Only read the 2D context after the proof is painted: getting it sooner
// would allocate a default sRGB buffer in the verifier itself.
async function verifyProofCanvas(page, timeout) {
  const supported = await page.evaluate(() => {
    try {
      const ctx = globalThis.document.createElement('canvas').getContext('2d', { colorSpace: 'display-p3' });
      return ctx?.getContextAttributes?.().colorSpace === 'display-p3'
        && new globalThis.ImageData(1, 1, { colorSpace: 'display-p3' }).colorSpace === 'display-p3';
    } catch { return false; }
  });
  if (!supported) return { skipReason: '2D Display P3 unavailable' };
  const spaces = [];
  try {
    await page.evaluate(() => globalThis.__CLEARROLL_TEST__.setPages({ exportOpen: true }));
    for (const expected of ['display-p3', 'srgb', 'display-p3']) {
      if (spaces.length) {
        await page.evaluate((previewGamut) => globalThis.__CLEARROLL_TEST__.setSettings({ previewGamut }), expected);
      }
      const buffer = await page.waitForFunction((space) => {
        const canvas = globalThis.document.querySelector('[data-testid="export-proof"]');
        if (!canvas || !globalThis.document.querySelector('[data-testid="proof-stats"]')) return false;
        const actual = canvas.getContext('2d')?.getContextAttributes()?.colorSpace;
        return actual === space && actual;
      }, expected, { timeout, polling: 100 });
      spaces.push(await buffer.jsonValue());
      await buffer.dispose();
    }
    return { spaces };
  } finally {
    await page.evaluate(() => globalThis.__CLEARROLL_TEST__.setPages({ exportOpen: false }));
  }
}

/** Observe the native WCS result and check that a viewport gamut change
 * stays separate from the explicitly requested proof/export transform. */
export async function verifyDisplayProfile(page, photo, folders, timeout) {
  const before = await page.evaluate(async ({ photo, timeout }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const profile = await globalThis.__TAURI_INTERNALS__.invoke('display_profile');
    if (!profile.monitor || !['icc', 'missing', 'invalid'].includes(profile.profile?.status)) {
      throw new Error(`Could not read the current Windows display: ${JSON.stringify(profile)}`);
    }
    if (profile.profile.status === 'icc' && !/^[a-f0-9]{64}$/.test(profile.profile.sha256)) throw new Error('Invalid ICC fingerprint');
    await bridge.waitForHostReady(timeout);
    bridge.setSettings({ previewGamut: 'srgb' });
    await bridge.openPaths([photo]);
    await bridge.waitForRender(0, timeout);
    const version = bridge.getState().imageVersion;
    if (bridge.getState().sidecarVersion.processVersion !== 2) {
      bridge.setProcessVersion(2);
      await bridge.waitForRender(version, timeout);
    }
    return profile;
  }, { photo, timeout });

  await page.waitForFunction(() =>
    globalThis.__CLEARROLL_TEST__.getState().print?.colorSpace?.toLowerCase() === 'srgb', null, { timeout });
  const srgbCanvas = await page.evaluate(readCanvasConfiguration);
  if (srgbCanvas.colorSpace !== 'srgb') throw new Error('Expected an sRGB canvas before the P3 request');
  const srgb = await take(page, folders[0]);
  const previous = await page.evaluate(async () => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const { renderer } = (await bridge.getTelemetry()).telemetry;
    bridge.setSettings({ previewGamut: 'display-p3' });
    return renderer.updatedAt;
  });
  // The renderer refreshes even on an sRGB-only device, but in that case
  // the host does not need another frame and its tag never changes to P3.
  await page.waitForFunction(async (previous) => {
    const { renderer } = (await globalThis.__CLEARROLL_TEST__.getTelemetry()).telemetry;
    return renderer?.updatedAt > previous;
  }, previous, { timeout, polling: 100 });
  const p3Canvas = await page.evaluate(readCanvasConfiguration);
  const fallback = p3Canvas.colorSpace === 'srgb';
  if (fallback && await page.evaluate(supportsP3OnScratchCanvas, p3Canvas.backend)) {
    throw new Error(`${p3Canvas.backend} supports Display P3 but the Develop canvas stayed in sRGB`);
  }
  await page.waitForFunction((expected) => {
    const display = globalThis.__CLEARROLL_TEST__.getState().print?.colorSpace;
    return display?.toLowerCase().replace(' ', '-') === expected;
  }, p3Canvas.colorSpace, { timeout });
  const p3 = await take(page, folders[1]);
  const a = tiffPixelsAndProfile(srgb.path), b = tiffPixelsAndProfile(p3.path);
  if (p3.width !== srgb.width || p3.height !== srgb.height ||
      p3.proof !== srgb.proof || a.pixels !== b.pixels || a.icc !== b.icc) {
    throw new Error(`Viewport gamut changed the fixed target: ${JSON.stringify({
      size: [srgb.width, srgb.height, p3.width, p3.height], proof: p3.proof === srgb.proof, pixels: a.pixels === b.pixels, icc: a.icc === b.icc,
    })}`);
  }
  const skipReason = fallback ? `${p3Canvas.backend} only supports sRGB here. Fixed outputs match, P3 untested` : undefined;
  const proofCanvas = fallback ? { skipReason } : await verifyProofCanvas(page, timeout);
  return { ...before, skipReason: proofCanvas.skipReason, proofCanvas, canvases: [srgbCanvas, p3Canvas], sizes: [p3.width, p3.height], display: [srgb.display, p3.display],
    proofSha256: p3.proof, tiffPixelsSha256: a.pixels, tiffIccSha256: a.icc };
}

// A redraw must follow the actual window move. No synthetic focus/resize
// events here. The native WCS reading is independent of the canvas observer.
async function waitForDraw(page, monitor, after, timeout) {
  await page.waitForFunction(({ monitor, after }) => {
    const draw = globalThis.__CLEARROLL_TEST__.displayDraw();
    return draw.sequence > after && draw.display?.monitor === monitor;
  }, { monitor, after }, { timeout });
  return page.evaluate(async () => {
    const native = await globalThis.__TAURI_INTERNALS__.invoke('display_profile');
    const { display, sequence } = globalThis.__CLEARROLL_TEST__.displayDraw();
    const { status, sha256 } = native.profile;
    if (native.monitor !== display?.monitor || status !== display.profile.status ||
        sha256 !== display.profile.sha256 || !['icc', 'missing', 'invalid'].includes(status) ||
        (status === 'icc' && !/^[a-f0-9]{64}$/.test(sha256))) {
      throw new Error('Canvas identity disagrees with the current WCS profile');
    }
    return { monitor: native.monitor, sequence, status, sha256 };
  });
}

export async function checkDisplayRoute({ monitors, start, move, capture }) {
  if (!monitors.includes(start.monitor)) throw new Error('Starting monitor disconnected');
  const route = [start];
  const destinations = [...new Set(monitors)].filter(key => key !== start.monitor);
  if (!destinations.length) return { route, skipReason: 'Only one display detected' };
  const baseline = await capture(0);
  const visit = async (target) => {
    const previous = route.at(-1);
    const draw = await move(target, previous.sequence);
    if (draw.monitor !== target || !(draw.sequence > previous.sequence)) {
      throw new Error('Expected a fresh canvas draw on the target monitor');
    }
    const prior = route.find(entry => entry.monitor === target);
    if (prior && (draw.status !== prior.status || draw.sha256 !== prior.sha256)) {
      throw new Error('The original display profile changed during verification');
    }
    const current = await capture(route.length);
    for (const key of ['proof', 'pixels', 'icc', 'width', 'height']) {
      if (current[key] !== baseline[key]) throw new Error(`Monitor move changed fixed output: ${key}`);
    }
    route.push(draw);
    return draw;
  };
  // The launch display may have no usable ICC. In that case keep the
  // first valid display as the starting point for subsequent round trips.
  let anchor = start.status === 'icc' ? start : null;
  let distinct = false;
  for (const target of destinations) {
    try {
      const other = await visit(target);
      if (!anchor) {
        if (other.status === 'icc') anchor = other;
        continue;
      }
      distinct = other.status === 'icc' && other.sha256 !== anchor.sha256;
      if (anchor !== start) await visit(anchor.monitor);
    } catch (error) {
      // Preserve the first failure even if the original display was unplugged.
      try { await move(start.monitor, 0); } catch (restore) {
        throw new AggregateError([error, restore], `${error.message}. Restore failed: ${restore.message}`, { cause: restore });
      }
      throw error;
    }
    if (anchor === start) await visit(start.monitor);
    if (distinct) break;
  }
  if (anchor !== start) await visit(start.monitor);
  if (distinct) return { route, baseline };
  return { route, baseline, skipReason: 'No pair with distinct valid ICC profiles' };
}

export async function verifyDisplayRoundTrip(page, exportDir, timeout) {
  const position = (target) => page.evaluate(target =>
    globalThis.__TAURI_INTERNALS__.invoke('test_display_monitor', { target }), target);
  const monitors = await position(null);
  const { monitor } = await page.evaluate(() => globalThis.__TAURI_INTERNALS__.invoke('display_profile'));
  const start = await waitForDraw(page, monitor, 0, timeout);
  return checkDisplayRoute({
    monitors, start,
    async move(target, after) {
      await position(target);
      return waitForDraw(page, target, after, timeout);
    },
    async capture(index) {
      const dir = join(exportDir, `monitor-${index}`);
      mkdirSync(dir, { recursive: true });
      const { proof, path, width, height } = await take(page, dir);
      return { proof, width, height, ...tiffPixelsAndProfile(path) };
    },
  });
}
