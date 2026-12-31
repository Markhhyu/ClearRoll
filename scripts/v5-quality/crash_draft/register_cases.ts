// Copy to the isolated desktop's src/state/w18.test.ts. Run in Vitest/Node.
// The clock, display bytes, host and thumbnail completion are synthetic.
// The scheduler, entry checks, full-frame publication and gesture are real.
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';

const previous = JSON.parse(readFileSync(process.env.W18_TIMES!, 'utf8'));
const instrumented = process.env.W18_TAPS === 'yes';
const trace: [string,number,number][] = [];
const attempt = () => trace.filter(([k]) => k.startsWith('attempt.')).at(-1);
const labels = () => trace.map(([k]) => k);

beforeEach(() => {
  vi.resetModules();
  vi.useFakeTimers();
  trace.length = 0;
  vi.stubGlobal('__gapMark', (tag:string,a:number,b:number) => trace.push([tag,a,b]));
});
afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function fixture(hold=270, thumb=30) {
  const session = await import('./session');
  const {renderScheduler: clock, FULL_DELAY_MS} = await import('./renderScheduler');
  const {createSessionRuntime} = await import('./sessionRuntime');
  const {frameImages} = await import('./frames');
  const {installHostPort} = await import('../ports/host');
  const platform = await import('../platform');
  vi.spyOn(platform,'platform').mockReturnValue({log:vi.fn()} as never);
  expect(FULL_DELAY_MS).toBe(400);
  const get = session.sessionStore.getState, set = session.sessionStore.setState;
  const initial = get();
  set({selection:'chart.png',engineSession:'fixture',nativeSize:{width:5000,height:3000},
    sidecar:{...initial.sidecar,processVersion:2},view:{...initial.view,fit:true},
    hello:{methods:['render_linear_print','prepare_linear_view'],process_versions:[1,2]} as never});
  const tiers:string[] = [], errors:unknown[] = [];
  const later = (ms:number) => new Promise(done => setTimeout(done,ms));
  installHostPort({
    async render(_sid:string,tier:string) {
      tiers.push(tier);
      if (tier === 'full') await later(hold);
      return {tier,width:32,height:24};
    }
  } as never);
  const noop = () => {};
  const runtime = createSessionRuntime({
    get,getForView:get,set,sync:{configuredProfileRefKey:'',sentParams:get().sidecar.params},
    hostViews:()=>false,foregroundWork:noop,resumePreviewsWhenIdle:noop,
    resolveCurrentFilmEdge:noop,viewLongEdge:()=>0,previewEdge:()=>2560,
    notePrintCommitted:noop,refreshExposureReading:noop,resolvePendingPlacement:()=>false,
    noteError:(_label:string,e:unknown)=>errors.push(e),scheduleLatitudeRefresh:noop,
    refreshThumb:()=>later(thumb),
  } as never);
  await runtime.requestPrint();
  expect(errors).toEqual([]);
  expect(tiers).toEqual(['live']);
  const req = session.linearViewportRequest()!;
  expect(req.current()).toBe(true);
  const draw = vi.fn(() => true);
  function register() {
    return session.registerLinearViewport(req,draw,vi.fn());
  }
  function move(reason:string) {
    const n = draw.mock.calls.length;
    const ok = session.previewLinearAdjustment(a=>({...a,exposure:1}),performance.now());
    expect(ok).toBe(reason==='ok');
    expect(draw.mock.calls.length-n).toBe(Number(reason==='ok'||reason==='draw'));
    if (instrumented) expect(attempt()?.[0]).toBe('attempt.'+reason);
    expect(errors).toEqual([]);
  }
  return {clock,frameImages,get,set,session,req,draw,register,move,tiers,errors};
}

it('last opportunity is the first accepted move, not registration',async()=>{
  const {move,register,tiers,req} = await fixture();
  await vi.advanceTimersByTimeAsync(390);
  register();
  await vi.advanceTimersByTimeAsync(9);
  move('ok');
  await vi.advanceTimersByTimeAsync(500);
  expect(req.current()).toBe(true);
  move('ok');
  expect(tiers).toEqual(['live']);
});

it('same registration, move after timer: busy, then stale, then absent',async()=>{
  const {clock,move,register,tiers,req} = await fixture();
  await vi.advanceTimersByTimeAsync(390);
  const drop = register();
  await vi.advanceTimersByTimeAsync(11);
  expect(clock.inFlight && req.current()).toBe(true);
  move('busy');
  await vi.advanceTimersByTimeAsync(270);
  expect(clock.inFlight).toBe(true); // full published, thumbnail pending
  expect(req.current()).toBe(false);
  move('stale');
  await vi.advanceTimersByTimeAsync(30);
  expect(clock.inFlight).toBe(false);
  move('stale');
  drop();
  move('absent');
  expect(tiers).toEqual(['live','full']);
  if (instrumented) {
    for (const name of ['fullOn','thumbOn','thumbOff','fullOff']) expect(labels()).toContain(name);
  }
});

it('same generation, different owner only after a successful draw',async()=>{
  const {move,register,req,clock} = await fixture();
  const dropA = register();
  move('ok');
  move('ok');
  register();
  dropA(); // old cleanup must not remove the replacement
  expect(req.current()).toBe(true);
  expect(clock.inFlight).toBe(false);
  move('owner');
  if (instrumented) expect(attempt()).toEqual(['attempt.owner',2,1]);
});

it('same generation and session, only the print identity changed',async()=>{
  const {frameImages,register,move,req,clock} = await fixture();
  const original = frameImages.print!;
  register();
  const generation = clock.current;
  frameImages.print = {...original};
  expect(clock.current).toBe(generation);
  expect(req.current()).toBe(false);
  move('stale');
  // Restore the object in this fixture only. Production must never reuse
  // an old registration by ignoring an identity change.
  frameImages.print = original;
  expect(req.current()).toBe(true);
  move('ok');
});

it('busy masks the ownership conflict only while the renderer is occupied',async()=>{
  const {register,move,clock} = await fixture();
  register();
  move('ok');
  register();
  clock.inFlight = true;
  move('busy');
  clock.inFlight = false;
  move('owner');
});

it('changing the entry before any success has no owner conflict',async()=>{
  const {move,register,draw} = await fixture();
  register();
  draw.mockReturnValueOnce(false);
  move('draw');
  register();
  move('ok');
  if (instrumented) expect(attempt()).toEqual(['attempt.ok',2,0]);
});

it('generation mismatch and view mismatch each stop a live entry',async()=>{
  const {move,register,clock,get,set} = await fixture();
  register();
  const view = get().view;
  set({view:{...view,fit:false}});
  move('stale');
  set({view});
  clock.scheduleDecode(()=>{});
  move('decode');
  clock.clearDecode();
  clock.invalidate();
  move('stale');
});

it('in-flight rejection is transient if the same current entry survives',async()=>{
  const {move,register,clock} = await fixture();
  register();
  clock.inFlight = true;
  move('busy');
  clock.inFlight = false;
  move('ok');
});

it('a fresh valid registration restores drawing after replacement without a prior gesture', async()=>{
  const {session,move,clock,register,draw} = await fixture();
  const drop = register();
  await vi.advanceTimersByTimeAsync(401);
  move('busy');
  await vi.advanceTimersByTimeAsync(300);
  move('stale');
  drop();
  move('absent');
  expect(clock.inFlight).toBe(false);
  session.registerLinearViewport(session.linearViewportRequest()!,draw,vi.fn());
  move('ok');
});

// Inputs contain offsets from the first ordinary reply. No observed draw
// count, second response, full request time or exposure drives the schedule.
async function replay(row: {ready: number, points: number[]}, withhold = false) {
  const {register,session,tiers,clock,errors} = await fixture();
  if (withhold) clock.clearFull();
  const drawn:number[] = [];
  let now = 0, active = false;
  for (const [i,t] of row.points.entries()) {
    if (!active && row.ready <= t) {
      await vi.advanceTimersByTimeAsync(Math.floor(row.ready)-now);
      now = Math.floor(row.ready);
      register();
      active = true;
    }
    await vi.advanceTimersByTimeAsync(Math.floor(t)-now);
    now = Math.floor(t);
    if (session.previewLinearAdjustment(a=>a,performance.now())) drawn.push(i+1);
  }
  expect(errors).toEqual([]);
  expect(active).toBe(true);
  expect(tiers).toEqual(drawn.length ? ['live'] : ['live','full']);
  return drawn;
}

expect(previous).toHaveLength(9);
for (const [index,row] of previous.entries()) {
  it('previous event order '+(index+1), async()=>{
    const drawn = await replay(row);
    expect(drawn).toEqual(row.points.map((_:number,i:number)=>i+1).slice(row.missed));
  });
}

// Change only the queued full timer. Never override inFlight or accept a
// stale frame. This is a diagnostic counterfactual, not a product fix.
for (const [index,before] of [[0,7],[1,6],[4,8]]) {
  it('withhold full before dispatch '+(index+1), async()=>{
    expect(previous[index].missed).toBe(25);
    const drawn = await replay(previous[index],true);
    expect(drawn).toEqual(Array.from({length:25},(_,i)=>i+1).slice(before));
  });
}
