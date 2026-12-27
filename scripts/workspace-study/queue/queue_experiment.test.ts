// Copied into a disposable source tree only. No real Tauri, image, or settings requests.
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { isDeepStrictEqual } from 'node:util';
import { expect, it, vi } from 'vitest';
import { framingKey } from '@shared/filmEdge';
import { encodeSidecar, newSidecar } from '@shared/sidecar';
import type * as Session from './session';

const f = vi.hoisted(() => ({
  invoke: vi.fn(), solve: vi.fn(), close: vi.fn(), open: vi.fn(),
}));
vi.mock('@tauri-apps/api/core', async (original) => ({
  ...await original<typeof import('@tauri-apps/api/core')>(), invoke: f.invoke,
}));
vi.mock('../platform', async (original) => {
  const { tauriPlatform } = await import('../platform/tauri');
  const { sidecarLoad, sidecarSave } = tauriPlatform();
  return {
    ...await original<typeof import('../platform')>(),
    platform: () => ({
      sidecarLoad, sidecarSave,
      log: vi.fn(), setTitle: vi.fn(), message: vi.fn(),
      confirm: async () => false,
    }),
  };
});
vi.mock('./thumbs', () => ({ thumbs: { invalidate: vi.fn(), setPrint: vi.fn() } }));
vi.mock('./displayCache', () => ({
  displayCacheKey: async () => null, readDisplayCache: async () => null,
  writeDisplayCache: async () => true, forgetDisplayMemoryCache: vi.fn(), peekDisplayCache: vi.fn(() => null),
}));
vi.mock('../ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({
    solve: f.solve, close: f.close, open: f.open,
    setParams: async () => ({}),
    renderView: async (_sid: string, tier: string) => ({width: 3, height: 2, data: new Uint8Array(24), tier, ms: 1}),
    thumbnail: async () => { throw new Error('No embedded preview'); },
  }),
}));

const modes = ['normal','rejected','newer','away-control','away','back','first','drop','restart'];
const A = 'A.NEF', B = 'B.NEF';
const origin = { [A]: [0.40, -0.30], [B]: [0.65, -0.35] };
const arm = process.env.Q_ARM!;
const area = process.env.Q_AREA!;
const smoke = process.env.Q_MODE === 'smoke';
const exe = process.env.Q_EXE!;
type Obj = Record<string, any>;
const eq = (l: any, r: any) => expect(l).toStrictEqual(r);
const pack = (o: any) => JSON.parse(JSON.stringify(o));
const shifts = (o: any) => o ? [o.params.yFilterShift, o.params.mFilterShift] : null;
const waiting = () => Promise.withResolvers<void>();
async function until<T>(p: Promise<T>, what: string) {
  const a = new AbortController();
  try {
    return await Promise.race([p, delay(6000, null, {signal:a.signal}).then(() => { throw new Error('unreached '+what); })]);
  } finally { a.abort(); }
}

function fixture(image: string, legacy = false) {
  const v = structuredClone(newSidecar());
  v.params.filmEdge.seeded = true;
  if(!legacy)v.params.filmEdge.framing = framingKey(v.geometry);
  v.state = 'processed';
  [v.params.yFilterShift, v.params.mFilterShift] = origin[image];
  return pack(encodeSidecar(v));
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
      eq(row.done,false);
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

function facts(token:any) {
  return token==null ? null : {number:token.reader ?? null, instance:typeof token.instance==='string'};
}

function clean(o: Obj) {
  const copy=pack(o);
  delete copy._spkRevision; delete copy.source;
  return copy;
}

async function one(mode:string) {
  const first=['first','drop','empty-route'].includes(mode);
  const switched=['away','back'].includes(mode);
  const logs:any[]=[];
  const mark = (...record:any[]) => { logs.push(pack(record)); };
  let opened=0, commitN=0, active=0, maxActive=0;
  const loads: {image:string,key:any}[]=[];
  let minted=null as any;
  const writes:Obj[]=[];
  const solve=waiting(), started=waiting(), closing=waiting(), held=waiting(), issued=waiting(), resume=waiting();
  const wire=start(mode);
  const lookup=(op:string,image:string) => wire.ask(op,{image});
  const disk=(image:string) => lookup('disk',image);
  const snap=async () => [await disk(A),await disk(B)];
  let detach = () => {};
  try {
    // The fixture setup has its own workspace. Never allocate a reader to inspect disk.
    for(const image of first?[B]:[A,B]){
      const value=fixture(image,mode==='unframed-route'&&image===A);
      const result=await wire.ask('save',{image,sidecar:value});
      eq(typeof result,'string');
      eq(clean(await disk(image)),value);
    }
    eq(await wire.ask('reopen'),null);
    const before=await snap();
    eq(before.map(shifts),[first?null:origin[A],origin[B]]);
    mark('init',...before.map(shifts));
    if(mode==='restart'){
      const a1=await lookup('load',A);
      eq(clean(a1),clean(before[0]));
      eq(await wire.ask('reopen'),null);
      const a2=await lookup('load',A);
      const t1=a1._spkRevision,t2=a2._spkRevision;
      expect(t1&&t2).toBeTruthy();
      eq(t1.key,t2.key); eq(t1.base,t2.base);
      eq(facts(t1),facts(t2));
      if(arm!=='M')eq(t1.reader,1);
      eq(t1.instance!==t2.instance,arm==='R');
      const stale=pack(a1);
      stale.params.yFilterShift=0; stale.params.mFilterShift=0;
      let answer;
      try {
        const reply=await wire.ask('save',{image:A,sidecar:stale});
        eq(typeof reply,'string'); answer='saved';
      } catch(e) { eq((e as Error).message,'Invalid sidecar revision'); answer='invalid'; }
      const after=await snap();
      eq(after[1],before[1]);
      eq(clean(after[0]),clean(answer==='saved'?stale:before[0]));
      mark('direct',facts(t1),facts(t2),t1.instance!==t2.instance,answer,...after.map(shifts));
      mark('finish',await wire.finish());
      return {mode,arm,logs};
    }
    vi.useFakeTimers({toFake:['setTimeout','clearTimeout']});
    vi.resetModules();
    vi.clearAllMocks();
    f.open.mockImplementation(async () => ({session:'id'+(++opened),width:30,height:20,kind:'raw',metadata:{}}));
    let solved=false, solveDone=false, closed=false;
    f.solve.mockImplementation(async (id:string,what:string)=>{
      eq([id,what],['id1','both']);
      solved=true; mark('solve',id,what);started.resolve();
      await solve.promise;
      solveDone=true;mark('return',mode==='rejected'?'reject':'success');
      if(mode==='rejected')throw new Error('fixture solve rejection');
      return {};
    });
    f.close.mockImplementation(async(id:string)=>{
      mark('close-start',id);
      closing.resolve();
      if(switched)await held.promise;
      closed=true;mark('close-finish',id);
    });
    const session:typeof Session=await import('./session');
    const current=()=>session.sessionStore.getState();
    const versions=(key:any)=>loads.flatMap((x,i)=>x.key && key && isDeepStrictEqual(key,x.key)?[i+1]:[]);
    const summary=()=>{
      const s=current();
      return [s.selection, shifts(s.sidecar),versions(s.sidecar.raw._spkRevision),s.engineSession];
    };
    const saved = (image:string) => loads.findLastIndex(x=>x.image===image);
    const barriers=[waiting(),waiting(),waiting()];
    detach=session.sessionStore.subscribe((s,prior)=>{
      if(s.selection && prior.selection!==s.selection) {
        eq(s.selection,loads.at(-1)?.image);
        eq(s.sidecar.raw._spkRevision??null,loads.at(-1)?.key??null);
        mark('adopt',++commitN,...summary());
        barriers[commitN-1].resolve();
      }
    });
    let firstResponse=false, delivered=false;
    const observed:unknown[]=[];
    f.invoke.mockImplementation(async (cmd:string,args:Obj) => {
      try{
        const input=pack(args);
        const image=input.image;
        expect([A,B]).toContain(image);
        if(cmd==='sidecar_load'){
          eq(Object.keys(input),['image']);
          const raw=await lookup('load',image);
          eq(raw===null,first&&image===A&&loads.length===0);
          if(raw) {
            expect(raw._spkRevision).toBeTruthy();
            eq(clean(raw),clean(await disk(image)));
          }
          const key=raw?._spkRevision??null;
          loads.push({image,key});
          mark('load',loads.length,image,shifts(raw),facts(key));
          return raw;
        }
        eq(cmd,'sidecar_save');
        eq(Object.keys(input).sort(),arm==='R'?['image','sidecar','withToken']:['image','sidecar']);
        eq(input.withToken,arm==='R'?true:undefined);
        expect(++active).toBe(1);maxActive=Math.max(active,maxActive);
        const token=input.sidecar._spkRevision??null;
        const i=writes.length+1;
        eq(image,current().selection);
        eq(shifts(input.sidecar),shifts(current().sidecar));
        eq(pack(encodeSidecar(current().sidecar)),input.sidecar);
        const next=first&&i===2;
        if(next) eq(delivered,true);
        const doc=saved(image);
        expect(doc).toBeGreaterThanOrEqual(0);
        const expected=next&&arm==='R'&&mode==='first'?minted:loads[doc].key;
        eq(token,expected);
        const info={i,image,doc:doc+1,shifts:shifts(input.sidecar),matches:versions(token),has:!!token,
          echoed:!!token&&minted!==null&&isDeepStrictEqual(token,minted),withToken:input.withToken===true};
        mark('send',info);writes.push(info);
        const prev=await disk(image);
        let reply;
        try{
          reply=await wire.ask('save',input);
        }catch(e){
          const msg=(e as Error).message;
          eq(mode,'drop');eq(arm,'R');eq(i,2);
          expect(msg).toMatch(/^EXTERNAL_EDIT_CONFLICT(: |$)/);
          eq(await disk(image),prev);
          mark('refuse',i,'conflict',shifts(prev));
          active--;
          throw e;
        }
        const stored=await disk(image);
        eq(clean(stored),clean(input.sidecar));
        if(arm==='R'){
          eq(Object.keys(reply).sort(),['path','token']);
          eq(typeof reply.path,'string');
          if(first&&i===1){
            expect(reply.token).toBeTruthy();
            eq(reply.path,reply.token.key);
            minted=pack(reply.token);
          }else eq(reply.token,null);
        }else eq(typeof reply,'string');
        mark('written',i,image,shifts(stored),typeof reply,facts(reply?.token));
        if(first&&i===1){
          firstResponse=true;issued.resolve();
          await resume.promise;
          if(mode==='drop'&&arm==='R')reply=reply.path;
          delivered=true;
        }
        mark('deliver',i,typeof reply,facts(reply?.token));
        active--;
        return reply;
      }catch(e){
        if(!String(e).includes('EXTERNAL_EDIT_CONFLICT'))observed.push(e);
        throw e;
      }
    });
    const hello={methods:['render_view']};
    session.sessionStore.setState({
      selection:null, engineSession:null,
      frames:[A,B].map(path=>({path,name:path,size:5,mtime_ms:0})),
      hello,hostState:{phase:'ready',hello},
    } as unknown as Partial<Session.SessionState>);
    const checkObserved=()=>{if(observed.length)throw observed[0];};
    await until(session.select(A),'opening fixture');checkObserved();
    eq([current().selection,current().engineSession,current().developing,current().externalEditConflict],[A,'id1',false,false]);
    eq(current().sidecar.params.filmEdge.seeded,true);
    eq(current().sidecar.state,'processed');
    if(!first)eq(shifts(current().sidecar),origin[A]);
    eq([loads.length,commitN,active,writes.length],[1,1,0,0]);
    eq(await snap(),before);
    mark('ready',...summary());
    const edit=(y:number,m:number)=>{
      session.setEnlarger((p)=>({...p,yFilterShift:y,mFilterShift:m}));
      eq(shifts(current().sidecar),[y,m]);mark('edit',...summary());
    };
    async function flush(tag:string){
      const ok=await until(session.flushSave(),tag);
      checkObserved();
      eq(ok,true);eq(active,0);
      mark('drain',tag,ok,...summary());
    }
    if(smoke){
      // Deliberately omit just framing on one loaded control. No solve or edit.
      if(!first)await flush('startup');
      if(mode==='unframed-route'){
        const ref=pack(before);
        eq(ref[0].params.filmEdge.framing,'');
        ref[0].params.filmEdge.framing=framingKey(current().sidecar.geometry);
        expect(ref[0].params.filmEdge.framing.length).toBeGreaterThan(0);
        eq(writes.length,1);
        eq(await snap(),ref);
      }else{
        eq(writes.length,0);eq(await snap(),before);
      }
    }else if(first){
      eq(shifts(before[0]),null);
      edit(0.50,-0.20);
      const send=session.flushSave();
      await until(issued.promise,'receipt ready');
      eq([active,delivered,firstResponse],[1,false,true]);
      eq(shifts(await disk(A)),[0.50,-0.20]);
      edit(0.75,-0.10);
      const also=session.flushSave();
      eq(also===send,true);
      eq([active,writes.length],[1,1]);mark('joined',also===send,active,writes.length);
      resume.resolve();
      const flag=await until(send,'first and second writes');
      checkObserved();
      eq([await also,active,writes.length],[flag,0,2]);
      const conflict=arm==='R'&&mode==='drop';
      eq([flag,current().externalEditConflict],[!conflict,conflict]);
      eq(shifts(current().sidecar),[0.75,-0.10]);
      eq(shifts(await disk(A)),conflict?[0.50,-0.20]:[0.75,-0.10]);
      if(arm==='R'&&!conflict)eq(current().sidecar.raw._spkRevision,minted);
      mark('ack',flag,current().externalEditConflict,...summary());
    }else if(mode==='away-control'){
      await until(session.select(B),'simple selection');checkObserved();
      eq(current().selection,B);eq(closed,true);eq(opened,2);
      await flush('leave');eq(writes.length,0);
    }else{
      const target=mode==='away'?B:A;
      const pending=session.solveNow();
      await until(started.promise,'solve started');
      eq(current().developing,true);
      const opening:Promise<void>[]=[];
      if(mode==='newer'){
        edit(0.25,-0.15);
        await flush('newer');
        eq(shifts(await disk(A)),[0.25,-0.15]);eq(writes.length,1);
      }
      if(switched){
        opening.push(session.select(B));
        await until(Promise.all([closing.promise,barriers[1].promise]),'B installed');checkObserved();
        eq([current().selection,closed,shifts(current().sidecar)],[B,false,origin[B]]);
        if(mode==='back'){
          opening.push(session.select(A));
          await until(barriers[2].promise,'A2 installed');checkObserved();
          eq(closed,false);eq(current().selection,A);
          eq(current().sidecar.raw._spkRevision,loads[2].key);
          if(arm!=='M')expect(loads[2].key.reader).not.toEqual(loads[0].key.reader);
        }
        eq(current().engineSession,null);eq(writes.length,0);
      }
      const expected=mode==='newer'?[0.25,-0.15]:origin[target];
      eq([solved,solveDone,current().selection,shifts(current().sidecar),shifts(await disk(target))],
         [true,false,target,expected,expected]);
      mark('before-return',...summary(),closed,shifts(await disk(target)));
      solve.resolve();await until(pending,'old solve');checkObserved();
      eq(solveDone,true);
      await flush('solve');
      const result=shifts(await disk(target));
      const moved=!isDeepStrictEqual(result,expected);
      eq(shifts(current().sidecar),result);
      eq(result,moved?[0,0]:expected);
      if(mode==='normal')eq(moved,true);
      if(mode==='rejected')eq(moved,false);
      eq(writes.length,Number(mode==='newer')+Number(moved));
      mark('outcome',target,moved,result,closed);
      if(switched){
        eq(closed,false);
        held.resolve();
        await until(Promise.all(opening),'selection released');
        checkObserved();
        eq(closed,true);eq(opened,2);eq(current().selection,target);
        await flush('settle');
        eq(shifts(current().sidecar),result);
        eq(writes.length,Number(moved));
      }
    }
    checkObserved();
    const after=await snap();
    if(!smoke){
      const shouldSelect=['away','away-control'].includes(mode)?B:A;
      eq(current().selection,shouldSelect);
      const other=shouldSelect===B?0:1;
      eq(after[other],before[other]);
      if(!writes.length)eq(after,before);
      if(writes.length)eq(maxActive,1);
      if(mode!=='drop'||arm!=='R'){
        eq(current().externalEditConflict,false);
        eq(shifts(current().sidecar),shifts(after[1-other]));
      }
    }
    eq(active,0);
    eq(f.invoke.mock.calls.length,writes.length+loads.length);
    eq(f.solve.mock.calls.length,solved?1:0);
    mark('final',...after.map(shifts),writes.length,maxActive,commitN,current().externalEditConflict);
    mark('finish',await wire.finish());
    return {mode,arm,logs};
  }finally{
    resume.resolve();held.resolve();solve.resolve();
    detach();vi.clearAllTimers();vi.useRealTimers();
    await wire.dispose();
  }
}

for(const mode of smoke?['unframed-route','loaded-route','empty-route']:modes){
  it('isolated '+mode,async()=>{
    const data=await one(mode);
    writeFileSync(join(area,mode+'.json'),JSON.stringify(data)+'\n',{flag:'wx'});
  },30_000);
}
