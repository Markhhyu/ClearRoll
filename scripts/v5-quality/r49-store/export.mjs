import assert from 'node:assert/strict';
import { ALL_FEATURES } from '@shared/params';
import { StockCatalog } from '@shared/stocks';
import { captureExportFrames, exportFrame } from '../../../desktop/src/export/exporter';
import { DEFAULT_RECIPES } from '../../../desktop/src/export/recipes';
import { known, path } from './workspace.mjs';

const catalog = new StockCatalog([]);
const methods = ['export_frame'];
const recipe = DEFAULT_RECIPES[0];

// Bind the policy to the exact input used by capture. Do not look it up again at dispatch.
export async function capture(selected) {
  const sidecar = selected && structuredClone(selected);
  let policy = sidecar?.raw.cameraPolicy;
  const ports = globalThis.ports;
  let sourceReads = 0;
  globalThis.ports = { ...ports, async sidecarLoad(p) {
    sourceReads++;
    const raw = await ports.sidecarLoad(p);
    policy = raw.cameraPolicy;
    return raw;
  } };
  try {
    const active = sidecar && { path, sidecar, session: 's1', native: { width: 32, height: 24 }, metadata: {} };
    const [item] = await captureExportFrames([path], active, catalog, ALL_FEATURES, false);
    assert(item.frame, item.error);
    assert.equal(sourceReads, active ? 0 : 1);
    assert(!Object.hasOwn(item.frame, 'cameraPolicy'));
    if (!known(policy)) return null;
    return structuredClone({ frame: item.frame, policy });
  } finally {
    globalThis.ports = ports;
  }
}

export async function dispatch(job, cancellation = 'none') {
  const { frame, policy } = structuredClone(job);
  assert(known(policy));
  const ready = Promise.withResolvers(), reply = Promise.withResolvers();
  let cancelled = cancellation === 'before';
  let sends = 0;
  const transport = {
    request(method, raw) {
      sends++;
      assert.equal(method, 'export_frame');
      assert.equal(raw.session, undefined);
      assert.equal(raw.source_path, path);
      assert(!Object.hasOwn(raw.params, 'cameraPolicy'));
      assert(!Object.hasOwn(raw, 'cameraPolicy'));
      // Research envelope at the port only. No new key on the product wire.
      ready.resolve({ policy, request: structuredClone(raw) });
      return reply.promise;
    },
  };
  const result = exportFrame(recipe, frame, catalog, methods, { transport, cancelled: () => cancelled });
  if (cancelled) {
    assert.equal((await result).kind, 'cancelled');
    assert.equal(sends, 0);
    return 'cancelled';
  }
  const envelope = await Promise.race([ready.promise, result.then(x => assert.fail(JSON.stringify(x)))]);
  const { request } = envelope;
  if (cancellation === 'late') cancelled = true;
  reply.resolve({ payload: new Uint8Array(), result: { path: request.path, width: 32, height: 24 } });
  const { kind } = await result;
  assert.equal(kind, 'written');
  assert.equal(sends, 1);
  return { policy: envelope.policy, mode: request.params.camera_ssf_profile,
    process: request.process_version, params: request.params, kind };
}
