// Injected only in the external test copy of tauriTransport.ts.
// A single outstanding lease. Never write to the snapshot used by the editor.
export function makeLease(invoke, uuid = () => crypto.randomUUID().replaceAll('-', '')) {
  let entry, serial = 0, revision = 0, fallbacks = 0;
  const clear = () => { entry = undefined; ++revision; };
  async function request(args) {
    const {params: p} = args;
    const layers = p.adjustments?.localAdjustments;
    const layer = layers?.[0];
    const strokes = layer?.strokes;
    if (args.method !== 'render_view' || !p.trace_id || p.process_version !== 2 ||
        !['live','full'].includes(p.tier)) return invoke('host_request',args);
    if (layer?.kind !== 'subject' || !Array.isArray(strokes) || !strokes.length ||
        strokes.length > 128 || strokes.reduce((n,s)=>n+(s?.points?.length ?? Infinity),0)>16384) {
      clear();
      return invoke('host_request',args);
    }
    // JSON is the actual stroke wire representation. Compare all bytes, in order.
    const text = JSON.stringify(strokes);
    if (text.length > 1048576 || /[^\x00-\x7f]/.test(text)) {
      clear();
      return invoke('host_request',args);
    }
    const hit = entry && entry.session===p.session && entry.text===text;
    if (!hit) clear();
    const own = revision;
    const lease = hit ? entry : {id:uuid(),serial:++serial,text,session:p.session};
    // Keep the key in place to preserve serde_json preserve_order on restoration.
    const params = hit ? {...p,adjustments:{...p.adjustments,
      localAdjustments:[{...layer,strokes:null},...layers.slice(1)]}} : p;
    try {
      const result = await invoke('wire_view',{...args,params,id:lease.id,serial:lease.serial,register:!hit});
      if (own===revision) entry=lease;
      return result;
    } catch (error) {
      if (own===revision) clear();
      // Only pre-dispatch rejections are safe to retry. Never replay a host error.
      if (error!=='wire_missing' && error!=='wire_disabled' && error!=='Command wire_view not found') throw error;
      ++fallbacks;
      return invoke('host_request',args);
    }
  }
  return {clear,request, fallbackCount:()=>fallbacks};
}

// The experimental driver uses the synchronous Tauri 2.13.1 brownfield POST path.
// Both arms observe the existing request body, never stringify it again for timing.
export function installWire(invoke, page) {
  const original = page.fetch;
  const lengths = new Uint32Array(512), calls = new Uint16Array(512);
  const tags = new Uint8Array(512), bodies = new Array(512), retries=new Array(512);
  let active=0, enabled=false, audit=false, previous=[0,0,0,0,0];
  page.fetch = function(url, init) {
    if (active) {
      const text=init.body;
      lengths[active]+=text.length;
      ++calls[active];
      if (audit) {
        if (calls[active]===1) bodies[active]=text;
        else retries[active]=text;
      }
    }
    return original.call(this,url,init);
  };
  function post(cmd,args) {
    const q=args.params;
    if (args.method!=='render_view' || !q.trace_id) return invoke(cmd,args);
    if(typeof q.trace_id!=='string' || !/^view-[1-9]\d{0,2}$/.test(q.trace_id))
      throw new Error('invalid trace');
    let n=0;
    for(let i=5;i<q.trace_id.length;i++) n=10*n+q.trace_id.charCodeAt(i)-48;
    if(n<=0 || n>=512 || active) throw new Error('trace capacity');
    active=n;
    tags[n]=cmd==='host_request'?0:args.register?1:2;
    try {return invoke(cmd,args)} finally {active=0}
  }
  const lease=makeLease(post);
  page.__wire={
    clear:lease.clear,
    mode(on,inspect=false) {lease.clear(); enabled=on; audit=inspect},
    lose:()=>invoke('wire_snapshot',{reset:true,audit:false}),
    async read(traces,expected) {
      const {counts,bytes,strokes}=await invoke('wire_snapshot',{reset:false,audit});
      if(audit && enabled && JSON.stringify(strokes)!==JSON.stringify(expected))
        throw new Error('receiver mismatch');
      const now=[...counts,lease.fallbackCount()];
      const delta=now.map((x,i)=>x-previous[i]);
      previous=now;
      const wire=traces.map(trace=>{
        const n=Number(trace.slice(5));
        if(trace!=='view-'+n || !calls[n] || calls[n]>2) throw new Error('trace count');
        if(audit) {
          let total=0;
          for(let i=0;i<calls[n];i++) {
            const text=i===0?bodies[n]:retries[n];
            total+=new TextEncoder().encode(text).byteLength;
            const frame=JSON.parse(text);
            const sent=frame.params.adjustments.localAdjustments[0].strokes;
            const ref=calls[n]===2 ? i===0 : tags[n]===2;
            if(frame.params.trace_id!==trace || (ref ? sent!==null || frame.register!==false :
                JSON.stringify(sent)!==JSON.stringify(expected)) ||
                (i===1 && ('id' in frame || 'register' in frame))) throw new Error('unexpected body');
          }
          lengths[n]=total;
        }
        // In the timing run accept only ASCII bodies. UTF-8 and JS lengths coincide
        // iff every code unit is ASCII. Any mismatch with the actual POST fails closed.
        if(lengths[n]!==bytes[n]) throw new Error('byte mismatch');
        bodies[n]=retries[n]=undefined;
        return [calls[n],tags[n],lengths[n],bytes[n]];
      });
      return {delta,wire};
    }
  };
  return args=>{
    if (args.method==='close') lease.clear();
    return enabled ? lease.request(args) : post('host_request',args);
  };
}
