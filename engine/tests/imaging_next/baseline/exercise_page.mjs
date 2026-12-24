// Loaded only on the exercise loopback. No paths, buffers or digests in reports.
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const now=()=>performance.now();
let stage=0, faults=0, token, before=0;
window.addEventListener('error',()=>faults++);
window.addEventListener('unhandledrejection',()=>faults++);
const check=(condition,id,...numbers)=>{
  if(!condition) throw Object.assign(Error('gate'),{id,numbers:numbers.filter(Number.isFinite)});
};
async function send(key,data) {
  const r=await fetch('/__exercise/'+key,{method:'POST',headers:{'X-Probe':token},body:JSON.stringify(data)});
  check(r.ok,1);
  return r;
}
async function until(test,id,timeout=15000,step=10){
  const start=now();
  while(!test()){
    check(now()-start<timeout,id,now()-start);
    await delay(step);
  }
}
const digest=async bytes=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))).join('.');
const frame=()=>new Promise(r=>requestAnimationFrame(r));

async function run() {
  await until(()=>window.__CLEARROLL_TEST__,2,60000,100);
  const b=window.__CLEARROLL_TEST__;
  token=b.config.dataDir.split('\\').at(-1);
  const {root,files,arms,soak,synthetic,sync}=await (await send('setup',{})).json();
  const session=await import('/src/state/session.ts');
  const {printThumbnails:lane,sessionStore:store}=session;
  const {thumbs}=await import('/src/state/thumbs.ts');
  const {frameImages}=await import('/src/state/frames.ts');
  const {renderScheduler:clock}=await import('/src/state/renderScheduler.ts');
  const {displayMemoryCacheStatus}=await import('/src/state/displayCache.ts');
  const {getTelemetrySnapshot:snap}=await import('/src/state/telemetry.ts');
  const {previewParams}=await import('/src/state/displayRecipe.ts');
  const {sourceGeometryFor,resolveFilmEdgeParams}=await import('/src/shared/filmEdge.ts');
  const {settingsStore}=await import('/src/state/settings.ts');
  const {hostPort}=await import('/src/ports/host.ts');
  const {platform}=await import('/src/platform/index.ts');
  const lib=await import('/src/state/library.ts');
  const {catalogPort}=await import('/src/ports/catalog.ts');
  const library=lib.libraryStore.getState;
  const get=store.getState;
  const style=document.createElement('style');
  style.textContent='.canvas-wrap{width:'+(1587/devicePixelRatio)+'px!important;height:'+
    (900/devicePixelRatio)+'px!important;flex:none!important}';
  document.head.appendChild(style);
  b.setSettings({parametersTab:'postDev',railSoloMode:false,previewLongEdge:1080,previewGamut:'srgb',
    recalculateEffectsAfterCrop:false,checkUpdatesOnStartup:false});
  await b.waitForHostReady(60000);
  const {packs}=await b.getPacks();
  const models=packs.filter(p=>p.active&&!p.disabled&&p.modelTask==='subject-segmentation');
  check(models.length===1&&models[0].id==='app.spektralab.model.isnet-general-use' &&
    b.config.platform==='tauri' && b.config.dataDir===root+'\\'+token &&
    (await (await b.getTelemetry()).hostDiagnostics).launch.mock===false && !settingsStore.getState().checkUpdatesOnStartup &&
    settingsStore.getState().aiEpPreference==='cpu' && !lane.snapshot().background &&
    !window.__thumb && b.getState().hello.api==='vulkan',3);
  const metrics={edits:0,switches:0,history:0,library:0,drags:0,comparisons:0,overlap:0,
    requests:0,embedded:0,cold:0,reads:0,concurrent:0,discards:0,maxReads:0,maxEmbedded:0,
    edgePeak:0,edgeChannels:0,edgeTransitions:0,hits:0,prefetch:0,readOverlap:0,fulls:0,globalWrites:0,guard:0,observed:0,wrong:0,aborted:0,urls:0,releases:0};
  let pending=0, embedded=0, activeMeasurement=false;
  const latencies=[], drags=[], visited=new Set();
  const watch=(obj,key,kind,eligible)=>{
    const original=obj[key];
    obj[key]=async function(...args){
      if(!eligible(...args))return original.apply(this,args);
      if(kind===0){
        if(clock.inFlight||lane.snapshot().active)metrics.readOverlap++;
        metrics.reads++;metrics.maxReads=Math.max(metrics.maxReads,++pending)}
      if(kind===1){metrics.embedded++;metrics.maxEmbedded=Math.max(metrics.maxEmbedded,++embedded)}
      try{return await original.apply(this,args)}
      finally{if(kind===0)pending--;if(kind===1)embedded--}
    };
  };
  // Observe real port calls. No delayed replies, fake rendering or alternate URLs.
  watch(catalogPort(),'thumbRead',0,()=>true);
  watch(hostPort(),'thumbnail',1,(_path,edge)=>edge===320);
  const rendered=new WeakMap();
  const originalPrefetch=hostPort().prefetch;
  if(originalPrefetch)hostPort().prefetch=async function(...args){
    const result=await originalPrefetch.apply(this,args);
    metrics.prefetch++;
    return result;
  };
  const port=hostPort(), render=port.renderView;
  port.renderView=function(sid,tier,q){
    const path=get().selection;
    if(pending&&(q.trace_id||q.long_edge===320))metrics.readOverlap++;
    if(q.trace_id&&tier==='full')metrics.fulls++;
    if(q.long_edge===320)metrics.requests++;
    const result=render.call(this,sid,tier,q);
    if(q.trace_id)result.then(image=>rendered.set(image,{sid,path,gen:q.generation}),()=>{});
    return result;
  };
  window.__drawWitness=image=>{
    const key=rendered.get(image);
    metrics.observed++;
    if(!key||key.sid!==get().engineSession||key.path!==get().selection||key.gen!==clock.current||
       image!==frameImages.print)metrics.wrong++;
  };
  const waiting=()=>get().developing||get().redecoding||get().subjectDetecting;
  const {t:translate}=await import('/src/i18n/index.ts');
  const cause=[];
  store.subscribe((s,p)=>{
    if(!s.lastError||s.lastError===p.lastError||cause.length)return;
    const code=['session.render','session.fullRender','session.whiteBalance','session.exposureMeter',
      'sidecarPersistence.savingSettings','session.checkingPinnedProfiles','session.process'].findIndex(
      k=>s.lastError.startsWith(translate(k)+':'));
    cause.push(stage,Number(s.externalEditConflict),code+1,
      [/timeout|timed out|超时/i,/cancel|superseded|取消/i,/session|会话/i,/alloc|memory|内存/i,
       /device.lost/i,/busy|denied|access|occupied|占用|拒绝/i,/invalid|无效/i].findIndex(r=>r.test(s.lastError))+1);
  });
  const healthy=()=>check(!cause.length&&!faults&&!get().lastError&&!snap().errorCount&&!lane.snapshot().errors&&!metrics.wrong,4,
    faults,Number(!!get().lastError),snap().errorCount,lane.snapshot().errors,metrics.wrong,...cause);
  let lastAction=0,maxGap=0;
  const act=()=>{
    if(activeMeasurement&&lastAction)maxGap=Math.max(maxGap,now()-lastAction);
    lastAction=now();
  };
  const finished=()=>!waiting()&&get().badge==='full'&&snap().recentRenders.at(-1)?.status==='presented';
  const drain=async()=>{
    const start=now();
    await until(()=>{healthy();return lane.idle()&&finished()&&lane.read().fresh},5);
    const t=lane.read();
    check(t.generation===clock.current&&t.url===thumbs.peekPrint(get().selection)&&
      t.stats.stale===t.stats.revoked&&t.stats.peak<=1&&t.stats.waiting<=1,6);
    return now()-start;
  };
  const settle=async (prev,path=get().selection)=>{
    await until(()=>{healthy();return get().selection===path&&get().engineSession&&
      get().imageVersion>prev&&finished()&&lane.idle()&&lane.read().fresh},7,30000);
    visited.add(path);
    await drain();
  };
  const stable=v=>JSON.stringify(v,(_k,x)=>x&&typeof x==='object'&&!Array.isArray(x)
    ?Object.fromEntries(Object.keys(x).sort().map(k=>[k,x[k]])):x);
  const change=(x,y)=>{
    const lhs=JSON.parse(x),rhs=JSON.parse(y);
    const keys=['filmEdge','dateBack','filmSeed','exposure','local','crop','lens','raw','autoExposure'];
    return lhs.flatMap((a,i)=>typeof a==='object'?Object.keys({...a,...rhs[i]}).filter(k=>
      stable(a[k])!==stable(rhs[i][k])).map(k=>100*(i+1)+keys.indexOf(k)+1):[Number(a!==rhs[i])]);
  };
  const reference=async()=>{
    const t=lane.read(), s=get(), p=frameImages.print;
    const seen=rendered.get(p);
    check(seen?.sid===s.engineSession&&seen.path===s.selection&&seen.gen===clock.current&&
      snap().recentRenders.at(-1).status==='presented',27);
    check(t.fresh&&t.generation===clock.current&&t.url===thumbs.peekPrint(s.selection)&&
      thumbs.isFilmCanvas(s.selection)===!!sourceGeometryFor(s.sidecar.params,s.sidecar.geometry,s.gate,s.sidecar.noFilm),8);
    const blob=await(await fetch(t.url)).blob(), bytes=new Uint8Array(await blob.arrayBuffer());
    check(blob.type==='image/jpeg'&&bytes[0]===255&&bytes[1]===216&&bytes.at(-2)===255&&bytes.at(-1)===217,9);
    const bitmap=await createImageBitmap(blob);
    let jpeg;
    try {
      const {width:w,height:h}=bitmap;
      const ctx=new OffscreenCanvas(w,h).getContext('2d');
      ctx.drawImage(bitmap,0,0);
      const pixels=ctx.getImageData(0,0,w,h).data;
      const n=thumbs.isFilmCanvas(s.selection)?p:s.nativeSize;
      check(Math.max(w,h)===320&&Math.min(w,h)>0&&pixels.some((x,i)=>x!==pixels[i%4])&&
        Math.abs(w*n.height-h*n.width)<=Math.max(n.width,n.height),10);
      jpeg=await digest(pixels);
    }finally{bitmap.close()}
    check(p===frameImages.print&&get().selection===s.selection&&s.badge==='full'&&
      p.data.length>0&&s.sidecar.processVersion===2&&p.format==='rgba16'&&p.colorSpace==='sRGB'&&t.generation===clock.current,11);
    // The desktop recalculates derived imprint fields before each request.
    // Bind both the effective sidecar and the actual (unresolved) wire values.
    const sc=s.sidecar;
    const resolved=resolveFilmEdgeParams(sc.params,sc.geometry,s.metadata,s.catalog,s.nativeSize);
    check(!sc.params.dateBack.active&&stable({...sc.params,dateBack:resolved.dateBack})===stable(resolved)
      &&stable(previewParams(s,sc.params))===stable(previewParams(s,resolved)),28);
    return [s.selection,stable([resolved,sc.adjustments,sc.geometry,sc.noFilm,previewParams(s,sc.params)]),
      p.width,p.height,await digest(p.data),jpeg];
  };
  const closeSegment=()=>{
    const q=lane.snapshot();
    check(q.errors===0&&q.stale===q.revoked&&q.enqueued===q.committed+q.discarded&&q.active===0&&q.pending===0,12);
    metrics.discards+=q.discarded;metrics.urls+=q.stale;metrics.releases+=q.revoked;
  };
  const compare=async label=>{
    const expected=await reference();
    const hit=Number(frameImages.print.reprinted);
    closeSegment();
    lane.begin(false);
    const prev=get().imageVersion;
    await session.requestPrint();
    await settle(prev);
    const actual=await reference();
    check(lane.snapshot().detached===0&&actual.every((v,i)=>v===expected[i]),13,label,
      ...expected.map((v,i)=>Number(v!==actual[i])),hit,Number(frameImages.print.reprinted),
      Number(frameImages.print.format==='rgba16'),...change(expected[1],actual[1]));
    metrics.comparisons++;
    closeSegment();
    lane.begin(true);
    const again=get().imageVersion;
    await session.requestPrint();
    await settle(again);
    const round=await reference();
    check(round.every((v,i)=>v===expected[i]),14,label);
    return expected;
  };
  const geometry={crop:{x:.10,y:.15,width:.60,height:.60},flipH:false,flipV:false,quarterTurns:0};
  const patch={autoExposure:false,grainActive:false,filmSeed:12403,halationActive:false,
    glareActive:false,printGrainAmount:0,scanUnsharpAmount:0,scannerLensBlur:0,enlargerLensBlur:1,
    scanFilm:false,contrastMask:{active:false},dateBack:{active:false},filmEdge:{active:false}};
  const layer=()=>get().sidecar.adjustments.local?.[0];
  const grade=ev=>{session.undoBoundary();session.setAdjustments(a=>({...a,exposure:ev}))};
  const local=(ev,arm)=>{
    session.undoBoundary();
    check(b.updateLocalMask(layer().id,{exposure:ev,...(arm?{strokes:arms[arm]}:{})}),15);
  };
  async function edit(fn,early=false,timed=false){
    const prior=snap(),start=now(), count=lane.snapshot().started,version=get().imageVersion;
    act();
    fn();
    if(early){
      await until(()=>{healthy();return lane.snapshot().started>count&&lane.snapshot().active===1},16,15000,1);
      metrics.overlap++;
      return;
    }
    if(timed)await until(()=>{healthy();return finished()&&get().imageVersion>version&&snap().renderCount>prior.renderCount},17);
    await settle(version);
    if(timed){
      const events=snap().recentRenders.slice(prior.renderCount-snap().renderCount);
      check(events.length===2&&events.every(e=>e.status==='presented')&&events[0].tier==='live'&&
        events[1].tier==='full'&&events[1].schedule_ms>=398,18,events.length);
      latencies.push([Math.round(start-before),...events.map(e=>Math.round((e.submitAt-start)*1000))]);
      check(latencies.at(-1).every(Number.isFinite),19);
    }
    metrics.edits++;
  }
  const freshEV=()=>get().sidecar.adjustments.exposure>.1?-.35:.45;
  const open=port.open;
  port.open=async function(...args){
    const response=await open.apply(this,args);
    if(response.timings_ms?.prefetch_hit)metrics.hits++;
    return response;
  };
  async function select(i) {
    stage=90+i;
    const prev=get().imageVersion,sid=get().engineSession;
    act();
    await session.select(files[i]);
    await settle(prev,files[i]);
    check(sid!==get().engineSession,20);
    metrics.switches++;
  }
  async function drag(reverse){
    stage=20;
    b.setSettings({parametersTab:'postDev'});
    const selector='[data-testid="adj-exposure"] .scrub';
    const disclosure=document.querySelector('[data-section="exposure2"] .disclosure');
    if(disclosure?.getAttribute('aria-expanded')==='false')disclosure.click();
    await until(()=>document.querySelector(selector)?.getBoundingClientRect().width,21);
    const el=document.querySelector(selector);
    el.scrollIntoView({block:'center'});
    await frame();await frame();
    const r=el.getBoundingClientRect();
    check(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest(selector)===el,22,
      innerWidth,innerHeight,r.x,r.y,r.width,r.height);
    const initial=await reference();
    const v=get().imageVersion, queued=lane.snapshot().enqueued,fulls=metrics.fulls;
    let down=0,up=0,released=0,moves=0,turns=0,sign=0,last,updates=0,commits=0,linear=0,frames=0;
    let running=true;
    const raf=()=>{if(running){if(down&&!up){frames++;if(session.linearGradeActive())linear++}requestAnimationFrame(raf)}};
    const event=e=>{
      if(!e.isTrusted)return;
      if(e.type==='pointerdown'){down=now();last=e.clientX}
      if(e.type==='pointermove'&&down&&!up&&e.buttons){
        const d=Math.sign(e.clientX-last);
        if(sign&&d&&sign!==d)turns++;
        if(d)sign=d;
        moves++;last=e.clientX;
      }
      if(e.type==='pointerup'){up=now();released=e.clientX;act()}
    };
    const keys=['pointerdown','pointermove','pointerup'];
    keys.forEach(k=>window.addEventListener(k,event,true));
    const stop=store.subscribe((s,p)=>{
      if(s.sidecar.adjustments.exposure!==p.sidecar.adjustments.exposure){
        if(up)commits++;else if(down)updates++;
      }
      if(down&&!up){
        if(moves)metrics.globalWrites++;
        if(lane.snapshot().enqueued>queued||metrics.fulls>fulls)metrics.guard++;
      }
    });
    const writes=metrics.globalWrites;
    raf();act();
    await send('pointer',{rect:r.toJSON(),width:innerWidth,height:innerHeight,reverse});
    await until(()=>up,23,3000);
    running=false;stop();keys.forEach(k=>window.removeEventListener(k,event,true));
    const expected=-3+(last-r.left)*6/r.width,actual=get().sidecar.adjustments.exposure;
    const row=[Math.round(up-down),moves,turns,frames,linear,updates,commits,Math.round(Math.abs(expected-actual)*1e8)];
    drags.push(row);
    check(released===last&&frames>0&&down&&moves>=30&&turns>=1&&up-down>=500&&up-down<=1200&&updates<=frames+2&&
      (linear?metrics.globalWrites===writes&&updates===0&&commits===1:updates>0&&commits<=1)&&Math.abs(expected-actual)<1e-6&&
      !metrics.guard,24,...row);
    await settle(v);
    check(metrics.fulls===fulls+1&&lane.snapshot().enqueued===queued+1&&snap().recentRenders.at(-1).schedule_ms>=398,25);
    const final=await reference();
    check(final[4]!==initial[4]&&final[5]!==initial[5],26);
    metrics.drags++;
    metrics.edits++;
  }

  async function gallery(cold=false){
    stage=40;
    const current=get().selection;
    const strip=document.querySelector('.filmstrip-cells');
    check(strip&&strip.scrollWidth>strip.clientWidth,41,strip?.scrollWidth,strip?.clientWidth);
    const v=get().imageVersion;
    act();
    strip.scrollLeft=strip.scrollWidth;
    await until(()=>strip.scrollLeft>0,42);
    await frame();
    act();
    grade(freshEV());
    strip.scrollLeft=0;
    await settle(v);
    if(cold){
      // Small import groups use the real foreground host, never an extra pool.
      await until(()=>metrics.embedded>0,43);
      for(let i=0;i<files.length;i+=6){
        await lib.importPaths(files.slice(i,i+6));
        check(!library().error&&!library().failures.length,44,i);
      }
    }
    const oldReads=metrics.reads,oldConcurrent=metrics.concurrent,overlap=metrics.readOverlap,
      sid=get().engineSession,prefetch=metrics.prefetch;
    // Evict only in-memory catalog JPEGs in the isolated test store. Real
    // catalog reads, viewport scheduling, scroll virtualization and IPC follow.
    lib.libraryStore.setState({thumbs:{}});
    lib.selectOnly(current);
    const start=get().imageVersion;
    act();
    grade(freshEV());
    b.showModule('library');
    const grid=()=>document.querySelector('[data-testid=library-grid]');
    await until(()=>grid()?.scrollHeight>grid()?.clientHeight&&metrics.reads>oldReads,45);
    const g=grid();
    for (const ratio of [1,.3,.8,0]){
      act();
      g.scrollTop=ratio*g.scrollHeight;
      await frame();
      await frame();
      if(lane.snapshot().active||clock.inFlight||get().imageVersion===start||get().badge!=='full')metrics.concurrent++;
    }
    await until(()=>!pending&&Object.keys(library().thumbs).length>0,46);
    check(!library().error&&metrics.reads>oldReads&&metrics.maxReads<=3&&metrics.maxEmbedded<=2,47);
    act();
    await lib.openSelection([current],current);
    await until(()=>!library().open&&get().selection===current&&get().imageVersion>start,48);
    await drain();
    await until(()=>!thumbs.snapshot().paused&&!thumbs.snapshot().running&&!thumbs.snapshot().queued,49);
    await until(()=>metrics.prefetch>prefetch,59);
    check(get().engineSession===sid&&thumbs.peekPrint(current)===lane.read().url&&
      metrics.concurrent>oldConcurrent&&metrics.readOverlap>overlap,50,
      Number(get().engineSession===sid),metrics.concurrent-oldConcurrent,metrics.readOverlap-overlap);
    if(cold)metrics.cold++;
    metrics.library++;
    metrics.edits+=2;
  }
  async function undoRedo(){
    stage=30;
    const old=get().sidecar.adjustments.exposure, next=freshEV();
    const stale=lane.snapshot().discarded;
    await edit(()=>grade(next),true);
    await edit(()=>session.undo(),true);
    check(get().sidecar.adjustments.exposure===old,31);
    await edit(()=>session.redo());
    check(get().sidecar.adjustments.exposure===next&&lane.snapshot().discarded>=stale+2,32);
    metrics.history+=2;
  }
  async function switchBack(){
    stage=50;
    const photo=get().selection,ev=freshEV(),sid=get().engineSession;
    await edit(()=>grade(ev),true);
    act();
    stage=501;
    const opening=session.select(files[1]);
    await session.select(photo);
    await opening;
    await drain();
    check(get().selection===photo&&get().engineSession===sid&&get().sidecar.adjustments.exposure===ev,51);
    metrics.aborted++;
    stage=502;
    await edit(()=>grade(-ev),true);
    act();
    stage=503;
    const inB=session.select(files[1]);
    await until(()=>get().selection===files[1],52);
    const prev=get().imageVersion;
    act();
    stage=504;
    await Promise.all([inB,session.select(photo)]);
    await settle(prev,photo);
    check(get().engineSession!==sid&&Math.abs(get().sidecar.adjustments.exposure+ev)<1e-8,53);
    metrics.switches+=2;
  }
  async function sequence(i,calibration){
    await drag(i%2);
    if(calibration)await compare(1);
    await switchBack();
    if(calibration)await compare(2);
    await undoRedo();
    if(calibration){
      const redo=await compare(3);
      await edit(()=>session.undo());
      const undone=await compare(12);
      check(undone[4]!==redo[4]&&undone[5]!==redo[5],81);
      await edit(()=>session.redo());
      const redone=await compare(13);
      check(redo.every((a,i)=>a===redone[i]),82);
    }
    await gallery(calibration);
    if(calibration)await compare(4);
    for(const n of [1,2,3,0])await select(n);
    check(!!layer(),54);
  }

  stage=10;
  b.showModule('develop');
  await b.openPaths(files);
  b.zoomToFit();
  await settle(-1,files[0]);
  const startup=lane.read();
  check(!startup.b&&startup.stats.committed>0&&!startup.stats.detached&&
    !startup.stats.overlaps&&!startup.stats.waiting&&startup.fresh,83);
  // After rollback, exercise B only by explicit research opt-in.
  lane.begin(true);
  await send('start',{});
  stage=11;
  const prev=get().imageVersion;
  b.beginGesture();
  b.setProcessVersion(2);
  b.selectFilmStock('kodak_vision3_50d');
  b.selectPrintStock('kodak_2393');
  b.setParams(patch);
  b.setGeometry(geometry);
  b.applyCrop();
  await settle(prev);
  // Open the other three dedicated copies with the same PV2 recipe and
  // crop. Never transfer the subject, metadata or history between photos.
  const {newSidecar,encodeSidecar}=await import('/src/shared/sidecar.ts');
  for(const path of files.slice(1,4)){
    const fresh=newSidecar();
    const params={...get().sidecar.params,dateBack:fresh.params.dateBack,filmEdge:fresh.params.filmEdge};
    await platform().sidecarSave(path,encodeSidecar({...fresh,params,processVersion:2,geometry,state:'processed'}));
  }
  await edit(()=>b.addLocalMask('subject',{exposure:-1,feather:.35,invert:false}));
  await (async()=>{
    const print=frameImages.print;
    const scale=512/Math.max(print.width,print.height);
    const width=Math.round(print.width*scale),height=Math.round(print.height*scale);
    const mask=await hostPort().maskPreview(get().engineSession,{
      width,height,layer:layer(),geometry:get().sidecar.geometry,process_version:2,no_film:false,
    });
    check(mask.subjectOutcome?.source==='ai'&&!mask.subjectOutcome.cpu_fallback,58);
    const erase=(mask.pixels??mask)[Math.floor(.29*height)*width+Math.floor(.24*width)]>=128;
    for(const strokes of Object.values(arms))strokes.forEach((stroke,i)=>{
      if((i%2===0)===erase)stroke.erase=true;
    });
  })();
  await edit(()=>local(-.75,'O128'));
  await until(()=>!thumbs.snapshot().paused&&metrics.embedded>0,55);
  const diagnostics=async()=>{
    const tail=(await (await b.getTelemetry()).hostDiagnostics).stderr_tail.join('\n');
    check(!/VK_ERROR_DEVICE_LOST|subject model unavailable|falling back to colour matte|subject provider=(?!cpu)/i.test(tail),56);
    return (tail.match(/subject provider=cpu/ig)||[]).length;
  };
  check(await diagnostics()>0,57);
  await sequence(0,true);
  stage=60;
  const ev=get().sidecar.adjustments.exposure;
  await edit(()=>grade(ev+.2),true);
  await edit(()=>grade(ev));
  await compare(5);
  const index=get().undo.length;
  await edit(()=>grade(ev+.15));
  await edit(()=>grade(ev+.25),true);
  await edit(()=>session.historyJump(index));
  check(get().sidecar.adjustments.exposure===ev,61);
  await compare(6);
  session.undoBoundary();
  await edit(()=>session.toggleNoFilm(),true);
  check(get().sidecar.noFilm,62);
  await edit(()=>session.undo());
  check(!get().sidecar.noFilm,63);
  await compare(7);
  await edit(()=>b.setGeometry({...geometry,quarterTurns:1,flipH:true}));
  await compare(8);
  await edit(()=>b.setGeometry(geometry));
  await compare(9);
  // Activation rebuilds the negative. Compare equal cache states across
  // both modes, and separately quantify any cold vs cached difference.
  const edge=get().sidecar.params.filmEdge;
  const fixed={...edge,active:true,format:'135',seeded:true,cameraSeed:123,frameSeed:12403,frameNumber:1};
  const edgeRefs=[];
  for(const background of [true,false,true]){
    closeSegment();
    lane.begin(background);
    await edit(()=>b.setParams({filmEdge:fixed}));
    check(thumbs.isFilmCanvas(get().selection)&&!frameImages.print.reprinted,65);
    const bytes=frameImages.print.data;
    const cold=await reference();
    const v=get().imageVersion;
    await session.requestPrint();
    await settle(v);
    const cached=await reference();
    check(cold.slice(0,4).every((v,i)=>v===cached[i])&&frameImages.print.reprinted&&cold[5]===cached[5]&&
      lane.snapshot().detached===2*Number(background),67);
    const words=d=>new Uint16Array(d.buffer,d.byteOffset,d.byteLength/2);
    const a=words(bytes),u=words(frameImages.print.data);
    check(a.length===u.length,68);
    let peak=0,channels=0;
    for(let i=0;i<a.length;i++)if(a[i]!==u[i]){
      peak=Math.max(peak,Math.abs(a[i]-u[i]));channels++;
    }
    const evidence=[...cold,...cached,peak,channels];
    if(edgeRefs.length){
      check(evidence.every((v,i)=>v===edgeRefs[i]),69,...evidence.map((v,i)=>Number(v!==edgeRefs[i])));
      metrics.comparisons+=2;
    }else edgeRefs.push(...evidence);
    metrics.edgePeak=peak;
    metrics.edgeChannels=channels;
    metrics.edgeTransitions++;
    await edit(()=>b.setParams({filmEdge:edge}));
    check(!thumbs.isFilmCanvas(get().selection),66);
  }
  await compare(11);
  const already=await reference();
  for(const arm of ['S1','D128','O128']){
    await edit(()=>local(-1,arm));
    await edit(()=>local(-.75));
  }
  const last=await reference();
  check(already[4]===last[4]&&already[5]===last[5],64);
  const cal={...metrics,dragsEvidence:drags.slice()};
  const summary=()=>({metrics,drags,cal,maxGap:Math.round(maxGap),faults});
  await send('cycle',summary());

  async function quiet(){
    stage=70;
    await drain();
    const drainMs=Math.max(0,lane.read().completedAt-snap().recentRenders.at(-1).submitAt);
    check(Number.isFinite(drainMs)&&drainMs<15000,75);
    await until(()=>!thumbs.snapshot().paused&&!thumbs.snapshot().running&&!thumbs.snapshot().queued&&!pending,71);
    // Exclude the same fixed cooldown at every checkpoint. Never force GC,
    // select a minimum sample, or count background prefetch time as edits.
    await delay(5000);
    await drain();
    await reference();
    await diagnostics();
    const memory=await hostPort().memoryReport();
    check(memory.persistent.sessions.length===1,72,memory.persistent.sessions.length);
    const snapLane=lane.snapshot();
    check(snapLane.background===!sync&&snapLane.detached===(sync?0:snapLane.enqueued),76);
    const cache=thumbs.snapshot();
    const display=displayMemoryCacheStatus();
    check(!cache.paused&&!cache.running&&!cache.queued&&!pending&&!embedded&&cache.prints<=visited.size&&display.bytes<=134217728&&Object.keys(library().thumbs).length<=192,73);
    check(!snapLane.errors&&snapLane.stale===snapLane.revoked&&lane.idle()&&lane.read().fresh,74);
    return {...(sync?{blocking:[Number(snapLane.background),snapLane.enqueued,snapLane.detached]}:{}),
      drain_ms:Math.round(drainMs*10)/10,host_active_sessions:memory.persistent.sessions.length,
      pool_mib:memory.total_bytes/1048576,prefetch_mib:memory.prefetch.cache_bytes/1048576,
      display_cache_mib:display.bytes/1048576,library_thumbs:Object.keys(library().thumbs).length,
      js_heap_mib:performance.memory?.usedJSHeapSize/1048576||null,live_print_urls:cache.prints,
      visited_photos:visited.size,blobs:cache.blobs,stale_urls:snapLane.stale,revoked_urls:snapLane.revoked,
      active_peak:snapLane.peak,pending_peak:snapLane.waiting,lane_errors:snapLane.errors,
      idle_after_drain:lane.idle(),queue:cache.queued,active:snapLane.active,pending:snapLane.pending,
      stale_presentations:metrics.wrong,submitted:snapLane.enqueued,completed:snapLane.committed,
      started:snapLane.started,discarded:snapLane.discarded};
  }
  let cycles=0;
  const work=async()=>{
    stage=80;
    const arm=['S1','D128','O128'][cycles++%3];
    await edit(()=>local(-1,arm),false,true);
    for(let j=0;j<5;j++)await edit(()=>local(j%2?-1:-.75),false,true);
  };
  if(sync){
    // The calibration round always checks both paths. Hold the same-build
    // blocking control from before warm-up through the last checkpoint.
    closeSegment();
    lane.begin(false);
    const v=get().imageVersion;
    await session.requestPrint();
    await settle(v);
  }
  const warmStart=now();
  before=warmStart;
  let warmCycles=0;
  do {
    if(soak)await sequence(++warmCycles,false);
    await work();
  }while(soak&&(now()-warmStart<300000||warmCycles<3));
  const first=await quiet();
  const warmup={duration_s:(now()-warmStart)/1000,cycles:warmCycles,drained:true};
  latencies.length=drags.length=0;
  Object.keys(metrics).forEach(k=>{metrics[k]=0});
  await send('point',{...first,t_s:0,active_s:0,warmup});
  activeMeasurement=true;before=now();
  let active=0;
  for(let k=1;k<=(soak?12:1);k++){
    lastAction=0;
    const start=now();
    await sequence(k,false);
    for(let n=0;n<(soak?2:0);n++)await undoRedo();
    do{await work()}while(soak&&now()-start<300000);
    maxGap=Math.max(maxGap,now()-lastAction);
    active+=now()-start;
    const checkpoint=await quiet();
    await send('point',{...checkpoint,t_s:(now()-before)/1000,active_s:active/1000,...summary(),latencies:latencies.splice(0)});
  }
  activeMeasurement=false;
  healthy();
  await send('end',{...summary(),active_s:active/1000,wall_s:(now()-before)/1000});
  await platform().closeWindow();
}
try{await run()}catch(e){
  const line=Number(/page\.js:(\d+)/.exec(e.stack)?.[1]||0);
  if(token)await send('failure',{stage,line,id:e.id??0,numbers:e.numbers??[]});
}
