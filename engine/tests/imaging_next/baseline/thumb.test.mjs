// Compile the actual transformed functions with isolated, controllable dependencies.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { stripTypeScriptTypes } from 'node:module';
import { transform } from './thumb_overlay.mjs';
import { lane } from './thumb_lane.mjs';

function source(name) {
  const path = '/src/state/'+name+'.ts';
  // Exercise the pinned #372 overlay against the original blocking code only.
  const ref='1d90a0d76b9693590c23c1a2d98a7ba436492b8b:desktop'+path;
  return transform(execFileSync('git',['show',ref],{cwd:import.meta.dirname,encoding:'utf8'}),path);
}
const session=source('session'), runtime=source('sessionRuntime');
const scheduler=source('renderScheduler');
function compile(src,start,end,env,name) {
  const code=src.slice(src.indexOf(start),src.indexOf(end,src.indexOf(start)));
  return Function(...Object.keys(env),stripTypeScriptTypes(code)+'\nreturn '+name)(...Object.values(env));
}
const turn=()=>new Promise(resolve=>setImmediate(resolve));

function fixture(b=true, {tiny=false,detail=false}={}) {
  let version=0, latitude=0, resumed=0;
  const s={selection:'p',engineSession:'one',sidecar:{},stalePacks:[],thumbVersion:0,imageVersion:0,
    nativeSize:tiny?{width:1,height:1}:null};
  const rs={current:1,inFlight:false};
  const frames={}, commits=[], revoked=[], views=[], encodes=[], errors=[], stale=[];
  const common={get:()=>s,set:p=>Object.assign(s,p),renderScheduler:rs,frameImages:frames};
  const refresh=compile(session,'async function refreshThumb(', '// ----',{
    ...common,hostViews:()=>true,hostPort:()=>({renderView(sid,tier,q){
      assert.equal(q.long_edge,320); assert.equal(q.format,'rgba8');
      const d=Promise.withResolvers(); views.push(d);return d.promise;
    }}),THUMB_EDGE:320, GEOMETRY_DEFAULT:{},renderProcessVersion:()=>2,
    hostProcessVersions:()=>[],sourceGeometryFor:()=>null,
    makeThumbFromPrint:()=>{const d=Promise.withResolvers();encodes.push(d);return d.promise;},
    thumbs:{setPrint:(p,url)=>commits.push([p,url])},URL:{revokeObjectURL:url=>revoked.push(url)},
    get thumbLane(){return {current:t=>l.current(t),stale:()=>l.stale(),revoked:()=>l.revoked()};}
  },'refreshThumb');
  const l=lane({get:common.get,scheduler:rs,refresh,lookup:()=>commits.at(-1)?.[1],blocked:x=>x.blocked});
  l.begin(b);
  let hold;
  const full=compile(runtime,'async function renderFull(', '\n  return {\n    requestPrint,',{
    ...common,window:{__thumb:l},refreshThumb:l.submit,profileRefs:()=>[],detailedGeneration:detail?1:-1,
    scheduleLatitudeRefresh:()=>latitude++,previewEdge:()=>2,foregroundWork:()=>{},
    renderForView:()=>hold?.promise ?? Promise.resolve({tier:'full'}), platform:()=>({log(){}}),
    resumePreviewsWhenIdle:()=>{assert.equal(rs.inFlight,false);resumed++;},
    finishRender:(_,status)=>stale.push(status),noteError:e=>errors.push(e),t:String,
    requestPrint:()=>{},pendingPrintOpts:{},printScheduledAt:0
  },'renderFull');
  if(tiny || detail) frames.print={tier:'full'};
  return {l,rs,s,views,encodes,revoked,commits,errors,stale,hold:()=>hold=Promise.withResolvers(),
    full:()=>full(rs.current),edit:()=>{rs.current++;l.cancel();version++;return !rs.inFlight;},
    counts:()=>[latitude,resumed,version]};
}

test('source pins and original 400 ms scheduler',()=>{
  assert.match(scheduler,/FULL_DELAY_MS = 400;/);
  assert.match(scheduler,/run\(gen\);\s*}, FULL_DELAY_MS\);/);
  assert.equal(runtime.match(/if \(window.__thumb.detached\)/g).length,3);
  assert.throws(()=>transform('','/src/state/session.ts'));
});

for(const b of [false,true]) for(const stage of ['views','encodes']) {
  test('synthetic 550 ms delayed '+stage+' '+(b?'B':'A'),async t=>{
    t.mock.timers.enable({apis:['setTimeout']});
    const f=fixture(b);
    const old=f.full(); await turn();
    if(stage==='encodes'){f.views[0].resolve({}); await turn();}
    setTimeout(()=>f[stage][0].resolve('old'),550);
    t.mock.timers.tick(10);
    assert.equal(f.edit(),b);
    let next;
    if(b) next=f.full();
    await turn();
    assert.equal(f.s.imageVersion,b?2:1);
    assert.equal(f.l.idle(),false);
    t.mock.timers.tick(540); await old; await turn();
    if(!b) next=f.full();
    await turn();
    assert.deepEqual(f.revoked,stage==='views'?[]:['old']);
    assert.equal(f.views.length,2);
    f.views[1].resolve({}); await turn(); f.encodes.at(-1).resolve('new');
    await next; await turn();
    assert.equal(f.l.idle(),true);
    assert.deepEqual(f.commits,[['p','new']]);
    assert.deepEqual(f.counts(),[2,2,1]);
    assert.equal(f.l.read().fresh,true);
    assert.deepEqual(f.errors,[]);
  });
}

test('ten superseding edits, bounded tickets, newest only',async()=>{
  const f=fixture();
  await f.full();
  for(let i=0;i<10;i++) {assert.ok(f.edit());await f.full();}
  assert.equal(f.views.length,1);
  f.views[0].resolve({}); await turn();
  assert.equal(f.views.length,2);
  f.views[1].resolve({}); await turn(); f.encodes[0].resolve('undo');await f.l.drain();
  const {stats,delta}=f.l.read();
  assert.deepEqual([stats.peak,stats.waiting,stats.merged,stats.discarded,delta],[1,1,9,10,1]);
});

for(const change of [{selection:'q'},{engineSession:'two'},{blocked:true}]) {
  test('invalidate '+Object.keys(change)[0],async()=>{
    const f=fixture();
    await f.full(); f.views[0].resolve({}); await turn();
    Object.assign(f.s,change); f.encodes[0].resolve('old'); await f.l.drain();
    assert.deepEqual(f.revoked,['old']);
    assert.equal(f.s.thumbVersion,0);
  });
}

test('stale full never enqueues',async()=>{
  const f=fixture(), deferred=f.hold(), full=f.full();
  assert.equal(f.s.imageVersion,0); f.edit(); deferred.resolve({}); await full;
  assert.deepEqual(f.stale,['stale']);assert.equal(f.views.length,0);
});

for(const kind of ['tiny','detail','normal']) test('release after failures '+kind,async()=>{
  const f=fixture(true,{[kind]:true});
  for(const result of ['host','encode','null','ok']) {
    await f.full(); const d=f.views.at(-1);
    if(result==='host') d.reject(Error());
    else {
      d.resolve({});await turn();const url=f.encodes.at(-1);
      if(result==='encode') url.reject(Error()); else url.resolve(result==='ok'?'ok':null);
    }
    await f.l.drain();
  }
  assert.deepEqual(f.errors,[]);
  assert.equal(f.l.read().stats.errors,3);
  assert.deepEqual(f.commits,[['p','ok']]);
});
