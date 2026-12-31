// Append to register_cases.ts in one isolated Vitest module to reuse W18's
// real scheduler, session, full publisher, anonymous timings and fake host.
const press = () => (globalThis as unknown as {__w19Pause:()=>undefined|(()=>void)}).__w19Pause();
const wait = (ms:number) => vi.advanceTimersByTimeAsync(ms);
const count = (k:string) => labels().filter(n=>n===k).length;

it('press at 399ms, first effective input at 401ms, unchanged release',async()=>{
  const {clock,register,tiers,move,frameImages} = await fixture();
  await wait(390);register();await wait(9);
  const end=press()!;
  await wait(2);move('ok');
  expect(tiers).toEqual(['live']);
  end();end();
  await wait(399);expect(tiers).toEqual(['live']);
  await wait(301);
  expect(tiers).toEqual(['live','full']);
  expect(frameImages.print?.tier).toBe('full');
  expect(count('rearm')).toBe(1);
  expect(clock.inFlight).toBe(false);
});

it('late press must not stop running full or bypass current()',async()=>{
  const {clock,register,tiers,move}=await fixture();
  register();await wait(401);
  expect(press()).toBeUndefined();
  expect(clock.inFlight).toBe(true);
  move('busy');await wait(300);move('stale');
  expect(tiers).toEqual(['live','full']);
  expect(count('held')).toBe(0);
});

it('no pending work must stay empty',async()=>{
  const {clock,tiers}=await fixture();
  clock.clearFull();expect(press()).toBeUndefined();
  await wait(800);expect(tiers).toEqual(['live']);
});

for (const path of ['photo','session','generation','decode','conflict','zoom','replacement','export']) {
  it('refuse obsolete job after '+path,async()=>{
    const {clock,set,get,tiers,frameImages}=await fixture();
    const end=press()!;
    if(path==='photo') set({selection:'next.png'});
    if(path==='session') set({engineSession:'next'});
    if(path==='generation') clock.invalidate();
    if(path==='decode') clock.scheduleDecode(()=>{});
    if(path==='conflict') set({externalEditConflict:true} as never);
    if(path==='zoom') set({view:{...get().view,fit:false}});
    if(path==='replacement') frameImages.print={...frameImages.print!};
    if(path==='export') set({batchExporting:true} as never);
    end();end();await wait(800);
    expect(count('retired')).toBe(1);
    expect(tiers).toEqual(['live']);
  });
}

it('old release cannot replace a newer timer even within the same generation',async()=>{
  const {clock,tiers}=await fixture();
  const a=press()!;
  const latest=vi.fn();
  clock.scheduleFull(latest);
  const b=press()!;
  a();await wait(500);
  expect(latest).not.toHaveBeenCalled();
  b();a();b();await wait(600);
  expect(count('rearm')).toBe(1);
  expect(latest).toHaveBeenCalledTimes(1);
  expect(tiers).toEqual(['live']);
});

it('a second short drag still restores the latest pending full once',async()=>{
  const {tiers}=await fixture();
  const a=press()!;
  a();await wait(200);
  const b=press()!;
  await wait(300);
  expect(tiers).toEqual(['live']);
  b();await wait(800);
  expect(tiers).toEqual(['live','full']);
});

for (const [i,row] of previous.entries()) {
  it('held historical order '+(i+1),async()=>{
    const {register,tiers,session,errors}=await fixture();
    const drawn:number[]=[];
    let finish:(()=>void)|undefined, now=0, active=false;
    for(const [j,t] of row.points.entries()) {
      if(!active && row.ready<=t){
        await wait(Math.floor(row.ready)-now);now=Math.floor(row.ready);
        register();active=true;
      }
      await wait(Math.floor(t)-now);now=Math.floor(t);
      if(!j) finish=press();
      if(session.previewLinearAdjustment(a=>a,performance.now())) drawn.push(j+1);
    }
    expect(finish).toBeTypeOf('function');
    const expected=row.points.flatMap((t:number,k:number)=>t>=row.ready?[k+1]:[]);
    expect(drawn).toEqual(expected);
    expect(tiers).toEqual(['live']);
    // Same-document release without a replacement job exercises rearming.
    // The real edited release and its replacement request are checked on desktop.
    finish!();await wait(800);
    expect(tiers).toEqual(['live','full']);
    expect(errors).toEqual([]);
  });
}

// Use the actual research begin/finish/abandon and pause wrappers. Substitute
// a minimal DOM, a receipt and a reset callback, not an actual navigation.
import {createRequire} from 'node:module';
const script = createRequire(process.env.W18_TIMES!);
for(const reason of ['same','escape','pointercancel','switch','slow-switch']) {
  it('mounted decision end: '+reason,async()=>{
    const {session,tiers,register,move,set}=await fixture();
    register();
    const reset=vi.fn(), push=vi.fn();
    const ctx={
      event:{type:'pointerdown',button:0,isPrimary:true},addEventListener:vi.fn(),
      __w19Pause:press,__gapMark:(globalThis as any).__gapMark,__w19:{},
      __draftStudy:{image:'chart.png',last:4},fixture:{store:session.sessionStore},
      storage:async(_:string,a:any)=>{
        if(reason==='slow-switch') await new Promise(r=>setTimeout(r,550));
        return [a.change,a.kind,a.parent];
      }
    } as any;
    vi.stubGlobal('window',ctx);
    vi.stubGlobal('MutationObserver',class {observe(){}});
    vi.stubGlobal('requestAnimationFrame',()=>1);
    vi.stubGlobal('document',{createElement:()=>({style:{}}),body:{appendChild:vi.fn()},querySelector:()=>({})});
    script('./decision.cjs').connect({track:'rail',point:'live',target:1,isolated:true});
    script('./hold.cjs').install('hold');
    const g=ctx.__temporaryGesture;
    g.begin(0,push,reset);
    expect(count('held')).toBe(1);
    move('ok');
    if(reason==='same') g.finish(0);
    else if(reason.endsWith('switch')) {
      const leaving=g.abandon('switch');
      if (reason==='slow-switch') await wait(551);
      await leaving;
      set({selection:'next.png',engineSession:'other'});
    } else g.abandon(reason);
    await ctx.__decisions.drain();
    await wait(900);
    expect(ctx.__decisions.snapshot().edits.map((e:any)=>e.kind)).toEqual(['cancel']);
    expect(reset).toHaveBeenCalledTimes(reason==='same'?0:1);
    expect(push).not.toHaveBeenCalled();
    expect(count('rearm')).toBe(1);
    // A switch request is not yet a session change. The parked job can be
    // requeued while the cancellation receipt is outstanding.
    if(reason==='slow-switch') expect(tiers).toEqual(['live','full']);
    else if(!reason.endsWith('switch')) expect(tiers).toEqual(['live','full']);
  });
}
