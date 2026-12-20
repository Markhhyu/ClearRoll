import {test} from 'node:test';
import assert from 'node:assert/strict';
import {absolute, breakEven, stopped, summarize} from './replay.mjs';

function batch(k=4) {
  const win = {label:'normal',points:6,span:2100,busy:5,
               samples:Array.from({length:6},(_,i)=>[420*i,110])};
  const stat = (n,t) => ({n,p50:t,p95:t,maximum:t});
  function arm(keep) {
    const call=keep?240:500, active=k*call;
    const outer=active+340;
    return {request:stat(k,call),first:call,active,loaded:keep?k:0,runs:k,
      prepare:keep?210:200*k,cold:200,release:keep?0:k*20,inference:30*k,
      releaseMin:keep?0:20,inferenceMax:30,warmPrepare:keep?5:200,warm:stat(k-1,call),
      startup:300,open:200,teardown:30,other:10,cpu:1500,peak:820,
      load:keep?{label:'uncertain',points:2,span:510,busy:null,samples:[[0,100],[510,100]]}:{...win},
      sampler:10,before:{...win},after:{...win},overlap:0,external:5200,total:outer+5,outer};
  }
  return ['AB','BA','BA','AB'].map((order,i)=>({order,reverse:!!(i%2),A:arm(false),B:arm(true)}));
}

test('nearest rank, balanced pairs and two-sided, disjoint brackets',()=>{
  assert.equal(absolute(Array.from({length:38},(_,i)=>i+1)).p95,37);
  const r=summarize(batch(),4,4,100);
  assert.equal(r.grade.strataCounts.bracketed_short_arm,4);
  assert.equal(r.grade.totalStats.median_ms,-1040);
  assert.equal(breakEven({4:r},'totalStats'),4);
  assert.equal(r.distribution['normal/uncertain'].n,4);
  const p=batch();
  p[0].B.after.label='abnormal';
  p[0].B.after.samples=p[0].B.after.samples.map(([t])=>[t,60]);
  p[1].B.after.label='uncertain';
  p[1].B.after.samples=p[1].B.after.samples.map(([t])=>[t,90]);
  const g=summarize(p,4,4,100).grade;
  assert.equal(g.strataCounts.unknown,1);
  assert.equal(g.strataCounts.mixed_external_bracket,1);
});

test('incomplete arms, false reuse, state coercion, wait elision and private data fail closed',()=>{
  for(const corrupt of [
    p=>p.pop(),p=>p[0].order='BA',p=>p[2].reverse=true,p=>p[0].B.runs--,
    p=>p[2].A.loaded++,p=>p[0].B.loaded--,p=>p[0].A.releaseMin=0,
    p=>p[0].B.load.label='normal',p=>p[1].B.overlap=1,p=>p[1].B.outer-=25,
    p=>p[0].A.load.busy=40,p=>p[0].B.total=10,p=>p[0].B.peak=6145,
    p=>p[0].A.camera_serial='private',p=>p[0].B.extra='unapproved',
    p=>p[0].A.inference=NaN,p=>p[0].B.request.p95=0,
  ]) {
    const rows=batch();
    corrupt(rows);
    assert.throws(()=>summarize(rows,4,4,50));
  }
});

test('late teardown can reverse a positive RPC outcome',()=>{
  const rows=batch();
  for(const {B} of rows) {
    B.teardown+=1200;
    B.total+=1200;
    B.outer+=1200;
  }
  const r=summarize(rows,4,4,100);
  assert.equal(breakEven({4:r},'activeStats'),4);
  assert.equal(breakEven({4:r},'totalStats'),null);
  assert.equal(r.times.total.BA.tailMs,160);
});

test('a stopped layer cannot contribute surviving rows or a speed estimate',()=>{
  const status={status:'stopped',reason:'PermissionError',phase:'arm-cleanup',
    elapsedMs:1000,retained:true,scratchRemoved:true};
  assert.equal(stopped(status).eligible,false);
  assert.throws(()=>stopped({...status,rows:batch()}));
  assert.throws(()=>stopped({...status,speedup:2}));
  assert.throws(()=>stopped({...status,retained:false}));
});

test('reject external bracket interference and resident cold preparation',()=>{
  for(const side of ['before','after']) {
    const rows=batch();
    rows[0].B[side].busy=40;
    assert.throws(()=>summarize(rows,4,4,50));
  }
  const rows=batch();
  rows[0].B.warmPrepare=51;
  rows[0].B.prepare+=46;
  assert.throws(()=>summarize(rows,4,4,50),/warm prepare exceeds reuse limit/);
});
