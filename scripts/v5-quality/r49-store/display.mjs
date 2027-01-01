import assert from 'node:assert/strict';
import { createSessionRuntime } from '../../../desktop/src/state/sessionRuntime';
import { renderScheduler } from '../../../desktop/src/state/renderScheduler';
import { frameImages } from '../../../desktop/src/state/frames';
import { ALL_FEATURES } from '@shared/params';
import { newSidecar } from '@shared/sidecar';

// Real full-frame commit. The host asynchronously returns a marker even after cancel.
// Suppress automatic follow-up work, so a second render cannot hide an incorrect commit.
export async function displayCases() {
  const results = [];
  for (const [action, expected] of Object.entries({
    current: true, edit: false, cancelOnly: true, invalidateAndCancel: false,
    differentSession: false, recycled: true, recycledInvalidated: false,
  })) {
    const before = frameImages.print = { tag: 'before' };
    const state = {
      engineSession: 's1', selection: 'A.NEF', sidecar: structuredClone(newSidecar()),
      stalePacks: [], imageVersion: 0, softProof: { enabled: false }, softProofStats: null,
      gate: ALL_FEATURES, batchExporting: true,
    };
    const gen = renderScheduler.invalidate();
    const start = Promise.withResolvers(), late = Promise.withResolvers();
    const cancels = [], cache = [];
    const noop = () => {};
    globalThis.ports = {
      log: noop, cancel: (sid, id) => cancels.push([sid, id]),
      renderView(sid, tier, request) {
        start.resolve({ sid, tier, request });
        return late.promise;
      },
    };
    const runtime = createSessionRuntime({
      get: () => state, set: v => Object.assign(state, v), sync: {}, hostViews: () => true,
      hostProcessVersions: () => [1, 2], viewLongEdge: () => 32, viewFormatFor: () => 'rgba8',
      cachedDisplayDescriptor: () => null, cameraDescriptor: () => null,
      cacheDisplay: (_, image) => cache.push(image.tag),
      foregroundWork: noop, resumePreviewsWhenIdle: noop, refreshThumb: noop,
      scheduleLatitudeRefresh: noop, noteError: (_, e) => { throw e; },
    });
    const task = runtime.renderFull(gen);
    const { sid, tier, request } = await Promise.race([start.promise, task.then(() => assert.fail('no dispatch'))]);
    assert.deepEqual([sid, tier, request.generation], ['s1', 'full', gen]);
    if (action === 'edit') await runtime.requestPrint({ full: false });
    if (action === 'cancelOnly' || action === 'invalidateAndCancel') {
      if (action === 'invalidateAndCancel') renderScheduler.cancelQueued();
      runtime.discardPendingPreview();
    }
    if (action === 'differentSession') state.engineSession = 's2';
    if (action.startsWith('recycled')) {
      state.engineSession = null;
      runtime.discardPendingPreview();
      if (action === 'recycledInvalidated') renderScheduler.cancelQueued();
      state.sidecar = structuredClone(state.sidecar);
      state.engineSession = 's1';
    }
    if (cancels.length) assert.deepEqual(cancels, [['s1', request.progress_id]]);
    const marker = { tag: 'old', width: 2, height: 2, format: 'rgba8', ms: 1 };
    late.resolve(marker);
    await task;
    const landed = frameImages.print === marker;
    assert.equal(frameImages.print, expected ? marker : before);
    assert.equal(state.imageVersion, Number(expected));
    assert.deepEqual(cache, expected ? ['old'] : []);
    assert.equal(cancels.length, ['current', 'differentSession'].includes(action) ? 0 : 1);
    results.push({ action, changed: renderScheduler.current !== gen, cancel: !!cancels.length,
      landed, imageVersion: state.imageVersion, cacheCallback: cache.length });
  }
  return results;
}
