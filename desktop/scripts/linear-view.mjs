import { setTimeout as delay } from 'node:timers/promises';
import { execFileSync } from 'node:child_process';

function gpuMemory() {
  try {
    const [name, used] = execFileSync('nvidia-smi', ['--query-gpu=name,memory.used', '--format=csv,noheader,nounits'], {
      encoding: 'utf8', timeout: 2000, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'],
    }).trim().split('\n')[0].split(',');
    return { name: name.trim(), usedMiB: Number(used) };
  } catch {
    return null;
  }
}

async function verifyHdrSwitch(page, timeout, highlights) {
  const { peakLinear: peak, aboveWhite, pixels } = highlights;
  const snapshot = () => page.evaluate(() => JSON.stringify(globalThis.__CLEARROLL_TEST__.getFullSidecar()));
  const recipe = await snapshot();
  const button = page.getByTestId('preview-gamut');
  const waitForDisplay = async (active, requested) => {
    await page.waitForFunction(({ active, requested }) => {
      const state = globalThis.__CLEARROLL_TEST__.getState();
      return state.settings.hdrPreview === requested && state.hdrPreviewActive === active
        && globalThis.document.querySelector('[data-testid="preview-gamut"]')?.textContent.includes('HDR') === active;
    }, { active, requested }, { timeout });
  };
  const readStatus = async (pattern) => {
    const status = await page.locator('#preview-hdr-status').innerText({ timeout });
    if (!pattern.test(status)) throw new Error(`Unexpected HDR status: ${status}`);
    return status;
  };
  const toggle = async (checked) => {
    await button.click();
    const item = page.getByTestId('preview-hdr');
    if (await item.getAttribute('aria-checked') !== String(checked)) throw new Error('Wrong HDR preference');
    if (await reading.count() || (!checked && await page.getByTestId('hdr-measure').count())) {
      throw new Error('HDR reading survived closing the menu or was offered in SDR');
    }
    await readStatus(checked ? /HDR active|HDR 已生效/i : /HDR is off|HDR 已关闭/i);
    await item.click();
    await waitForDisplay(!checked, !checked);
  };
  await waitForDisplay(true, true);
  await button.click();
  const reading = page.getByTestId('hdr-reading');
  if (await reading.count()) throw new Error('HDR meter ran without a request');
  await page.getByTestId('hdr-measure').click();
  const meter = await reading.innerText({ timeout });
  const percent = 100 * aboveWhite / pixels;
  const share = percent < 0.01 ? '<0.01%' : percent > 99.99 && percent < 100 ? '>99.99%' : percent.toFixed(2) + '%';
  if (!meter.includes(peak.toFixed(2) + '×') || !meter.includes(share)) throw new Error(`Wrong HDR reading: ${meter}`);
  await page.keyboard.press('Escape');
  await toggle(true);
  await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__.linearViewportState().linearPreview?.extended === false,
    null, { timeout });
  if (await snapshot() !== recipe) throw new Error('Switching to SDR changed the recipe');
  await toggle(false);
  const restored = await page.evaluate(() => globalThis.__CLEARROLL_TEST__.measureLinearHighlights());
  if (Math.abs(restored.peakLinear - peak) > 0.001) throw new Error('HDR peak changed after toggling');
  const proof = page.getByTestId('soft-proof-toggle');
  await proof.click();
  await waitForDisplay(false, true);
  await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__.getState().softProof.stats !== null, null, { timeout });
  await button.click();
  if (await page.getByTestId('hdr-measure').count()) throw new Error('HDR meter available during proofing');
  const proofStatus = await readStatus(/soft proof|软打样/i);
  await page.keyboard.press('Escape');
  await proof.click();
  await waitForDisplay(true, true);
  await button.click();
  const restoredStatus = await readStatus(/HDR active|HDR 已生效/i);
  await page.keyboard.press('Escape');
  const zoom = page.getByTestId('zoom-pill');
  await zoom.click();
  await page.getByRole('menuitem', { name: '100 %', exact: true }).click();
  await waitForDisplay(false, true);
  await button.click();
  const zoomStatus = await readStatus(/choose fit|适合窗口/i);
  await page.keyboard.press('Escape');
  await zoom.click();
  await page.getByRole('menuitem', { name: /fit|适合窗口/i }).click();
  await waitForDisplay(true, true);
  if (await snapshot() !== recipe) throw new Error('Preview, proof or zoom switch changed the recipe');
  return { meter, restoredPeak: restored.peakLinear, proofReturned: true, proofStatus, restoredStatus, zoomStatus, recipeUnchanged: true };
}

async function confirmHdrView(page, timeout, before) {
  await page.mouse.up();
  const presented = await page.evaluate(async ({ version, timeout }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const rendered = await bridge.waitForRender(version, timeout);
    return rendered.imageVersion;
  }, { version: before.version, timeout });
  await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__.linearViewportState().linearPreview?.extended,
    null, { timeout });
  const result = await page.evaluate(async () => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    return { exposure: bridge.getFullSidecar().adjustments.exposure, ...await bridge.measureLinearHighlights() };
  });
  if (result.exposure === before.exposure || !(result.peakLinear > 1.01 && result.peakLinear < 4.001 && result.allAboveWhite > 0)) {
    throw new Error(`Missing or invalid HDR highlights: ${JSON.stringify(result)}`);
  }
  return { presented, ...result, toggle: await verifyHdrSwitch(page, timeout, result) };
}

async function confirmStandardView(page, timeout, before) {
  // Arm capture for pointer-up so the readback starts after the drag commits.
  await page.evaluate(() => globalThis.__CLEARROLL_TEST__.captureLinearViewport());
  await page.mouse.up();
  const confirmation = await page.evaluate(async ({ version, timeout }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const presented = await bridge.waitForRender(version, timeout);
    return { presented: presented.imageVersion, exposure: bridge.getFullSidecar().adjustments.exposure, diff: await bridge.compareLinearViewport() };
  }, { version: before.version, timeout });
  if (confirmation.exposure === before.exposure || confirmation.diff.maxByteDelta > 1 ||
      confirmation.diff.maxCodeDelta > 32 || confirmation.diff.meanCodeDelta > 0.25) {
    throw new Error(`Host confirmation failed: ${JSON.stringify(confirmation)}`);
  }
  return confirmation;
}

export async function runLinearView(page, photo, timeout, { masked = false, hdr = false } = {}) {
  await page.evaluate(async ({ photo, timeout }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    await bridge.waitForHostReady(timeout);
    bridge.setSettings({ parametersTab: 'postDev', previewLongEdge: 2560 });
    await bridge.openPaths([photo]);
    await bridge.waitForRender(0, timeout);
  }, { photo, timeout });
  await page.waitForFunction((hdr) => {
    const state = globalThis.__CLEARROLL_TEST__.getState();
    return state.frameKind === 'raw' && (hdr || state.nativeSize?.width * state.nativeSize?.height >= 44e6);
  }, hdr, { timeout });
  const input = await page.evaluate(async (timeout) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const opened = bridge.getState();
    bridge.setProcessVersion(2);
    bridge.showModule('develop');
    await bridge.waitForRender(opened.imageVersion, timeout);
    return opened.nativeSize;
  }, timeout);
  if (masked) {
    await page.evaluate(async (timeout) => {
      const bridge = globalThis.__CLEARROLL_TEST__;
      const prototype = globalThis.GPUCanvasContext.prototype;
      const configure = prototype.configure;
      let p3 = false;
      prototype.configure = function (options) {
        const result = configure.call(this, options);
        if (options.colorSpace === 'display-p3') p3 = true;
        return result;
      };
      let version = bridge.getState().imageVersion;
      try {
        bridge.setSettings({ previewGamut: 'display-p3' });
        bridge.setGeometry({ crop: { x: 0.06, y: 0.1, width: 0.85, height: 0.78 }, quarterTurns: 1, angle: 2, flipV: true });
        bridge.applyCrop();
        await bridge.waitForRender(version, timeout);
      } finally {
        prototype.configure = configure;
      }
      if (!p3) throw new Error('The masked viewport did not configure a Display P3 swapchain');
      version = bridge.getState().imageVersion;
      bridge.addLocalMask('linear', { exposure: -0.55, x0: 0.3, y0: 0.5, x1: 0.7, y1: 0.5 });
      await bridge.waitForRender(version, timeout);
    }, timeout);
  }

  const slider = page.getByTestId('adj-exposure').getByRole('slider');
  await slider.scrollIntoViewIfNeeded({ timeout });
  // The initial half-size RAW can already have a draft while the full
  // decode is pending. Do not start dragging a superseded preview.
  await page.waitForFunction((hdr) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const state = bridge.getState();
    return (!hdr || (state.hdrPreviewActive && !state.redecoding && !state.developing && state.print?.tier === 'full'))
      && bridge.linearViewportState().linearPreview !== null;
  }, hdr, { timeout }).catch(async (error) => {
    if (!hdr) throw error;
    const detail = await page.evaluate(async () => {
      const api = globalThis.__CLEARROLL_TEST__;
      const state = api.getState();
      const { telemetry } = await api.getTelemetry();
      return {
        high: globalThis.matchMedia('(dynamic-range: high)').matches,
        requested: state.settings.hdrPreview,
        active: state.hdrPreviewActive,
        tier: state.print?.tier,
        renderer: telemetry.renderer,
        extended: api.linearViewportState().linearPreview?.extended,
      };
    });
    await page.getByTestId('preview-gamut').click({ timeout: 5000 });
    const status = await page.locator('#preview-hdr-status').textContent({ timeout: 2500 }).catch(() => null);
    throw new Error('HDR not ready: ' + JSON.stringify({ ...detail, status }), { cause: error });
  });
  const box = await slider.boundingBox();
  if (!box) throw new Error('Exposure slider is not visible');
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  const before = await page.evaluate(() => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const gpuBuffer = globalThis.GPUBuffer.prototype;
    const queue = globalThis.GPUQueue.prototype;
    const originalMap = gpuBuffer.mapAsync;
    const originalSubmit = queue.submit;
    const probe = { maps: 0, completed: 0, stop: false };
    gpuBuffer.mapAsync = function (...args) {
      if (!probe.stop) probe.maps++;
      return originalMap.apply(this, args);
    };
    queue.submit = function (...args) {
      originalSubmit.apply(this, args);
      if (!probe.stop) void this.onSubmittedWorkDone().then(() => {
        if (!probe.stop) probe.completed++;
      });
    };
    globalThis.__linearViewProbe = probe;
    return { ...bridge.linearViewportState(), version: bridge.getState().imageVersion, exposure: bridge.getFullSidecar().adjustments.exposure };
  });
  if (before.linearPreview?.extended !== hdr) throw new Error('Linear preview mode does not match the requested suite');
  const vramBefore = gpuMemory();
  const started = performance.now();
  await page.mouse.down();
  let step = 0;
  while (performance.now() - started < 3000) {
    const x = box.x + box.width * (0.55 + 0.18 * Math.sin(step++ * 0.2));
    await page.mouse.move(x, box.y + box.height / 2);
    await delay(12);
  }
  await page.mouse.move(box.x + box.width * (hdr ? 5 / 6 : 0.625), box.y + box.height / 2);
  await delay(40);
  const elapsed = performance.now() - started;
  const dragged = await page.evaluate(() => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const { maps, completed } = globalThis.__linearViewProbe;
    globalThis.__linearViewProbe.stop = true;
    return { ...bridge.linearViewportState(), maps, completed, exposure: bridge.getFullSidecar().adjustments.exposure };
  });
  const hostRequests = dragged.renderRequests - before.renderRequests;
  const submitted = dragged.linearDrawCount - before.linearDrawCount;
  const vramAfter = gpuMemory();
  if (hostRequests || dragged.maps || dragged.exposure !== before.exposure || submitted < 10) {
    await page.mouse.up();
    throw new Error(`Drag gate failed: ${JSON.stringify({ hostRequests, maps: dragged.maps, submitted, completed: dragged.completed, beforeExposure: before.exposure, exposure: dragged.exposure })}`);
  }

  const confirmation = hdr ? await confirmHdrView(page, timeout, before) : await confirmStandardView(page, timeout, before);
  const latencies = dragged.recentLinearDraws.slice(-submitted).map((draw) => draw.inputMs).sort((a, b) => a - b);
  return {
    source: hdr ? await page.evaluate(() => globalThis.__CLEARROLL_TEST__.getState().nativeSize) : input,
    elapsedMs: elapsed, renderRequestsDuringDrag: hostRequests, pixelMapsDuringDrag: dragged.maps,
    submitted, completed: dragged.completed, completedFps: dragged.completed * 1000 / elapsed,
    inputToSubmitP95Ms: latencies[Math.ceil(latencies.length * 0.95) - 1],
    viewport: before.linearPreview, vramBefore, vramAfter, ...confirmation,
  };
}

// Run after the active HDR path was positively verified. Never change system HDR.
export async function verifyHdrRestart(page, photo, timeout, restart) {
  const read = (target) => target.evaluate(() => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const state = bridge.getState();
    const doc = bridge.getFullSidecar();
    return {
      exposure: doc.adjustments.exposure,
      processVersion: state.sidecarVersion.processVersion,
      output: state.print?.colorSpace,
      active: state.hdrPreviewActive,
      requested: state.settings.hdrPreview,
    };
  });
  const before = await read(page);
  if (!before.active || !before.requested || before.processVersion !== 2) {
    throw new Error('An active PV2 HDR preview is required before restart');
  }
  const selectedGamut = (target) => target.getByRole('menuitem')
    .filter({ has: target.locator('.check', { hasText: '✓' }) }).innerText({ timeout });
  const menu = page.getByTestId('preview-gamut');
  await menu.click();
  before.gamut = await selectedGamut(page);
  await page.getByTestId('preview-hdr').click();
  await page.waitForFunction(() => {
    const api = globalThis.__CLEARROLL_TEST__;
    const state = api.getState();
    return !state.hdrPreviewActive && !state.settings.hdrPreview && !state.savingEdits
      && api.linearViewportState().linearPreview?.extended === false;
  }, null, { timeout });

  const reopened = await restart();
  await reopened.evaluate(async ({ photo, timeout }) => {
    const api = globalThis.__CLEARROLL_TEST__;
    await api.waitForHostReady(timeout);
    await api.openPaths([photo]);
    api.showModule('develop');
    await api.waitForRender(0, timeout);
  }, { photo, timeout });
  await reopened.waitForFunction(() => {
    const api = globalThis.__CLEARROLL_TEST__;
    const state = api.getState();
    return !state.redecoding && !state.developing && api.linearViewportState().linearPreview?.extended === false;
  }, null, { timeout });
  const after = await read(reopened);
  const button = reopened.getByTestId('preview-gamut');
  const label = await button.innerText({ timeout });
  await button.click();
  after.gamut = await selectedGamut(reopened);
  const checked = await reopened.getByTestId('preview-hdr').getAttribute('aria-checked');
  const status = await reopened.locator('#preview-hdr-status').innerText({ timeout });
  if (await reopened.getByTestId('hdr-measure').count()) throw new Error('HDR meter available after SDR restart');
  if (!before.output || after.output !== before.output || !before.gamut || after.active || after.requested
      || checked !== 'false' || label.includes('HDR')
      || !/HDR is off|HDR 已关闭/i.test(status) || after.exposure !== before.exposure
      || after.processVersion !== before.processVersion || after.gamut !== before.gamut) {
    throw new Error('Unexpected restored preview: ' + JSON.stringify({ before, after, checked, label, status }));
  }
  return { before, after, checked, label, status };
}

export async function runLinearViewFallback(page, photo, timeout) {
  await page.addInitScript(() => {
    Object.defineProperty(globalThis.Navigator.prototype, 'gpu', { configurable: true, get: () => undefined });
  });
  await page.reload();
  await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__ !== undefined, null, { timeout });
  const before = await page.evaluate(async ({ photo, timeout }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    await bridge.waitForHostReady(timeout);
    await bridge.openPaths([photo]);
    await bridge.waitForRender(0, timeout);
    bridge.setSettings({ parametersTab: 'postDev' });
    bridge.showModule('develop');
    bridge.setProcessVersion(2);
    return bridge.getFullSidecar().adjustments.exposure;
  }, { photo, timeout });
  await page.waitForFunction(async () => (await globalThis.__CLEARROLL_TEST__.getTelemetry()).telemetry.renderer?.backend === 'webgl2', null, { timeout });
  const slider = page.getByTestId('adj-exposure').getByRole('slider');
  await slider.scrollIntoViewIfNeeded({ timeout });
  const box = await slider.boundingBox();
  if (!box) throw new Error('Exposure slider is not visible in WebGL2');
  const beforeRender = await page.evaluate(() => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    return { version: bridge.getState().imageVersion, requests: bridge.linearViewportState().renderRequests };
  });
  await page.mouse.move(box.x + box.width * (before > 0 ? 0.375 : 0.625), box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.up();
  const result = await page.evaluate(async ({ version, timeout, requests }) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    await bridge.waitForRender(version, timeout);
    return { exposure: bridge.getFullSidecar().adjustments.exposure, processVersion: bridge.getState().sidecarVersion.processVersion,
      requests: bridge.linearViewportState().renderRequests - requests,
      linearDraws: bridge.linearViewportState().linearDrawCount };
  }, { ...beforeRender, timeout });
  if (result.processVersion !== 2 || !result.requests || result.exposure === before || result.linearDraws) {
    throw new Error(`Native fallback failed: ${JSON.stringify(result)}`);
  }
  return result;
}

export async function verifyStaleLinearFrame(page, timeout) {
  await page.waitForFunction(() => globalThis.__CLEARROLL_TEST__.linearViewportState().linearPreview !== null, null, { timeout });
  return page.evaluate(async (timeout) => {
    const bridge = globalThis.__CLEARROLL_TEST__;
    const original = globalThis.fetch;
    const before = bridge.linearViewportState().staleDrops;
    const version = bridge.getState().imageVersion;
    let release;
    let ready;
    const captured = new Promise((resolve) => { ready = resolve; });
    const blocked = new Promise((resolve) => { release = resolve; });
    globalThis.fetch = async (url, ...args) => {
      const response = await original(url, ...args);
      if (String(url).includes('spkframe')) {
        globalThis.fetch = original;
        ready();
        await blocked;
      }
      return response;
    };
    let timer;
    try {
      bridge.setExposure(-0.625);
      await Promise.race([captured, new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('No obsolete host frame to delay')), timeout);
      })]);
      bridge.setExposure(1.125);
      release();
      await bridge.waitForRender(version, timeout);
      const staleDrops = bridge.linearViewportState().staleDrops - before;
      const exposure = bridge.getFullSidecar().adjustments.exposure;
      if (!staleDrops || exposure !== 1.125) throw new Error('The delayed frame was not rejected');
      return { staleDrops, exposure };
    } finally {
      clearTimeout(timer);
      globalThis.fetch = original;
      release();
    }
  }, timeout);
}
