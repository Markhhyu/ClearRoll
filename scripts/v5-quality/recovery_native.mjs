// Fresh Node and native storage sessions at each boundary. Only the test
// directory, phase and (for explicit confirmation) a decision digest survive.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { constants, copyFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { loadProduct } from './print_style.mjs';
import { client } from './writer_client.mjs';
import { openWriters } from './writer_store.mjs';
import { live, liveCases } from './recovery_live.mjs';
import { stage, restart, coldCases } from './recovery_restart.mjs';

const [base, phase] = process.argv.slice(2);
const phases = ['live', 'stage', 'preview', 'apply', 'second', 'verify'];
if (!phase) {
  for (const name of phases) {
    const run = spawnSync(process.execPath, [import.meta.filename, base, name],
      { timeout: 60000, windowsHide: true, stdio: 'inherit' });
    assert.equal(run.status, 0, name);
  }
  console.log('TOTAL live', liveCases.length, 'restart', coldCases.length);
} else {
  assert.ok(phases.includes(phase));
  const create = phase === 'live' || phase === 'stage';
  const fixture = create ? await import('./batch_fixture.mjs') : null;
  const api = await loadProduct(base, { persistence: true });
  const candidate = phase === 'live' && await loadProduct(base, { persistence: true, queueCandidate: true });
  const alarm = setTimeout(() => process.exit(85), 55000);
  for (const test of phase === 'live' ? liveCases : phase === 'second' ? ['mixed'] : coldCases) {
    const dir = join(base, phase === 'live' ? 'live-' + test : 'cold-' + test);
    if (create) {
      mkdirSync(dir);
      mkdirSync(join(dir, 'Sidecars'));
      writeFileSync(join(dir, 'private-test'), '1', { flag: 'wx' });
      for (const id of 'ABC') {
        const name = id + '.png';
        copyFileSync(join(base, name), join(dir, name), constants.COPYFILE_EXCL);
      }
    }
    const io = client(dir), peer = client(dir);
    let db;
    try {
      let initial;
      if (create) {
        initial = structuredClone(fixture.seed);
        initial.B.raw = JSON.parse(JSON.stringify(api.editorDocument.encodeSidecar(api.sidecar.decodeSidecar(initial.B.raw))));
        for (const id of 'ABC') initial[id] = await io.commit(id, initial[id].raw, await io.read(id));
        db = openWriters(dir, initial);
      }
      if (phase === 'live') {
        const original = test === 'prior' || test === 'latePrior';
        await live(original ? api : candidate, dir, test, initial, fixture.versions, db, io, peer);
      } else if (phase === 'stage') {
        await stage(dir, test, db, io);
        db = null;
      } else {
        await restart(api, dir, phase, test, io, peer);
      }
    } finally {
      db?.close();
      await Promise.all([io.close(), peer.close()]);
    }
  }
  clearTimeout(alarm);
}
