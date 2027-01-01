import assert from 'node:assert/strict';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { canSaveSidecar, decodeSidecar, encodeSidecar, newSidecar } from '@shared/sidecar';
import { withProject } from './workspace.mjs';
import { capture, dispatch } from './export.mjs';
import { displayCases } from './display.mjs';

const hash = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');
const flip = policy => policy === 'legacy' ? 'pair-v1' : 'legacy';
const pairs = [[3,44], [7,54], [13,47], [14,48], [24,56], [26,46], [71,81], [76,86]];

function fresh(mode, policy) {
  const s = structuredClone(newSidecar());
  s.params.cameraSsfProfile = mode;
  if (policy !== undefined) s.raw.cameraPolicy = policy;
  return s;
}

async function valid(rpc, save, index, input) {
  const { policy, mode } = input;
  const initial = fresh(mode, policy);
  assert.equal(await save(initial), 1);
  const disk = await rpc('disk');
  assert.equal(disk.cameraPolicy, policy);
  const previous = await rpc('load');
  await rpc('reopen');
  const raw = await rpc('load');
  assert.equal(raw._spkRevision.base, previous._spkRevision.base);
  assert.notEqual(raw._spkRevision.instance, previous._spkRevision.instance);
  const stale = await rpc('save', { ...previous, cameraPolicy: flip(policy) }, 'Invalid sidecar revision');
  assert.deepEqual(await rpc('disk'), disk);

  const reopened = decodeSidecar(raw);
  assert.equal(reopened.raw.cameraPolicy, policy);
  assert.equal(reopened.params.cameraSsfProfile, mode);
  assert.equal(encodeSidecar(reopened).cameraPolicy, policy);
  const selected = await capture(reopened);
  const saved = await capture(null);
  // Change both the live and saved policy before running the two queued jobs.
  reopened.raw.cameraPolicy = flip(policy);
  assert.equal(await save(reopened), 1);
  const reread = (await rpc('disk')).cameraPolicy;
  assert.equal(reread, flip(policy));
  const a = await dispatch(selected);
  const b = await dispatch(saved);
  assert.deepEqual(a, b);
  assert.deepEqual([a.policy, a.mode], [policy, mode]);
  const row = { index, disk: disk.cameraPolicy, stale, reread, selected: a.policy, saved: b.policy,
    mode: a.mode, process: a.process, params: hash(a.params), fields: Object.keys(a.params).length };
  if (index === 3) {
    row.beforeCancel = await dispatch(saved, 'before');
    row.afterCancel = (await dispatch(saved, 'late')).kind;
    // Direct store call, deliberately bypassing the editor's serialized save loop.
    const late = { ...raw, cameraPolicy: policy };
    await rpc('save', late);
    row.sameReader = (await rpc('disk')).cameraPolicy;
    assert.equal(row.sameReader, policy);
  }
  return row;
}

async function invalid(rpc, save, policy, mode) {
  // Seed malformed current-build copies directly, before installing the candidate guard.
  const input = encodeSidecar(fresh(mode, policy));
  await rpc('save', input);
  const disk = await rpc('disk');
  await rpc('reopen');
  const s = decodeSidecar(await rpc('load'));
  assert.equal(Object.hasOwn(s.raw, 'cameraPolicy'), policy !== undefined);
  assert.deepEqual(s.raw.cameraPolicy, policy);
  assert(canSaveSidecar(s)); // process/schema alone do not enforce camera semantics
  s.params.exposureCompensationEV = 1;
  assert.equal(await save(s), 0);
  assert.equal(await capture(s), null);
  assert.equal(await capture(null), null);
  assert.deepEqual(await rpc('disk'), disk);
  return { mode, policy: policy === undefined ? '(absent)' : policy, writes: 0, queued: 0 };
}

export async function exercise(exe, out, source) {
  const prop = { ...fresh('auto'), cameraPolicy: 'pair-v1' };
  assert(!Object.hasOwn(encodeSidecar(prop), 'cameraPolicy'));
  const observed = i => source.rows[i - 1].observed;
  const recipes = [], rejected = [];
  for (const index of [...pairs.flat(), 89, 92]) {
    const row = await withProject(exe, join(out, 'case-' + index),
      (rpc, save) => valid(rpc, save, index, observed(index)));
    recipes.push(row);
  }
  const changed = [];
  for (const [i, j] of pairs) {
    const left = observed(i), right = observed(j);
    assert.equal(left.readback, right.readback);
    assert.equal(Object.keys(source.bank[left.readback]).length, 150);
    const a = recipes.find(x => x.index === i), b = recipes.find(x => x.index === j);
    assert.equal(a.params, b.params);
    assert.equal(a.process, b.process);
    assert.deepEqual([a.saved, b.saved], ['pair-v1', 'legacy']);
    if (hash(left.combined) !== hash(right.combined)) {
      assert.notDeepEqual(left.samples, right.samples);
      changed.push(i);
    }
  }
  assert.deepEqual(changed, [3, 7, 13, 14, 24, 26]);
  for (const i of [71,81,89,92]) {
    const x = observed(i);
    assert.deepEqual([x.status, x.calls, x.multiplies], i < 89 ? ['off',0,0] : ['short-identity',1,1]);
  }
  for (const mode of ['auto', 'off']) {
    for (const policy of mode === 'off' ? [undefined, 'future'] : [undefined, 'future', '', null, 1]) {
      rejected.push(await withProject(exe, join(out, 'bad-' + rejected.length),
        (rpc, save) => invalid(rpc, save, policy, mode)));
    }
  }
  return { recipes, changed, rejected, display: await displayCases() };
}
