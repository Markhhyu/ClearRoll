// Run against the sealed stop and a read-only copy of M's standalone estimator.
// Control inputs never go to a host, product workspace, driver or memory provider.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [root, modulePath] = process.argv.slice(2);
const { admitRenderLanes, GIB } = await import(pathToFileURL(modulePath));
const steps = readFileSync(join(root, 'base/AA/30736.trace'), 'utf8').trimEnd().split('\n')
  .map(row => row.split('\t')).filter(([tag]) => ['in', 'out'].includes(tag))
  .map(([tag, raw]) => [tag, JSON.parse(raw)]);
const one = (tag, id) => {
  const rows = steps.filter(([t, r]) => t === tag && r.id === id);
  assert.equal(rows.length, 1);
  return rows[0][1];
};
assert.equal(one('in', 21).method, 'memory_report');
const reply = one('out', 21);
assert.equal(reply.ok, true);
assert.equal(Object.hasOwn(reply.result, 'device_heap_capacity_bytes'), false);
const sizes = [22, 23].map(id => {
  const { width, height } = one('out', id).result;
  assert.deepEqual([width, height], [1104, 72]);
  return { width, height };
});
const admit = report => admitRenderLanes(2, sizes, report, { gpuBudgetGiB: 4, hostBudgetGiB: 6 });
assert.deepEqual(admit(reply.result), { lanes: 1, basis: 'unavailable' });
assert.equal(admit({ ...reply.result, device_heap_capacity_bytes: 0 }).lanes, 1);
assert.equal(admit({ ...reply.result, device_heap_capacity_bytes: 4 * GIB }).lanes, 2);
console.log('M admission unit control only: missing / zero / ample => 1 / 1 / 2 lanes');
