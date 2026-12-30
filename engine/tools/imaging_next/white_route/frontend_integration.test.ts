// CR396-STAGE2 #404 WHITE-CACHE reachability: real mainline frontend modules
// over a real installed content-pack registry.
//
// The business modules (session, filmActions, sessionRuntime, packRefs,
// sidecar, stocks, hostLifecycle) are the verbatim mainline 824f5f5e sources.
// Only the platform, host and pack ports are simulated; the pack port calls
// the compiled mainline pack harness against a real installed Packs root, so
// catalog entries and profile roots come from the actual registry. Every
// simulated port is recorded as such in the output.
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { HelloResult, HostState } from '@shared/protocol';
import { decodeSidecar, encodeSidecar } from '@shared/sidecar';

const fake = vi.hoisted(() => {
  const sidecars = new Map<string, unknown>();
  const saves: { path: string; sidecar: unknown }[] = [];
  const logs: string[] = [];
  const base: Record<string, unknown> = {
    kind: 'browser',
    sidecarLoad: async (image: string) => {
      const value = sidecars.get(image);
      return value === undefined ? null : JSON.parse(JSON.stringify(value));
    },
    sidecarSave: async (image: string, sidecar: unknown) => {
      const copy = JSON.parse(JSON.stringify(sidecar));
      sidecars.set(image, copy);
      saves.push({ path: image, sidecar: copy });
      return 'simulated-sidecar:' + image;
    },
    pairLoad: async () => null,
    pairSave: async () => {},
    pairList: async () => [],
    listImages: async () => [],
    expandPaths: async (paths: string[]) =>
      paths.map((p) => ({ path: p, name: p.split('/').pop() ?? p, size: 1, mtime_ms: 0 })),
    pathExists: async () => false,
    setTitle: async () => {},
    log: (level: string, message: string) => {
      logs.push(level + ':' + message);
    },
    onOpenPaths: () => () => {},
    onDrop: () => () => {},
    takeLaunchPaths: async () => [],
    agentChanges: async () => null,
    confirm: async () => true,
    message: async () => {},
    catalogThumbRead: async () => null,
    catalogThumbSave: async () => '',
    catalogThumbRemove: async () => {},
    storeRead: async () => null,
    storeWrite: async () => {},
    pairCreate: async () => {
      throw new Error('pair creation is not used in this probe');
    },
    pairDelete: async () => {},
    appPaths: async () => ({
      appData: '(simulated)', sidecars: '(simulated)', logs: '(simulated)',
      home: '(simulated)', pictures: '(simulated)', os: 'simulated', version: 'simulated',
    }),
    testBridgeConfig: async () => ({ enabled: false, dataDir: null }),
    testBridgeReadLogs: async () => ({ file: null, directory: '(simulated)', lineCount: 0, lines: [] }),
  };
  const platform = new Proxy(base, {
    get(target, prop) {
      if (prop in target) return (target as Record<string, unknown>)[String(prop)];
      return async () => null;
    },
  });
  return { sidecars, saves, logs, platform };
});

vi.mock('../platform', () => ({
  platform: () => fake.platform,
  baseName: (p: string) => p.split(/[\\/]/).pop() ?? p,
  dirName: (p: string) => {
    const i = Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'));
    return i > 0 ? p.slice(0, i) : p;
  },
  joinPath: (dir: string, name: string) => dir.replace(/[\\/]$/, '') + '/' + name,
}));

interface FrontendConfig {
  packId: string;
  stock: string;
  printStock: string;
  harness: string;
  packsRoot: string;
  builtins: string;
  zipB: string;
  catalogPath: string;
  outPath: string;
  versions: { A: string; B: string };
  references: { A: string; B: string };
}

const configPath = process.env.WHITE_ROUTE_FRONTEND_CONFIG;
if (!configPath) throw new Error('WHITE_ROUTE_FRONTEND_CONFIG is required');
const config = JSON.parse(fs.readFileSync(configPath, 'utf8')) as FrontendConfig;

const harnessCalls: { args: string[]; result: unknown }[] = [];

function harness(...args: string[]): Record<string, any> {
  const env = { ...process.env };
  delete env.SPK_V2_REFERENCE_OPTICAL;
  const stdout = execFileSync(config.harness, [config.packsRoot, ...args], {
    encoding: 'utf8', env, timeout: 60_000,
  });
  const parsed = JSON.parse(stdout.trim()) as Record<string, any>;
  harnessCalls.push({ args, result: parsed });
  return parsed;
}

function sha256File(file: string): string {
  return createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

function installedProfile(root: string, stock: string) {
  const file = path.join(root, stock + '.json');
  const doc = JSON.parse(fs.readFileSync(file, 'utf8')) as {
    info?: { stock?: string; reference_illuminant?: string };
  };
  return {
    path: file,
    sha256: sha256File(file),
    stock: doc.info?.stock ?? null,
    reference_illuminant: doc.info?.reference_illuminant ?? null,
  };
}

function makeHost() {
  const events: Record<string, unknown>[] = [];
  let roots: string[] = [];
  let sequence = 0;
  const hello = {
    methods: ['render_view'],
    process_versions: [1, 2],
    backend: { available: true },
    capabilities: { backend: {} },
    view_options: [],
  } as unknown as HelloResult;
  const ready = { phase: 'ready', hello } as HostState;
  const image = (tier: string) => ({
    width: 6, height: 4, data: new Uint8Array(6 * 4 * 4), format: 'rgba8' as const,
    colorSpace: 'sRGB' as const, tier: tier as never, reprinted: false, ms: 1,
  });
  const port = {
    state: async () => ready,
    hello: async () => hello,
    restart: async () => {},
    diagnostics: async () => ({}),
    memoryReport: async () => ({}),
    onState: (_cb: (state: HostState) => void) => () => {},
    setProfileRoots: async (next: string[]) => {
      roots = [...next];
      events.push({ kind: 'setProfileRoots', roots: [...roots] });
    },
    open: async (p: string, params: Record<string, any>, _decode: unknown, processVersion?: number) => {
      const session = 'sim-session-' + (++sequence);
      events.push({
        kind: 'open', path: p, session, roots: [...roots],
        params: {
          film_stock: params?.film_stock ?? null,
          print_stock: params?.print_stock ?? null,
        },
        processVersion: processVersion ?? null,
      });
      return { session, width: 6, height: 4, kind: 'raw', metadata: { orientation: 1 } };
    },
    close: async (session: string) => {
      events.push({ kind: 'close', session, roots: [...roots] });
    },
    render: async (session: string, tier: string) => {
      events.push({ kind: 'render', session, tier, roots: [...roots] });
      return image(tier);
    },
    renderView: async (session: string, tier: string, opts: Record<string, any>) => {
      events.push({
        kind: 'renderView', session, tier, roots: [...roots],
        process_version: opts?.process_version ?? null,
      });
      return image(tier);
    },
    renderSource: async (session: string) => {
      events.push({ kind: 'renderSource', session, roots: [...roots] });
      return image('full');
    },
    setParams: async (session: string, delta: Record<string, any>) => {
      events.push({
        kind: 'setParams', session, roots: [...roots],
        delta: {
          film_stock: delta?.film_stock ?? null,
          print_stock: delta?.print_stock ?? null,
        },
        deltaKeys: Object.keys(delta ?? {}),
      });
      return {};
    },
    updatePair: async () => {
      throw new Error('pair update is not used in this probe');
    },
    redecode: async () => {
      throw new Error('redecode is not used in this probe');
    },
    sceneLatitude: async () => ({}),
    solve: async () => ({}),
    pickNeutral: async () => ({ temperature_k: 5500, tint: 0 }),
    sampleLinearPrint: async () => ({ rgb: [0, 0, 0], linear: [0, 0, 0] }),
    thumbnail: async () => {
      throw new Error('thumbnail is simulated unavailable');
    },
    probe: async () => ({}),
    cancel: async () => true,
    prefetch: async () => {},
    retouchApply: async () => ({}),
    retouchSync: async () => ({}),
  };
  return { port, events, roots: () => [...roots] };
}

function makePackPort() {
  const calls: Record<string, unknown>[] = [];
  const port = {
    list: async () => {
      const data = harness('list');
      calls.push({ kind: 'list', root: data.root, packs: data.packs });
      return { root: data.root, packs: data.packs ?? [] };
    },
    profileRoots: async (refs: readonly { id: string; version: string }[]) => {
      const roots: string[] = [];
      for (const ref of refs) {
        const data = harness('profile_roots', ref.id, ref.version);
        calls.push({ kind: 'profileRoots', ref, roots: data.roots ?? [] });
        roots.push(...(data.roots ?? []));
      }
      return roots;
    },
    install: async () => {
      throw new Error('install is driven by the real harness in this probe');
    },
    uninstall: async () => {
      throw new Error('uninstall is not used in this probe');
    },
    setActive: async () => {
      throw new Error('setActive is not used in this probe');
    },
    setIgnored: async () => {
      throw new Error('setIgnored is not used in this probe');
    },
    repositoryList: async () => ({ configured: false, packs: [] }),
    repositoryInstall: async () => {
      throw new Error('repository install is not used in this probe');
    },
    lut: async () => {
      throw new Error('LUT packs are not used in this probe');
    },
    presets: async () => [],
    watermarks: async () => [],
    borders: async () => [],
  };
  return { port, calls };
}

async function loadSession() {
  vi.resetModules();
  const hostModule = await import('../ports/host');
  const packModule = await import('../ports/packs');
  const host = makeHost();
  const pack = makePackPort();
  hostModule.installHostPort(host.port as never);
  packModule.installPackPort(pack.port as never);
  const session = await import('./session');
  return { session, host, pack };
}

function savedSidecar(image: string) {
  const raw = fake.sidecars.get(image);
  return raw === undefined ? null : decodeSidecar(JSON.parse(JSON.stringify(raw)));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(performance, 'now').mockReturnValue(10_000);
  vi.stubGlobal('window', { addEventListener: vi.fn(), removeEventListener: vi.fn() });
  vi.stubGlobal('fetch', async (url: unknown) => {
    if (String(url).includes('StockCatalog.json')) {
      const catalog = JSON.parse(fs.readFileSync(config.catalogPath, 'utf8'));
      return { json: async () => catalog } as never;
    }
    throw new Error('network disabled in frontend probe');
  });
  fake.sidecars.clear();
  fake.saves.length = 0;
  fake.logs.length = 0;
  harnessCalls.length = 0;
});

afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('real mainline frontend over a real installed pack registry', () => {
  it('observes selection, same-name reselect, adjustment, open and same-session reload', async () => {
    const preList = harness('list');
    const preRow = preList.packs.find((p: any) => p.id === config.packId);
    expect(preRow).toBeTruthy();
    expect(preRow.active).toBe(config.versions.A);
    expect(preRow.installed.map((r: any) => r.version)).toEqual([config.versions.A]);
    const rootA = harness('resolve_ref', config.packId, config.versions.A, config.stock).root as string;
    const profileA = installedProfile(rootA, config.stock);
    expect(profileA.stock).toBe(config.stock);
    expect(profileA.reference_illuminant).toBe(config.references.A);

    const observations: Record<string, unknown> = {
      simulated: {
        platform: 'in-memory sidecar store and platform port; marked simulated',
        host: 'recording host port that returns fixed 6x4 images and records dispatched calls; marked simulated',
        pack: 'pack port calls the compiled mainline 824f5f5e pack harness against the real installed Packs root',
        network: 'fetch is stubbed to the exported mainline StockCatalog.json; no network',
      },
      preconditions: {
        list_before_A: preRow,
        root_A: rootA,
        profile_A: profileA,
      },
    };

    let { session, host, pack } = await loadSession();
    await session.boot();
    await vi.advanceTimersByTimeAsync(50);
    let state = session.sessionStore.getState();
    const catalogA = state.catalog.stock(config.stock);
    expect(catalogA).toBeTruthy();
    expect(catalogA?.pack).toEqual({ id: config.packId, version: config.versions.A });
    expect(catalogA?.targetPrint).toBe(config.printStock);

    // New photo1, then pick the installed pack stock through the real door.
    await session.select('/owned/photo1.dng');
    await vi.advanceTimersByTimeAsync(100);
    const beforeChoose1 = host.events.length;
    const sessionIdChoose1 = session.sessionStore.getState().engineSession;
    session.selectFilmStock(config.stock);
    await vi.advanceTimersByTimeAsync(150);
    await session.flushSave();
    state = session.sessionStore.getState();
    expect(state.sidecar.params.filmStock).toBe(config.stock);
    expect(state.sidecar.packs?.film).toEqual({ id: config.packId, version: config.versions.A });
    const choose1Events = host.events.slice(beforeChoose1);
    const choose1RootsIndex = choose1Events.findIndex(
      (e) => e.kind === 'setProfileRoots' && (e.roots as string[]).length > 0,
    );
    const choose1ParamsIndex = choose1Events.findIndex(
      (e) => e.kind === 'setParams' && (e.delta as any)?.film_stock === config.stock,
    );
    expect(choose1RootsIndex).toBeGreaterThanOrEqual(0);
    expect(choose1ParamsIndex).toBeGreaterThan(choose1RootsIndex);
    const choose1Roots = choose1Events[choose1RootsIndex];
    const choose1Params = choose1Events[choose1ParamsIndex];
    expect(choose1Roots?.roots).toEqual([rootA]);
    expect(choose1Params?.session).toBe(sessionIdChoose1);
    expect(choose1Params?.roots).toEqual([rootA]);
    expect((choose1Params?.delta as any)?.film_stock).toBe(config.stock);
    expect((choose1Params?.delta as any)?.print_stock).toBe(config.printStock);
    const saved1 = savedSidecar('/owned/photo1.dng');
    expect(saved1?.packs?.film).toEqual({ id: config.packId, version: config.versions.A });
    observations.photo1_choose_A = {
      session_before: sessionIdChoose1,
      session_after: session.sessionStore.getState().engineSession,
      sidecar_pin: state.sidecar.packs?.film,
      saved_sidecar_pin: saved1?.packs?.film,
      dispatched: choose1Events.filter((e) => ['setProfileRoots', 'setParams', 'open', 'renderView', 'render'].includes(String(e.kind))),
      profile_at_root: profileA,
    };

    // Install B through the real mainline local installer, then refresh the real catalog.
    const installB = harness('install', config.zipB, config.builtins);
    expect(installB.ok).toBe(true);
    const rowAfterB = harness('list').packs.find((p: any) => p.id === config.packId);
    expect(rowAfterB.active).toBe(config.versions.B);
    expect(rowAfterB.installed.map((r: any) => r.version)).toEqual([config.versions.B, config.versions.A]);
    const rootB = harness('resolve_ref', config.packId, config.versions.B, config.stock).root as string;
    const profileB = installedProfile(rootB, config.stock);
    expect(profileB.stock).toBe(config.stock);
    expect(profileB.reference_illuminant).toBe(config.references.B);
    expect(profileA.sha256).not.toBe(profileB.sha256);

    await session.refreshPackCatalog();
    await vi.advanceTimersByTimeAsync(50);
    state = session.sessionStore.getState();
    const catalogB = state.catalog.stock(config.stock);
    expect(catalogB?.pack).toEqual({ id: config.packId, version: config.versions.B });
    expect(state.sidecar.packs?.film).toEqual({ id: config.packId, version: config.versions.A });

    const sessionId1 = state.engineSession;
    const beforeReloadA = host.events.length;
    await session.requestPrint();
    await vi.advanceTimersByTimeAsync(150);
    const reloadAEvents = host.events.slice(beforeReloadA);
    const reloadARootsIndex = reloadAEvents.findIndex(
      (e) => e.kind === 'setProfileRoots' && (e.roots as string[]).length > 0,
    );
    const reloadAParamsIndex = reloadAEvents.findIndex((e) => e.kind === 'setParams');
    expect(reloadARootsIndex).toBeGreaterThanOrEqual(0);
    expect(reloadAParamsIndex).toBeGreaterThan(reloadARootsIndex);
    const reloadARoots = reloadAEvents[reloadARootsIndex];
    const reloadAParams = reloadAEvents[reloadAParamsIndex];
    expect(reloadARoots?.roots).toEqual([rootA]);
    expect(reloadAParams?.session).toBe(sessionId1);
    expect((reloadAParams?.delta as any)?.film_stock).toBe(config.stock);
    expect((reloadAParams?.delta as any)?.print_stock).toBe(config.printStock);
    expect(reloadAParams?.roots).toEqual([rootA]);
    expect(reloadAEvents.some((e) => e.kind === 'open')).toBe(false);
    observations.photo1_same_session_reload_A = {
      session_before: sessionId1,
      session_after: session.sessionStore.getState().engineSession,
      dispatched: reloadAEvents.filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind))),
      sidecar_pin: session.sessionStore.getState().sidecar.packs?.film,
      profile_at_root: profileA,
    };

    // New photo2: catalog active B gives the frame a B pin.
    await session.select('/owned/photo2.dng');
    await vi.advanceTimersByTimeAsync(100);
    const beforeChoose2 = host.events.length;
    const sessionIdChoose2 = session.sessionStore.getState().engineSession;
    session.selectFilmStock(config.stock);
    await vi.advanceTimersByTimeAsync(150);
    await session.flushSave();
    state = session.sessionStore.getState();
    expect(state.sidecar.packs?.film).toEqual({ id: config.packId, version: config.versions.B });
    const choose2Events = host.events.slice(beforeChoose2);
    const choose2RootsIndex = choose2Events.findIndex(
      (e) => e.kind === 'setProfileRoots' && (e.roots as string[]).length > 0,
    );
    const choose2ParamsIndex = choose2Events.findIndex(
      (e) => e.kind === 'setParams' && (e.delta as any)?.film_stock === config.stock,
    );
    expect(choose2RootsIndex).toBeGreaterThanOrEqual(0);
    expect(choose2ParamsIndex).toBeGreaterThan(choose2RootsIndex);
    const choose2Roots = choose2Events[choose2RootsIndex];
    const choose2Params = choose2Events[choose2ParamsIndex];
    expect(choose2Roots?.roots).toEqual([rootB]);
    expect(choose2Params?.session).toBe(sessionIdChoose2);
    expect(choose2Params?.roots).toEqual([rootB]);
    expect((choose2Params?.delta as any)?.film_stock).toBe(config.stock);
    expect((choose2Params?.delta as any)?.print_stock).toBe(config.printStock);
    const saved2 = savedSidecar('/owned/photo2.dng');
    expect(saved2?.packs?.film).toEqual({ id: config.packId, version: config.versions.B });
    observations.photo2_choose_B = {
      session_before: sessionIdChoose2,
      session_after: session.sessionStore.getState().engineSession,
      sidecar_pin: state.sidecar.packs?.film,
      saved_sidecar_pin: saved2?.packs?.film,
      dispatched: choose2Events.filter((e) => ['setProfileRoots', 'setParams', 'open', 'renderView', 'render'].includes(String(e.kind))),
      profile_at_root: profileB,
    };

    // Cross-photo open: switch to saved photo1 (pin A) then back to saved photo2 (pin B).
    const beforeOpenA = host.events.length;
    await session.select('/owned/photo1.dng');
    await vi.advanceTimersByTimeAsync(150);
    const openAEvents = host.events.slice(beforeOpenA);
    const openARootsIndex = openAEvents.findIndex(
      (e) => e.kind === 'setProfileRoots' && (e.roots as string[]).length > 0,
    );
    const openAIndex = openAEvents.findIndex((e) => e.kind === 'open' && e.path === '/owned/photo1.dng');
    expect(openARootsIndex).toBeGreaterThanOrEqual(0);
    expect(openAIndex).toBeGreaterThan(openARootsIndex);
    const openARoots = openAEvents[openARootsIndex];
    const openA = openAEvents[openAIndex];
    expect(openARoots?.roots).toEqual([rootA]);
    expect(openA?.roots).toEqual([rootA]);
    expect((openA?.params as any)?.film_stock).toBe(config.stock);
    expect((openA?.params as any)?.print_stock).toBe(config.printStock);
    expect(openAEvents
      .filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind)))
      .some((e) => Array.isArray(e.roots) && (e.roots as string[]).includes(rootB))).toBe(false);
    expect(savedSidecar('/owned/photo1.dng')?.packs?.film).toEqual({ id: config.packId, version: config.versions.A });
    observations.open_photo1_A = {
      dispatched: openAEvents.filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind))),
      sidecar_pin: session.sessionStore.getState().sidecar.packs?.film,
      profile_at_root: profileA,
    };

    const beforeOpenB = host.events.length;
    await session.select('/owned/photo2.dng');
    await vi.advanceTimersByTimeAsync(150);
    const openBEvents = host.events.slice(beforeOpenB);
    const openBRootsIndex = openBEvents.findIndex(
      (e) => e.kind === 'setProfileRoots' && (e.roots as string[]).length > 0,
    );
    const openBIndex = openBEvents.findIndex((e) => e.kind === 'open' && e.path === '/owned/photo2.dng');
    expect(openBRootsIndex).toBeGreaterThanOrEqual(0);
    expect(openBIndex).toBeGreaterThan(openBRootsIndex);
    const openBRoots = openBEvents[openBRootsIndex];
    const openB = openBEvents[openBIndex];
    expect(openBRoots?.roots).toEqual([rootB]);
    expect(openB?.roots).toEqual([rootB]);
    expect((openB?.params as any)?.film_stock).toBe(config.stock);
    expect((openB?.params as any)?.print_stock).toBe(config.printStock);
    expect(openBEvents
      .filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind)))
      .some((e) => Array.isArray(e.roots) && (e.roots as string[]).includes(rootA))).toBe(false);
    expect(savedSidecar('/owned/photo2.dng')?.packs?.film).toEqual({ id: config.packId, version: config.versions.B });
    observations.open_photo2_B = {
      dispatched: openBEvents.filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind))),
      sidecar_pin: session.sessionStore.getState().sidecar.packs?.film,
      profile_at_root: profileB,
    };

    // Same-name reselect on old photo1 keeps the stored A pin (not a version switch).
    await session.select('/owned/photo1.dng');
    await vi.advanceTimersByTimeAsync(150);
    const beforeReselect = host.events.length;
    session.selectFilmStock(config.stock);
    await vi.advanceTimersByTimeAsync(150);
    await session.flushSave();
    const reselectEvents = host.events.slice(beforeReselect);
    expect(session.sessionStore.getState().sidecar.packs?.film).toEqual({ id: config.packId, version: config.versions.A });
    expect(savedSidecar('/owned/photo1.dng')?.packs?.film).toEqual({ id: config.packId, version: config.versions.A });
    expect(reselectEvents.some((e) => Array.isArray(e.roots) && (e.roots as string[]).includes(rootB))).toBe(false);
    observations.same_name_reselect_photo1 = {
      sidecar_pin: session.sessionStore.getState().sidecar.packs?.film,
      saved_sidecar_pin: savedSidecar('/owned/photo1.dng')?.packs?.film,
      dispatched: reselectEvents.filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind))),
    };

    // Ordinary adjustment keeps the A pin and root.
    const beforeAdjust = host.events.length;
    session.setAdjustments((a) => ({ ...a, exposure: 0.25 }));
    await vi.advanceTimersByTimeAsync(250);
    await session.flushSave();
    const adjustEvents = host.events.slice(beforeAdjust);
    expect(session.sessionStore.getState().sidecar.packs?.film).toEqual({ id: config.packId, version: config.versions.A });
    expect(savedSidecar('/owned/photo1.dng')?.packs?.film).toEqual({ id: config.packId, version: config.versions.A });
    expect(adjustEvents.some((e) => e.kind === 'renderView' || e.kind === 'render')).toBe(true);
    expect(adjustEvents.some((e) => Array.isArray(e.roots) && (e.roots as string[]).includes(rootB))).toBe(false);
    observations.adjust_photo1 = {
      sidecar_pin: session.sessionStore.getState().sidecar.packs?.film,
      saved_sidecar_pin: savedSidecar('/owned/photo1.dng')?.packs?.film,
      dispatched: adjustEvents.filter((e) => ['setProfileRoots', 'setParams', 'renderView', 'render'].includes(String(e.kind))),
    };

    // Save, then simulate an application restart with a fresh module graph and
    // the same simulated platform sidecar store.
    await session.flushSave();
    const saved1BeforeRestart = savedSidecar('/owned/photo1.dng');
    expect(saved1BeforeRestart?.packs?.film).toEqual({ id: config.packId, version: config.versions.A });

    const restarted = await loadSession();
    await restarted.session.boot();
    await vi.advanceTimersByTimeAsync(50);
    expect(restarted.session.sessionStore.getState().catalog.stock(config.stock)?.pack)
      .toEqual({ id: config.packId, version: config.versions.B });
    const beforeReopenA = restarted.host.events.length;
    await restarted.session.select('/owned/photo1.dng');
    await vi.advanceTimersByTimeAsync(150);
    const reopenAEvents = restarted.host.events.slice(beforeReopenA);
    const reopenARootsIndex = reopenAEvents.findIndex(
      (e) => e.kind === 'setProfileRoots' && (e.roots as string[]).length > 0,
    );
    const reopenAIndex = reopenAEvents.findIndex((e) => e.kind === 'open' && e.path === '/owned/photo1.dng');
    expect(reopenARootsIndex).toBeGreaterThanOrEqual(0);
    expect(reopenAIndex).toBeGreaterThan(reopenARootsIndex);
    const reopenA = reopenAEvents[reopenAIndex];
    const reopenARoots = reopenAEvents[reopenARootsIndex];
    expect(reopenARoots?.roots).toEqual([rootA]);
    expect(reopenA?.roots).toEqual([rootA]);
    expect((reopenA?.params as any)?.film_stock).toBe(config.stock);
    expect((reopenA?.params as any)?.print_stock).toBe(config.printStock);
    expect(restarted.session.sessionStore.getState().sidecar.packs?.film)
      .toEqual({ id: config.packId, version: config.versions.A });
    observations.reopen_photo1_A = {
      dispatched: reopenAEvents.filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind))),
      sidecar_pin: restarted.session.sessionStore.getState().sidecar.packs?.film,
      profile_at_root: profileA,
    };

    const beforeReopenB = restarted.host.events.length;
    await restarted.session.select('/owned/photo2.dng');
    await vi.advanceTimersByTimeAsync(150);
    const reopenBEvents = restarted.host.events.slice(beforeReopenB);
    const reopenBRootsIndex = reopenBEvents.findIndex(
      (e) => e.kind === 'setProfileRoots' && (e.roots as string[]).length > 0,
    );
    const reopenBIndex = reopenBEvents.findIndex((e) => e.kind === 'open' && e.path === '/owned/photo2.dng');
    expect(reopenBRootsIndex).toBeGreaterThanOrEqual(0);
    expect(reopenBIndex).toBeGreaterThan(reopenBRootsIndex);
    const reopenB = reopenBEvents[reopenBIndex];
    const reopenBRoots = reopenBEvents[reopenBRootsIndex];
    expect(reopenBRoots?.roots).toEqual([rootB]);
    expect(reopenB?.roots).toEqual([rootB]);
    expect((reopenB?.params as any)?.film_stock).toBe(config.stock);
    expect((reopenB?.params as any)?.print_stock).toBe(config.printStock);
    expect(restarted.session.sessionStore.getState().sidecar.packs?.film)
      .toEqual({ id: config.packId, version: config.versions.B });
    observations.reopen_photo2_B = {
      dispatched: reopenBEvents.filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind))),
      sidecar_pin: restarted.session.sessionStore.getState().sidecar.packs?.film,
      profile_at_root: profileB,
    };

    // Same-session reload on photo2 with pin B.
    const sessionIdReloadB = restarted.session.sessionStore.getState().engineSession;
    await restarted.session.refreshPackCatalog();
    const beforeReloadB = restarted.host.events.length;
    await restarted.session.requestPrint();
    await vi.advanceTimersByTimeAsync(150);
    const reloadBEvents = restarted.host.events.slice(beforeReloadB);
    const reloadBRootsIndex = reloadBEvents.findIndex(
      (e) => e.kind === 'setProfileRoots' && (e.roots as string[]).length > 0,
    );
    const reloadBParamsIndex = reloadBEvents.findIndex((e) => e.kind === 'setParams');
    expect(reloadBRootsIndex).toBeGreaterThanOrEqual(0);
    expect(reloadBParamsIndex).toBeGreaterThan(reloadBRootsIndex);
    const reloadBRoots = reloadBEvents[reloadBRootsIndex];
    const reloadBParams = reloadBEvents[reloadBParamsIndex];
    expect(reloadBRoots?.roots).toEqual([rootB]);
    expect(reloadBParams?.session).toBe(sessionIdReloadB);
    expect(reloadBParams?.roots).toEqual([rootB]);
    expect((reloadBParams?.delta as any)?.film_stock).toBe(config.stock);
    expect((reloadBParams?.delta as any)?.print_stock).toBe(config.printStock);
    expect(reloadBEvents.some((e) => e.kind === 'open')).toBe(false);
    observations.photo2_same_session_reload_B = {
      session_before: sessionIdReloadB,
      session_after: restarted.session.sessionStore.getState().engineSession,
      dispatched: reloadBEvents.filter((e) => ['setProfileRoots', 'setParams', 'open'].includes(String(e.kind))),
      sidecar_pin: restarted.session.sessionStore.getState().sidecar.packs?.film,
      profile_at_root: profileB,
    };
    observations.reopen_after_restart = {
      catalog_pack_after_restart: restarted.session.sessionStore.getState().catalog.stock(config.stock)?.pack ?? null,
      saved_photo1_pin: saved1BeforeRestart?.packs?.film ?? null,
    };
    observations.saved_sidecar_paths = Array.from(fake.sidecars.keys());
    observations.sidecar_save_count = fake.saves.length;
    observations.harness_calls = harnessCalls;
    observations.pack_port_calls = pack.calls;
    observations.host_events_initial = host.events;
    observations.host_events_restarted = restarted.host.events;
    observations.final_list = harness('list');
    observations.saved_photo1 = savedSidecar('/owned/photo1.dng');
    observations.saved_photo2 = savedSidecar('/owned/photo2.dng');

    fs.mkdirSync(path.dirname(config.outPath), { recursive: true });
    fs.writeFileSync(config.outPath, JSON.stringify(observations, null, 2), 'utf8');
  });
});
