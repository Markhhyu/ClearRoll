// Synthetic WebView only, after the last timed/validated action. Never returns images.
export async function controls(source,assert,pipe=false) {
  const {host}=await import('/src/host/client.ts');
  const {sessionStore}=await import('/src/state/session.ts');
  const {previewParams,cachedDisplayDescriptor}=await import('/src/state/displayRecipe.ts');
  const {displayCacheKey}=await import('/src/state/displayCache.ts');
  const {gradeRequest}=await import('/src/shared/adjustments.ts');
  const {GEOMETRY_DEFAULT}=await import('/src/shared/geometry.ts');
  const {tauriTransport}=await import('/src/host/tauriTransport.ts');
  const {unpackHostReply}=await import('/src/host/frameReply.ts');
  const state=sessionStore.getState(), transport=tauriTransport();
  const side=state.sidecar;
  const q={session:state.engineSession,tier:'full',cache_display_frame:false,
    generation:500,display:'srgb',format:'rgba16',long_edge:160,process_version:2,
    geometry:side.geometry,source_geometry:GEOMETRY_DEFAULT,...gradeRequest(side.adjustments,2)};
  const invoke=window.__TAURI_INTERNALS__.invoke;
  const method='render_view';
  if(pipe) await window.__wire.mode(true,true);
  const local=x=>x.adjustments.localAdjustments[0];
  let serial=200, count=0;
  const key=()=>displayCacheKey(cachedDisplayDescriptor('print',sessionStore.getState()));
  const firstKey=await key();
  assert(/^[a-f0-9]{64}$/.test(firstKey),'cache key');
  const equal=(a,b)=>a.length===b.length && a.every((v,i)=>v===b[i]);
  const reference=async params=>unpackHostReply(method,await invoke('host_request',{method,params}));
  async function compare(params,thumbnail=false) {
    const args=structuredClone(params);
    if (!thumbnail) args.trace_id='view-'+(++serial);
    const before=JSON.stringify(args);
    // Untraced controls always take the original encoder, including under concurrent requests.
    const a=await reference(pipe?{...args,trace_id:undefined}:args);
    const b=await transport.request(method,args);
    if(pipe && !thumbnail){
      const {pipe:[[writes,kind,,,audit]]}=await window.__wire.read([args.trace_id]);
      const fallback=args.adjustments.localAdjustments.length!==1 || !local(args).strokes.length;
      assert(writes===1 && audit===1 && (fallback?kind===3:kind===1||kind===2),'control route');
    }
    assert(a.payload.length>0 && equal(a.payload,b.payload) && b.result.generation===args.generation
      && before===JSON.stringify(args),'synthetic pixels '+count);
    count++;
    return b.payload;
  }
  const base=await compare(q);
  const thumb={...q,geometry:GEOMETRY_DEFAULT,format:'rgba8',long_edge:320};
  await compare(thumb,true);
  for(const patch of [{exposure:-.75},{contrast:20},{feather:.45},{invert:true},{opacity:.7},
    {enabled:false},{clarity:15}]) {
    const x=structuredClone(q); Object.assign(local(x),patch); await compare(x);
  }
  for(const patch of [{quarterTurns:1},{angle:2},{flipH:true},{flipV:true},
    {crop:{x:.18,y:.1,width:.65,height:.65}}]) {
    await compare({...q,geometry:{...q.geometry,...patch}});
  }
  const strokes=x=>local(x).strokes;
  for(const change of [
    s=>s[63].points[31][0]+=.000001, s=>s[63].points[31][0]+=.0001,
    s=>s[63].radius=.024,s=>s[63].feather=.5,s=>s[63].erase=!s[63].erase,
    s=>s[127].points=[[.2,.25],[.25,.32],[.21,.37],[.24,.3]],
    s=>s[127].points=[[.2,.25],[.21,.37],[.25,.32],[.24,.3]],
  ]) {
    const x=structuredClone(q);change(strokes(x));await compare(x);await compare(x);
  }
  const swap=structuredClone(q);
  strokes(swap).reverse();
  const reversed=await compare(swap);
  assert(!equal(base,reversed),'non-commutative control');
  const empty=structuredClone(q);local(empty).strokes=[];
  for(const v of [q,swap,empty,q]) await compare(v);
  const max=structuredClone(q);
  local(max).strokes=[{...strokes(max)[0],points:Array.from({length:4096},(_,i)=>[.2+i/1e6,.4])}];
  await compare(max);await compare(max);
  const combined=structuredClone(q);
  combined.adjustments.localAdjustments.push(...['radial','linear','brush'].map(kind=>
    ({...local(q),kind,strokes:kind==='brush'?strokes(q).slice(0,1):undefined})));
  await compare(combined);
  await Promise.all([compare({...q,tier:'live',format:'rgba8'}),compare(swap),compare(thumb,true)]);
  const other=await host().open(source,previewParams(state,side.params),null,2);
  assert(other.session!==q.session,'session switch');
  for(const x of [q,swap]) await compare({...x,session:other.session});
  await host().close(other.session);
  assert(equal(base,await compare(q)) && firstKey===await key(),'return');
  if(pipe) return count;
  const inline=structuredClone(q);
  inline.trace_id='view-480';
  for(const mutate of [s=>s.push(s[0]),s=>s[0].points=Array(4097).fill([0,0]),
    s=>s[0].points[0][0]=1.01,s=>s[0].points[0][0]=NaN,s=>s[0].radius=0,s=>s[0].erase=1]) {
    const params=structuredClone(inline);
    mutate(strokes(params));
    let rejected=false;
    try {await invoke('wire_view',{method,params,id:'a'.repeat(32),serial:999,register:true})}
    catch(e){rejected=e==='bad_request'}
    assert(rejected,'malformed');
  }
  return count;
}
