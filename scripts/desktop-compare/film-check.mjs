// Standalone fragment inserted in a private copy of the installed verification driver.
await record('Synthetic film and paper exposure response', 'perf', async () => {
  const cases = [];
  for (const [filmStock, printStock] of [
    ['kodak_vision3_50d','kodak_2383'], ['kodak_vision3_50d','kodak_2393'],
    ['kodak_portra_400','kodak_portra_endura'], ['kodak_ektar_100','kodak_portra_endura'],
  ]) {
    for (const exposureCompensationEV of [-1, 0, 1, 0]) {
      await waitForIdleRender(page, opts.timeoutMs);
      const recipe = {filmStock, printStock, exposureCompensationEV, autoExposure:false,
        exposureBaselineEV:0, grainActive:false, halationActive:false, glareActive:false,
        digitalIntermediate:false, scanFilm:false, printBrightnessStops:0};
      const initial = await page.evaluate(p => {
        const bridge = globalThis.__CLEARROLL_TEST__;
        const version = bridge.getState().imageVersion;
        bridge.setParams(p);
        return version;
      }, recipe);
      await page.evaluate(([v, t]) => globalThis.__CLEARROLL_TEST__.waitForRender(v,t),
                          [initial, opts.timeoutMs]);
      await waitForIdleRender(page, opts.timeoutMs);
      const result = await page.evaluate(p => {
        const bridge = globalThis.__CLEARROLL_TEST__, state = bridge.getState();
        const actual = bridge.getFullSidecar().params;
        for (const [k,v] of Object.entries(p)) {
          if (actual[k] !== v) throw Error(k+' did not commit: '+actual[k]);
        }
        const s = bridge.sampleFrameStats();
        return {version:state.imageVersion, samples:s.sampleCount, tier:s.tier, width:s.width,
                mean:s.meanLuma, checksum:s.checksum};
      }, recipe);
      if (result.version<=initial || result.samples!==4096 || !Number.isFinite(result.mean)) {
        throw Error('invalid render evidence');
      }
      cases.push({filmStock, printStock, exposureCompensationEV, ...result});
    }
  }
  return { cases };
});
