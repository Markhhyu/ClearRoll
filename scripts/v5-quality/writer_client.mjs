// One independent process per client. These files belong to the private harness.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { digest } from './batch_store.mjs';

function identity(file) {
  const s = statSync(file, { bigint: true });
  return [s.dev, s.ino, s.size, s.birthtimeNs, s.ctimeNs, s.mtimeNs].map(String);
}

export function client(dir) {
  const exe = join(dir, '../target/debug/workspace-check' + (process.platform === 'win32' ? '.exe' : ''));
  const proc = spawn(exe, [], { cwd: dir, timeout: 32000, windowsHide: true, stdio: ['pipe', 'pipe', 'inherit'] });
  const exit = once(proc, 'exit');
  const lines = createInterface({ input: proc.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]();
  async function answer() {
    const line = await lines.next();
    assert.ok(!line.done);
    return JSON.parse(line.value);
  }
  const ready = answer().then(r => assert.ok(r.ready));
  async function call(op, id, raw) {
    await ready;
    proc.stdin.write(JSON.stringify({ op, id, raw }) + '\n');
    const reply = await answer();
    if (reply.error) throw Error(reply.error);
    return reply.ok;
  }
  function snapshot(id, { raw, token }) {
    const photo = digest([id, identity(join(dir, id + '.png'))]);
    if (!raw) return { raw, photo, receipt: 'missing', token };
    const receipt = digest([identity(token.key), digest(raw)]);
    assert.deepEqual(raw, JSON.parse(readFileSync(token.key, 'utf8')));
    return { raw, photo, receipt, token };
  }
  return {
    call, pid: proc.pid, read: async id => snapshot(id, await call('read', id)),
    commit: async (id, raw, prior) => snapshot(id, await call('write', id, { ...raw, _spkRevision: prior.token })),
    async close() { proc.stdin.end(); assert.deepEqual(await exit, [0, null]); },
  };
}
