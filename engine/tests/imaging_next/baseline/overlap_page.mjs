// Imported only inside the opt-in loopback observer. All payloads stay private.
export async function measure({overlap,root,route,send,save,state,logs,delay,geometry,assert,take}) {
  const bridge=window.__CLEARROLL_TEST__;
  const layer=()=>bridge.getFullSidecar().adjustments.local[0];
  const id=layer().id, initial=layer();
  const w=window.maskWidth,h=window.rawMask.length/w;
  const erase=window.rawMask[Math.floor(.29*h)*w+Math.floor(.24*w)]>=128;
  if (overlap.calibrate) {
    await take('R0','refine',{radius:.08,feather:.35,points:[[.22,.28],[.26,.30]]});
    await take('reset','undo');
  }
  const match=(a,b)=>Object.entries(b).every(([k,v])=>
    typeof v==='object' && v!==null ? match(a[k],v) : a[k]===v);
  const digest=async bytes=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)));
  const seen=new Set();
  const wire=overlap.wire;
  let gen=-1;
  const traces=[];
  if(wire?.pipe) {
    const control=(mode,ids=[])=>window.__TAURI_INTERNALS__.invoke('pipe_control',{mode,ids});
    window.__wire={
      mode:(b,a)=>control(Number(b)+2*Number(a)),
      lose:()=>control(3),
      read:async traces=>({pipe:await control(4,traces.map(t=>{
        assert(/^view-[0-9]+$/.test(t),'trace id');
        return Number(t.slice(5));
      }))})
    };
  }
  if(wire) await window.__wire.mode(wire.b,wire.audit);
  const fixed=overlap.lean ? Array.from({length:128},()=>new Array(5)) : null;
  let action=0;
  async function edit(arm, strokes, iteration) {
    const exposure=iteration%2===0 ? -.75 : -1;
    const load=iteration===-1;
    const patch=load?{strokes,exposure}:{exposure};
    const prev=state();
    route.reset();
    const since=route.mark();
    const stamps=[];
    let count=0;
    const observe=fixed && ((key,gen,tier,trace)=>{
      const slot=fixed[count++];
      if(!slot) throw new Error('slot overflow');
      slot[0]=performance.now();slot[1]=key;slot[2]=gen;slot[3]=tier;slot[4]=trace;
    });
    const start=performance.now();
    if(overlap.attribution) window.__at=observe || ((...args)=>stamps.push([performance.now(),...args]));
    assert(bridge.updateLocalMask(id,patch),'update');
    let after;
    for (;;) {
      await delay(25);
      after=state();
      assert(!after.errors && performance.now()-start<15000,'action timeout');
      if(after.version>prev.version && after.draws>prev.draws && after.full && after.presented && !after.busy) break;
    }
    const events=window.snap().recentRenders.slice(prev.count-after.count);
    const observations=route.events(since,events);
    if(wire) {
      const [a,b]=observations;
      assert(observations.length===2 && Number.isSafeInteger(a.generation) &&
        a.generation===b.generation && a.generation>gen,'generation');
      gen=a.generation;
      traces.push(...events.map(e=>e.traceId));
    }
    const frame=window.framesForTest.print;
    const side=bridge.getFullSidecar();
    const expected={...initial,exposure,strokes};
    assert(side.adjustments.local.length===1 && match(layer(),expected)
      && JSON.stringify(layer().strokes)===JSON.stringify(strokes)
      && match(side.params,window.recipe) && side.params.filmStock==='kodak_vision3_50d'
      && side.params.printStock==='kodak_2393' && side.processVersion===2 && !side.noFilm
      && match(side.geometry,geometry(0)) && match(frame.processedGeometry,geometry(0))
      && frame.colorSpace==='sRGB' && frame.format==='rgba16'
      && observations.at(-1).payload===frame.data,'readback');
    const records=[];
    for (const [i,event] of events.entries()) {
      assert(!seen.has(event.traceId),'old trace');
      seen.add(event.traceId);
      const {payload,...path}=observations[i];
      const us=event.status==='presented'? Math.round((event.submitAt-start)*1000) : null;
      records.push({us,path,trace:event.traceId,tier:event.tier,status:event.status,w:event.width,h:event.height,
        format:event.format,hash:await digest(payload)});
    }
    if (load) await send('step.rgba',frame.data);
    const observed=await logs();
    const measured=overlap.attribution ? {action:++action,
      stamps:(fixed?fixed.slice(0,count):stamps).map(([t,...args])=>[Math.round((t-start)*1000),...args])} : {};
    if(fixed) measured.host=events.map(e=>{
      const s=e.engine_stages_ms;
      return [e.engine_ms,s.local_mask,s.local_grade,s.view,s.pack,s.readback].map(x=>Math.round(x*1000));
    });
    if(overlap.attribution) delete window.__at;
    if(wire && iteration>=overlap.reps+1 && (iteration-overlap.reps-1)%2===0) {
      measured.receipt=await window.__wire.read(traces.splice(0),strokes);
    }
    await save('step',{arm,iteration,prev,after,records,observed,layer:load?layer():null,erase,...measured});
    await send('check',{label:'step'});
  }

  for (const [arm,template] of overlap.arms) {
    const strokes=template.map((stroke,i)=>({...stroke,...((i%2===0)===erase?{erase:true}:{})}));
    for(let i=-1;i<overlap.reps+2;i++) await edit(arm,strokes,i);
    if (wire?.roundtrip && arm==='O128') {
      await window.__wire.mode(true,true);
      for(let offset=0;offset<6;offset++) {
        if(offset===2) await window.__wire.lose();
        if(offset===4) await window.__wire.mode(false,true);
        await edit(arm,strokes,overlap.reps+2+offset);
      }
    }
    if(overlap.exports.includes(arm)) {
      const dir=root+'\\'+arm;
      await send('prepare',{label:arm});
      const prior=route.mark();
      const exported=await bridge.exportCurrent({
        dir,format:'tiff',bitDepth:16,colorSpace:'sRGB',longEdge:0,instantFrame:false,existing:'overwrite'
      });
      assert(exported.kind==='written','export');
      await send('export',{label:arm,path:exported.path});
      await save(arm,{path:route.tiff(prior,exported.path),observed:await logs()});
      await send('check',{label:arm});
    }
  }
}
