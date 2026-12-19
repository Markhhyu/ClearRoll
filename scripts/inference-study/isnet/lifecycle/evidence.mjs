import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {QUALITY_TOLERANCES, scanPrivacyLeaks} from './oracle/verifier.mjs';
import {absolute} from './replay.mjs';

const exact = (r,keys)=>assert.deepEqual(Object.keys(r).sort(),keys.split(' ').sort());
const finite = x=>assert(Number.isFinite(x) && x>=0);
const arms = ['A','B'];

function distribution(stat,n) {
  exact(stat,'n p50 p95 maximum');
  assert.equal(stat.n,n);
  for(const v of Object.values(stat)) finite(v);
  assert(stat.p50<=stat.p95 && stat.p95===stat.maximum);
}

export function checkRuns(r,keep) {
  exact(r,'runs creates reuse milestones state localPeak wsPeak releases first hot requests outer loaded phases warmDrift wsDrift atEnd samplers peak minBudgetHeadroom');
  for(const key of ['runs','requests','atEnd']) distribution(r[key],8);
  distribution(r.hot,7);
  assert.equal(r.phases.length,3);
  for(const phase of r.phases) distribution(phase,8);
  assert.equal(r.creates,keep?1:8);
  assert.equal(r.reuse,keep?7:0);
  assert.equal(r.releases,keep?0:8);
  assert.equal(r.loaded,keep?8:0);
  assert(['uncertain','normal','abnormal'].includes(r.state));
  assert(r.samplers>0 && r.peak>0 && r.localPeak>0 && r.wsPeak>0);
  exact(r.milestones,'1 2 4 8');
  let prev=0;
  for(const k of [1,2,4,8]) {
    const {active,call}=r.milestones[k];
    exact(r.milestones[k],'call active');
    assert(call>0 && call<=r.requests.maximum && active>prev && active<=r.outer);
    assert(active+.001>=prev+call);
    prev=active;
  }
  assert.equal(r.milestones[1].call,r.first);
  assert.equal(r.milestones[1].active,r.first);
}

export function quality(r,real=false) {
  exact(r,'cpu release resident quality');
  checkRuns(r.cpu,true);
  checkRuns(r.release,false);
  checkRuns(r.resident,true);
  const {strata,n,comparisons}=r.quality;
  exact(r.quality,'strata n comparisons');
  assert.equal(n,8);
  assert.deepEqual(strata,real?{small:5,medium:3}:{medium:8});
  assert.equal(Object.values(strata).reduce((s,x)=>s+x,0),n);
  exact(comparisons,'cpuA cpuB ab');
  const failures=[];
  for(const [key,row] of Object.entries(comparisons)) {
    exact(row,'worst counts failures distinct bleedRegions');
    assert.deepEqual(row.distinct,[8,8,8]);
    const {worst:w,counts,failures:failed}=row;
    for(const name of 'max p99 mean flip confident pre iou area lost sdfMaxPx sdf99Px sdfMeanPx sign bandMax band95 bandMean bandFlip boundaryIoU boundary95Px far farProb'.split(' ')) {
      assert.equal(counts[name],8);
      finite(w[name]);
    }
    const tol=QUALITY_TOLERANCES[real?'complex_or_real':'standard_synthetic'];
    // The retained aggregates satisfy even the stricter standard-area bounds.
    const limits={max:tol.probMaxAbsDiff,p99:tol.probP99AbsDiff,mean:tol.probMeanAbsDiff,
      flip:tol.probFlipRate,pre:tol.preMorphFlipRate,area:tol.areaRelDiffStandard,
      sdfMaxPx:tol.sdfMaxPx,sdf99Px:tol.sdfP99Px,sdfMeanPx:tol.sdfMeanPx,
      sign:tol.sdfSignFlipRate,bandMax:tol.bandProbMaxAbsDiff,band95:tol.bandProbP95AbsDiff,
      bandMean:tol.bandProbMeanAbsDiff,bandFlip:tol.bandFlipRate,boundary95Px:tol.boundarySdfP95Px,
      lost:0,far:0,farProb:0,confident:0};
    const bad=Object.entries(limits).some(([k,max])=>w[k]>max) ||
      w.iou<tol.maskIoUStandard || w.boundaryIoU<tol.boundaryIoU;
    assert.equal(bad,Object.keys(failed).length>0);
    if(bad) failures.push(key);
    if(real) for(const metric of ['thinMax','thinFlip','textureMax','textureFlip']) {
      assert.equal(counts[metric],n);
      finite(w[metric]);
    }
    if(key==='ab') {
      assert(w.max<=.0001 && w.mean<=.00001 && w.flip<=.00001 && !w.confident);
      assert(w.iou>=.999 && w.sdfMaxPx<=.5 && !w.far && !w.lost);
      assert(row.bleedRegions>0 && counts.bleed===row.bleedRegions && w.bleed<=.001);
    }
  }
  return failures;
}

function tail(a,b) {
  const verdict={};
  for(const [key,rel,abs,cap] of [['p50',10,30,15],['p95',15,50,25],['max',30,150,50]]) {
    const ms=b[key]-a[key], pct=100*ms/a[key];
    verdict[key]={ms,pct,pass:pct<=cap && (pct<=rel || ms<=abs)};
  }
  return {a,b,verdict};
}

export function render(full) {
  exact(full,'pairs summary');
  assert.equal(full.pairs.length,2);
  const result={};
  for(const key of ['preview','export','viewRender','exportPrint','encode','interaction','local','shared','peakWorkingSet','mask']) {
    const stats=arms.map(a=>{
      const values=full.pairs.flatMap(p=>{
        exact(p,'A B');
        exact(p[a],'outer records eventPeak headroom wsPeak localPeak');
        assert.equal(p[a].records.length,3);
        return p[a].records.map(row=>{
          exact(row,'mask preview viewRender export exportPrint encode interaction local shared peakWorkingSet');
          assert(row.interaction>=row.mask+row.preview+row.export);
          return row[key];
        });
      });
      const dist=absolute(values);
      const recorded=full.summary[a][key];
      distribution(recorded,6);
      assert.equal(recorded.p50,dist.p50);
      assert.equal(recorded.p95,dist.p95);
      return dist;
    });
    result[key]=['preview','export'].includes(key)?tail(...stats):stats;
  }
  return result;
}

export function pairedDiagnostics(rows) {
  assert.equal(rows.length,4);
  const orders=['AB','BA','BA','AB'];
  for(const [i,row] of rows.entries()) {
    exact(row,'A B');
    assert.equal(Object.keys(row).join(''),orders[i]);
    for(const a of arms) checkRuns(row[a],a==='B');
  }
  const report={};
  for(const a of arms) {
    const rs=rows.map(r=>r[a]);
    const profile={};
    for(const k of [1,2,4,8]) {
      profile[k]={};
      for(const key of ['call','active']) profile[k][key]=absolute(rs.map(r=>r.milestones[k][key]));
    }
    report[a]={profile,outer:absolute(rs.map(r=>r.outer)),
      hotMax:Math.max(...rs.map(r=>r.hot.maximum)),loaded:rs.map(r=>r.loaded),
      states:rs.map(r=>r.state),peak:Math.max(...rs.map(r=>Math.max(r.peak,r.localPeak))),
      residual:Math.max(...rs.map(r=>r.warmDrift)),
      ws:rs.map(r=>r.wsDrift),headroom:Math.min(...rs.map(r=>r.minBudgetHeadroom))};
  }
  return report;
}

export function memory(stages,{capacity,cycles:mask}) {
  exact(stages,'A B');
  assert(capacity>0);
  const report={capacity};
  for(const arm of arms) {
    const {rounds}=stages[arm];
    assert.equal(rounds.length,3);
    for(const row of rounds) {
      exact(row,'source trim pre created run mask end quiet after localPeak eventPeak ws');
      assert.equal(row.pre,row.trim);
      assert(row.created>row.trim && row.run>row.created && row.eventPeak>=row.run);
      assert(row.quiet.n>=2 && row.after.n>=2);
    }
    const drift=fn=>fn(rounds[2])-fn(rounds[0]);
    report[arm]={increment:rounds.map(r=>r.run-r.pre),
      sampledResidual:rounds.map(r=>r.after.p50-r.pre),
      peakDrift:drift(r=>r.run),wsDrift:drift(r=>r.ws.p50),
      residualDrift:drift(r=>r.after.p50-r.pre)};
  }
  assert.equal(mask.length,4);
  for(const r of mask) {
    exact(r,'base created run end after delay');
    Object.values(r).forEach(finite);
    assert(r.run>r.created && r.created>r.base);
  }
  report.maskResidual=mask.map(r=>r.after-r.base);
  assert(mask[0].delay>=89000 && mask[0].delay<=95000);
  assert(mask.slice(1).every(r=>r.delay<5000));
  return report;
}

export function transitions(s) {
  exact(s,'stock90 120 cache switchStop switch recovery interrupt configuration');
  assert.deepEqual(s.stock90,['external-process','external-load']);
  assert.equal(s.switchStop,'external-process');
  const idle=s[120];
  exact(idle,'ttl trim idle expired explicit explicitMs released rebuild cold phases memory');
  assert.equal(idle.ttl,120);
  assert(idle.idle>=119000 && idle.idle<=125000 && idle.expired && idle.released);
  assert(idle.explicit===1 && idle.rebuild>0 && idle.cold>0);
  assert.equal(idle.phases.length,3);
  exact(idle.memory,'start settled before after');
  for(const window of Object.values(idle.memory)) {
    exact(window,'low high count');
    assert(window.count>0 && window.high>=window.low && window.low>0);
  }
  assert(idle.memory.before.low>idle.memory.after.high);
  assert.deepEqual(s.cache.map(({runs,hits,stores})=>[runs,hits,stores]),[[1,0,1],[0,1,0]]);
  for(const r of s.cache) exact(r,'first repeated runs hits stores');
  exact(s.switch,'switch phases peak ws');
  assert.deepEqual(s.switch.switch.map(r=>r.same),[true,false,true]);
  assert.equal(s.switch.phases.length,3);
  assert(s.switch.peak>0 && s.switch.ws>0);
  const {recovery:r,interrupt:i,configuration:c}=s;
  exact(r,'running cancelled elapsed badInput missingRejected missingLoaded validAfter');
  exact(i,'reaped elapsed newHostOk');
  exact(c,'invalidDeviceRejected deviceUnchanged corruptRejected corruptLoaded validAfter');
  assert(r.running && r.cancelled && r.elapsed>0 && r.elapsed<=5000 && r.badInput && r.validAfter===3);
  assert(i.reaped && i.elapsed>0 && i.elapsed<=5000 && i.newHostOk);
  assert(c.deviceUnchanged && c.validAfter===2);
  // These are observed product outcomes. A changed outcome needs new evidence.
  for(const flag of [r.missingLoaded,r.missingRejected,c.corruptLoaded,c.corruptRejected,
                     c.invalidDeviceRejected]) assert.equal(flag,false);
  return {missingAccepted:!r.missingRejected,corruptAccepted:!c.corruptRejected,
          deviceIgnored:!c.invalidDeviceRejected && c.deviceUnchanged};
}

export function verify(data) {
  assert(scanPrivacyLeaks(data).ok);
  exact(data,'stockSingle generated photos continuous stages mask full states stops');
  for(const x of [data.stockSingle,data.generated,data.photos,data.continuous,data.stages,data.full])
    assert(x.clean===true && x.wall>0 && x.wall<3600000);
  assert.equal(data.stockSingle.unchanged,true);
  for(const a of arms) {
    const r=data.stockSingle.data[a];
    exact(r,'open outer startup other teardown peak mask loaded phases');
    for(const key of ['open','outer','startup','other','teardown','peak','mask']) distribution(r[key],8);
    assert.equal(r.loaded,a==='A'?0:8);
  }
  assert.deepEqual(data.stops,['external-load','external-load']);
  const faults=transitions(data.states);
  const veto=faults.missingAccepted || faults.corruptAccepted;
  return {generated:quality(data.generated.data),photos:quality(data.photos.data.result,true),
    continuous:pairedDiagnostics(data.continuous.data.result),
    render:render(data.full.data),memory:memory(data.stages.data,data.mask),
    faults,eligible:false,decision:veto?'not_worth_step_c':'inconclusive_or_invalid_batch'};
}

if(import.meta.main) {
  const data=JSON.parse(readFileSync(new URL('metrics.json',import.meta.url),'utf8'));
  console.log(JSON.stringify(verify(data),null,2));
}
