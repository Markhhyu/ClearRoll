// W21. Append after register_cases.ts, hold_cases.ts and switch_cases.ts.
for (const elapsed of [399,400,650]) {
  it('resume only the remaining delay at '+elapsed,async()=>{
    const {clock,register,tiers}=await fixture();
    vi.stubGlobal('__w20',{remaining:true});
    register();
    await wait(100);
    const restore=press()!;
    const finish=clock.fenceDeparture(()=>true,()=>true);
    restore();
    await wait(elapsed-100);
    expect(tiers).toEqual(['live']);
    finish();finish();
    expect(tiers).toEqual(['live']);
    expect(trace.find(e=>e[0]==='delay')?.[2]).toBe(Math.max(0,400-elapsed));
    await wait(302);
    expect(tiers).toEqual(['live','full']);
    expect(count('published')).toBe(1);
  });
}

for (const timing of ['parked','queued','started']) {
  it('second press relative to immediate callback: '+timing,async()=>{
    const {clock,register,tiers,move}=await fixture();
    vi.stubGlobal('__w20',{remaining:true});
    register();
    const first=press()!;
    const done=clock.fenceDeparture(()=>true,()=>true);
    first();await wait(610);
    if (timing!=='parked') done();
    if (timing==='started') await wait(1);
    const second=press();
    done();
    if (timing==='started') {
      expect(second).toBeUndefined();
      expect(clock.inFlight).toBe(true);
      move('busy');
    } else {
      expect(second).toBeTypeOf('function');
      await wait(500);
      expect(tiers).toEqual(['live']);
      move('ok');second!();second!();
      await wait(399);
      expect(tiers).toEqual(['live']);
    }
    await wait(500);
    expect(tiers).toEqual(['live','full']);
    expect(count('published')).toBe(1);
  });
}

it('a replacement at 600 ms receives its own deadline',async()=>{
  const {clock,tiers}=await fixture();
  vi.stubGlobal('__w20',{remaining:true});
  const done=clock.fenceDeparture(()=>true,()=>true);
  await wait(600);
  const run=vi.fn();
  clock.scheduleFull(run);
  await wait(150);
  done();
  expect(trace.find(e=>e[0]==='delay')?.[2]).toBe(250);
  await wait(249);
  expect(run).not.toHaveBeenCalled();
  await wait(1);
  expect(run).toHaveBeenCalledOnce();
  expect(tiers).toEqual(['live']);
});

for (const changed of ['intent','generation','conflict']) {
  it('no expired callback after '+changed,async()=>{
    const {clock,tiers}=await fixture();
    vi.stubGlobal('__w20',{remaining:true});
    let owner=true,healthy=true;
    const end=clock.fenceDeparture(()=>owner,()=>healthy);
    await wait(450);
    if (changed==='intent') owner=false;
    if (changed==='generation') clock.invalidate();
    if (changed==='conflict') healthy=false;
    end();await wait(900);
    expect(tiers).toEqual(['live']);
    expect(count('published')).toBe(0);
  });
}
