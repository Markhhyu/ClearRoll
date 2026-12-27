// Stage-one characterization, not acceptance of these writes. The known bad
// outcomes and the replacement criteria are paired in STAGE1-COUNTEREXAMPLES.md.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ClipboardGroup } from '@shared/clipboard';
import { decodeSidecar } from '@shared/sidecar';
import { t } from '../../src/i18n';
import * as platformModule from '../../src/platform';
import { browserPlatform } from '../../src/platform/browser';
import { hostPort } from '../../src/ports/host';
import { libraryStore, syncDevelopSettings } from '../../src/state/library';
import { copySettings, pasteSettings, sessionStore, syncSettings } from '../../src/state/session';

const a = '/mock/A.ARW';
const b = '/mock/B.ARW';
const hello = {
  protocol: 1, host_version: 'test', build_info: '', backend: { api: 'mock', device_name: 'mock' },
  capabilities: null, resources_dir: '', process_versions: [1, 2],
};
const revision = { key: b, base: 'a'.repeat(64) };
const white = { whiteBalance: 'Custom', temperature: 6200, tint: 8 };

function recipe(exposure: number) {
  return { schemaVersion: 3, processVersion: 2, state: { processed: {} }, adjustments: { exposure } };
}

const sibling = { id: 'first', name: 'First', recipe: recipe(-0.5) };
const active = { id: 'second', name: 'Second', recipe: recipe(0.125) };
const target = {
  ...recipe(0.125), _spkRevision: revision, activeVariantId: active.id, variants: [sibling, active],
  snapshots: [{ id: 'snap', name: 'Snap', variantId: sibling.id, createdAt: '2026-01-01T00:00:00Z', recipe: recipe(-0.75) }],
};

// Keep the raw rows independent. Encoding this fixture through encodeSidecar
// would overwrite the active row before the action under test even starts.
function withActive(row: unknown) {
  return { ...target, variants: [sibling, { ...active, recipe: row }] };
}

beforeEach(() => {
  const memory = new Map<string, string>();
  vi.stubGlobal('window', { localStorage: {
    getItem: (key: string) => memory.get(key) ?? null,
    setItem: (key: string, value: string) => memory.set(key, value),
  } });
  vi.spyOn(hostPort(), 'state').mockResolvedValue({ phase: 'ready', hello });
});

afterEach(() => {
  sessionStore.setState(sessionStore.getInitialState(), true);
  libraryStore.setState(libraryStore.getInitialState(), true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const editorRoutes = ['sync', 'paste'] as const;
const routes = ['library', ...editorRoutes] as const;
type Route = typeof routes[number];

interface SavedTarget {
  activeVariantId: string;
  variants: { recipe: unknown }[];
}

async function run(route: Route, before: SavedTarget, options: {
  group?: ClipboardGroup;
  race?: 'browser' | 'reject';
  takeOver?: boolean;
} = {}) {
  const group = options.group ?? 'postGrade';
  const source = group === 'whiteBalance' ? { ...recipe(0.75), decode: white } : recipe(0.75);
  const other = browserPlatform();
  await other.sidecarSave(a, source);
  await other.sidecarSave(b, before);
  const client = browserPlatform();
  vi.spyOn(platformModule, 'platform').mockReturnValue(client);
  const read = client.sidecarLoad;
  let firstRead: unknown;
  let secondRead: unknown;
  let competing: unknown;
  const loads = vi.spyOn(client, 'sidecarLoad').mockImplementation(async path => {
    const snapshot = await read(path);
    if (path === b) firstRead = structuredClone(snapshot);
    if (path === b && options.race) {
      secondRead = await other.sidecarLoad(b);
      if (!secondRead || typeof secondRead !== 'object') throw Error('Missing competing baseline');
      await other.sidecarSave(b, { ...secondRead, competitor: 7 });
      competing = await other.sidecarLoad(b);
    }
    if (path === b && options.takeOver) {
      sessionStore.setState({ selection: b, sidecar: decodeSidecar(recipe(-1)), status: 'Editing B' });
    }
    return snapshot;
  });
  const saves = vi.spyOn(client, 'sidecarSave');
  if (options.race === 'reject') saves.mockRejectedValue(new Error('EXTERNAL_EDIT_CONFLICT'));
  sessionStore.setState({ hello, selection: a, picked: [b], sidecar: decodeSidecar(source), clipboardGroups: [group] });
  if (route === 'library') await syncDevelopSettings([b, a]);
  else if (route === 'sync') await syncSettings();
  else {
    copySettings();
    await pasteSettings();
  }

  // Both action handlers catch I/O errors. Assert outside the callbacks so an
  // assertion failure cannot be mistaken for a handled conflict.
  expect(loads.mock.calls).toEqual(route === 'library' ? [[a], [b]] : [[b]]);
  expect(firstRead).toEqual(before);
  if (options.race) expect(secondRead).toEqual(before);
  expect(await other.sidecarLoad(a)).toEqual(source);
  if (!options.takeOver) expect(sessionStore.getState().sidecar).toEqual(decodeSidecar(source));
  const attempts = saves.mock.calls.map(([path, payload]) => {
    expect(path).toBe(b);
    expect(payload).toHaveProperty('_spkRevision', revision);
    return payload;
  });
  const result = await other.sidecarLoad(b);
  expect(result).toHaveProperty('snapshots', target.snapshots);
  if (before.activeVariantId === active.id && before.variants[1]?.recipe) {
    expect(result).toHaveProperty('variants.0', sibling);
  }
  return { attempts, competing, result };
}

const partial = () => t('clipboard.partial', { written: 0, skipped: 1, name: 'B.ARW' });

describe.each(routes)('%s — saved target and active variant', route => {
  it.each(['schemaVersion', 'processVersion'])('control: unsupported top-level %s is skipped', async key => {
    const before = { ...target, [key]: 99 };
    const { attempts, result } = await run(route, before);
    expect(attempts).toHaveLength(0);
    if (route === 'library') expect(libraryStore.getState().error).toContain(t('library.unsupportedSidecarOrProcessVersion'));
    else expect(sessionStore.getState().status).toBe(partial());
    expect(result).toEqual(before);
  });

  it.each([
    { kind: 'schema', before: withActive({ ...active.recipe, schemaVersion: 99 }) },
    { kind: 'process', before: withActive({ ...active.recipe, processVersion: 99 }) },
    { kind: 'broken', before: withActive(false) },
    { kind: 'missing', before: { ...target, activeVariantId: 'absent', variants: [sibling] } },
    { kind: 'empty', before: { ...target, activeVariantId: 'absent', variants: [] } },
  ])('baseline: invalid active row ($kind)', async ({ kind, before }) => {
    const { attempts, result } = await run(route, before);
    if (route === 'library') {
      expect(attempts).toHaveLength(0);
      expect(libraryStore.getState().error).toContain(t('library.unsupportedSidecarOrProcessVersion'));
      expect(result).toEqual(before);
      return;
    }
    // The editor currently replaces a future recipe or redirects a broken
    // selection to the first decodable sibling. Neither is a safe write.
    expect(attempts).toHaveLength(1);
    expect(result).toMatchObject({ adjustments: { exposure: 0.75 } });
    const overwritten = { schemaVersion: 3, processVersion: 2, adjustments: { exposure: 0.75 } };
    if (kind === 'empty') {
      expect(result).toMatchObject({ activeVariantId: 'absent', variants: [] });
    } else if (kind === 'broken' || kind === 'missing') {
      const first = { id: sibling.id, recipe: overwritten };
      expect(result).toMatchObject({
        activeVariantId: sibling.id, variants: kind === 'broken' ? [first, { ...active, recipe: false }] : [first],
      });
    } else {
      expect(result).toMatchObject({ activeVariantId: active.id, variants: [sibling, { id: active.id, recipe: overwritten }] });
    }
  });

  it('baseline: distinguishes the active row’s own rotation, mask and unknown field', async () => {
    const own = { onlyHere: 8, geometry: { quarterTurns: 2 } };
    const local = [{ kind: 'future-mask', weight: 0.4 }];
    const before = withActive({ ...active.recipe, ...own, adjustments: { exposure: 0.125, local } });
    const { attempts, result } = await run(route, before);
    expect(attempts).toHaveLength(1);
    expect(result).toMatchObject({
      adjustments: { exposure: 0.75 }, activeVariantId: active.id,
      variants: [sibling, { id: active.id, recipe: route === 'library'
        ? { ...own, adjustments: { exposure: 0.75, local } }
        : { geometry: { quarterTurns: 0 }, adjustments: { exposure: 0.75, local: [] } } }],
    });
    if (route !== 'library') expect(result).not.toHaveProperty('variants.1.recipe.onlyHere');
  });
});

describe.each(editorRoutes)('%s — editor-only groups and interleavings', route => {
  it('baseline: white balance alone also replaces unselected per-variant edits', async () => {
    const before = {
      ...withActive({
        ...active.recipe, decode: { lensCorrection: false },
        adjustments: { temperature: 11, tint: 9, local: [{ kind: 'future-active' }] },
      }),
      decode: { lensCorrection: true },
      adjustments: { temperature: 3, tint: 4, local: [{ kind: 'future-root' }] },
    };
    const { attempts, result } = await run(route, before, { group: 'whiteBalance' });
    const rootFields = {
      decode: { ...white, lensCorrection: true },
      adjustments: { temperature: 3, tint: 4, local: [] },
    };
    expect(attempts).toHaveLength(1);
    expect(result).toMatchObject({ ...rootFields, variants: [sibling, { id: active.id, recipe: rootFields }] });
  });

  it.each([0.125, 0.75])('baseline: a matching top level suppresses a save even with active exposure %s', async exposure => {
    const before = { ...withActive(recipe(exposure)), ...recipe(0.75) };
    const { attempts, result } = await run(route, before);
    expect(attempts).toHaveLength(0);
    expect(sessionStore.getState().status).toBe(route === 'sync'
      ? t('clipboard.syncedToFrames', { written: 0 }) : t('clipboard.nothingToPasteTheFramesAlreadyHave'));
    expect(result).toEqual(before);
  });

  it('baseline: changing only the top level also invalidates an already matching active recipe', async () => {
    const { attempts, result } = await run(route, withActive(recipe(0.75)));
    expect(attempts).toHaveLength(1);
    const updated = { adjustments: { exposure: 0.75 }, state: { stale: {} } };
    expect(result).toMatchObject({ ...updated, variants: [sibling, { id: active.id, recipe: updated }] });
  });

  it('control: the editor taking over B during load prevents an offline save', async () => {
    const { attempts, result } = await run(route, target, { takeOver: true });
    expect(attempts).toHaveLength(0);
    expect(result).toEqual(target);
    expect(sessionStore.getState()).toMatchObject({
      selection: b, status: 'Editing B', sidecar: { adjustments: { exposure: -1 } },
    });
  });

  it.each(['browser', 'reject'] as const)('stale submission after a second reader saves (%s)', async race => {
    const { attempts, competing, result } = await run(route, target, { race });
    expect(competing).toEqual({ ...target, competitor: 7 });
    expect(attempts).toHaveLength(1);
    expect(attempts[0]).toMatchObject({ adjustments: { exposure: 0.75 } });
    expect(attempts[0]).not.toHaveProperty('competitor');
    if (race === 'reject') {
      expect(result).toEqual(competing);
      expect(sessionStore.getState().status).toBe(partial());
    } else {
      // The browser adapter has no native revision checks. This only shows
      // what the stale payload replaces if the storage layer accepts it.
      expect(result).toEqual(JSON.parse(JSON.stringify(attempts[0])));
      expect(result).not.toHaveProperty('competitor');
    }
  });
});
