// Runs inside the test WebView only. No images or diagnostics go to console.
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
// Keep the first failed check, even if later cleanup fails. A missing witness
// is unknown. Never persist an exception, stack, URL or arbitrary label.
function firstFault(snapshot) {
  const reasons=['local transfer','update','runtime','action timeout','generation','trace order',
    'layer','strokes','recipe','geometry','format','readback','old trace','missing trace',
    'unexpected inference','desktop drain','final thumb','encoded','thumb content','export'];
  let first, sequence=0, arm=0, phase=0, step=0;
  function enter(name,kind,iteration=0) {
    arm=['S1','D4','O4','D16','O16','D32','O32','D64','O64','D128','O128'].indexOf(name)+1;
    phase=kind;
    step=iteration;
    sequence++;
  }
  function record(error,reason) {
    if(first)return first;
    const stack=String(error?.stack??'');
    const route=/\/__probe\/route\.js:(\d+)/.exec(stack);
    if(route && !reason && ['missing trace','unexpected inference'].includes(error.message))reason=error.message;
    const fault=reasons.indexOf(reason)+1;
    const site=route??/\/__probe\/overlap\.js:(\d+)/.exec(stack);
    const line=Number(site?.[1]??/\/__probe\/probe\.js:(\d+)/.exec(stack)?.[1]??0);
    let category=0;
    if(fault===3)try {
      const t=snapshot();
      // An evicted prefix makes even the first visible runtime error ambiguous.
      const e=t.errorCount===t.recentErrors.length&&t.recentErrors[0];
      if(e)category=/ResizeObserver loop/.test(e.message)?4:
        /revoked|blob:/.test(e.message)?5:/maximum update depth/i.test(e.message)?6:
        ['pageerror','console','unhandledrejection'].indexOf(e.kind)+1;
    }catch{ /* no diagnostic */ }
    return first=Object.freeze({sequence,arm,phase,step,fault,category,line,source:route?3:site?2:line?1:0});
  }
  function assert(condition,reason) {
    if(condition)return;
    const error=new Error(reason);
    record(error,reason);
    throw error;
  }
  return {assert,enter,record};
}
const faultLog=firstFault(()=>window.snap());
const {assert}=faultLog;
const call=(fn,arg)=>fn(arg);
let stage='boot';
for(let i=0;i<600&&!window.__CLEARROLL_TEST__;i++) await delay(100);
const token=window.__CLEARROLL_TEST__.config.dataDir.split('\\').at(-1);
async function send(key,value) {
  let response;
  try {
    response=await fetch('/__probe/'+key,{method:'POST',headers:{'X-Probe':token},
      body:value instanceof Uint8Array ? value : JSON.stringify(value)});
  } catch(error) {
    faultLog.record(error,'local transfer');
    throw error;
  }
  assert(response.ok,'local transfer');
  return response;
}
const save=(key,value)=>send(key+'.json',value);
const {root,source,cold,stroke,synthetic,paired,gpu,overlap}=await (await send('setup',{})).json();
const state = () => call(() => {
  const s = window.__CLEARROLL_TEST__.getState();
  const t = window.snap();
  const last = t.recentRenders.at(-1);
  return { version:s.imageVersion, draws:t.canvasDrawCount, count:t.renderCount,
    errors:t.errorCount, dropped:t.staleDrops, presented:last?.status === 'presented',
    busy:s.developing || s.redecoding || s.subjectDetecting,
    full:s.badge === 'full', tier:s.print?.tier, hit:s.print?.reprinted,
    ready:!!s.engineSession, mock:s.hello?.api !== 'vulkan' };
});
async function settle(prev) {
  const until = Date.now() + 120000;
  await call(v => window.__CLEARROLL_TEST__.waitForRender(v,120000), prev.version);
  while (Date.now() < until) {
    const a = await state();
    await save('last', a);
    if (a.full && !a.busy && a.presented && a.version > prev.version && a.draws > prev.draws) {
      await delay(400);
      const b = await state();
      if (a.version === b.version && a.count === b.count && !b.busy) return b;
    }
    await delay(100);
  }
  throw new Error('settle');
}
let route;

const action = (op, arg) => call(([op,arg]) => {
  const b = window.__CLEARROLL_TEST__;
  // beginGesture pushes a snapshot and clears redo. Only start edits with it.
  if (op!=='undo' && op!=='redo') b.beginGesture();
  const layers = () => b.getFullSidecar().adjustments[gpu?'local':'dodgeBurn'] ?? [];
  const add=gpu?b.addLocalMask:b.addDodgeBurnLayer;
  const update=gpu?b.updateLocalMask:b.updateDodgeBurnLayer;
  const exposure=gpu?'exposure':'ev';
  const brush = () => layers().find(l => l.kind === 'brush').id;
  const subject = {[exposure]:-1, feather:0.35, invert:false};
  if (op === 'setup') {
    b.setProcessVersion(2);
    b.selectFilmStock('kodak_vision3_50d');
    b.selectPrintStock('kodak_2393');
    b.setParams(window.recipe);
    if (arg.subject) add('subject',subject);
    if (arg.stroke) add('brush',{[exposure]:1.5, radius:.08, feather:.35, strokes:[arg.stroke]});
    b.setGeometry(arg.geo); b.applyCrop();
  } else if (op === 'geometry') { b.setGeometry(arg); b.applyCrop(); }
  else if (op === 'add') add('subject',subject);
  else if (op === 'prepare') update(brush(),{radius:.08, feather:.35, [exposure]:1.5});
  else if (op === 'refine') {
    const w=window.maskWidth, h=window.rawMask.length/w;
    const erase=window.rawMask[Math.floor(.29*h)*w+Math.floor(.24*w)]>=128;
    update(layers()[0].id,{strokes:[{...arg,erase}]});
  } else if (op==='remove') (gpu?b.removeLocalMask:b.removeDodgeBurnLayer)(brush());
  else if (op === 'edit') update(brush(),{[exposure]:.75});
  else if (op === 'repeat') update(brush(),{name:'Repeat'});
  else if (op === 'combine') add('brush',{[exposure]:1.5,radius:.08,feather:.35,strokes:[arg]});
  else if(gpu && op==='clearDodgeBurn') b.clearLocalMasks();
  else b[op]();
},[op,arg]);

async function boot() {
  stage='bridge';
  const valid = await call(async dir=>{
    const b=window.__CLEARROLL_TEST__;
    const {settingsStore}=await import('/src/state/settings.ts');
    window.snap=(await import('/src/state/telemetry.ts')).getTelemetrySnapshot;
    window.framesForTest=(await import('/src/state/frames.ts')).frameImages;
    window.port=(await import('/src/ports/host.ts')).hostPort();
    b.setSettings({parametersTab:'masks',railSoloMode:false,previewLongEdge:1080,previewGamut:'srgb',
      recalculateEffectsAfterCrop:false,checkUpdatesOnStartup:false});
    await b.waitForHostReady(60000);
    const {packs}=await b.getPacks();
    const models=packs.filter(p=>p.active&&!p.disabled&&p.modelTask==='subject-segmentation');
    const telemetry=await b.getTelemetry();
    const cfg=settingsStore.getState();
    window.recipe={autoExposure:false,grainActive:false,filmSeed:12403,halationActive:false,
      glareActive:false,printGrainAmount:0,scanUnsharpAmount:0,scannerLensBlur:0,enlargerLensBlur:1,
      scanFilm:false,contrastMask:{active:false},dateBack:{active:false},filmEdge:{active:false}};
    return {tauri:b.config.platform==='tauri', isolated:b.config.dataDir===dir,
      native:(await telemetry.hostDiagnostics)?.launch?.mock===false,
      offline:!cfg.checkUpdatesOnStartup && !cfg.recalculateEffectsAfterCrop && cfg.aiEpPreference==='cpu',
      pack:models.length===1 && models[0].id==='app.spektralab.model.isnet-general-use'};
  },root+'\\'+token);
  await save('environment',valid);
  assert(Object.values(valid).every(Boolean),'environment');
  if(gpu) {
    const {observe}=await import('/__probe/route.js');
    const {host}=await import('/src/host/client.ts');
    const {gradeRequest,isNeutral}=await import('/src/shared/adjustments.ts');
    const backend=(await host().state()).hello?.backend;
    route=observe(host().transport,backend,window.__CLEARROLL_TEST__,window.snap,gradeRequest,isNeutral,!!overlap);
  }
  // Fit uses max(viewport in device pixels). Do not let a change of
  // monitor/work area change the target between launches. Keep actual
  // ResizeObserver, Fit calculation and both render sizes under test.
  if (overlap?.wire?.thumb) {
    const style=document.createElement('style');
    style.textContent='.canvas-wrap{width:'+(1587/devicePixelRatio)+'px!important;height:'+
      (900/devicePixelRatio)+'px!important;flex:none!important}';
    document.head.appendChild(style);
  }
  stage = 'open';
  const prev=await state();
  await call(async path=>{
    const b=window.__CLEARROLL_TEST__;
    await b.openPaths([path]); b.showModule('develop'); b.zoomToFit();
  },source);
  await settle(prev);
}

async function logs() {
  return call(async ()=>{
    const b=window.__CLEARROLL_TEST__;
    const d=await (await b.getTelemetry()).hostDiagnostics;
    const tail=d.stderr_tail.join('\n');
    const providers=[...tail.matchAll(/subject provider=(\S+)/gi)].map(m=>m[1].toLowerCase());
    return {segmenter:/subject segmenter: isnet-general-use-fp16\.onnx /i.test(tail),
      fallback:/subject model unavailable|falling back to colour matte/i.test(tail),
      cache:(tail.match(/subject prediction cache hit/g)||[]).length,
      inference:providers.length, direct:providers.filter(p=>['directml','dml'].includes(p)).length,
      cpu:providers.filter(p=>p==='cpu').length};
  });
}

async function paint() {
  const find=async selector=>{
    for(let i=0;i<100;i++){
      const el=document.querySelector(selector);
      if(el && el.getBoundingClientRect().width) return el;
      await delay(100);
    }
    throw new Error('control '+selector);
  };
  const section=await find(gpu?'[data-section="local"] .disclosure':'[data-section="opticalDodgeBurn"] .disclosure');
  if (section.getAttribute('aria-expanded')==='false') section.click();
  (await find(gpu?'[data-testid="local-add-brush"]':'[data-testid="dodge-burn-add-brush"]')).click();
  await action('prepare');
  const place=await find(gpu?'[data-testid="local-brush-place"]':'[data-testid="dodge-burn-brush-place"]');
  if (place.getAttribute('aria-pressed')!=='true') place.click();
  const overlay=await find('[data-testid="brush-overlay"]');
  await delay(500);
  const rect=overlay.getBoundingClientRect();
  await call(()=>{
    window.trusted=[0,0,0];
    ['pointerdown','pointermove','pointerup'].forEach((kind,i)=>
      document.querySelector('[data-testid="brush-overlay"]').addEventListener(kind,
        e=>{if(e.isTrusted && (i!==1 || e.buttons)) window.trusted[i]++}));
  });
  const prev=await state();
  await send('paint',{rect:rect.toJSON(),width:innerWidth,height:innerHeight});
  await delay(200);
  assert(window.trusted.every(n=>n>0),'pointer');
  place.click();
  return prev;
}

const geometry=i=>({crop:{x:i===2?.30:.10,y:i===2?.25:.15,width:.60,height:.60},flipH:i===1});
async function take(label,op,arg,index=0) {
  stage=label;
  await save('position',{step:label});
  const g=geometry(index);
  const before=await logs();
  const since=route?.mark();
  let prev=await state();
  if (op==='paint') prev=await paint();
  else await action(op,op==='geometry'?g:arg);
  const after=await settle(prev);
  const observed=await logs();
  stage=label+' frame';
  const meta=await call(async ({g,subject,start})=>{
    const b=window.__CLEARROLL_TEST__, s=b.getState(), sc=b.getFullSidecar(), p=sc.params;
    const frame=window.framesForTest.print;
    const layers=sc.adjustments[gpu?'local':'dodgeBurn']??[];
    const matches=(p,x)=>Object.entries(x).every(([k,v])=>typeof v==='object'?matches(p[k],v):p[k]===v);
    const okGeo=v=>matches(v,g)&&!v.flipV&&!v.angle&&!v.quarterTurns;
    const events=window.snap().recentRenders.slice(start-window.snap().renderCount);
    window.rawBytes=frame.data;
    if (subject) {
      const edge=512/Math.max(frame.width,frame.height);
      const width=Math.round(frame.width*edge),height=Math.round(frame.height*edge);
      const layer=layers[0];
      window.maskWidth=width;
      const mask=await window.port.maskPreview(s.engineSession,{width,height,
        layer, geometry:sc.geometry,process_version:2,no_film:false});
      window.rawMask=mask.pixels ?? mask;
      if (overlap)
        assert(mask.subjectOutcome?.source==='ai' && !mask.subjectOutcome.cpu_fallback,'mask outcome');
    }
    return {w:frame.width,h:frame.height,format:frame.format,srgb:frame.colorSpace==='sRGB',
      native:[s.nativeSize.width,s.nativeSize.height],trusted:window.trusted,
      params:matches(p,window.recipe)&&sc.processVersion===2&&p.filmStock==='kodak_vision3_50d'
        &&p.printStock==='kodak_2393'&&!sc.noFilm&&!sc.adjustments[gpu?'dodgeBurn':'local']?.length,
      geometry:okGeo(sc.geometry)&&okGeo(frame.processedGeometry),
      layers:gpu?layers:layers.map(({kind,ev,feather,invert,enabled,strokes})=>({kind,ev,feather,invert,enabled,strokes})),
      events:events.map(e=>[e.tier,e.status,e.reprinted]), maskWidth:subject?Math.round(frame.width*512/Math.max(frame.width,frame.height)):0};
  },{g,subject:['S','C','R'].includes(label[0]),start:prev.count});
  if(overlap?.wire?.thumb) {
    const box=document.querySelector('.canvas-wrap').getBoundingClientRect();
    meta.viewport=[box.width,box.height].map(x=>Math.round(x*devicePixelRatio));
  }
  if(gpu) meta.display=route.display(window.rawBytes,since,window.snap().recentRenders.at(-1));
  await send(label+'.rgba',window.rawBytes);
  if(meta.maskWidth) await send(label+'.mask',window.rawMask);
  stage=label+' export';
  const dir=root+'\\'+label;
  await send('prepare',{label});
  const prior=route?.mark();
  const exported=await call(dir=>window.__CLEARROLL_TEST__.exportCurrent({
    dir,format:'tiff',bitDepth:16,colorSpace:'sRGB',longEdge:0,instantFrame:false,existing:'overwrite'
  }),dir);
  assert(exported.kind==='written','export');
  if(gpu) meta.tiff=route.tiff(prior,exported.path);
  await send('export',{label,path:exported.path});
  const end=await state();
  assert(end.version===after.version && !end.busy,'unstable');
  await save(label,{prev,after,before,observed,meta,end,final:await logs()});
  // Parent checks each private result before letting the next operation start.
  await send('check',{label});
  return meta;
}

async function run() {
  await boot();
  const i=cold?Number(cold[1]):0;
  await take(cold||'B0','setup',{geo:geometry(i),subject:cold?.startsWith('C'),stroke},i);
  if(overlap) {
    await take('S0','add');
    const {measure}=await import('/__probe/overlap.js');
    await measure({overlap,root,route,send,save,state,logs,delay,geometry,assert,take,enter:faultLog.enter});
    if (synthetic && overlap.wire?.controls) {
      stage='controls';
      const {controls}=await import('/__probe/controls.js');
      await save('controls',{pairs:await controls(source,assert,overlap.wire.pipe)});
    }
    return;
  }
  if (cold) return;
  async function transforms(arm) {
    for (const n of [1,2,3]) await take(arm+n,'geometry',null,n);
  }
  await transforms('B');
  const ordinary=await take('O0','paint');
  await transforms('O');
  await take('empty','clearDodgeBurn');
  await take('S0','add');
  if(!paired){
    await take('R0','refine',ordinary.layers[0].strokes[0]);
    await take('reset','undo');
  }
  await take('C0','combine',ordinary.layers[0].strokes[0]);
  for(const [label,op] of [['edit','edit'],['back','undo'],['redo','redo'],['undo','undo'],
      ['clear','clearDodgeBurn'],['restore','undo'],['repeat','repeat']]) await take(label,op);
  await transforms('C');
  await take('subject','remove');
  await transforms('S');
}


try {
  await run();
  await send('done',{});
} catch(error) {
  // Export only a fixed numeric diagnostic, never exception text or a stack.
  await send('failure',{stage,...faultLog.record(error)});
}
