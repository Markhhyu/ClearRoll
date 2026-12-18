import { readFileSync } from 'node:fs';
import { join, basename } from 'node:path';
import { pathToFileURL } from 'node:url';
import assert from 'node:assert/strict';
import { plan, fixture, sha } from './fixture.mjs';
import { METRICS, evaluatePairedDataset } from './oracle/stats_oracle.mjs';

const med = xs => {
  const s = [...xs].sort((a,b)=>a-b);
  return (s[Math.floor((s.length-1)/2)] + s[Math.floor(s.length/2)]) / 2;
};

export function interval(rows) {
  const strata = ['AB','BA'].map(o => rows.filter(p=>p.order===o).map(p=>p.pct));
  assert(strata.every(s=>s.length===3));
  const samples = [];
  function draw(xs) {
    if (xs.length===6) return samples.push(med(xs));
    for (const v of strata[Math.floor(xs.length/3)]) draw([...xs,v]);
  }
  draw([]);
  samples.sort((a,b)=>a-b);
  assert.equal(samples.length,729);
  return [.025,.975].map(q=>samples[Math.ceil(q*samples.length)-1]);
}

export function readPairs(root) {
  return Object.entries(plan).flatMap(([group,[,,schedule]]) => schedule.split(' ').map((_,i) =>
    JSON.parse(readFileSync(join(root,group,'pair-'+(i+1)+'.json'),'utf8'))));
}

export function readDiagnostics(root) {
  return Object.keys(plan).map(group=>{
    const p = JSON.parse(readFileSync(join(root,group,'pair-1.json'),'utf8'));
    assert.equal(p.mode,'diagnostic');
    assert.equal(p.group,group);
    assert.equal(p.order,'AB');
    return p;
  });
}

export function auditDiagnostics(pairs,diagnostics) {
  assert.deepEqual(diagnostics.map(p=>p.group),Object.keys(plan));
  for (const p of diagnostics) {
    const reference = pairs.find(row=>row.group===p.group);
    assert.equal(p.version,reference.version);
    assert.equal(p.arms.map(a=>a.arm).join(''),'AB');
    for (const a of p.arms) {
      assert.equal(a.exported,3);
      assert.equal(a.selectionExportSha256,reference.arms[0].selectionExportSha256);
      assert.equal(a.warm.visibleSha256,reference.arms[0].warm.visibleSha256);
      assert.equal(a.warm.queryCalls,a.arm==='A'?Math.ceil(plan[p.group][1]/500):0);
      assert.deepEqual(a.warm.viewport,reference.arms[0].warm.viewport);
      assert(a.warm.resources.totals.app && a.warm.resources.totals.renderer);
      if (p.group==='primary') assert(a.staleResponses>0);
      if (p.group==='small') assert.equal(a.noncanonicalMatches,a.arm==='A'?0:1);
    }
  }
}

export function replay(pairs) {
  const targets = new Map();
  const expected = Object.entries(plan).flatMap(([group,[,,orders]]) =>
    orders.split(' ').map((order,i)=>[group,i+1,order]));
  assert.deepEqual(pairs.map(p=>[p.group,p.index,p.order]),expected);
  const primary = [];
  for (const p of pairs) {
    assert.equal(p.mode,'timing');
    assert.equal(p.version,pairs[0].version);
    assert.equal(p.arms.map(a=>a.arm).join(''),p.order);
    assert.equal(p.arms.length,2);
    const [n,m] = plan[p.group];
    if (!targets.has(p.group)) {
      const names = fixture(p.group,'synthetic').pick.map(path=>basename(path));
      targets.set(p.group,[names,names.slice(1,4)].map(list=>sha(JSON.stringify(list))));
    }
    const [hash,selected] = targets.get(p.group);
    const pair = { pairId:p.group+'-'+p.index, group:p.group, order:p.order, expectedVisibleSha256:hash };
    for (const a of p.arms) {
      assert(a.complete && a.persisted && a.native);
      assert.equal(a.full,n);
      assert.equal(a.loadPages,Math.ceil(n/1000));
      assert.equal(a.revision,p.arms[0].revision);
      assert.equal(a.selectionExportSha256,selected);
      for (const phase of ['first','warm','rapid']) {
        const t = a[phase];
        const inputs = phase === 'rapid' ? 3 : 1;
        assert.equal(t.inputs,inputs);
        assert.equal(t.visibleSha256,hash);
        assert.deepEqual(t.viewport,pairs[0].arms[0].warm.viewport);
        assert(t.firstCells>0 && t.finalCells===t.firstCells);
        assert(METRICS.every(k=>Number.isFinite(t[k]) && t[k]>0));
        assert(t.listStableMs>=t.firstScreenMs);
        assert.equal(t.published,a.arm==='A');
        assert.equal(t.skipped,a.arm==='A'?0:inputs);
        assert.equal(t.finalPages,a.arm==='A'?Math.ceil(m/500):0);
        if (inputs===1 || a.arm==='B') assert.equal(t.queryCalls,t.finalPages);
        else assert(t.queryCalls>=t.finalPages+2);
        assert.equal(t.nativeRecomputes>0,a.arm==='A');
        assert(t.commits>=1);
      }
      pair['arm'+a.arm] = {
        correct:true, errors:0, visibleSha256:a.warm.visibleSha256, matchCount:m,
        selectionExportSha256:a.selectionExportSha256, queryCalls:a.warm.queryCalls,
        browseResultPublished:a.warm.published, fallbackUsed:false, skippedNativeQuery:!!a.warm.skipped,
        browseResultCleared:!a.warm.published, snapshotComplete:a.complete, persistedVersionMatch:a.persisted,
        metrics:a.warm,
      };
    }
    primary.push(pair);
  }
  const check = evaluatePairedDataset({pairs:primary});
  assert.deepEqual(check.hardFailures,[]);
  const table = [];
  for (const group of Object.keys(plan)) for (const phase of ['first','warm','rapid']) {
    const list = pairs.filter(p=>p.group===group);
    for (const metric of METRICS) {
      const records = list.map(p=>{
        const [a,b] = ['A','B'].map(k=>p.arms.find(a=>a.arm===k)[phase][metric]);
        return {order:p.order,a,b,ms:b-a,pct:100*(b-a)/a};
      });
      for (const order of ['both','AB','BA']) {
        const rows = records.filter(p=>order==='both'||p.order===order);
        const stats = {};
        for (const key of ['a','b','ms','pct']) {
          const xs = rows.map(p=>p[key]).sort((a,b)=>a-b);
          stats[key] = [med(xs),xs[Math.ceil(.95*xs.length)-1]];
        }
        table.push({group,phase,metric,order,...stats,improved:rows.filter(r=>r.ms<0).length,
          n:rows.length, interval:rows.length===6?interval(rows):null});
      }
    }
  }
  return {verdict:check.verdict, primarySignal:check.primarySignal, guardPass:check.guardPass, table};
}
// A checked-in, human-readable view. Decisions always use unrounded inputs.
export function csv(pairs) {
  const rows = ['group,phase,metric,order,n,improved,A_P50,A_P95,B_P50,B_P95,delta_P50,delta_P95,pct_P50,pct_P95,pct_low,pct_high'];
  for (const t of replay(pairs).table) {
    rows.push([t.group,t.phase,t.metric,t.order,t.n,t.improved,
      ...[...t.a,...t.b,...t.ms,...t.pct,...(t.interval ?? [null,null])].map(x=>x?.toFixed(3) ?? '')
    ].join(','));
  }
  return rows.join('\n')+'\n';
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  const [mode,root] = process.argv.slice(2);
  if (mode==='collect') {
    const pairs = readPairs(root);
    assert(pairs.every(p=>p.version && p.version===pairs[0].version));
    replay(pairs);
    // Only the synthetic measurements are portable. Omit local binary identity.
    console.log(JSON.stringify(pairs.map(({version,...p})=>p),null,2));
  } else if (mode==='diagnose') {
    const rows = readDiagnostics(root);
    auditDiagnostics(readPairs(process.argv[4]),rows);
    console.log(JSON.stringify(rows.map(({version,...p})=>p),null,2));
  } else if (mode==='csv') {
    process.stdout.write(csv(JSON.parse(readFileSync(root,'utf8'))));
  } else {
    assert.equal(mode,'replay');
    console.log(JSON.stringify(replay(JSON.parse(readFileSync(root,'utf8')))));
  }
}
