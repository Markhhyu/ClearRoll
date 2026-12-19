import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import {verify} from './evidence.mjs';
import {replay} from './replay.mjs';

const fixture=name=>JSON.parse(readFileSync(new URL(name,import.meta.url)));
const original=fixture('metrics.json');
const timing=fixture('series.json');

test('summary replay is diagnostic, stopped stock data are never eligible',()=>{
  const result=verify(original);
  assert.deepEqual(result.photos,[]);
  assert.deepEqual(result.generated,[]);
  assert.equal(result.eligible,false);
  assert.equal(result.decision,'not_worth_step_c');
  assert.equal(result.render.export.a.n,6);
  assert.equal(result.continuous.A.outer.n,4);
  assert.equal(result.memory.maskResidual.length,4);
  const {controls,real}=replay(timing);
  assert.equal(controls.symmetric,false);
  assert.equal(real.eligible,false);
});

test('detect changed calls, lost cohorts and unbalanced pairs',()=>{
  for(const corrupt of [
    r=>r[0].A.timing[1][0]++,
    r=>r[4].A.timing[3][2]++,
    r=>r[1].B.timing.pop(),
    r=>r[0].A.before.samples=[],
    r=>r[1].order='AB',
  ]) {
    const data=structuredClone(timing);
    corrupt(data.synthetic[4]);
    assert.throws(()=>replay(data));
  }
});

test('reject stale, incomplete, private or contradictory evidence',()=>{
  for(const corrupt of [
    d=>d.photos.data.result.quality.comparisons.ab.worst.bleed=.01,
    d=>d.photos.data.result.quality.comparisons.cpuA.worst.flip=.1,
    d=>d.photos.data.result.quality.comparisons.ab.distinct[0]=7,
    d=>d.photos.data.result.quality.comparisons.cpuB.counts.sdfMaxPx=0,
    d=>d.generated.data.release.releases=0,
    d=>d.continuous.data.result[0].B.creates=8,
    d=>d.continuous.data.result[1].A.milestones[4].active=0,
    d=>d.full.data.pairs[0].B.records.pop(),
    d=>d.full.data.summary.A.preview.p95=10000,
    d=>d.stages.data.B.rounds[0].pre=0,
    d=>d.mask.cycles.pop(),
    d=>d.states.stock90.pop(),
    d=>d.states[120].idle=1000,
    d=>d.states.cache[1].runs=1,
    d=>d.states.recovery.missingRejected=true,
    d=>d.states.configuration.corruptRejected=true,
    d=>d.stockSingle.unchanged=false,
    d=>d.stops.pop(),
    d=>d.photos.data.result.cpu.camera_serial='redacted',
  ]) {
    const data=structuredClone(original);
    corrupt(data);
    assert.throws(()=>verify(data));
  }
});
