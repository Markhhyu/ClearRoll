// Copied into a disposable source tree only. No real Tauri, image, or settings requests.
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { expect, it, vi } from 'vitest';
import { DEFAULT_CLIPBOARD_GROUPS } from '@shared/clipboard';
import { decodeSidecar, encodeSidecar, newSidecar } from '@shared/sidecar';

const f = vi.hoisted(() => ({
  invoke: vi.fn(), state: vi.fn(),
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
vi.mock('./thumbs', () => ({ thumbs: { invalidate: vi.fn(), setPrint: vi.fn(), setFallback: vi.fn() } }));
vi.mock('./displayCache', () => ({
  displayCacheKey: async () => null, readDisplayCache: async () => null,
  writeDisplayCache: async () => true, forgetDisplayMemoryCache: vi.fn(), peekDisplayCache: vi.fn(() => null),
}));
vi.mock('../ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({
    state: f.state,
  }),
}));


const A = 'A.NEF', B = 'B.NEF';
const arm = process.env.Q_ARM!;
const area = process.env.Q_AREA!;
const smoke = process.env.Q_MODE === 'smoke';
const exe = process.env.Q_EXE!;
const research = arm === 'R' || arm === 'X';
const original = arm === 'R' || arm === 'M';
type Obj = Record<string, any>;
const eq = (l: any, r: any) => expect(l).toStrictEqual(r);
const pack = (o: any) => JSON.parse(JSON.stringify(o));
const routes = ['library', 'sync', 'paste'];
const normal = ['plain', 'legacy', 'active', 'implicit', 'sibling'];
const suspect = ['active-schema', 'active-pv', 'broken', 'missing', 'empty'];
const cases = [...normal, 'root-schema', 'root-pv', ...suspect];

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


function recipe(ev: number, pv2 = true): Obj {
  const item = structuredClone(newSidecar());
  if (pv2) item.processVersion = 2;
  item.adjustments.exposure = ev;
  item.state = 'processed';
  const result = pack(encodeSidecar(decodeSidecar(pack(encodeSidecar(item)))));
  eq([result.schemaVersion, result.processVersion, result.adjustments.exposure], [3, pv2 ? 2 : undefined, ev]);
  eq(result.state, {processed: {}});
  return result;
}

function fixture(kind: string): Obj {
  const base = recipe(0.125, kind !== 'legacy');
  if (kind === 'root-schema') base.schemaVersion = 99;
  if (kind === 'root-pv') base.processVersion = 99;
  if (kind === 'empty') base.activeVariantId = 'absent';
  if (['plain', 'legacy', 'root-schema', 'root-pv', 'empty'].includes(kind)) return base;
  const other = recipe(-0.5);
  const active = recipe(0.125);
  const snapshot = recipe(-0.75);
  if (kind === 'sibling') {
    Object.assign(other, {schemaVersion: 99, futureOnly: true});
    Object.assign(snapshot, {processVersion: 99, futureOnly: true});
  }
  if (kind === 'active-schema') Object.assign(active, {schemaVersion: 99, futureOnly: true});
  if (kind === 'active-pv') Object.assign(active, {processVersion: 99, futureOnly: true});
  const implicit = kind === 'implicit';
  base.variants = [{id: 'first', name: 'first', recipe: implicit ? active : other}];
  if (kind !== 'missing') {
    base.variants.push({id: 'second', name: 'second', recipe: kind === 'broken' ? false : implicit ? other : active});
  }
  if (!implicit) base.activeVariantId = kind === 'missing' ? 'absent' : 'second';
  base.snapshots = [{id: 'snap', name: 'snap', variantId: 'first', createdAt: '2026-01-01T00:00:00Z', recipe: snapshot}];
  return base;
}

function answer(kind: string, before: Obj): Obj {
  const after = pack(before);
  after.adjustments.exposure = 0.75;
  after.state = {stale: {}};
  if (after.variants) {
    const i = ['implicit', 'missing', 'broken'].includes(kind) ? 0 : 1;
    after.activeVariantId = after.variants[i].id;
    const active = pack(after);
    delete active.activeVariantId;
    delete active.variants;
    delete active.snapshots;
    after.variants[i].recipe = active;
  }
  return after;
}

async function checkCase(route: string, kind: string) {
  expect(['M','R','W','X']).toContain(arm);
  const name = route + '-' + (smoke ? 'bridge' : kind);
  const source = recipe(0.75, false);
  const before = fixture(kind);
  const wire = start(name);
  const disk = (image: string) => wire.ask('disk', {image});
  const load = (image: string) => wire.ask('load', {image});
  try {
    for (const [image, sidecar] of [[A, source], [B, before]] as const) {
      eq(typeof await wire.ask('save', {image, sidecar}), 'string');
      eq(clean(await disk(image)), sidecar);
    }
    eq(await wire.ask('reopen'), null);
    vi.resetModules();
    vi.clearAllMocks();
    // Keep the real guard. Prove the rejection came from it, not a swallowed exception.
    const shared = await import('@shared/librarySync');
    const basic = await import('@shared/sidecar');
    const fullGuard = vi.spyOn(shared, 'canSyncRecipe');
    const rootGuard = vi.spyOn(basic, 'canSaveSidecar');
    const hello = {process_versions: [1, 2]};
    const hostState = {phase: 'ready', hello};
    f.state.mockResolvedValue(hostState);
    const loads: string[] = [];
    const writes: Obj[] = [];
    const errors: unknown[] = [];
    const tokens: Obj[] = [];
    f.invoke.mockImplementation(async (cmd: string, args: Obj) => {
      try {
        const input = pack(args);
        const image = input.image;
        if (cmd === 'sidecar_load') {
          eq(Object.keys(input), ['image']);
          eq(image, [A, B][loads.length]);
          const row = await load(image);
          expect(row._spkRevision).toBeTruthy();
          eq(row.source, {path: image, size: image.length});
          eq(clean(row), image === A ? source : before);
          eq(clean(await disk(image)), clean(row));
          tokens.push(pack(row._spkRevision));
          loads.push(image === A ? 'A' : 'B');
          return row;
        }
        eq(cmd, 'sidecar_save');
        eq(Object.keys(input).sort(), research ? ['image','sidecar','withToken'] : ['image','sidecar']);
        eq(input.withToken, research ? true : undefined);
        eq(image, B);
        eq(loads, ['A','B']);
        eq(writes.length, 0);
        eq(input.sidecar._spkRevision, tokens[1]);
        eq(input.sidecar.source, {path: B, size: B.length});
        const result = await wire.ask('save', input);
        if (research) {
          eq(Object.keys(result).sort(), ['path','token']);
          eq(result.path, tokens[1]!.key);
          eq(result.token, null);
        } else eq(result, tokens[1]!.key);
        writes.push(clean(input.sidecar));
        return result;
      } catch (err) {
        errors.push(err);
        throw err;
      }
    });
    if (route === 'library') {
      const lib = await import('./library');
      eq(lib.libraryStore.getState().catalog.entries, []);
      await lib.syncDevelopSettings([B, A]);
      eq(f.state.mock.calls.length, 1);
      eq(!!lib.libraryStore.getState().error, writes.length === 0);
    } else {
      const session = await import('./session');
      const {platform} = await import('../platform');
      const active = decodeSidecar(await platform().sidecarLoad(A));
      const store = session.sessionStore;
      store.setState({
        selection: A, picked: [B], sidecar: active, engineSession: 'source',
        hello: hello as any, hostState: hostState as any,
      });
      eq(store.getState().clipboardGroups, [...DEFAULT_CLIPBOARD_GROUPS]);
      if (route === 'paste') {
        session.copySettings();
        eq(store.getState().clipboard?.settings, active);
        await session.pasteSettings();
      } else {
        eq(route, 'sync');
        await session.syncSettings();
      }
      eq(store.getState().selection, A);
      eq(clean(encodeSidecar(store.getState().sidecar)), source);
      eq(f.state.mock.calls.length, 0);
    }
    if (errors.length) throw errors[0];
    eq(f.invoke.mock.calls.length, 2 + writes.length);
    eq(loads, ['A','B']);
    expect(tokens[0]!.key).not.toBe(tokens[1]!.key);
    eq(clean(await disk(A)), source);
    const after = clean(await disk(B));
    eq(writes, writes.length ? [after] : []);
    eq(await wire.ask('reopen'), null);
    const origin = clean(await load(A));
    const reopened = clean(await load(B));
    eq(origin, source);
    eq(reopened, after);
    const rpc = await wire.finish();
    eq(rpc, 15 + writes.length);
    if (normal.includes(kind)) eq(writes.length, 1);
    if (writes.length && !normal.includes(kind)) {
      eq(original && route !== 'library' && suspect.includes(kind), true);
    }
    eq(after, writes.length ? answer(kind, before) : before);
    const full = route === 'library' || !original;
    const calls = (full ? fullGuard : rootGuard).mock;
    const matches = calls.calls.flatMap(([doc, versions], i) => {
      if ((doc.raw as Obj).source?.path !== B) return [];
      eq(versions, [1, 2]);
      const reply = calls.results[i]!;
      eq(reply.type, 'return');
      return [reply.value];
    });
    eq(matches, [writes.length === 1]);
    if (!full) eq(fullGuard.mock.calls.length, 0);
    const trace = {arm, route, kind, full, matches};
    writeFileSync(join(area, name+'.guard'), JSON.stringify(trace)+'\n', {flag:'wx'});
    const result = {arm, route, kind, source, before, writes, after, reopened, origin, loads, verified: true, rpc};
    writeFileSync(join(area, name+'.json'), JSON.stringify(result)+'\n', {flag:'wx'});
  } finally {
    vi.restoreAllMocks();
    await wire.dispose();
  }
}

for (const route of routes) {
  for (const kind of smoke ? ['plain'] : cases) {
    it('ownership ' + route + '-' + (smoke ? 'bridge' : kind), () => checkCase(route, kind), 16000);
  }
}
