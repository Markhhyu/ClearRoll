// recipePrep.ts — unified recipe preparation boundary shared by FilmTrials,
// renderProof, and exportFrame. Resolves pinned pack profile_roots, builds
// canonical wire params/decode/scenePlacement, and idempotently syncs retouch
// operations onto a host session keyed by an op-list digest.

import { GEOMETRY_DEFAULT, type Geometry } from '@shared/geometry';
import { packLabel } from '@shared/packRefs';
import type { HalfFramePair } from '@shared/pair';
import { fullDelta, type FeatureGate, type FilmParams } from '@shared/params';
import type { RetouchSyncResult, WireParams } from '@shared/protocol';
import { wireRetouchOps, type RetouchOp } from '@shared/retouch';
import { DEFAULT_PROCESS_VERSION, isKnownProcessVersion, legacyProcessVersions, type DecodeSettings, type PackRef, type PackRefs } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import { decodeWire, isRawPath } from '@shared/whiteBalance';
import { t } from '../i18n';
import { packPort } from '../ports/packs';

export interface RecipeSnapshot {
  path: string;
  params: FilmParams;
  gate: FeatureGate;
  processVersion?: number;
  decode?: DecodeSettings;
  packs?: PackRefs;
  retouch?: readonly RetouchOp[];
  scenePlacement?: Record<string, unknown>;
  scenePlacementSide?: 'right';
  sourceGeometry?: Geometry;
  pair?: HalfFramePair & { printEffects?: boolean };
}

export interface RecipePrepHost {
  retouchSync?: (session: string, ops: Record<string, unknown>[], progressId?: string) => Promise<RetouchSyncResult>;
  setProfileRoots?: (roots: string[]) => Promise<void>;
}

export interface PrepareRecipeOptions {
  catalog: StockCatalog;
  methods?: readonly string[];
  /** From hello.process_versions. An older host only guarantees PV1. */
  processVersions?: readonly number[];
  paramOverrides?: WireParams;
  progressId?: string;
  /** When false, compute wire fields only without mutating a live session. */
  syncSession?: boolean;
  /** Check ownership after any asynchronous lookup, before changing a live session. */
  assertCurrent?: () => void;
  /** When true and profileRoots is non-empty, call host.setProfileRoots(roots). */
  applyProfileRoots?: boolean;
}

export interface PreparedRecipe {
  profileRoots: string[];
  processVersion: number;
  params: WireParams;
  decode: object | undefined;
  retouch: Record<string, unknown>[];
  retouchDigest: string;
  retouchSynced: boolean;
  scenePlacement?: Record<string, unknown>;
  scenePlacementSide?: 'right';
  sourceGeometry: Geometry;
}

const syncedRetouchByHost = new WeakMap<object, Map<string, string>>();
const appliedRootsByHost = new WeakMap<object, Map<string, string>>();

function sessionMap(store: WeakMap<object, Map<string, string>>, host: object): Map<string, string> {
  let map = store.get(host);
  if (!map) {
    map = new Map<string, string>();
    store.set(host, map);
  }
  return map;
}

/** The active picker does not describe a retained version of the same stock.
 * Use no inferred metadata rather than sending a different version's mode,
 * grain or paper choice with the frame's correct native profile roots. */
export function catalogForRecipe(catalog: StockCatalog, params: FilmParams, packs?: PackRefs): StockCatalog {
  if (!packs?.film && !packs?.print) return catalog;
  const incompatible = (stock: StockCatalog['stocks'][number], id: string, pin?: PackRef) =>
    !!pin && stock.id === id && (stock.pack?.id !== pin.id || stock.pack?.version !== pin.version);
  const usable = catalog.stocks.filter(
    (stock) => !incompatible(stock, params.filmStock, packs.film) && !incompatible(stock, params.printStock, packs.print),
  );
  return usable.length === catalog.stocks.length ? catalog : new StockCatalog(usable);
}

/** Resolve pinned content pack versions to host profile roots. */
export async function resolveRecipeProfileRoots(packs: PackRefs | undefined): Promise<string[]> {
  const refs: PackRef[] = [packs?.film, packs?.print].filter((ref): ref is PackRef => !!ref);
  if (!refs.length) return [];
  const roots = await packPort().profileRoots(refs);
  if (roots.length < refs.length) {
    throw new Error(t('recipePrep.pinnedContentPackUnavailableInstallACompatible', { value: packLabel(refs) }));
  }
  return roots;
}

/** Deterministic digest of wire retouch operations (empty string when none). */
export function retouchOpsDigest(ops: readonly RetouchOp[] | undefined): string {
  if (!ops?.length) return '';
  const wire = wireRetouchOps([...ops]);
  return wire.length ? JSON.stringify(wire) : '';
}

/** Drop cached sync digests when a temporary host session is closed. */
export function clearPreparedSession(host: RecipePrepHost | null | undefined, session: string | undefined): void {
  if (!host || !session) return;
  syncedRetouchByHost.get(host)?.delete(session);
  appliedRootsByHost.get(host)?.delete(session);
}

/** Prepare a frozen recipe snapshot for export, proof, or trial rendering.
 * When `session` is provided and `syncSession !== false`, idempotently syncs
 * retouch ops (keyed by op-list digest) and optional profile roots onto the
 * host session before the caller dispatches `renderView`. */
export async function prepareSessionForRecipe(
  host: RecipePrepHost | null | undefined,
  session: string | undefined,
  snapshot: RecipeSnapshot,
  opts: PrepareRecipeOptions,
): Promise<PreparedRecipe> {
  const processVersion = snapshot.processVersion ?? DEFAULT_PROCESS_VERSION;
  const supported: readonly number[] = opts.processVersions ?? legacyProcessVersions;
  if (!isKnownProcessVersion(processVersion) || !supported.includes(processVersion)) {
    throw new Error(t('recipePrep.unsupportedPhotographProcessVersion'));
  }
  const profileRoots = await resolveRecipeProfileRoots(snapshot.packs);
  const frameCatalog = catalogForRecipe(opts.catalog, snapshot.params, snapshot.packs);
  const params: WireParams = {
    ...fullDelta(snapshot.params, snapshot.gate, frameCatalog),
    ...opts.paramOverrides,
  };
  const decode = snapshot.decode ? (decodeWire(snapshot.decode, isRawPath(snapshot.path)) ?? undefined) : undefined;
  const retouch = snapshot.retouch?.length ? wireRetouchOps([...snapshot.retouch]) : [];
  const retouchDigest = retouch.length ? JSON.stringify(retouch) : '';
  let retouchSynced = false;

  if (host && session && opts.syncSession !== false) {
    if (opts.applyProfileRoots && host.setProfileRoots) {
      const rootsKey = profileRoots.join('\0');
      const rootsMap = sessionMap(appliedRootsByHost, host);
      if ((rootsMap.get(session) ?? '') !== rootsKey) {
        opts.assertCurrent?.();
        await host.setProfileRoots(profileRoots);
        rootsMap.set(session, rootsKey);
      }
    }
    const supportsRetouchSync = !opts.methods || opts.methods.includes('retouch_sync');
    if (supportsRetouchSync && !snapshot.pair && host.retouchSync) {
      const retouchMap = sessionMap(syncedRetouchByHost, host);
      const previous = retouchMap.get(session) ?? '';
      if (previous !== retouchDigest) {
        opts.assertCurrent?.();
        await host.retouchSync(session, retouch, opts.progressId);
        retouchMap.set(session, retouchDigest);
        retouchSynced = true;
      }
    }
  }

  return {
    profileRoots,
    processVersion,
    params,
    decode,
    retouch,
    retouchDigest,
    retouchSynced,
    scenePlacement: snapshot.scenePlacement,
    scenePlacementSide: snapshot.scenePlacementSide,
    sourceGeometry: snapshot.sourceGeometry ?? GEOMETRY_DEFAULT,
  };
}
