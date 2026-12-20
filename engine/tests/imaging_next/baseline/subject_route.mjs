// Observe the existing Tauri transport. Never change the request or response.
export function observe(transport, backend, bridge, snapshot, gradeRequest, isNeutral, track=false) {
  const pending=new Map();
  let serial=0, lastExport, linearRequests=0;
  const frames=new WeakMap();
  const request=transport.request.bind(transport);
  transport.request=async (method,q,...args)=>{
    if (method==='prepare_linear_view') linearRequests++;
    if (!['render_view','export_frame'].includes(method)) return request(method,q,...args);
    const id=++serial;
    // The overlap run checks the wire against the settled edit outside the timed interval.
    const matches=()=>{
      const a=bridge.getFullSidecar().adjustments;
      const expected=gradeRequest(a,2);
      return transport.kind==='tauri' && q.process_version===2 && !q.no_film && !q.look_lut && a.enabled===true
      && !a.dodgeBurn?.length && isNeutral({...a,local:[]})
      && !q.adjustments?.opticalDodgeBurn
      && JSON.stringify(q.adjustments)===JSON.stringify(expected.adjustments);
    };
    const wire=track ? matches : matches();
    const reply=await request(method,q,...args);
    const r=reply.result;
    const info={id,wire,generation:q.generation,outcome:r.subject_ai,geometry:q.geometry,layers:q.adjustments?.localAdjustments,session:q.session,
      optical:r.optical_dodge_burn?.active===false && r.optical_dodge_burn.uploaded===false && r.optical_dodge_burn.bytes===0
        && r.optical_dodge_burn.ms===0 && r.timings_ms?.optical_dodge_burn===0,
      timing:r.timings_ms,hit:r.print_cached,trace:r.trace_id,
      format:q.format,path:r.path,matched:method==='render_view' ?
        r.process_version===2 && r.generation===q.generation && r.tier===q.tier && q.trace_id===r.trace_id :
        q.color_space==='sRGB' && r.color_space==='sRGB' && r.print_cached===true
        && q.path===r.path && q.long_edge===0 && r.bytes>0 && reply.payload.byteLength===0};
    if(method==='render_view') {
      frames.set(reply.payload,info);
      if(track && info.trace) pending.set(info.trace,{info,payload:reply.payload});
    }
    else lastExport=info;
    return reply;
  };

  function evidence(info, since, event, path) {
    const b=bridge, s=b.getState();
    const t=info?.timing??{};
    const stages=event?.engine_stages_ms;
    const sc=b.getFullSidecar(), current=sc.adjustments.local??[];
    const g=info?.geometry, saved=sc.geometry;
    const ai=info?.outcome;
    const subject=track && current.some(l=>l.kind==='subject');
    const valid=!subject || (ai?.source==='ai' && ai.model==='isnet' && ai.provider?.toLowerCase()==='cpu'
      && ai.requested_ep==='cpu' && ai.cpu_fallback===false
      && (ai.inferred===true ? ai.cache==='none' : ai.inferred===false && ['mask','prediction'].includes(ai.cache)));
    const sameCrop=g?.crop && ['x','y','width','height'].every(k=>g.crop[k]===saved.crop[k]);
    return {
      vulkan:backend?.render_core==='native-vulkan' && backend.api==='vulkan' &&
        s.hello?.api==='vulkan' && s.hdrPreviewActive===false && snapshot().linearDrawCount===0,
      // Canvas also prewarms the interactive viewport during idle SDR. Only a draw is disqualifying.
      prepared:linearRequests,
      wire:valid && (track ? info?.wire() : info?.wire)===true && info.optical && info.session===s.engineSession &&
        !!sameCrop && g.flipH===saved.flipH && !g.flipV && !g.angle && !g.quarterTurns &&
        JSON.stringify(info.layers)===JSON.stringify(current),
      bound:info?.matched===true && info.id>since && (event ?
        (info.format==='rgba16' || (track && event.tier==='live' && info.format==='rgba8'))
        && !!info.trace && event.traceId===info.trace && info.hit===event.reprinted
        && stages?.local_grade===t.local_grade && stages?.local_mask===t.local_mask
        && (info.hit ? stages?.film===0 && stages?.print===0 : stages?.print>0) :
        info.format==='tiff16' && info.path===path && lastExport.id===since+1),
      grade:t.local_grade, mask:t.local_mask, hit:info?.hit,
      cpu:['local_unpack','local_linear','local_encode','local_pack'].map(k=>t[k]??null)
    };
  }
  return {
    mark:()=>serial,
    reset:()=>pending.clear(),
    events:(since,events)=>events.map(event=>{
      const item=pending.get(event.traceId);
      if(!item || pending.size!==events.length) throw new Error('missing trace');
      pending.set(event.traceId,null);
      if(item.info.outcome?.inferred) throw new Error('unexpected inference');
      return {...evidence(item.info,since,event),generation:item.info.generation,payload:item.payload};
    }),
    display:(payload,since,event)=>evidence(frames.get(payload),since,event),
    tiff:(since,path)=>evidence(lastExport,since,null,path),
  };
}
