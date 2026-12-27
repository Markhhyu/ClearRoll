// Only imported in a disposable, instrumented editor. No real files, process or window.
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it, vi } from 'vitest';
import { encodeSidecar, newSidecar } from '@shared/sidecar';
import { framingKey } from '@shared/filmEdge';
import cases from './edge_cases.json';

const f = vi.hoisted(() => ({ solve: vi.fn(), state: vi.fn(), save: vi.fn(), log: vi.fn() }));
vi.mock('../platform', async (original) => ({
  ...await original<typeof import('../platform')>(),
  platform: () => ({ sidecarSave: f.save, log: f.log, setTitle: vi.fn(), message: vi.fn() }),
}));
vi.mock('./thumbs', () => ({ thumbs: { setPaused: vi.fn(), invalidate: vi.fn(), setPrint: vi.fn() } }));
vi.mock('../ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({ solve: f.solve, state: f.state, onState: vi.fn() }),
}));
vi.mock('../app/libraryActions', async (original) => ({
  ...await original<typeof import('../app/libraryActions')>(), notifyLibraryRecipeSaved: vi.fn(),
}));

const arm = process.env.Q_ARM!;
const A = 'A.NEF', B = 'B.NEF';
const mark = { key: 'A', tag: 'issued' };
const existing = { key: 'A', tag: 'previous' };
const eq = (a: unknown, b: unknown) => expect(a).toStrictEqual(b);
const pair = (s: any) => [s.params.yFilterShift, s.params.mFilterShift];
const wait = () => Promise.withResolvers<void>();
type Gate = ReturnType<typeof wait>;
type Job = { task: Promise<void>; done: Gate; index: number };

async function run(mode: string) {
  vi.resetModules();
  vi.clearAllMocks();
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  const logs: any[] = [];
  const note = (...event: unknown[]) => logs.push(event);
  const base = mode === 'sentinel';
  const profile = mode.startsWith('pre-');
  const pinned = /^(unconfigured|refresh)-/.test(mode);
  const receipt = mode === 'receipt';
  const session = await import('./session');
  const store = session.sessionStore;
  const get = store.getState;
  const set = (patch: any) => store.setState(patch);
  const p = session.guardProbe;
  const transitions: string[][] = [];
  const writes: any[] = [];
  const hello = { methods: ['render_view'] };
  const ready = { phase: 'ready', hello };
  function sidecar(path: string) {
    const s = structuredClone(newSidecar());
    s.state = 'processed';
    s.params.filmEdge.seeded = true;
    s.params.filmEdge.framing = framingKey(s.geometry);
    [s.params.yFilterShift, s.params.mFilterShift] = path === A ? [0.4, -0.3] : [0.65, -0.35];
    if (profile || pinned) s.packs = { film: { id: 'trial', version: '1' } };
    if (!receipt) s.raw._spkRevision = path === A ? existing : { key: 'B', tag: 'previous' };
    return s;
  }
  set({
    selection: A, engineSession: 's1', sidecar: sidecar(A), hostState: ready, hello,
    developing: false, status: 'ready', lastError: null,
    frames: [A, B].map(path => ({ path, name: path, size: 5, mtime_ms: 0 })),
  });
  let cached: any = get().sidecar.params;
  let cacheWrites = 0;
  Object.defineProperty(p.sync, 'sentParams', {
    get: () => cached,
    set(value: unknown) { cacheWrites++; cached = value; },
    configurable: true,
  });
  let printing = 0;
  const preparations: Gate[] = [];
  p.print = () => {
    printing++;
    return preparations.shift()?.promise ?? Promise.resolve();
  };
  const gates: Gate[] = [];
  f.solve.mockImplementation((sid, kind) => {
    eq([sid, kind], [get().engineSession, 'both']);
    const gate = wait();
    gates.push(gate);
    note('submit', gates.length, get().selection);
    return gate.promise;
  });
  const sent = wait(), deliver = wait();
  f.save.mockImplementation(async (image, document) => {
    const n = writes.length + 1;
    const token = document._spkRevision;
    eq(image, get().selection);
    eq(pair(document), pair(get().sidecar));
    eq(document, encodeSidecar(get().sidecar));
    const expected = receipt ? (arm === 'R' && n === 2 ? mark : undefined) :
      (image === A ? existing : { key: 'B', tag: 'previous' });
    eq(token, expected);
    writes.push(structuredClone(document));
    note('store', image, ...pair(document), token?.tag ?? 'none');
    if (receipt && n === 1) {
      sent.resolve();
      await deliver.promise;
    }
    return arm === 'R' ? { path: image, token: receipt && n === 1 ? mark : null } : image;
  });
  const original = store.subscribe;
  const detach = original((next, prior) => {
    transitions.push(Object.keys(next).filter(k => !Object.is(Reflect.get(next, k), Reflect.get(prior, k))).sort());
  });
  let listeners = 0;
  const observer = vi.spyOn(store, 'subscribe').mockImplementation(listener => {
    const off = original(listener);
    listeners++;
    let running = true;
    return () => {
      eq(running, true);
      running = false;
      listeners--;
      off();
    };
  });
  const counts = () => [
    p.scheduleSave, p.pushUndo, printing, cacheWrites, writes.length,
    p.queue.hasPendingDocument, p.queue.hasPendingWrites, f.log.mock.calls.length,
  ];
  const flush = async () => {
    eq(await session.flushSave(), true);
    eq([p.queue.hasPendingDocument, p.queue.hasPendingWrites, get().savingEdits], [false, false, false]);
  };
  function edit(y = 0.25, m = -0.15) {
    session.setEnlarger(v => ({ ...v, yFilterShift: y, mFilterShift: m }));
    eq(pair(get().sidecar), [y, m]);
    eq(p.queue.hasPendingDocument, true);
  }
  function attach(task: Promise<void>, index: number): Job {
    eq(gates.length, index);
    eq(get().developing, true);
    eq(listeners, base ? 0 : 1);
    return { task, index, done: gates[index - 1]! };
  }
  function begin(): Job {
    const n = gates.length + 1;
    eq(get().developing, false);
    return attach(session.solveNow(), n);
  }
  async function end(j: Job, error: boolean) {
    if (error) j.done.reject(new Error('reply-' + j.index));
    else j.done.resolve();
    await j.task;
  }
  async function accept(j: Job, error = false) {
    const location = get().selection;
    const was = pair(get().sidecar);
    const before = [p.scheduleSave, p.pushUndo, printing, cacheWrites, writes.length];
    eq(p.queue.hasPendingWrites, false);
    expect(was).not.toEqual([0, 0]);
    await end(j, error);
    eq([listeners, get().developing, get().selection], [0, false, location]);
    const delta = [p.scheduleSave, p.pushUndo, printing, cacheWrites, writes.length].map((n,i) => n - before[i]!);
    eq(delta, error ? [0, 0, 0, 0, 0] : [1, 1, 2, 1, 0]);
    eq(p.queue.hasPendingDocument, !error);
    eq(pair(get().sidecar), error ? was : [0, 0]);
    if (error) {
      expect(get().lastError).toContain('reply-' + j.index);
      expect(get().status).toContain('reply-' + j.index);
    } else {
      eq(cached, null);
      eq(get().status, (await import('../i18n')).t('session.solved'));
    }
    await flush();
    eq(writes.length, before[4]! + Number(!error));
    note('accepted', j.index, error, location, ...delta);
  }
  async function stale(j: Job, error: boolean, owns: boolean) {
    const before = get();
    const cachedBefore = cached;
    const prior = counts();
    const start = transitions.length;
    const expectedListeners = listeners - Number(owns);
    const content = structuredClone(before.sidecar);
    const snapshot = () => [get().undo, get().redo, get().lastError, encodeSidecar(get().sidecar), cached];
    const frozen = structuredClone(snapshot());
    const solving = (await import('../i18n')).t('session.solving');
    await end(j, error);
    const observed = transitions.slice(start);
    const reset = owns && before.status === solving;
    eq(observed, owns ? [reset ? ['developing', 'status'] : ['developing']] : []);
    eq(counts(), prior);
    eq(Object.is(cached, cachedBefore), true);
    eq(get().sidecar, content);
    eq(snapshot(), frozen);
    eq(listeners, expectedListeners);
    eq(get().status, reset ? 'ready' : before.status);
    eq(get().developing, owns ? false : before.developing);
    note('stale', j.index, error, owns, observed, listeners);
  }
  function removed() {
    set({ engineSession: null });
    eq([get().developing, listeners], [false, 0]);
  }
  function adopt(path: string, busy: boolean, id: string | null) {
    p.frameOpen.begin();
    set({
      selection: path, engineSession: id, sidecar: sidecar(path), developing: busy,
      status: busy ? 'opening' : 'ready', lastError: 'keep', hostState: ready, undo: [], redo: [],
    });
  }
  async function lose(how: string) {
    const failed = how === 'no-backend'
      ? { phase: 'ready', hello: { backend: { available: false, error: 'device-offline' } } }
      : how === 'restart' ? { phase: 'restarting' } : { phase: 'failed', reason: 'offline' };
    f.state.mockResolvedValue(failed);
    await p.lifecycle.connect();
    eq(get().hostState.phase, how === 'restart' ? 'restarting' : 'failed');
    eq(get().engineSession, how === 'no-backend' ? 's1' : null);
    if (how === 'no-backend') eq((get().hostState as any).reason, 'device-offline');
    else if (how !== 'restart') eq(get().status, 'offline');
    eq([listeners, get().developing], [0, false]);
    eq(gates.length, 1);
    await session.solveNow();
    eq(gates.length, 1);
    note('lost', how, get().engineSession !== null);
  }
  async function check() {
    note('start', mode);
    if (base) {
      const old = begin();
      set({ engineSession: null });
      adopt(B, true, null);
      eq([get().developing, get().lastError], [true, 'keep']);
      await end(old, true);
      eq(get().developing, false);
      expect(get().lastError).toContain('reply-1');
      eq([p.scheduleSave, printing, writes.length], [0, 0, 0]);
      note('detected', 'busy-and-error');
      return;
    }
    if (mode === 'valid') {
      const j = begin();
      await session.solveNow();
      eq(gates.length, 1);
      return accept(j);
    }
    if (mode === 'current-error') {
      await accept(begin(), true);
      return accept(begin());
    }
    if (receipt) {
      edit(0.50, -0.20);
      const first = session.flushSave();
      await sent.promise;
      const prior = get().sidecar;
      const j = begin();
      deliver.resolve();
      eq(await first, true);
      const expected = arm === 'R' ? { ...prior, raw: { ...prior.raw, _spkRevision: mark } } : prior;
      eq(get().sidecar, expected);
      eq(get().sidecar.params === prior.params, true);
      eq(writes.length, 1);
      return accept(j);
    }
    if (profile) return prepare();
    if (pinned) {
      p.sync.configuredProfileRefKey = 'trial@1';
      const job = begin();
      if (mode.startsWith('refresh-')) set({ catalog: { ...get().catalog } });
      p.sync.configuredProfileRefKey = null;
      set({ status: 'updated', lastError: 'new-error' });
      if (mode.startsWith('refresh-')) p.sync.configuredProfileRefKey = 'trial@1';
      await stale(job, mode.endsWith('-err'), true);
      eq([get().lastError, get().status], ['new-error', 'updated']);
      return;
    }
    const old = begin();
    const error = mode.endsWith('-err');
    const name = mode.slice(0, mode.lastIndexOf('-'));
    if (mode.startsWith('other-') || mode.startsWith('same-')) {
      const same = mode.startsWith('same-');
      if (same) await lose('reopen');
      else removed();
      adopt(same ? A : B, false, same ? 's1' : 's2');
      const next = begin();
      const oldError = name.endsWith('-err');
      if (same) {
        await accept(next, error);
        await stale(old, oldError, false);
      } else {
        await stale(old, oldError, false);
        await accept(next, error);
      }
      return;
    }
    if (['edit-away', 'edit-failed'].includes(name)) { edit(); await flush(); }
    if (['away', 'back', 'edit-away'].includes(name)) {
      removed();
      adopt(B, true, null);
      if (name === 'back') {
        adopt(A, true, null);
        set({ undo: [sidecar(B)], redo: [sidecar(A)] });
        eq([get().undo.length, get().redo.length], [1, 1]);
      }
      await stale(old, error, false);
      eq([get().status, get().developing, get().lastError], ['opening', true, 'keep']);
      eq(get().selection, name === 'back' ? A : B);
      return;
    }
    if (['failed', 'restart', 'no-backend', 'reopen', 'edit-failed'].includes(name)) {
      await lose(name);
      if (name === 'reopen') adopt(A, false, 's1');
      await stale(old, error, false);
      if (name === 'reopen') await accept(begin());
      return;
    }
    if (['pending', 'drained', 'undo'].includes(name)) {
      edit();
      if (name === 'drained') await flush();
      if (name === 'undo') edit(0.40, -0.30);
    } else if (name === 'exposure') {
      session.setEnlarger(v => ({ ...v, printBrightnessStops: 0.4 }));
      eq(get().sidecar.params.printBrightnessStops, 0.4);
    } else {
      const key = ({ conflict: 'externalEditConflict', batch: 'batchExporting', decode: 'redecoding' } as any)[name];
      expect(key).toBeTruthy();
      set({ [key]: true });
      set({ [key]: false });
    }
    if (name !== 'pending') set({ status: 'manual', lastError: 'keep' });
    const frozen = structuredClone(encodeSidecar(get().sidecar));
    await stale(old, error, true);
    await flush();
    const manual = ['pending', 'drained', 'undo', 'exposure'].includes(name);
    eq(writes.length, Number(manual));
    if (manual) eq(writes[0], frozen);
    if (name === 'exposure') {
      eq(writes[0].params.printBrightnessStops, 0.4);
      note('brightness', writes[0].params.printBrightnessStops);
    }
    await accept(begin());
  }
  async function prepare() {
    const initial = wait();
    preparations.push(initial);
    const first = session.solveNow();
    const configure = () => { p.sync.configuredProfileRefKey = 'trial@1'; };
    eq([printing, listeners, gates.length, get().developing], [1, 1, 0, false]);
    if (mode === 'pre-valid') {
      configure();
      initial.resolve();
      await Promise.resolve();
      return accept(attach(first, 1));
    }
    if (mode === 'pre-early' || mode === 'pre-late') {
      const later = wait();
      preparations.push(later);
      const second = session.solveNow();
      eq([printing, listeners, gates.length], [2, 1, 0]);
      configure();
      if (mode === 'pre-early') {
        initial.resolve();
        await first;
        eq([listeners, gates.length, get().developing], [1, 0, false]);
        later.resolve();
        await Promise.resolve();
      } else {
        later.resolve();
        await Promise.resolve();
        eq([listeners, gates.length, get().developing], [1, 1, true]);
        const state = get();
        initial.resolve();
        await first;
        eq(get() === state, true);
      }
      return accept(attach(second, 1));
    }
    if (mode === 'pre-inflight') {
      await session.solveNow();
      eq([printing, listeners, gates.length], [2, 0, 0]);
      configure();
      initial.resolve();
      await first;
      eq([gates.length, get().developing], [0, false]);
      return accept(begin());
    }
    if (mode === 'pre-edit') edit();
    if (mode === 'pre-away' || mode === 'pre-back') {
      removed();
      adopt(B, true, null);
      if (mode === 'pre-back') adopt(A, false, 's1');
    }
    if (mode === 'pre-obsolete') { set({ batchExporting: true }); set({ batchExporting: false }); }
    if (['pre-edit','pre-obsolete','pre-away','pre-back'].includes(mode)) eq(listeners, 0);
    if (mode !== 'pre-mismatch') configure();
    const snapshot = get();
    const cost = counts();
    if (mode === 'pre-reject' || mode === 'pre-obsolete') initial.reject(new Error('configuration'));
    else initial.resolve();
    await first;
    eq([listeners, gates.length], [0, 0]);
    if (mode === 'pre-reject') {
      expect(get().lastError).toContain('configuration');
      eq([get().developing, p.scheduleSave, cacheWrites], [false, 0, 0]);
    } else {
      eq(snapshot === get(), true);
      eq(counts(), cost);
    }
    await flush();
    eq(writes.length, Number(mode === 'pre-edit'));
    note('not-sent', mode === 'pre-reject');
  }

  try {
    await check();
    await flush();
    eq([listeners, f.solve.mock.calls.length, f.save.mock.calls.length, preparations.length],
       [0, gates.length, writes.length, 0]);
    eq(p.scheduleSave, p.pushUndo);
    note('finish', gates.length, writes.length, p.scheduleSave, printing, listeners);
    return { mode, arm, logs };
  } finally {
    observer.mockRestore();
    detach();
    vi.clearAllTimers();
    vi.useRealTimers();
  }
}

for (const mode of process.env.Q_MODE === 'sentinel' ? ['sentinel'] : cases) {
  it('isolated ' + mode, async () => {
    const data = await run(mode);
    writeFileSync(join(process.env.Q_AREA!, mode + '.json'), JSON.stringify(data) + '\n', { flag: 'wx' });
  }, 30_000);
}
