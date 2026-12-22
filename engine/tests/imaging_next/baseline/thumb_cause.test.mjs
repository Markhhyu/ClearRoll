// Real lane logic, deterministic virtual time and mock dependencies. No desktop or device.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import { partition } from './thumb_timeline.mjs';

const read = path => readFileSync(new URL(path,import.meta.url),'utf8');
const source = read('../../../../desktop/src/state/printThumbnails.ts');
const code = stripTypeScriptTypes(source.slice(source.indexOf('interface Ticket')).replace('export function','function'));
const page = read('./subject_page.mjs');
const recorder = Function(page.slice(page.indexOf('function firstFault'),page.indexOf('const faultLog='))+
  '\nreturn firstFault')();

test('P03 source check is stable across a later error and phase change',()=>{
  for(const [i,reason] of ['local transfer','update','runtime','action timeout','generation','trace order',
    'layer','strokes','recipe','geometry','format','readback','old trace'].entries()) {
    const log=recorder(()=>({errorCount:2,recentErrors:[{kind:'console',message:'blob:private'},
      {kind:'pageerror',message:'later'}]}));
    log.enter('D128',7);
    log.enter('O128',1,1);
    assert.throws(()=>log.assert(false,reason));
    log.enter('O128',2,1);
    assert.deepEqual(log.record(Error('later'),'local transfer'),
      {sequence:2,arm:11,phase:1,step:1,fault:i+1,category:i===2?5:0,line:0,source:0});
  }
  const lost=recorder(()=>({errorCount:2,recentErrors:[{kind:'console',message:'blob:private'}]}));
  assert.throws(()=>lost.assert(false,'runtime'));
  assert.equal(lost.record(Error()).category,0);
  const unknown=recorder(()=>{});
  assert.equal(unknown.record(Error('update')).fault,0);
  assert.equal(recorder(()=>{}).record({stack:'at f (http://127.0.0.1/__probe/overlap.js:91:4)'}).line,91);
});

test('actual overlap checks distinguish O128 load failures; trace order precedes duplicate',async()=>{
  const overlapCode=read('./overlap_page.mjs').replace('export async','async');
  for(const fault of [1,2,3,4,5,6,7,8,9,10,11,12,13]) {
    const log=recorder(()=>({errorCount:0,recentErrors:[]}));
    const bytes=new Uint8Array(4);
    const frame={data:bytes,colorSpace:'sRGB',format:fault===11?'rgba8':'rgba16',processedGeometry:{x:0}};
    const side={adjustments:{local:[{id:1}]},geometry:{x:Number(fault===10)},processVersion:2,
      params:{filmStock:'kodak_vision3_50d',printStock:fault===9?'other':'kodak_2393'}};
    let edits=0,tick=0;
    const env={rawMask:bytes,maskWidth:2,framesForTest:{print:frame},recipe:{},
      __thumb:{async drain(){},begin(){}},
      __CLEARROLL_TEST__:{
        getFullSidecar:()=>side,
        updateLocalMask(_,patch) {
          edits++;
          side.adjustments.local[0]={id:1,...patch};
          if(fault===7)side.adjustments.local[0].id=0;
          if(fault===8)side.adjustments.local[0].strokes=[...patch.strokes,{}];
          return fault!==2;
        },
      },
      snap:()=>({recentRenders:[{traceId:'view-1'},{traceId:fault===6?'bad':'view-2',schedule_ms:400}]}),
    };
    const measure=Function('window','performance',overlapCode+
      '\nreturn measure;\n//# sourceURL=http://127.0.0.1/__probe/overlap.js')(env,{now:()=>tick});
    const send=Function('assert','fetch','token',page.slice(page.indexOf('async function send('),
      page.indexOf('const save='))+'\nreturn send')(log.assert,async url=>({ok:fault!==1||!url.endsWith('/check')}),'synthetic');
    const opts={
      overlap:{arms:[['O128',[{points:[[0,0]]}]]],exports:[],reps:2,wire:{thumb:true}},
      route:{reset(){},mark(){},events:()=>[{generation:edits,payload:bytes},
        {generation:edits+Number(fault===5),payload:fault===12?bytes.slice():bytes}]},
      state:()=>({count:edits*2,version:edits,draws:edits,full:true,presented:true,errors:fault===3}),
      delay:async()=>{tick+=fault===4?15000:25},geometry:()=>({x:0}),save:async()=>{},logs:async()=>[],
      assert:log.assert,enter:log.enter,send,
    };
    await assert.rejects(measure(opts));
    const first=log.record(Error('later'));
    assert.equal(first.arm,11);
    assert.equal(first.fault,fault===13?6:fault);
    assert.equal(first.phase,fault===1?2:1);
    assert.equal(first.step,fault===13?2:1);
    assert.equal(first.source,2);
  }
});

const delay=6820300;
async function run(b,where,enable) {
  let tick=0, current, url;
  const events=[], wake=[];
  const stamp=kind=>{
    if(enable)events.push([events.length+1,1,1,current,current,current,current,kind,tick]);
  };
  const s={selection:'p',engineSession:'s',hostState:{phase:'ready'},sidecar:{params:{}},thumbVersion:0};
  const scheduler={current:0,inFlight:false}, frameImages={};
  const deps={
    scheduler,frameImages,THUMB_EDGE:320,GEOMETRY_DEFAULT:{},renderProcessVersion:()=>2,
    performance:{now:()=>tick/1000},sourceGeometryFor:()=>undefined,
    thumbs:{setPrint:(_,value)=>{url=value;stamp('commit')},peekPrint:()=>url},
    hostPort:()=>({renderView:async(sid,tier,q)=>{
      assert.deepEqual([sid,tier,q.long_edge,q.generation],['s','full',320,current]);
      stamp('send');
      await Promise.resolve();
      if(where==='rpc')tick+=delay;
      stamp('receive');
      return current;
    }}),
    makeThumbFromPrint:async image=>{
      stamp('encode');
      await Promise.resolve();
      if(where==='jpeg')tick+=delay;
      stamp('encoded');
      return 'url'+image;
    },
  };
  const create=Function(...Object.keys(deps),code+'\nreturn createPrintThumbnails')(...Object.values(deps));
  const lane=create(()=>s,()=>s.thumbVersion++,()=>true,()=>[2],()=>stamp('drained'));
  assert.equal(lane.snapshot().background,false);
  if(b)lane.begin(true);
  const results=[];
  for(current=1;current<=6;current++) {
    events.length=wake.length=0;
    scheduler.current=current;
    frameImages.print={tier:'full'};
    s.sidecar.adjustments={exposure:current%2?-1:-.75};
    stamp('start');
    tick+=67800;
    stamp('live');
    tick+=593900;
    stamp('full');
    stamp('enqueue');
    stamp('begin');
    const barrier=lane.submit(current,'s');
    assert.equal(barrier===undefined,b);
    assert.equal(lane.idle(),false);
    await barrier;
    for(let i=0;i<10&&!lane.idle();i++)await Promise.resolve();
    const done=lane.read();
    assert.ok(done.fresh && done.url==='url'+current && done.generation===current);
    assert.equal(done.stats.committed,current);
    if(where==='wake') {
      wake.push([tick,tick+delay]);
      tick+=delay;
    }
    stamp('settled');
    if(where==='script')tick+=delay;
    stamp('next');
    if(enable)results.push(structuredClone({events,wake,native:null,overflow:0}));
  }
  return {tick,stats:lane.snapshot(),results};
}

test('six edits in both orders, same endpoints with four distinct synthetic waits',async()=>{
  for(const order of [[false,true],[true,false]])for(const b of order) {
    for(const [where,slot] of [['rpc',1],['jpeg',2],['wake',5],['script',6],['none',-1]]) {
      const [off,on]=await Promise.all([run(b,where,false),run(b,where,true)]);
      assert.deepEqual(off.stats,on.stats);
      assert.equal(off.tick,on.tick);
      assert.equal(on.tick,6*(where==='none'?661700:7482000));
      for(const row of on.results) {
        const result=partition(row);
        assert.equal(result.post,slot<0?0:delay);
        assert.equal(result.remainder,0);
        assert.equal(result.service,null);
        assert.equal(result.late,slot===5?delay:0);
        assert.deepEqual(result.slices,Array.from({length:7},(_,i)=>i===slot?delay:0));
      }
    }
  }
});

test('pre-full work clipped, concurrent timer not summed, service on its own clock',async()=>{
  const [row]=(await run(true,'rpc',true)).results;
  const t=661700;
  const full=row.events.splice(2,1)[0];
  full[8]+=100;
  row.events.splice(5,0,full);
  row.events.forEach((e,i)=>e[0]=i+1);
  row.wake=[[t,t+200]];
  row.native={id:full.slice(1,7),ticks:[10,20,5020,5040,5100,6000,6010]};
  const result=partition(row);
  assert.equal(result.slices[1],delay-100);
  assert.equal(result.overlap,100);
  assert.equal(result.remainder,0);
  assert.deepEqual(result.service,[10,5000,20,60,900,10]);
  for(const breakIt of [
    r=>r.events.pop(),r=>r.events[5][0]++,r=>r.events[6][8]=0,
    r=>r.native.id[0]++,r=>r.native.ticks[2]=7000,r=>r.native.ticks[6]=delay*2,
    r=>r.native.id=Array(6),r=>delete r.native.ticks[3],r=>delete r.events[0][2],
    r=>r.wake.push([t,t+200]),r=>r.overflow++,r=>r.events[3][7]='discard',
    ...[1,2,3,4,5,6].map(j=>r=>r.events[3][j]++),
  ]) {
    const clone=structuredClone(row);
    breakIt(clone);
    assert.throws(()=>partition(clone));
  }
});

test('a concurrent prefetch does not identify queue residence',async()=>{
  const [row]= (await run(true,'rpc',true)).results;
  const id=row.events[0].slice(1,7);
  const queue=[0,1,delay-4,delay-3,delay-2,delay-1,delay];
  const compute=[0,1,2,3,4,delay-1,delay];
  const observed = ticks=>partition({...row,native:{id,ticks}});
  assert.equal(observed(queue).service[1],delay-5);
  assert.equal(observed(compute).service[1],1);
  assert.deepEqual(observed(queue).slices,observed(compute).slices);
  assert.throws(()=>partition({...row,native:{id,ticks:queue,prefetch:delay}}));
});

// Drive the actual full-release and idle callbacks. Control the arrival of
// an old prefetch separately from admission of the next one.
test('400 ms full admission and 1200 ms idle retry while the real lane drains',async()=>{
  const state = name => read('../../../../desktop/src/state/'+name+'.ts');
  const ts=(body,deps,expr)=>Function(...Object.keys(deps),stripTypeScriptTypes(body)+'\nreturn '+expr)
    (...Object.values(deps));
  const app=state('session'), rt=state('sessionRuntime');
  const policy=app.slice(app.indexOf('let waitingForThumbnail'),app.indexOf('function queueImportPreviews'));
  const release=rt.slice(rt.indexOf('async function renderFull('),rt.indexOf('\n  return {',rt.indexOf('function releaseFull')));
  const timers=state('renderScheduler').replace(/^import .*$/m,'').replaceAll('export ','');
  for(const b of [false,true])for(const before of [false,true]) {
    const jobs=new Map(), admitted=[];
    let tick=0, count=0, url, launched=false;
    const scheduler=ts(timers,{
      setTimeout(fn,ms){jobs.set(++count,{fn,at:tick+ms});return count},
      clearTimeout(id){jobs.delete(id)},
    },'renderScheduler');
    async function advance(ms) {
      tick+=ms;
      for(const [id,job] of jobs)if(job.at<=tick) {
        jobs.delete(id);
        job.fn();
      }
      await new Promise(resolve=>setImmediate(resolve));
    }
    const s={selection:'p',engineSession:'s',hostState:{phase:'ready'},sidecar:{params:{}},
      thumbVersion:0,stalePacks:[],imageVersion:0};
    const get=()=>s,frameImages={},thumbs={peekPrint:()=>url,setPrint:(_,v)=>{url=v}};
    const jpeg=Promise.withResolvers();
    const create=Function('scheduler','frameImages','thumbs','sourceGeometryFor','makeThumbFromPrint',
      code+'\nreturn createPrintThumbnails')(scheduler,frameImages,thumbs,()=>undefined,()=>jpeg.promise);
    const printThumbnails=create(get,()=>{},()=>false,()=>[],()=>idle.retry());
    if(b)printThumbnails.begin(true);
    const idle=ts(policy,{get,renderScheduler:scheduler,printThumbnails,thumbs,previewLibraryVisible:false,
      originalInFlight:false,scheduleAdjacentPrefetch:()=>admitted.push(tick)},
      '{arm:resumePreviewsWhenIdle,retry:()=>{if(waitingForThumbnail)resumePreviewsWhenIdle()}}');
    const full=ts(release,{get,renderScheduler:scheduler,printThumbnails,frameImages,profileRefs:()=>[],
      detailedGeneration:-1,foregroundWork:()=>scheduler.foregroundWork(),scheduleLatitudeRefresh:()=>{},
      renderForView:async()=>{launched=true;return {tier:'full'}},platform:()=>({log(){}}),
      set:v=>Object.assign(s,v),resumePreviewsWhenIdle:idle.arm},'renderFull');
    if(before) {idle.arm();await advance(1200)}
    const start=tick;
    scheduler.invalidate();
    scheduler.scheduleFull(gen=>void full(gen));
    await advance(399);
    assert.equal(launched,false);
    await advance(1);
    assert.equal(launched,true);
    assert.equal(scheduler.inFlight,!b);
    await advance(1200);
    await advance(5620);
    assert.equal(printThumbnails.snapshot().active,1);
    assert.deepEqual(admitted,before?[1200]:[]);
    jpeg.resolve('ok');
    await advance(0);
    assert.ok(printThumbnails.read().fresh);
    await advance(1199);
    assert.equal(admitted.length,Number(before));
    await advance(1);
    assert.equal(admitted.at(-1),start+400+6820+1200);
  }
});
