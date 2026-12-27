// Copied into a disposable source tree only. No real Tauri, image, or settings requests.
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { expect, it, vi } from 'vitest';
import { edgeText, framingKey } from '@shared/filmEdge';
import { StockCatalog } from '@shared/stocks';
import { filmFormatMM, ALL_FEATURES } from '@shared/params';
import stockData from '../../../assets/FilmStocks/StockCatalog.json';
import { DEFAULT_CLIPBOARD_GROUPS, type ClipboardGroup } from '@shared/clipboard';
import { decodeSidecar, encodeSidecar, newSidecar } from '@shared/sidecar';

const f=vi.hoisted(()=>({
  invoke:vi.fn(),state:vi.fn(),open:vi.fn(),close:vi.fn(),set:vi.fn(),view:vi.fn(),request:vi.fn(),
  proof:vi.fn(),probe:vi.fn(),ensure:vi.fn(),exists:vi.fn(),
}));
vi.mock('@tauri-apps/api/core', async (original) => ({
  ...await original<typeof import('@tauri-apps/api/core')>(), invoke: f.invoke,
}));
vi.mock('../platform',async original=>{
  const {tauriPlatform}=await import('../platform/tauri');
  const {sidecarLoad,sidecarSave}=tauriPlatform();
  return {
    ...await original<typeof import('../platform')>(),
    platform:()=>({sidecarLoad,sidecarSave,log:vi.fn(),setTitle:vi.fn(),message:vi.fn(),
      confirm:async()=>false, ensureDir:f.ensure,pathExists:f.exists}),
  };
});
vi.mock('./thumbs',()=>({thumbs:{invalidate:vi.fn(),setPrint:vi.fn(),setFallback:vi.fn()}}));
vi.mock('./displayCache',()=>({
  displayCacheKey:async()=>null,readDisplayCache:async()=>null,writeDisplayCache:async()=>true,
  forgetDisplayMemoryCache:vi.fn(),peekDisplayCache:vi.fn(()=>null),
}));
vi.mock('../ports/host',()=>({
  HostCallError:class extends Error {},
  hostPort:()=>({
    state:f.state,open:f.open,close:f.close,setParams:f.set,renderView:f.view,
    thumbnail:async()=>{ throw new Error('No embedded preview'); },
  }),
}));
vi.mock('../ports/exportHost',()=>({
  exportHostPort:()=>({endpoint:()=>({request:f.request}),renderProof:f.proof,probe:f.probe}),
}));
vi.mock('../ports/packs',()=>({packPort:()=>({profileRoots:async()=>[]})}));
const A = 'A.NEF', B = 'B.NEF';
const arm = process.env.Q_ARM!;
const area = process.env.Q_AREA!;
const smoke = process.env.Q_MODE === 'smoke';
const exe = process.env.Q_EXE!;
const research = arm === 'R';

type Obj = Record<string, any>;
const eq = (l: any, r: any) => expect(l).toStrictEqual(r);
const pack = (o: any) => JSON.parse(JSON.stringify(o));
async function until<T>(p: Promise<T>, what: string) {
  const a = new AbortController();
  try {
    return await Promise.race([p, delay(6000, null, {signal:a.signal}).then(() => { throw new Error('unreached '+what); })]);
  } finally { a.abort(); }
}

function start(name: string) {
  const cwd = join(area, name);
  mkdirSync(cwd);
  const child=spawn(exe, [], {cwd, windowsHide: true, shell: false, stdio: ['pipe','pipe','pipe']});
  const closed = new Promise<number|null>((res,rej) => {child.once('close', res); child.once('error',rej);});
  const lines=createInterface({input:child.stdout,crlfDelay:Infinity})[Symbol.asyncIterator]();
  let stderr=0, serial=0, tail=Promise.resolve(), closedClean=false;
  child.stderr.on('data', (b) => {stderr+=b.length;});
  function ask(op:string, input:Obj={}): Promise<any> {
    const task=tail.then(async () => {
      const seq=++serial;
      const req=pack({seq,op,...input});
      child.stdin.write(JSON.stringify(req)+'\n');
      const row=await until(lines.next(),op);
      if (row.done) throw new Error('Missing Rust reply');
      const data=JSON.parse(row.value);
      eq(data.seq, seq);
      eq(Object.keys(data).sort(),(data.ok ? ['ok','seq','value'] : ['error','ok','seq']));
      if(data.ok===false) throw new Error(data.error);
      eq(data.ok,true);
      return data.value;
    });
    tail=task.then(()=>{},()=>{});
    return task;
  }
  async function finish() {
    eq(await ask('finish'),null);
    child.stdin.end();
    eq(await until(closed,'exit'),0);
    eq((await lines.next()).done,true);
    eq(stderr,0);
    closedClean=true;
    return serial;
  }
  return {ask,finish,async dispose(){
    child.stdin.end();
    if(!closedClean && child.exitCode===null)child.kill();
    await until(closed,'drain');
  }};
}

function clean(o: Obj) {
  const copy=pack(o);
  delete copy._spkRevision; delete copy.source;
  return copy;
}


const catalog = new StockCatalog(stockData.stocks);
const hello = {process_versions:[1,2],methods:['render_view','export_frame','render_proof'],frame_options:['no-film']};
const host = {phase:'ready',hello};
const keys = ['plain','library','sync','paste','live','grade','bypass','defaultH','frame','framePaste','frameLive','frameBypass','legacy','refused'];
const frameKeys = ['frame','framePaste','frameLive','frameBypass'];
function flag(di:boolean, half:boolean) {
  eq([typeof di,typeof half,di&&half],['boolean','boolean',false]);
  return di?'D':half?'H':'-';
}
function snapshot(sc:Obj):any[] {
  return [sc.processVersion??1,flag(sc.params.digitalIntermediate,sc.params.filmEdge.pair),sc.noFilm];
}
function stored(doc:Obj) {
  return snapshot(decodeSidecar(pack(doc)));
}
function packet(p:Obj,v:number,off:boolean){
  eq([p.film_stock,p.print_stock],['kodak_vision3_50d','kodak_2383']);
  eq([p.scan_film,p.auto_exposure,p.overscan_active],[false,false,false]);
  return [v,flag(p.digital_intermediate,p.overscan_pair),off];
}
function fixture(source:boolean,key:string) {
  const item=structuredClone(newSidecar());
  const p=item.params;
  p.filmStock='kodak_vision3_50d';
  p.printStock='kodak_2383';
  p.scanFilm=false;
  p.autoExposure=false;
  p.filmFormatMM=filmFormatMM(p.filmSide,p.sideLengthMM,1.5);
  p.filmEdge.seeded=true;
  p.filmEdge.framing=framingKey(item.geometry);
  if(source) {
    if(frameKeys.includes(key)||key==='defaultH') {
      p.filmEdge.active=false;
      p.filmEdge.pair=true;
      p.filmEdge.format='135_half';
    } else if(key!=='plain') p.digitalIntermediate=true;
  } else {
    if(!['legacy','live'].includes(key)) item.processVersion=2;
    item.noFilm=['bypass','frameBypass'].includes(key);
  }
  const stock=catalog.stock(p.filmStock);
  expect(stock).toBeTruthy();
  eq(edgeText(stock,p.filmEdge.format),'EASTMAN 5203');
  p.filmEdge.edgeText='EASTMAN 5203';
  item.state='processed';
  item.adjustments.exposure=source ? .75 : .125;
  return pack(encodeSidecar(decodeSidecar(pack(encodeSidecar(item)))));
}
async function run(key:string){
  eq(['M','R'].includes(arm),true);
  const id=smoke?'test-'+key:key;
  const wire=start(id);
  const src=fixture(true,key),target=fixture(false,key);
  const from=stored(src)[1];
  const off=['bypass','frameBypass'].includes(key);
  const v=key==='legacy'?1:2;
  const diff=frameKeys.includes(key)?'H':['plain','grade','defaultH','refused'].includes(key)?'-':'D';
  const live=key==='live'||key==='frameLive';
  const groups:ClipboardGroup[]=frameKeys.includes(key)?['framing']:
    key==='grade'?['postGrade']:['sync','live','bypass'].includes(key)?['filmAndPaper']:[...DEFAULT_CLIPBOARD_GROUPS];
  eq(from,frameKeys.includes(key)||key==='defaultH'?'H':key==='plain'?'-':'D');
  eq(stored(target),[key==='live'?1:v,'-',off]);
  let phase='prepare',chose=false,rejected=false,serial=0;
  let sensor:Obj={},sid='';
  const failures:unknown[]=[],events:Obj[]=[],saves:Obj[]=[],calls:string[]=[];
  // Independent, complete allowed writes. Do not derive these from the saved payload.
  const initial=pack(target);
  if(key==='live')initial.processVersion=2;
  const appliedWant=pack(initial);
  appliedWant.state={stale:{}};
  if(['plain','library','paste','grade','defaultH','legacy','refused'].includes(key)){
    appliedWant.adjustments.exposure=.75;
  }
  if(diff==='D'||key==='refused')appliedWant.params.digitalIntermediate=true;
  if(diff==='H'){
    appliedWant.params.filmEdge.pair=true;
    appliedWant.params.filmEdge.format='135_half';
  }
  const done=pack(key==='refused'?initial:appliedWant);
  if(diff==='H')done.params.filmEdge.pair=false;
  if(diff==='D'&&v===2)done.params.digitalIntermediate=false;
  const ledger:[string,Obj][]=[];
  if(key==='live')ledger.push(['choose',initial]);
  ledger.push(['apply',appliedWant]);
  if(diff==='H')ledger.push(['reopen',done]);
  if(diff==='D'&&v===2)ledger.push(['recover',done]);
  let requested=0;
  const tokens=new Map<string,Obj>();
  const disk=(image:string)=>cmd('disk',{image});
  const cmd=async(op:string,data:Obj={})=>{
    calls.push(op);
    return wire.ask(op,data);
  };
  const visit=async (image:string)=>{
    const doc=await cmd('load',{image});
    eq(doc.source,{path:image,size:image.length});
    expect(doc._spkRevision).toBeTruthy();
    eq(clean(await disk(image)),clean(doc));
    tokens.set(image,pack(doc._spkRevision));
    return doc;
  };
  function ensure(){if(failures.length)throw failures[0]}
  function check<T>(body:()=>T):T{
    try{return body()}catch(e){failures.push(e);throw e}
  }
  vi.clearAllMocks();
  vi.useFakeTimers({toFake:['setTimeout','clearTimeout']});
  try{
    for(const [image,sidecar] of [[A,src],[B,target]] as const){
      eq(typeof await cmd('save',{image,sidecar}),'string');
      eq(clean(await disk(image)),sidecar);
    }
    eq(await cmd('reopen'),null);
    f.invoke.mockImplementation(async (verb:string,args:Obj)=>{
      try {
        const request=pack(args),image=request.image;
        expect([A,B]).toContain(image);
        if(verb==='sidecar_load'){
          eq(request,{image});
          return await visit(image);
        }
        eq(verb,'sidecar_save');
        eq(image,B);
        eq(Object.keys(request).sort(),research?['image','sidecar','withToken']:['image','sidecar']);
        eq(request.withToken,research?true:undefined);
        eq(request.sidecar.source,{path:B,size:B.length});
        const token=tokens.get(B);
        expect(token?.key).toBeTruthy();
        eq(request.sidecar._spkRevision,token);
        ensure();
        const write=ledger[requested++];
        expect(write).toBeDefined();
        eq(phase,write![0]);eq(clean(request.sidecar),write![1]);
        if(key==='refused'&&phase==='apply'){
          eq(rejected,false);
          rejected=true;
          eq(stored(request.sidecar),[2,'D',false]);
          eq(clean(await disk(B)),target);
          throw new Error('EXTERNAL_EDIT_CONFLICT');
        }
        const reply=await cmd('save',request);
        eq(reply,research?{path:token!.key,token:null}:token!.key);
        const written=clean(await disk(B));
        eq(written,clean(request.sidecar));
        saves.push({phase,doc:written});
        return reply;
      } catch(e) {
        if(!(rejected && e instanceof Error && e.message==='EXTERNAL_EDIT_CONFLICT'))failures.push(e);
        throw e;
      }
    });
    f.state.mockResolvedValue(host);
    f.open.mockImplementation(async (path:string,p:Obj,_d:Obj,pv:number)=>check(()=>{
      eq(path,B);sensor=pack(p);sid='s'+(++serial);
      eq(phase,live&&serial===1?'initial':'reopen');
      const want=phase==='initial'?stored(target):[v,diff==='H'?'-':diff,off];
      const state=packet(sensor,pv,off);
      eq(state,want);
      events.push({phase,op:'open',sid,pv,params:sensor,state});
      return {session:sid,process_version:pv,width:192,height:128,kind:'raw',metadata:{},full_resolution:true};
    }));
    f.set.mockImplementation(async(id:string,d:Obj)=>check(()=>{
      eq(id,sid); sensor={...sensor,...pack(d)};
      eq([sensor.auto_exposure,sensor.scan_film,sensor.overscan_active],[false,false,false]);
      if(phase==='apply'||phase==='recover') {
        const expected=phase==='apply'?diff:'-';
        eq(flag(sensor.digital_intermediate,sensor.overscan_pair),expected);
        eq(d[diff==='D'?'digital_intermediate':'overscan_pair'],expected!=='-');
      }
      events.push({phase,op:'set',sid,delta:pack(d),di:sensor.digital_intermediate,h:sensor.overscan_pair});
      return {};
    }));
    f.view.mockImplementation(async (id:string,tier:string,options:Obj)=>{
      const state=check(()=>{
        eq(id,sid);eq(tier,'live');
        eq(typeof options.generation,'number');
        const actual=packet(sensor,options.process_version,options.no_film===true);
        const expected:Record<string,any[]>={
          initial:stored(target), choose:[2,'-',off], apply:[2,diff,off],
          reopen:[v,diff==='H'?'-':diff,off], recover:[2,'-',off],
        };
        eq(actual,expected[phase]);
        return actual;
      });
      // Deterministic response model, never count this as a native render.
      const blocked=state[0]===2&&(state[1]==='H'||state[1]==='D'&&!state[2]);
      events.push({phase,op:'view',sid,state,blocked,generation:options.generation});
      if(blocked)throw new Error('fixture version conflict');
      return {width:3,height:2,data:new Uint8Array(24),tier,ms:1};
    });
    f.close.mockResolvedValue(undefined);
    f.probe.mockImplementation(async path=>check(()=>{
      eq(path,B); return {width:192,height:128,metadata:{}};
    }));
    f.ensure.mockResolvedValue(undefined);
    f.exists.mockResolvedValue(false);
    f.request.mockImplementation(async (method:string,r:Obj)=>check(()=>{
      eq(method,'export_frame');
      eq([r.format,r.color_space],['jpeg','display-p3']);
      eq([r.source_path,r.session,r.pair],[B,undefined,undefined]);
      return {result:{path:r.path,width:192,height:128,timings_ms:{}},payload:new Uint8Array()};
    }));
    f.proof.mockImplementation(async (r:Obj)=>check(()=>{
      eq([r.format,r.color_space,r.display],['jpeg','display-p3','srgb']);
      eq([r.source_path,r.session,r.pair],[B,undefined,undefined]);
      return {width:192,height:128,data:new Uint8Array(192*128*4),proof:{generation:1}};
    }));
    async function modules(){
      vi.resetModules();
      const session=await import('./session');
      const exp=await import('../export/exporter');
      const recipes=await import('../export/recipes');
      const {platform}=await import('../platform');
      const store=session.sessionStore;
      store.setState({selection:null,engineSession:null,
        frames:[A,B].map(path=>({path,name:path,size:path.length,mtime_ms:0})),
        hello,hostState:host,catalog,gate:structuredClone(ALL_FEATURES)} as any);
      eq(store.getState().clipboardGroups,[...DEFAULT_CLIPBOARD_GROUPS]);
      const current=()=>store.getState();
      const flush=async ()=>{
        eq(await until(session.flushSave(),'save'),true);ensure()
      };
      const wait=async (op:string)=>{
        // Allow the promise chain of the stubbed host to finish. Autosave timers remain frozen.
        for(let n=0;n<12;n++){
          ensure();
          await delay(0);
          if(events.some(x=>x.phase===op&&x.op==='view'))break;
        }
        ensure();
        const now=events.filter(x=>x.phase===op&&x.op==='view');
        expect(now.length).toBeGreaterThan(0);
        for(const e of now)eq(e.state,snapshot(current().sidecar));
        return now.at(-1)!.state;
      };
      const select=async ()=>{
        await until(session.select(B),'select');
        ensure();
        eq([current().selection,current().engineSession,current().pair],[B,sid,null]);
        return await wait(phase);
      };
      const capture=async ()=>{
        const out=await exp.captureExportFrames([B],null,catalog,ALL_FEATURES,false);
        ensure();
        eq(out.length,1);
        const item=out[0]!;
        if(!('frame' in item))throw new Error(item.error);
        eq(item.path,B);eq(item.frame.session,undefined);
        return item.frame;
      };
      const send=async (frame:Awaited<ReturnType<typeof capture>>)=>{
        const frozen=pack(frame);
        const ctl={processVersions:[1,2]};
        const r=structuredClone(recipes.DEFAULT_RECIPES[0]!);
        eq([r.id,r.format,r.colorSpace],['jpeg-p3','jpeg','display-p3']);
        const [n,m]=[f.request.mock.calls.length,f.proof.mock.calls.length];
        const stop=key==='frameBypass'&&phase!=='late';
        eq(frame.noFilm && frame.params.filmEdge.pair,stop);
        if(stop)eq(snapshot(frame),[2,'H',true]);
        const out=await exp.exportFrame(r,frame,catalog,['export_frame'],ctl);
        ensure();
        eq(pack(frame),frozen);
        const blocked=stop;
        if(blocked) {
          eq(out.kind,'failed');
          if(out.kind==='failed')expect(out.message).toMatch(/half-frame pairs/i);
          eq([f.request.mock.calls.length,f.proof.mock.calls.length],[n,m]);
        } else {
          eq(out.kind,'written');
          eq(f.request.mock.calls.length,n+1);
          const file=f.request.mock.calls[n]![1] as Obj;
          eq(packet(file.params,file.process_version,file.no_film===true),snapshot(frame));
        }
        const reason=await exp.renderProof(r,frame,catalog,['render_proof'],'srgb',192,1,ctl)
          .then(()=>'',(err:Error)=>err.message);
        ensure();
        eq(pack(frame),frozen);
        if(blocked){
          expect(reason).toMatch(/half-frame pairs/i);
          eq([f.request.mock.calls.length,f.proof.mock.calls.length],[n,m]);
          return 'blocked';
        }
        eq(reason,'');eq(out.kind,'written');
        eq([f.request.mock.calls.length,f.proof.mock.calls.length],[n+1,m+1]);
        const file=f.request.mock.calls[n]![1] as Obj,proof=f.proof.mock.calls[m]![0] as Obj;
        for (const field of ['params','process_version','no_film','decode','geometry','source_geometry','adjustments','source_path','session','pair']){
          eq(file[field],proof[field]);
        }
        const state=packet(file.params,file.process_version,file.no_film===true);
        events.push({phase,op:'dispatch',state,params:pack(file.params),
          output:[file.format,file.color_space,proof.format,proof.color_space,proof.display]});
        return state;
      };
      return {store,current,session,platform,flush,wait,select,capture,send};
    }
    const first=await modules();
    phase='apply';
    if(key==='library'){
      const lib=await import('./library');
      await lib.syncDevelopSettings([B,A]);
      eq(lib.libraryStore.getState().error,null);
      eq(f.state.mock.calls.length,1);
    }else{
      const active=decodeSidecar(await first.platform().sidecarLoad(A));
      eq(snapshot(active),[1,from,false]);
      first.store.setState({selection:A,picked:[B],sidecar:active,engineSession:'source',clipboardGroups:groups});
      if(live || ['paste','framePaste'].includes(key)){
        first.session.copySettings();
        eq(first.current().clipboard?.groups,groups);
        if(live){
          // Detach the source fixture before using the real selection/open path for B.
          first.store.setState({selection:null,engineSession:null,sidecar:newSidecar(),picked:[B]});
          phase='initial';
          eq(await first.select(),stored(target));
          eq(first.session.canChooseProcessVersion(first.current()),true);
          await first.flush();
          eq(saves,[]);
          if(key==='live'){
            phase='choose';
            first.session.setProcessVersion(2);
            eq(await first.wait(phase),[2,'-',false]);
            await first.flush();
            const selected=clean(await disk(B));
            eq(selected,{...target,processVersion:2});
            eq(selected,initial);
            chose=true;
          }
          phase='apply';
        }
        await first.session.pasteSettings();
        if(live){
          eq(await first.wait(phase),[2,diff,false]);
          eq(first.current().pair,null);
          await first.flush();
        }
      }else{
        await first.session.syncSettings();
      }
      if(!live){
        eq(first.current().selection,A);
        eq(clean(encodeSidecar(first.current().sidecar)),src);
      }
    }
    ensure();
    eq(rejected,key==='refused');
    eq(saves.filter(s=>s.phase==='apply').length,rejected?0:1);
    const applied=clean(await disk(B));
    eq(applied,key==='refused'?target:appliedWant);
    const saved=stored(applied);
    eq(saved,[v,diff,off]);
    if(rejected)eq(applied,target);
    else{
      eq(applied.state,{stale:{}});
      const result=decodeSidecar(applied);
      eq(result.adjustments.exposure,groups.includes('postGrade') ? .75 : .125);
      if(frameKeys.includes(key))eq(result.params.filmEdge.format,'135_half');
    }
    eq(clean(await disk(A)),src);
    phase='early';
    const captured=await first.capture();
    eq(snapshot(captured),saved);
    const retained=structuredClone(captured);
    const early=await first.send(captured);
    eq(captured,retained);
    eq(early,diff==='H'&&off?'blocked':saved);
    eq(await cmd('reopen'),null);
    tokens.clear();
    const second=await modules();
    phase='reopen';
    const opened=await second.select();
    const reopened=snapshot(second.current().sidecar);
    const allowed=second.session.canChooseProcessVersion(second.current());
    eq(opened,reopened);
    eq(allowed,diff!=='D');
    eq(reopened,[v,diff==='H'?'-':diff,off]);
    if(diff==='H'){
      const p=second.current().sidecar.params;
      eq([p.filmEdge.pair,p.filmEdge.format,p.pairSplit],[false,'135_half',0]);
    }
    await second.flush();
    eq(stored(clean(await disk(B))),reopened);
    if(diff==='D'&&v===2){
      phase='chooseBlocked';
      second.session.setProcessVersion(1);
      await delay(0);
      eq(snapshot(second.current().sidecar),reopened);
      eq(events.filter(x=>x.phase==='chooseBlocked'),[]);
      phase='recover';
      second.session.selectPrintStock('kodak_2383');
      eq(await second.wait(phase),[2,'-',off]);
      eq(second.current().sidecar.params.scanFilm,false);
      await second.flush();
    }
    ensure();
    eq(await cmd('reopen'),null);
    tokens.clear();
    phase='read';
    const origin=clean(await visit(A));
    const result=clean(await visit(B));
    const final=stored(result);
    eq(origin,src);
    eq(result,done);eq(requested,ledger.length);
    eq(final,[v,v===1?'D':'-',off]);
    phase='frozen';
    eq(captured,retained);
    const frozen=await second.send(captured);
    eq(captured,retained);
    eq(frozen,early);
    phase='late';
    const fresh=await second.capture();
    eq(snapshot(fresh),final);
    const late=await second.send(fresh);
    eq(late,final);
    ensure();
    eq(clean(await disk(B)),result);
    eq(clean(await disk(A)),src);
    eq(saves.map(x=>x.phase),[
      ...(chose?['choose']:[]),...(rejected?[]:['apply']),
      ...(diff==='H'?['reopen']:[]),...(diff==='D'&&v===2?['recover']:[]),
    ]);
    const row={arm,key,source:from,before:stored(initial),saved,reopened,final,version_allowed:allowed,
      early,frozen,late,opened,chose,unchanged:true,rejected};
    eq(captured,retained);
    const rpc=await wire.finish();
    eq(rpc,calls.length+1);
    const record={row,source:src,origin,target,initial,applied,result,events,saves,calls,rpc};
    writeFileSync(join(area,id+'.json'),JSON.stringify(record)+'\n',{flag:'wx'});
  }finally{
    await wire.dispose();
    vi.clearAllTimers();vi.useRealTimers();vi.clearAllMocks();
  }
}
for(const key of smoke?['plain']:keys)it('dispatch '+key,()=>run(key),18000);
