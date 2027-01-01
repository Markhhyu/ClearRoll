import assert from 'node:assert/strict';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { decodeSidecar, encodeSidecar, newSidecar } from '@shared/sidecar';
import { withProject } from './workspace.mjs';
import { capture, dispatch } from './export.mjs';

// Only an external, frozen response reference. No injection into product parameters.
export async function bindCases(exe, out, source) {
  const results = [];
  for (const index of [5, 89, 26, 92, 46]) {
    const ref = source.rows[index - 1].observed;
    const orig = source.bank[ref.readback];
    const result = await withProject(exe, join(out, 'case-' + index), async rpc => {
      const s = structuredClone(newSidecar());
      s.raw.cameraPolicy = ref.policy;
      Object.assign(s.params, {
        filmStock: orig.film_stock, printStock: orig.print_stock,
        exposureCompensationEV: orig.exposure_compensation_ev,
        autoExposure: orig.auto_exposure, cameraSsfProfile: orig.camera_ssf_profile,
      });
      const { token } = await rpc('save', encodeSidecar(s));
      const before = await rpc('disk');
      await rpc('reopen');
      const raw = await rpc('load');
      const current = raw._spkRevision;
      assert.notEqual(current.instance, token.instance);
      assert.deepEqual({ ...token, instance: current.instance }, current);
      assert.equal(current.reader, 1);
      const active = await capture(decodeSidecar(raw));
      const queued = await capture(null);
      const next = { ...raw, cameraPolicy: ref.policy === 'legacy' ? 'pair-v1' : 'legacy' };
      const error = await rpc('save', { ...next, _spkRevision: token }, 'Invalid sidecar revision');
      assert.deepEqual(await rpc('disk'), before);
      await rpc('save', next);
      assert.equal((await rpc('disk')).cameraPolicy, next.cameraPolicy);

      const a = await dispatch(active), b = await dispatch(queued);
      assert.deepEqual(a, b);
      assert.equal(a.policy, ref.policy);
      const fields = ['film_stock','print_stock','exposure_compensation_ev','auto_exposure','camera_ssf_profile'];
      const values = fields.map(key => a.params[key]);
      assert.deepEqual(values, fields.map(key => orig[key]));
      assert.deepEqual(values, ['kodak_vision3_50d','kodak_2393',index === 5 || index === 89 ? -0.5 : 0.25,false,'auto']);
      return {
        index, reader: current.reader, error, newDisk: next.cameraPolicy, queued: a.policy, values,
        fields: Object.keys(a.params).length,
        params: createHash('sha256').update(JSON.stringify(a.params)).digest('hex'),
        reference: [ref.id, ref.length, ref.status],
      };
    });
    results.push(result);
  }
  for (const [i,j] of [[5,89],[26,92],[26,46]]) {
    const [a,b] = [i,j].map(k => results.find(r => r.index === k));
    const [x,y] = [i,j].map(k => source.rows[k - 1].observed);
    assert.equal(a.params, b.params);
    assert.equal(x.status, 'applied');
    assert.notDeepEqual(x.combined, y.combined);
    assert.notDeepEqual(x.samples, y.samples);
    if (j === 46) {
      assert.notEqual(a.queued, b.queued);
      assert.equal(y.status, 'unmatched');
    } else {
      for (const key of ['make','model','id','policy','photo','revision','half']) assert.equal(x[key], y[key]);
      assert.deepEqual([x.length,y.length,y.status], [243,242,'short-identity']);
    }
  }
  return results;
}
