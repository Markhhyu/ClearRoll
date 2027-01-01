import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdirSync, appendFileSync } from 'node:fs';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { canSaveSidecar } from '@shared/sidecar';
import { createSidecarPersistence } from '../../../desktop/src/state/sidecarPersistence';

export const path = 'A.NEF';
export const known = version => version === 'pair-v1' || version === 'legacy';

// The repository's queue driver accepts only its own two brand-new dummy files.
// Store the complete exchange outside Git, including rejected tokens.
export async function withProject(exe, dir, test) {
  mkdirSync(dir);
  const child = spawn(exe, [], { cwd: dir, stdio: ['pipe', 'pipe', 'inherit'], timeout: 15000 });
  const done = once(child, 'exit');
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let seq = 0;
  async function rpc(op, sidecar, rejection) {
    const msg = { seq: ++seq, op };
    if (['load', 'disk', 'save'].includes(op)) msg.image = path;
    if (op === 'save') Object.assign(msg, { sidecar, withToken: true });
    child.stdin.write(JSON.stringify(msg) + '\n');
    const reply = JSON.parse((await lines.next()).value);
    appendFileSync(join(dir, '../rpc.ndjson'), JSON.stringify({ msg, reply }) + '\n');
    assert.equal(reply.seq, seq);
    if (rejection) {
      assert.equal(reply.ok, false);
      assert.equal(reply.error, rejection);
      return reply.error;
    }
    assert.equal(reply.ok, true, reply.error);
    return reply.value;
  }
  let writes = 0;
  globalThis.ports = {
    log() {}, ensureDir() {}, pathExists: () => false,
    probe: () => ({ width: 32, height: 24, metadata: {} }),
    sidecarLoad(p) { assert.equal(p, path); return rpc('load'); },
    sidecarSave(p, data) { assert.equal(p, path); writes++; return rpc('save', data); },
  };
  async function save(sidecar) {
    const state = { selection: path, sidecar, savedGeometry: {} };
    const persistence = createSidecarPersistence({
      get: () => state, set: v => Object.assign(state, v),
      canSave: s => canSaveSidecar(s.sidecar) && known(s.sidecar.raw.cameraPolicy),
      pendingPairDecodes: new Map(), noteError: (_, e) => { throw e; },
    });
    const before = writes;
    persistence.scheduleSave();
    assert(await persistence.flushSave());
    assert.equal(persistence.hasPendingWrites, false);
    return writes - before;
  }
  try {
    assert.equal(await rpc('load'), null);
    const result = await test(rpc, save);
    await rpc('finish');
    assert.deepEqual(await done, [0, null]);
    return result;
  } finally {
    child.stdin.end();
    await done;
  }
}
