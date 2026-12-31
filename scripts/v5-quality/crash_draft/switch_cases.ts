// Append to register_cases.ts + hold_cases.ts. Synthetic host, real scheduler.
for (const flow of ['denied','timeout','return','edit','replacement','conflict','decode','in-flight','other-engine']) {
  it('departure guard: '+flow,async()=>{
    const {clock,register,tiers,session,move,set,frameImages,get}=await fixture();
    register();
    if (flow==='in-flight') await wait(401);
    const release = press();
    if (flow==='in-flight') expect(release).toBeUndefined();
    else { expect(release).toBeTypeOf('function');move('ok'); }
    let resolve!:()=>void, reject!:(e:Error)=>void;
    const ack = new Promise<void>((yes,no)=>{resolve=yes;reject=no;});
    const abandon = vi.fn(()=>{
      release?.();
      return ack;
    });
    vi.stubGlobal('__temporaryGesture',{abandon});
    vi.stubGlobal('__w20',{fence:true});
    const leaving = session.select('other.png');
    await wait(1);
    expect(abandon).toHaveBeenCalledOnce();
    if (flow==='in-flight' || flow==='other-engine') {
      // Same path with another engine must never inherit the old callback.
      set({engineSession:'changed'});
    }
    const run = vi.fn();
    if (flow==='edit' || flow==='replacement') {
      if (flow==='edit') clock.invalidate();
      clock.scheduleFull(run);
    }
    if (flow==='conflict') set({externalEditConflict:true});
    if (flow==='decode') set({redecoding:true});
    await wait(600);
    expect(run).not.toHaveBeenCalled();
    expect(count('fullOn')).toBe(Number(flow==='in-flight'));
    expect(count('published')).toBe(0);
    if (flow==='denied' || flow==='timeout') {
      const caught = expect(leaving).rejects.toThrow(flow);
      reject(new Error(flow));
      await caught;
    } else if (flow==='in-flight' || flow==='other-engine') {
      resolve();await leaving;
    } else {
      const back=session.select('chart.png');
      await wait(600);
      expect(run).not.toHaveBeenCalled();
      expect(count('fullOn')).toBe(0);
      resolve();await Promise.all([leaving,back]);
    }
    expect(abandon).toHaveBeenCalledOnce();
    await wait(1200);
    const resume = ['return','denied','timeout'].includes(flow);
    expect(get().selection).toBe('chart.png');
    expect(tiers).toEqual(resume || flow==='in-flight'?['live','full']:['live']);
    expect(count('published')).toBe(Number(resume));
    expect(run).toHaveBeenCalledTimes(Number(flow==='edit'||flow==='replacement'));
    if (resume) expect(frameImages.print?.tier).toBe('full');
  });
}

it('new engine can queue while stale departure is unresolved',async()=>{
  const {clock,set,tiers,get}=await fixture();
  const release=clock.fenceDeparture(()=>get().engineSession==='fixture',()=>true);
  clock.cancelQueued();
  set({selection:'other.png',engineSession:'other'});
  const run=vi.fn();
  clock.scheduleFull(run);
  release();release();
  await wait(900);
  expect(run).toHaveBeenCalledOnce();
  expect(tiers).toEqual(['live']);
});

// The first candidate skipped the second abandon and only waited on #1.
for (const refuse of [0,1,2]) for (const order of [[1,2],[2,1]])
it('second cancellation must drain both '+order+' refused '+refuse,async()=>{
  const {session,get}=await fixture();
  const cancelled:number[]=[];
  let generation=1,done=false;
  const resolve:Record<number,()=>void>={};
  vi.stubGlobal('__w20',{fence:true});
  vi.stubGlobal('__temporaryGesture',{abandon(){
    cancelled.push(generation);
    const number=generation;
    return new Promise<void>((yes,no)=>{
      resolve[number]=()=>number===refuse ? no(new Error('denied')) : yes();
    });
  }});
  const first=session.select('b.png');
  await wait(20);
  expect(cancelled).toEqual([1]);
  generation=2;
  const second=session.select('c.png');
  await wait(20);
  const back=session.select('chart.png').finally(()=>{done=true;});
  const outcomes=Promise.allSettled([first,second,back]);
  expect(cancelled).toEqual([1,2]);
  resolve[order[0]!]!();
  await wait(600);
  expect(done).toBe(false);
  expect(count('fullOn')).toBe(0);
  resolve[order[1]!]!();
  const results=await outcomes;
  expect(results.map(r=>r.status)).toEqual([refuse===1?'rejected':'fulfilled',
    refuse?'rejected':'fulfilled',refuse?'rejected':'fulfilled']);
  expect(get().selection).toBe('chart.png');
  await wait(900);
  expect(count('published')).toBe(1);
});
