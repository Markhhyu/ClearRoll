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
    d=>d.stockSingle.data.A.phases='corrupted',
    d=>d.stockSingle.data.B.phases.prepare.n=7,
    d=>d.full.data.summary.A.outer.p50++,
    d=>d.full.data.pairs[0].B.localPeak=999999,
    d=>d.full.data.pairs[0].A.eventPeak=NaN,
    d=>d.full.data.pairs[0].B.wsPeak=1,
    d=>d.full.data.pairs[0].B.headroom=-5000,
    d=>d.continuous.data.result[0].B.warmDrift='corrupted',
    d=>d.continuous.data.result[0].B.wsDrift='corrupted',
    d=>d.continuous.data.result[0].B.minBudgetHeadroom=-9999,
    d=>d.stages.data.A.peak=-1,
    d=>d.stages.data.A.postOpen='bad',
    d=>d.stages.data.B.rounds[0].ws.p50=-999,
    d=>d.stages.data.B.rounds[0].after.p50=50000,
    d=>d.stages.data.B.rounds[0].quiet.n=1,
    d=>d.mask.cycles[0].after=d.mask.capacity+1,
    d=>d.states[120].trim=-500,
    d=>d.states.switch.switch[0].before=-999,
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

test('stage overflow cannot hide behind conserved totals',()=>{
  const data=fixture('series.json');
  const a=data.synthetic[2][0].A;
  a.timing[0][1]-=500;
  a.timing[1][1]+=500;
  a.cold-=500;
  a.warmPrepare+=500;
  assert.throws(()=>replay(data),/stages exceed call duration/);
});

test('each arm uses its own inference reference for stalls',()=>{
  const {synthetic:s}=replay(timing);
  assert.deepEqual([s[8].details.A.threshold,s[8].details.B.threshold],[447.2,250]);
  assert.equal(s[1].details.A.threshold,null);
  assert.equal(s[1].details.B.stalls,null);
  assert.equal(s[8].details.A.stalls,1);
  assert.equal(s[8].details.B.stalls,0);
});
