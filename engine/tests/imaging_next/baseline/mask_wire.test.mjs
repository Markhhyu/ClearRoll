import assert from 'node:assert/strict';
import test from 'node:test';
import {makeLease} from './mask_wire.mjs';

const sample=()=>({method:'render_view',params:{
  session:'first',process_version:2,tier:'live',trace_id:'view-1',generation:3,
  geometry:{crop:[0,0,1,1]},adjustments:{localAdjustments:[{
    kind:'subject',exposure:-1,strokes:[false,true].map(erase=>({
      points:[[.111111,.2],[.3,.4],[.2,.5],[.1,.2]],radius:.022,feather:1,erase
    }))}]}
}});
const layer=a=>a.params.adjustments.localAdjustments[0];
const pen=a=>layer(a).strokes[0];

function harness() {
  let current;
  const kinds=[];
  // Independent receiver oracle. Round trip actual JSON, including order.
  const bridge=makeLease(async(cmd,data)=>{
    const args=JSON.parse(JSON.stringify(data));
    const {id,serial,register,...rest}=args;
    if(cmd==='host_request') kinds.push('inline');
    else if(register) {
      kinds.push('register');
      current={id,serial,session:args.params.session,points:structuredClone(layer(args).strokes)};
    } else {
      kinds.push('hit');
      assert.equal(layer(args).strokes,null);
      if(current?.id!==id || current.serial!==serial || current.session!==args.params.session) throw 'wire_missing';
      layer(args).strokes=structuredClone(current.points);
    }
    return rest;
  });
  return {bridge,kinds,drop:()=>{current=null},async run(v,k) {
    const json=JSON.stringify(v);
    const result=await bridge.request(v);
    assert.equal(JSON.stringify(result),json);
    assert.equal(JSON.stringify(v),json);
    assert.equal(kinds.at(-1),k);
  }};
}

test('identity, ordering, undo, clearing, session and geometry',async()=>{
  const h=harness(), v=sample();
  await h.run(v,'register');
  for(const change of [
    a=>pen(a).points[0][0]=.111112, a=>pen(a).radius=.024, a=>pen(a).feather=.5,
    a=>pen(a).erase=true,a=>layer(a).strokes.reverse(),a=>pen(a).points.reverse(),
    a=>a.params.session='second'
  ]) {
    const changed=structuredClone(v); change(changed);
    for(const item of [changed,v,changed,v]) {
      await h.run(item,'register');
      await h.run(item,'hit');
    }
  }
  const empty=sample();layer(empty).strokes=[];
  await h.run(empty,'inline');
  await h.run(v,'register');
  v.params.geometry={flipH:true,quarterTurns:1};
  Object.assign(layer(v),{contrast:5,feather:.2,invert:true,exposure:-.75,enabled:false,opacity:.7,clarity:.2});
  layer(v).components=[{kind:'subject',strokes:layer(sample()).strokes}];
  v.params.adjustments.opticalDodgeBurn=[layer(sample())];
  v.params.adjustments.localAdjustments.push({kind:'radial'}, {kind:'brush',strokes:[]});
  await h.run(v,'hit');
  for(const method of ['export_frame','mask_preview','render_proof','prepare_linear_view','render_view']) {
    const q=sample(); q.method=method;delete q.params.trace_id;
    await h.run(q,'inline');
  }
  await h.run(v,'hit');
  h.drop();
  await h.run(v,'inline');
  assert.equal(h.bridge.fallbackCount(),1);
  await h.run(v,'register');
});

test('budget bypass and replacement',async()=>{
  const h=harness(),v=sample();
  pen(v).points=Array(4096).fill([.1,.3]);
  await h.run(v,'register');
  await h.run(v,'hit');
  layer(v).strokes=Array(128).fill(pen(v));
  await h.run(v,'inline');
  for(let i=0;i<10;i++){
    const q=sample();pen(q).radius=.01+i*.01; await h.run(q,'register');
  }
  await h.run(sample(),'register');
});

test('out-of-order responses cannot rebind the frontend',async()=>{
  const queue=[];
  const h=makeLease((cmd,q)=>new Promise(r=>queue.push({q,r})));
  const a=sample(),b=sample();pen(b).points[0][0]=.121111;
  const first=h.request(a), second=h.request(b);
  queue[1].r(2); await second;queue[0].r(1);await first;
  const third=h.request(b);
  assert.equal(queue[2].q.id,queue[1].q.id);
  assert.equal(queue[2].q.register,false);
  h.clear();queue[2].r(3);await third;
  const fourth=h.request(b);
  assert.equal(queue[3].q.register,true);
  queue[3].r(4);await fourth;
});

test('bounded retry before dispatch only',async()=>{
  for(const e of ['wire_missing','Command wire_view not found','bad_request','timeout','cancelled']) {
    const sent=[];
    const h=makeLease(async cmd=>{sent.push(cmd);throw e});
    await assert.rejects(h.request(sample()),reason=>reason===e);
    assert.deepEqual(sent,e==='wire_missing'||e.startsWith('Command')?
      ['wire_view','host_request']:['wire_view']);
  }
});
