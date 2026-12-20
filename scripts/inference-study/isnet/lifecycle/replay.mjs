// Offline summaries only. A failed research threshold is data, not a CI failure.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {classifyState357, dualSeedBootstrapCI, evaluatePairedHorizon, median,
        nearestRankQuantile, scanPrivacyLeaks} from './oracle/verifier.mjs';

const states = ['uncertain','normal','abnormal'];
const orders = ['AB','BA','BA','AB'];
const finite = x => assert(Number.isFinite(x) && x >= 0);
const near = (x,y) => assert(Math.abs(x-y)<.002, 'ledger mismatch');
const exact = (r, keys) => assert.deepEqual(Object.keys(r).sort(), keys.split(' ').sort());

export function absolute(xs) {
  assert(xs.length);
  xs.forEach(finite);
  return {n:xs.length, p50:median(xs), p95:nearestRankQuantile(xs,.95), max:Math.max(...xs)};
}

function checkStats(r,n) {
  exact(r,'n p50 p95 maximum');
  Object.values(r).forEach(finite);
  assert.equal(r.n,n);
  assert(r.p50>0 && r.p50<=r.p95 && r.p95===r.maximum);
}

function checkWindow(w) {
  exact(w,'label points span busy samples');
  assert(Array.isArray(w.samples) && w.samples.length<=500);
  let last=-1;
  const valid=[];
  for(const pair of w.samples) {
    assert(Array.isArray(pair) && pair.length===2);
    const [t,v]=pair;
    finite(t);
    assert(t>last);
    last=t;
    if(v!==null) {
      finite(v);
      valid.push(t);
    }
  }
  assert.equal(valid.length,w.points);
  near(w.span,valid.length?valid.at(-1)-valid[0]:0);
  assert.equal(classifyState357(w.samples),w.label);
  assert(states.includes(w.label));
  assert(Number.isInteger(w.points) && w.points>=0);
  finite(w.span);
  if (w.busy!==null) {
    finite(w.busy);
    assert(w.busy<=100);
  }
  if (w.points<5 || w.span<2000) assert.equal(w.label,'uncertain');
}

function verifyArm(r, arm, k, mode='paired') {
  const fields='request first active loaded runs prepare cold release inference releaseMin inferenceMax warmPrepare warm startup open teardown outer other cpu peak';
  exact(r, fields+(mode==='clean'?'':' load sampler')+(mode==='paired'?' before after overlap external total':''));
  for (const [key,v] of Object.entries(r)) {
    if (!['request','load','before','after','warm','warmPrepare'].includes(key)) finite(v);
  }
  checkStats(r.request,k);
  assert.equal(r.runs,k);
  assert.equal(r.loaded,arm==='A'?0:k);
  assert(r.cold>0 && r.prepare>=r.cold && r.inferenceMax>0 && r.inference>=r.inferenceMax);
  assert(arm==='A' ? r.releaseMin>0 : r.releaseMin>=0);
  assert(r.peak>0 && r.peak<=6144 && r.outer<=240000 && r.open<=r.startup);
  assert(r.first>0 && r.first<=r.request.maximum && r.active>=r.first);
  assert(r.prepare+r.inference+r.release<=r.active+1);
  near(r.outer,r.startup+r.active+r.other+r.teardown);
  if (k===1) {
    near(r.active,r.first);
    near(r.first,r.request.maximum);
    assert.equal(r.warm,null);
    assert.equal(r.warmPrepare,null);
  } else {
    checkStats(r.warm,k-1);
    finite(r.warmPrepare);
    if(arm==='B') assert(r.warmPrepare<=Math.max(50,.10*r.cold),'warm prepare exceeds reuse limit');
    near(r.request.maximum,Math.max(r.first,r.warm.maximum));
    assert(r.active>r.first && r.active<=k*r.request.maximum+.001);
  }
  if (mode!=='clean') {
    checkWindow(r.load);
    assert(r.load.busy===null || r.load.busy<40);
    assert(r.load.span<=r.outer);
  }
  if (mode!=='paired') return;
  for (const w of [r.before,r.after]) {
    checkWindow(w);
    assert(w.busy!==null && w.busy<40 && w.points<=6);
  }
  assert.equal(r.overlap,0);
  assert(r.external>=r.before.span+r.after.span && r.total>=r.outer);
  return {
    ledger:{
      host_startup_and_open_ms:r.startup,
      // RPC remainder includes source, mask and transport. No estimate of source alone.
      subject_source_prep_ms:Math.max(0,r.active-r.prepare-r.inference-r.release),
      cold_session_create_ms:r.prepare, active_inference_sum_ms:r.inference,
      immediate_release_sum_ms:r.release, vulkan_interleaved_ms:0,
      deferred_idle_or_teardown_wait_ms:r.teardown, process_outer_ms:r.outer,
      post_exit_reclaim_wait_ms:r.total-r.outer, inter_arm_cooldown_wait_ms:0,
      external_bracket_sampling_ms:r.external, total_with_waits_ms:r.total,
    },
    active_rpc_ms:r.active, total_with_waits_ms:r.total,
    call_p95_ms:r.request.p95, call_max_ms:r.request.maximum,
    in_load_state_357:r.load.label, warm_max_ms:r.warm?.maximum,
    warm_median_ms:r.warm?.p50
  };
}

function bracket(pair) {
  const uncertain = [pair.A,pair.B].filter(r=>r.load.label==='uncertain');
  if (!uncertain.length || uncertain.some(r=>r.total>5000 ||
      (r.load.points>=5 && r.load.span>=2000))) return undefined;
  const combine = key => {
    const labels = new Set(uncertain.map(r=>r[key].label));
    return labels.size===1?[...labels][0]:'uncertain';
  };
  return {pre_state:combine('before'),post_state:combine('after'),
    gap_ms:Math.max(...uncertain.map(r=>r.total)),overlap_ms:0,
    external_interference_detected:uncertain.some(r=>Math.max(r.before.busy,r.after.busy)>=40)};
}

export function summarize(rows,k,n,replicates=10000) {
  assert(scanPrivacyLeaks(rows).ok);
  assert([1,2,4,8].includes(k) && rows.length===n && [4,8].includes(n));
  const pairs=rows.map((p,i)=>{
    exact(p,'order reverse A B');
    assert.equal(p.order,orders[i%4]);
    assert.equal(p.reverse,i%2===1);
    return {order:p.order,arm_a:verifyArm(p.A,'A',k),arm_b:verifyArm(p.B,'B',k),
            external_bracket:bracket(p)};
  });
  const grade=evaluatePairedHorizon(k,pairs,{replicates});
  assert.equal(grade.validPairs,n);
  const times = {};
  for (const key of ['active','total','first','startup','open','teardown','other',
                      'prepare','inference','release','external','peak','inferenceMax']) {
    const byOrder = {};
    for (const order of ['all','AB','BA']) {
      const group=rows.filter(p=>order==='all' || p.order===order);
      const a=absolute(group.map(p=>p.A[key])), b=absolute(group.map(p=>p.B[key]));
      byOrder[order]={a,b,tailMs:b.p95-a.p95,tailPct:100*(b.p95/a.p95-1),maxMs:b.max-a.max};
      if (order!=='all' && ['active','total'].includes(key)) {
        const paired=group.map(p=>p.B[key]-p.A[key]);
        const percent=group.map((p,i)=>100*paired[i]/p.A[key]);
        const ci=values=>{
          const {pointMedian,primaryCI,independentCI}=dualSeedBootstrapCI(values,[],replicates);
          return {pointMedian,primaryCI,independentCI};
        };
        byOrder[order].difference=ci(paired);
        byOrder[order].percent=ci(percent);
      }
    }
    times[key]=byOrder;
  }
  const states = {};
  for (const p of rows) {
    const label=p.A.load.label+'/'+p.B.load.label;
    const group=states[label]??=[];
    group.push(p.B.total-p.A.total);
  }
  const distribution = Object.fromEntries(Object.entries(states).map(([key,xs])=>
    [key,{n:xs.length,medianTotalDelta:median(xs)}]));
  return {grade,times,distribution,
          warmViolations:rows.filter(p=>p.B.warmPrepare>Math.max(50,.10*p.B.cold)).length};
}

export function overhead(rows) {
  assert.equal(rows.length,4);
  const report={};
  for(const a of ['A','B']) {
    const result={};
    for(const mode of ['clean','observed']) {
      const series=rows.map(row=>{
        exact(row,'A B');
        exact(row[a],'clean observed');
        const r=row[a][mode];
        verifyArm(r,a,2,mode);
        return r;
      });
      result[mode]=absolute(series.map(r=>r.outer));
      if(mode==='observed') result.maxCpuPct=Math.max(...series.map(r=>100*r.sampler/r.cpu));
    }
    for(const stat of ['p50','p95']) {
      const base=result.clean[stat], delta=result.observed[stat]-base;
      const pct=100*delta/base;
      result[stat]={delta,pct,pass:stat==='p50'?
        ((pct<=3 || delta<=15) && (base<500 || pct<=5)) : (pct<=5 || delta<=30)};
    }
    report[a]=result;
  }
  report.symmetric=Math.abs(report.A.p50.pct-report.B.p50.pct)<=2 ||
                   Math.abs(report.A.p50.delta-report.B.p50.delta)<=10;
  return report;
}

export function breakEven(results,metric) {
  return [1,2,4,8].find(k=>{
    const m=results[k]?.grade[metric];
    return m && m.median_ms<0 && m.ab_median_ms<0 && m.ba_median_ms<0 &&
           m.conservative_upper_ms<0 && m.conservative_upper_pct<0;
  })??null;
}

export function stopped(r) {
  exact(r,'status reason phase elapsedMs retained scratchRemoved');
  assert.equal(r.status,'stopped');
  assert.equal(r.phase,'arm-cleanup');
  assert.equal(r.reason,'PermissionError');
  assert.equal(r.retained,true);
  assert.equal(r.scratchRemoved,true);
  finite(r.elapsedMs);
  assert(r.elapsedMs>0);
  return {status:'stopped',eligible:false};
}

export function inspectTiming(rows,k) {
  const calls={A:[], B:[]};
  const stripped=rows.map(({order,reverse,...arms})=>{
    exact(arms,'A B');
    const out={order,reverse};
    for(const a of ['A','B']) {
      const {timing,...r}=arms[a];
      assert.equal(timing.length,k);
      for(const t of timing) {
        assert.equal(t.length,4);
        t.forEach(finite);
        assert(t[1]+t[2]+t[3]<=t[0]+1,'stages exceed call duration');
        assert(t[0]>0 && t[2]>0 && (a==='B' || t[3]>0));
      }
      for(const [i,key] of ['active','prepare','inference','release'].entries())
        near(timing.reduce((sum,t)=>sum+t[i],0),r[key]);
      near(timing[0][0],r.first);
      near(timing[0][1],r.cold);
      near(Math.min(...timing.map(t=>t[3])),r.releaseMin);
      near(Math.max(...timing.map(t=>t[2])),r.inferenceMax);
      if(k>1) near(Math.max(...timing.slice(1).map(t=>t[1])),r.warmPrepare);
      for(const [i,key] of ['request','warm'].slice(0,Math.min(k,2)).entries()) {
        const stat=absolute(timing.slice(i).map(t=>t[0]));
        near(stat.p50,r[key].p50);
        near(stat.p95,r[key].p95);
      }
      calls[a].push(timing);
      out[a]=r;
    }
    return out;
  });
  const details={};
  for(const a of ['A','B']) {
    const xs=calls[a];
    const ref=k>1?median(xs.flatMap(ts=>ts.slice(1).map(t=>t[2]))):null;
    const threshold=ref===null?null:Math.max(250,2*ref);
    details[a]={
      threshold,
      positions:Object.fromEntries([1,2,4,8].filter(i=>i<=k)
        .map(i=>[i,absolute(xs.map(batch=>batch[i-1][0]))])),
      cumulative:Object.fromEntries([1,2,4,8].filter(i=>i<=k)
        .map(i=>[i,absolute(xs.map(batch=>batch.slice(0,i).reduce((s,t)=>s+t[0],0)))])),
      stalls:threshold===null?null:xs.flat().filter(t=>t[2]>=threshold).length,
      setupAndCleanup:absolute(rows.map(p=>p[a].total-p[a].outer)),
      withBrackets:absolute(rows.map(p=>p[a].total+p[a].external)),
    };
  }
  if(k===8) {
    details.prefix={};
    for(const n of [1,2,4,8]) {
      const sum=t=>t.slice(0,n).reduce((s,item)=>s+item[0],0);
      const diffs=order=>rows.filter(p=>p.order===order).map(p=>sum(p.B.timing)-sum(p.A.timing));
      details.prefix[n]=dualSeedBootstrapCI(diffs('AB'),diffs('BA'));
    }
  }
  return {stripped,details};
}

export function replay(data) {
  assert(scanPrivacyLeaks(data).ok);
  exact(data,'controls synthetic real stock4Stop wall');
  exact(data.stock4Stop,'phase reason elapsedMs');
  assert.equal(data.stock4Stop.phase,'before');
  assert.equal(data.stock4Stop.reason,'external-process');
  finite(data.stock4Stop.elapsedMs);
  assert(data.stock4Stop.elapsedMs>0);
  exact(data.wall,'1 2 4 8');
  const report={controls:overhead(data.controls),real:stopped(data.real)};
  exact(data.synthetic,'1 2 4 8');
  const result={};
  for(const k of [1,2,4,8]) {
    const {stripped,details}=inspectTiming(data.synthetic[k],k);
    result[k]={...summarize(stripped,k,8),details};
    const measured=stripped.reduce((sum,p)=>sum+p.A.total+p.B.total+p.A.external+p.B.external,0);
    assert(data.wall[k]>=measured && data.wall[k]<3600000);
    result[k].wall=data.wall[k];
    result[k].outsideArms=data.wall[k]-measured;
  }
  result.activeBreakEven=breakEven(result,'activeStats');
  result.totalBreakEven=breakEven(result,'totalStats');
  const a=median(data.synthetic[1].map(p=>p.A.total));
  const warm=median(data.synthetic[8].map(p=>p.B.warm.p50));
  const fixed=median(data.synthetic[1].map(p=>p.B.total))-warm;
  result.model={a,warm,fixed,k:a>warm?fixed/(a-warm):null};
  report.synthetic=result;
  return report;
}

if(import.meta.main) {
  const data=JSON.parse(readFileSync(new URL('series.json',import.meta.url),'utf8'));
  console.log(JSON.stringify(replay(data),null,2));
}
