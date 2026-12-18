import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { readFileSync, mkdtempSync, rmSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { plan, fixture } from './fixture.mjs';
import { fresh } from './instance.mjs';
import { auditDiagnostics, csv, interval, replay } from './report.mjs';
import { checkPageChain, resources, verifyTrace } from './verify.mjs';

test('a late apply or an unobserved IPC invalidates even a fast correct-looking frame',()=>{
  const input = ['pick','reject','pick'].map((flag,t)=>({flag,t}));
  const events = input.flatMap((_,gen)=>[
    {gen,seq:2*gen,type:'refresh',arm:'B',eligible:true,shortcut:true,t:gen},
    {gen,seq:2*gen+1,type:'applied',mode:'memory',t:gen},
  ]);
  events.push({type:'recompute',mode:'memory'});
  const trace = {input,events,calls:[],ipcCount:0,
    elapsed:{ firstScreenMs:40,listStableMs:40,backgroundDrainMs:5 },
    state:{ filters:{flag:'pick'},catalogIsPersisted:true,supportsNative:true,browseResult:null },
    first:{seen:5},stable:{seen:5},frameGaps:[16],long:null};
  const verify = () => verifyTrace(trace,'B',{},true,true);
  assert.equal(verify().skipped,3);
  trace.ipcCount = 1;
  assert.throws(verify,/observed IPC count/);
  trace.ipcCount = 0;
  events[1].seq = 7;
  assert.throws(verify,/late apply/);
});

test('exact independent counts, clustering and source order', () => {
  for (const [group,[n,m]] of Object.entries(plan)) {
    const {all, pick, reject} = fixture(group,'synthetic');
    assert.equal(all.length,n);
    assert.equal(new Set([...pick,...reject]).size,n);
    assert.equal(pick.length,m);
    const start = group === 'cluster' ? 20000 : Math.floor(n/m/2);
    const spacing = group === 'cluster' ? 1 : n/m;
    assert(pick.every((path,i)=>path===all[start+i*spacing]));
  }
});

test('refuses reused directories and existing synthetic markers', () => {
  const temp = mkdtempSync(join(tmpdir(),'browse-test-'));
  try {
    assert.throws(()=>fresh(temp),{code:'EEXIST'});
    const sub = fresh(join(temp,'sub'));
    assert(existsSync(join(sub,'.synthetic')));
    assert.throws(()=>fresh(sub),{code:'EEXIST'});
  } finally {
    rmSync(temp,{recursive:true});
  }
});

test('cursor, terminal page and sqlite path are obligatory',()=>{
  const paths = Array.from({length:501},(_,i)=>String(i));
  const pages = [
    {index:1,after:null,count:500,nextCursor:'499',adapter:'sqlite'},
    {index:2,after:'499',count:1,nextCursor:null,adapter:'sqlite'},
  ];
  checkPageChain(pages,paths);
  checkPageChain([{...pages[0],count:0,nextCursor:null}],[]);
  for (const change of [{after:'500'},{count:0},{adapter:'json'},{nextCursor:'499'}]) {
    assert.throws(()=>checkPageChain([pages[0],{...pages[1],...change}],paths));
  }
  assert.throws(()=>checkPageChain(pages.slice(0,1),paths));
});

test('independent order strata remain balanced in every bootstrap draw',()=>{
  const rows = Array.from({length:6},(_,i)=>({order:i%2?'BA':'AB',pct:i%2?10:-6}));
  assert.deepEqual(interval(rows),[2,2]);
  assert.throws(()=>interval(rows.slice(1)));
});

test('unmatched processes never create a fake IO or CPU delta',()=>{
  const a = { role:'app',cpuMs:2,readBytes:300,rss:100,private:90 };
  const b = {...a, cpuMs:3,readBytes:400};
  const result = resources({1:a,2:a},{2:b,3:b});
  assert.equal(result.changed,2);
  assert.equal(result.totals.app.cpuMs,1);
  assert.equal(result.totals.app.readBytes,100);
});

test('portable measurements must be complete and fail closed on silent fallback',()=>{
  const pairs = JSON.parse(readFileSync(new URL('pairs.json',import.meta.url)));
  const result = replay(pairs);
  assert.equal(csv(pairs),readFileSync(new URL('summary.csv',import.meta.url),'utf8').replaceAll('\r\n','\n'));
  const diagnostics = JSON.parse(readFileSync(new URL('diagnostics.json',import.meta.url)));
  auditDiagnostics(pairs,diagnostics);
  const extra = JSON.parse(readFileSync(new URL('extra-primary.json',import.meta.url)));
  auditDiagnostics(pairs,[extra,...diagnostics.slice(1)]);
  diagnostics[0].arms[0].staleResponses = 0;
  assert.throws(()=>auditDiagnostics(pairs,diagnostics));
  assert.equal(result.table.length,108);
  for (const mutate of [
    p => p.pop(),
    p => {p[0].arms[0].warm.queryCalls = 0;},
    p => {p[0].arms[1].rapid.skipped = 0;},
    p => {p[0].arms[0].persisted = false;},
    p => {p[0].arms[0].first.visibleSha256 = p[6].arms[0].first.visibleSha256;},
  ]) {
    const copy = structuredClone(pairs);
    mutate(copy);
    assert.throws(()=>replay(copy));
  }
});
