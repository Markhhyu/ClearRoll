// Read-only observer of the stock desktop renderer. No transforms, IPC wrappers,
// queue replacement, cache injection, manual prefetch or forced collection.
const wait=ms=>new Promise(r=>setTimeout(r,ms));
let token, stage=0;
const check=(value,id)=>{if(!value)throw Object.assign(Error(),{id})};
async function send(key,data) {
  const r=await fetch('/__exercise/'+key,{method:'POST',headers:{'X-Probe':token},body:JSON.stringify(data)});
  check(r.ok,1);
  return r;
}
async function until(test,ms=30000){
  const t=performance.now();
  while(!test()){check(performance.now()-t<ms,2);await wait(12)}
}
async function run(){
  await until(()=>window.__CLEARROLL_TEST__);
  const b=window.__CLEARROLL_TEST__;
  token=b.config.dataDir.split('\\').at(-1);
  const {files,arms,nav,root}=await(await send('setup',{})).json();
  const expected=structuredClone(arms);
  const app=await import('/src/state/session.ts');
  const lane=app.printThumbnails;
  const {thumbs}=await import('/src/state/thumbs.ts');
  const {renderScheduler:scheduler}=await import('/src/state/renderScheduler.ts');
  const {frameImages}=await import('/src/state/frames.ts');
  const {getTelemetrySnapshot:snap}=await import('/src/state/telemetry.ts');
  const {newSidecar,encodeSidecar}=await import('/src/shared/sidecar.ts');
  const {hostPort}=await import('/src/ports/host.ts');
  const {platform}=await import('/src/platform/index.ts');
  const get=app.sessionStore.getState;
  check(!!lane===(nav.mode!=='O')&&!window.__thumb,3);
  if(lane){
    check(lane.snapshot().background,4);
    if(nav.mode==='A')lane.begin(false);
  }
  const style=document.createElement('style');
  style.textContent='.canvas-wrap{width:'+(1587/devicePixelRatio)+'px!important;height:'+
    (900/devicePixelRatio)+'px!important;flex:none!important}';
  document.head.appendChild(style);
  b.setSettings({parametersTab:'postDev',railSoloMode:false,previewLongEdge:1080,previewGamut:'srgb',
    recalculateEffectsAfterCrop:false,checkUpdatesOnStartup:false,aiEpPreference:'cpu'});
  await b.waitForHostReady(60000);
  const {packs}=await b.getPacks();
  const models=packs.filter(p=>p.active&&!p.disabled&&p.modelTask==='subject-segmentation');
  check(models.length===1&&models[0].id==='app.spektralab.model.isnet-general-use'&&
    b.config.platform==='tauri'&&b.config.dataDir===root+'\\'+token&&
    (await(await b.getTelemetry()).hostDiagnostics).launch.mock===false&&
    b.getState().hello.api==='vulkan',5);
  const geometry={crop:{x:.10,y:.15,width:.60,height:.60},flipH:false,flipV:false,quarterTurns:0};
  for(const path of files.slice(0,4)){
    const sc=newSidecar(),p=sc.params;
    const params={...p,filmStock:'kodak_vision3_50d',printStock:'kodak_2393',
      autoExposure:false,grainActive:false,filmSeed:12403,halationActive:false,glareActive:false,
      printGrainAmount:0,scanUnsharpAmount:0,scannerLensBlur:0,enlargerLensBlur:1,scanFilm:false,
      contrastMask:{...p.contrastMask,active:false},dateBack:{...p.dateBack,active:false},
      filmEdge:{...p.filmEdge,active:false,seeded:true,cameraSeed:123,frameSeed:12403,frameNumber:1}};
    await platform().sidecarSave(path,encodeSidecar({...sc,params,processVersion:2,geometry,state:'processed'}));
  }
  let error=false;
  app.sessionStore.subscribe(s=>{if(s.lastError)error=true});
  const rows=[],rests=[],local=[];
  const origin=performance.now();
  const now=()=>Math.round(performance.now()-origin);
  const epoch=performance.timeOrigin+origin;
  await send('start',{epoch});
  const healthy=()=>check(!error&&!snap().errorCount&&!get().externalEditConflict,6);
  const url=i=>{
    const entry=thumbs.map.get(files[i]);
    return entry?.print?entry.url:null;
  };
  const digest=async bytes=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)));
  async function step(i,fn,early=false){
    const version=get().imageVersion,prior=snap().renderCount,previous=url(i);
    const t=now();
    let selected=-1,live=-1,full=-1;
    const op=fn();
    await until(()=>{
      healthy();
      const s=get(),tele=snap();
      if(s.selection!==files[i])return false;
      if(selected<0)selected=now();
      if(tele.renderCount<=prior||s.imageVersion<=version)return false;
      const events=tele.recentRenders.slice(prior-tele.renderCount);
      if(live<0&&events.some(e=>e.status==='presented'&&e.tier==='live'))live=now();
      if(!s.engineSession||s.developing||s.redecoding||s.subjectDetecting||
        s.badge!=='full'||events.at(-1)?.status!=='presented'||events.at(-1).tier!=='full')return false;
      if(full<0)full=now();
      return early||(!scheduler.inFlight&&url(i)&&url(i)!==previous&&(!lane||lane.idle()));
    });
    await op;
    const s=get(),p=frameImages.print;
    check(s.selection===files[i]&&s.sidecar.processVersion===2&&p?.format==='rgba16'&&
      p.colorSpace==='sRGB'&&s.sidecar.params.filmSeed===12403&&!s.sidecar.params.grainActive&&
      !s.sidecar.params.filmEdge.active,7);
    const fresh=!!url(i)&&url(i)!==previous;
    if(!early)check(fresh&&(!lane||lane.read().fresh),8);
    rows.push([stage,i,t,selected,live,full,fresh?now():-1,now(),Number(scheduler.inFlight),
      Number(p.reprinted),p.width,p.height,lane?lane.snapshot().active:-1]);
  }
  async function compare(i){
    const p=frameImages.print;
    const blob=await(await fetch(url(i))).blob();
    const bitmap=await createImageBitmap(blob);
    check(blob.type==='image/jpeg'&&Math.max(bitmap.width,bitmap.height)===320,9);
    const c=new OffscreenCanvas(bitmap.width,bitmap.height).getContext('2d');
    c.drawImage(bitmap,0,0);bitmap.close();
    local.push([await digest(p.data),await digest(c.getImageData(0,0,c.canvas.width,c.canvas.height).data)]);
  }
  async function rest(seconds,after){
    const last=rows.at(-1),i=last[1],start=now();
    const landed=frameImages.print,printUrl=url(i),count=snap().renderCount;
    await wait(Math.max(0,last[5]+seconds*1000-now()));
    const end=now();
    healthy();
    check(landed===frameImages.print&&printUrl===url(i)&&count===snap().renderCount&&
      get().selection===files[i]&&!scheduler.inFlight&&(!lane||lane.idle()),10);
    const mem=await hostPort().memoryReport();
    const q=lane?.snapshot();
    if(q)check(!q.errors&&q.stale===q.revoked&&q.active===0&&q.pending===0&&
      q.background===(nav.mode==='B')&&q.detached===(q.background?q.enqueued:0),11);
    await compare(i);
    if(after)await after();
    rests.push([stage,start,end,mem.prefetch.hits,mem.prefetch.misses,mem.prefetch.cache_entries,
      mem.persistent.sessions.length,q?q.committed:-1,q?q.discarded:-1,
      q?q.enqueued:-1,q?q.detached:-1,now()]);
    if(stage<8)await wait(4200);
  }
  b.showModule('develop');
  await wait(4000);
  // First visit and repeat. Group boundaries alone include a fixed rest.
  for(stage=1;stage<=2;stage++){
    for(const i of stage===1?[0,1,2,3]:[0,1,2,3,0]){
      await step(i,()=>rows.length?app.select(files[i]):b.openPaths(files));
    }
    await rest(30);
  }
  stage=3;
  await step(0,()=>b.addLocalMask('subject',{exposure:-.75,feather:.35,invert:false}));
  const layer=()=>get().sidecar.adjustments.local[0];
  let erase;
  await rest(30,async()=>{
  const p=frameImages.print;
  const scale=512/Math.max(p.width,p.height),w=Math.round(p.width*scale),h=Math.round(p.height*scale);
  const mask=await hostPort().maskPreview(get().engineSession,{
    width:w,height:h,layer:layer(),geometry:get().sidecar.geometry,process_version:2,no_film:false});
  check(mask.subjectOutcome?.source==='ai'&&!mask.subjectOutcome.cpu_fallback,12);
  erase=(mask.pixels??mask)[Math.floor(.29*h)*w+Math.floor(.24*w)]>=128;
  });
  const grade=patch=>check(b.updateLocalMask(layer().id,patch),13);
  // Read-only per-point match, including erase polarity. Neither serialize
  // the recipe again nor retain frames when checking the exposure series.
  const matches=(actual,arm)=>actual.length===expected[arm].length&&actual.every((s,i)=>{
    const t=expected[arm][i];
    return s.radius===t.radius&&s.feather===t.feather&&!!s.erase===((i%2===0)===erase)&&
      s.points.length===t.points.length&&s.points.every(([x,y],j)=>x===t.points[j][0]&&y===t.points[j][1]);
  });
  const series=[];
  for(const arm of nav.order){
    stage++;
    const strokes=arms[arm].map((s,i)=>({...s,...((i%2===0)===erase?{erase:true}:{})}));
    for(let j=0;j<5;j++){
      const exposure=j%2?-.75:-1;
      await step(0,()=>grade(j?{exposure}:{exposure,strokes}),j<4);
      check(layer().exposure===exposure&&matches(layer().strokes,arm),14);
    }
    await rest(30);
  }
  stage=7;
  await step(0,()=>grade({exposure:-.75}),true);
  await step(1,()=>app.select(files[1]));
  await step(0,()=>app.select(files[0]));
  check(layer().exposure===-.75,15);
  await rest(60);
  // Separate continuous control. Match the six-step workload in the soak,
  // including waiting for a fresh JPEG before the next action in all modes.
  stage=8;
  for(let cycle=0;cycle<9;cycle++){
    const strokes=arms[nav.order[cycle%3]].map((s,i)=>({...s,...((i%2===0)===erase?{erase:true}:{})}));
    for(let j=0;j<6;j++){
      const exposure=j%2?-.75:-1;
      app.undoBoundary();
      await step(0,()=>grade(j?{exposure}:{exposure,strokes}));
      const current=layer(),actual=current.strokes;
      const code=actual.length===1?0:actual[1].points[0][0]===actual[0].points[0][0]?2:1;
      check(current.exposure===exposure&&matches(actual,nav.order[cycle%3]),17);
      series.push(code);
    }
  }
  await rest(30);
  // Revisit both intermediate photos outside all measured windows.
  const audit=[];
  stage=9;
  for(const i of [1,2]){
    await step(i,()=>app.select(files[i]));
    audit.push(rows.pop());
    await compare(i);
  }
  const tail=(await(await b.getTelemetry()).hostDiagnostics).stderr_tail.join('\n');
  check(!/VK_ERROR_DEVICE_LOST|subject model unavailable|falling back to colour matte|subject provider=(?!cpu)/i.test(tail),16);
  await send('end',{rows,rests,local,audit,series,mode:lane?Number(lane.snapshot().background):-1,
    order:nav.order.map(k=>['S1','D128','O128'].indexOf(k)),stopTime:now()});
  await platform().closeWindow();
}
try{await run()}catch(e){
  if(token)await send('failure',{stage,id:e.id??0,line:Number(/page\.js:(\d+)/.exec(e.stack)?.[1]||0)});
}
