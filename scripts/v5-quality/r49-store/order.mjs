import assert from 'node:assert/strict';
import { newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import { exportFrame, ExportTargets } from '../../../desktop/src/export/exporter';
import { runPooled } from '../../../desktop/src/export/poolBatch';
import { DEFAULT_RECIPES } from '../../../desktop/src/export/recipes';
import { capture } from './export.mjs';

// Exact-path overwrite only. Distinguish submission order from arrival at the writer map.
export async function orderCases() {
  const jobs = [];
  for (const policy of ['pair-v1', 'legacy']) {
    const s = structuredClone(newSidecar());
    s.params.cameraSsfProfile = 'auto';
    s.raw.cameraPolicy = policy;
    jobs.push(await capture(s));
  }
  const rows = [];
  const recipe = { ...DEFAULT_RECIPES[0], existing: 'overwrite' };
  for (const [scenario, sent, completed] of [
    ['lateReply','AB','AB'], ['cancelWaiting','A','A'],
    ['latePreparation','BA','BA'], ['separateMaps','AB','BA'],
  ]) {
    const release = Promise.withResolvers();
    const trace = { scenario, start: '', requests: '', returns: '' };
    const seen = [];
    let directory = 0, writers = 0, cancel = false;
    class Observed extends ExportTargets {
      writeInOrder(path, write) {
        const result = super.writeInOrder(path, write);
        if (++writers === 2 && ['lateReply','cancelWaiting'].includes(scenario)) {
          cancel = scenario === 'cancelWaiting';
          release.resolve();
        }
        return result;
      }
    }
    const shared = new Observed();
    globalThis.ports = {
      pathExists: () => true, log() {},
      ensureDir() { if (++directory === 1 && scenario === 'latePreparation') return release.promise; },
    };
    const outcomes = await runPooled(jobs, 2, async ({ policy, frame }, i) => {
      const name = policy === 'pair-v1' ? 'A' : 'B';
      trace.start += name;
      const outcome = await exportFrame(recipe, frame, new StockCatalog([]), ['export_frame'], {
        targets: scenario === 'separateMaps' ? new Observed() : shared,
        cancelled: () => i === 1 && cancel,
        transport: { async request(method, request) {
          assert.equal(method, 'export_frame');
          assert.equal(request.overwrite, true);
          seen.push([request.path, request.params]);
          trace.requests += name;
          if (!i && scenario !== 'latePreparation') await release.promise;
          trace.returns += name;
          return { payload: new Uint8Array(), result: { path: request.path, width: 32, height: 24 } };
        } },
      });
      if (i === 1) release.resolve();
      return outcome.kind;
    });
    assert.deepEqual(outcomes, ['written', cancel ? 'cancelled' : 'written']);
    assert.equal(directory, 2);
    assert.equal(writers, 2);
    assert.deepEqual([trace.start, trace.requests, trace.returns], ['AB', sent, completed]);
    if (!cancel) assert.deepEqual(seen[0], seen[1]);
    rows.push({ ...trace, outcomes });
  }
  return rows;
}
