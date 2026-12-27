
import type { ClipboardGroup } from '@shared/clipboard';

const white = {whiteBalance:'Custom', temperature:6200, tint:8};
const lut = {id:'org.example.look',version:'1.0.0'};
function setup(kind:string) {
  const source = recipe(.75,kind==='pin');
  if (kind==='white') Object.assign(source.decode,white);
  if (kind==='pin') {
    source.packs={lut};
    source.adjustments.lookLut={...lut,strength:37};
  }
  const q4 = kind==='root-schema'||kind==='root-pv'||normal.includes(kind)||suspect.includes(kind);
  const before = fixture(q4?kind:'active');
  if (!q4) {
    const active=before.variants[1].recipe;
    if(kind==='extra')active.onlyHere=8;
    if(kind==='newer')delete before.processVersion;
    if(kind==='older')delete active.processVersion;
    if(kind==='turn')active.geometry.quarterTurns=2;
    if(kind==='mask')for(const d of [before,active])d.adjustments.local=[{kind:'future-mask'}];
    if(kind==='activeOnly'||kind==='noChange')before.adjustments.exposure=.75;
    if(kind==='rootOnly'||kind==='noChange')active.adjustments.exposure=.75;
    if(kind==='white'){
      Object.assign(before.adjustments,{temperature:3,tint:4,local:[{kind:'future-root'}]});
      before.decode.lensCorrection=true;
      Object.assign(active.adjustments,{temperature:11,tint:9,local:[{kind:'future-active'}]});
    }
  }
  return {source,before};
}

function predicted(kind:string,before:Obj){
  const acquired=kind==='acquired', conflict=kind==='conflict'||(kind==='shared'&&research);
  const allowed=kind!=='root-schema' && kind!=='root-pv' && (original||!suspect.includes(kind));
  const guard=acquired ? [] : [allowed];
  const idle=kind==='noChange'|| (kind==='activeOnly'&&original);
  const attempted=!acquired && allowed && !idle;
  const next=pack(before);
  function change(r:Obj) {
    if(kind==='white')Object.assign(r.decode,white);
    else r.adjustments.exposure=.75;
    r.state={stale:{}};
    if(kind==='pin'){
      r.packs={lut};
      r.adjustments.lookLut={...lut,strength:37};
    }
  }
  if(attempted){
    if(original||kind!=='activeOnly')change(next);
    if(original&&(kind==='white'||kind==='mask'))next.adjustments.local=[];
    if(next.variants){
      const index=['implicit','broken','missing'].includes(kind)?0:1;
      const row=next.variants[index];
      next.activeVariantId=row.id;
      if(original){
        const copy=pack(next);
        delete copy.activeVariantId;delete copy.variants;delete copy.snapshots;
        row.recipe=copy;
      } else if(kind!=='rootOnly')change(row.recipe);
    }
  }
  const final=conflict?{...before,competitor:7}:next;
  return {acquired,conflict,guard,allowed,attempted,next,final};
}

async function checkCase(route:string,kind:string){
  expect(['M','R','W','X']).toContain(arm);
  const name=route+'-'+(smoke?'bridge':kind);
  const {source,before}=setup(kind);
  const want=predicted(kind,before);
  const groups:ClipboardGroup[]=kind==='white'?['whiteBalance']:kind==='pin'?['postGrade']:[...DEFAULT_CLIPBOARD_GROUPS];
  const wire=start(name);
  const disk=(image:string)=>wire.ask('disk',{image});
  const load=(image:string)=>wire.ask('load',{image});
  try{
    for(const [image,sidecar] of [[A,source],[B,before]] as const){
      eq(typeof await wire.ask('save',{image,sidecar}),'string');
      eq(clean(await disk(image)),sidecar);
    }
    eq(await wire.ask('reopen'),null);
    vi.resetModules();
    vi.clearAllMocks();
    const shared=await import('@shared/librarySync');
    const basic=await import('@shared/sidecar');
    const fullGuard=vi.spyOn(shared,'canSyncRecipe');
    const rootGuard=vi.spyOn(basic,'canSaveSidecar');
    const session=await import('./session');
    const {platform}=await import('../platform');
    const {t}=await import('../i18n');
    const store=session.sessionStore;
    const hello={process_versions:[1,2]};
    const hostState={phase:'ready',hello};
    f.state.mockResolvedValue(hostState);
    const loads:string[]=[],tokens:Obj[]=[],attempts:Obj[]=[],writes:Obj[]=[];
    const errors:unknown[]=[];
    let acquired=false,conflict=false,competing=false;
    let held:ReturnType<typeof decodeSidecar>|undefined;
    f.invoke.mockImplementation(async (verb:string,args:Obj)=>{
      try{
        if(errors.length)throw errors[0];
        const input=pack(args),image=input.image;
        if(verb==='sidecar_load'){
          eq(input,{image});
          eq(image,[A,B][loads.length]);
          const data=await load(image);
          eq(data.source,{path:image,size:image.length});
          eq(clean(data),image===A?source:before);
          eq(clean(await disk(image)),clean(data));
          expect(data._spkRevision?.key).toBeTruthy();
          tokens.push(pack(data._spkRevision));
          loads.push(image===A?'A':'B');
          if(image===B&&(kind==='shared'||kind==='conflict')){
            const rival=await load(B);
            eq(rival.source,data.source);
            eq(clean(rival),before);
            eq(rival._spkRevision.key,tokens[1]!.key);
            eq(rival._spkRevision.base,tokens[1]!.base);
            if(research){
              expect(tokens[1]!.instance).toBeTruthy();
              eq(rival._spkRevision.instance,tokens[1]!.instance);
              expect(rival._spkRevision.reader).toBeGreaterThan(tokens[1]!.reader);
            }else{
              eq(Object.keys(rival._spkRevision).sort(),['base','key']);
              eq(rival._spkRevision,tokens[1]);
            }
            const stages = kind==='shared'?[7]:[3,7];
            let actual=rival;
            for(const marker of stages){
              if(marker===7&&kind==='conflict'){
                actual=await load(B);
                eq(actual.source,data.source);
                eq(clean(actual),{...before,competitor:3});
                eq(actual._spkRevision.key,tokens[1]!.key);
                expect(actual._spkRevision.base).not.toBe(tokens[1]!.base);
                if(research){
                  eq(actual._spkRevision.instance,tokens[1]!.instance);
                  expect(actual._spkRevision.reader).toBeGreaterThan(rival._spkRevision.reader);
                }else eq(Object.keys(actual._spkRevision).sort(),['base','key']);
              }
              actual.competitor=marker;
              eq(await wire.ask('save',{image:B,sidecar:actual}),tokens[1]!.key);
              eq(clean(await disk(B)),{...before,competitor:marker});
            }
            competing=true;
          }
          if(image===B&&want.acquired){
            eq(store.getState().selection,A);
            const b=decodeSidecar(pack(data));
            held=structuredClone(b);
            store.setState({selection:B,sidecar:b,engineSession:'new-owner',status:'new-owner-pending'});
            acquired=true;
          }
          return data;
        }
        eq(verb,'sidecar_save');
        eq(image,B);
        eq(store.getState().selection,A);
        eq([loads,attempts.length,want.attempted],[['A','B'],0,true]);
        eq(Object.keys(input).sort(),research?['image','sidecar','withToken']:['image','sidecar']);
        eq(input.withToken,research?true:undefined);
        eq(input.sidecar.source,{path:B,size:B.length});
        eq(input.sidecar._spkRevision,tokens[1]);
        const outgoing=clean(input.sidecar);
        eq(outgoing,want.next);
        attempts.push(outgoing);
        let reply;
        try{reply=await wire.ask('save',input)}
        catch(err){
          if(!want.conflict||!competing||!(err instanceof Error)||!/^EXTERNAL_EDIT_CONFLICT(: |$)/.test(err.message))throw err;
          conflict=true;
          throw err;
        }
        eq(want.conflict,false);
        eq(reply,research?{path:tokens[1]!.key,token:null}:tokens[1]!.key);
        writes.push(outgoing);
        return reply;
      }catch(err){
        if(!(err instanceof Error && conflict && /^EXTERNAL_EDIT_CONFLICT(: |$)/.test(err.message)))errors.push(err);
        throw err;
      }
    });
    const active=decodeSidecar(await platform().sidecarLoad(A));
    const liveSource=structuredClone(active);
    store.setState({selection:A, picked:[B], sidecar:active, engineSession:'source',
      hello:hello as any, hostState:hostState as any, clipboardGroups:groups});
    eq(clean(encodeSidecar(active)),source);
    if(route==='paste'){
      session.copySettings();
      eq(store.getState().clipboard?.settings,active);
      eq(store.getState().clipboard?.groups,groups);
      await until(session.pasteSettings(),'paste');
    }else{
      eq(route,'sync');
      await until(session.syncSettings(),'sync');
    }
    if(errors.length)throw errors[0];
    const end=store.getState();
    eq([acquired,conflict,competing],[want.acquired,want.conflict,kind==='shared'||kind==='conflict']);
    eq([end.selection,end.engineSession],acquired?[B,'new-owner']:[A,'source']);
    eq(active,liveSource);
    eq(end.sidecar,acquired?held:liveSource);
    eq(clean(encodeSidecar(end.sidecar)),acquired?before:source);
    if(acquired)eq(end.status,'new-owner-pending');
    else {
      const skipped=!want.allowed||conflict;
      const status=skipped?t('clipboard.partial',{written:0,skipped:1,name:B}):
        route==='sync'?t('clipboard.syncedToFrames',{written:writes.length}):
        writes.length===0?t('clipboard.nothingToPasteTheFramesAlreadyHave'):
        t('clipboard.pastedGroupsOntoFrames',{value:groups.length,written:1});
      eq(end.status,status);
    }
    eq(f.state.mock.calls.length,0);
    eq(f.invoke.mock.calls.length,2+attempts.length);
    eq(loads,['A','B']);
    expect(tokens[0]!.key).not.toBe(tokens[1]!.key);
    eq(attempts,want.attempted?[want.next]:[]);
    eq(writes,conflict?[]:attempts);
    const spy=(original?rootGuard:fullGuard).mock;
    const guard=spy.calls.flatMap(([doc,versions],i)=>{
      if((doc.raw as Obj).source?.path!==B)return [];
      eq(versions,[1,2]);
      const r=spy.results[i]!;
      eq(r.type,'return');
      return [r.value];
    });
    eq(guard,want.guard);
    if(original)eq(fullGuard.mock.calls.length,0);
    eq(clean(await disk(A)),source);
    const after=clean(await disk(B));
    eq(after,want.final);
    eq(await wire.ask('reopen'),null);
    const origin=clean(await load(A)),reopened=clean(await load(B));
    eq(origin,source);eq(reopened,want.final);
    const rpc=await wire.finish();
    eq(rpc,kind==='shared'?19:kind==='conflict'?22:15+writes.length);
    const result={arm,route,kind,source,before,writes,after,reopened,origin,loads,verified:true,rpc,guard,conflict,acquired,attempts};
    writeFileSync(join(area,name+'.json'),JSON.stringify(result)+'\n',{flag:'wx'});
  } finally {
    vi.restoreAllMocks();
    await wire.dispose();
  }
}

for(const route of routes)for(const kind of smoke?['plain']:cases){
  it('projection '+route+'-'+(smoke?'bridge':kind),()=>checkCase(route,kind),16000);
}
