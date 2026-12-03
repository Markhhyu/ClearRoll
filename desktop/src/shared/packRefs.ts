// packRefs.ts — which content packs a frame names, and whether they are here.
//
// PACKS.md §10.3/§10.4: a sidecar keeps the pack id and version; a missing pack
// must never turn into a different profile. These helpers are the one place
// that decides what "the frame needs pack X 1.0.0" means.

import type { FilmParams } from './params';
import type { PackRef, PackRefs, Sidecar } from './sidecar';
import type { StockCatalog } from './stocks';

/** The packs the current film/paper choices came from. */
function stockOf(catalog: StockCatalog, id: string) {
  // Some unit fixtures stub only the methods their case exercises.
  return typeof catalog?.stock === 'function' ? catalog.stock(id) : undefined;
}

export function packRefsFor(params: FilmParams, catalog: StockCatalog): PackRefs | undefined {
  const out: PackRefs = {};
  const film = stockOf(catalog, params.filmStock)?.pack;
  const print = stockOf(catalog, params.printStock)?.pack;
  if (film) out.film = film;
  if (print) out.print = print;
  return Object.keys(out).length ? out : undefined;
}

function refOf(kind: 'film' | 'print', params: FilmParams, catalog: StockCatalog): PackRef | undefined {
  const stock = stockOf(catalog, kind === 'film' ? params.filmStock : params.printStock);
  return stock?.pack;
}

/** References the frame names but this catalog cannot satisfy. */
export function missingPackRefsFor(packs: PackRefs | undefined, params: FilmParams, catalog: StockCatalog): PackRef[] {
  if (!packs) return [];
  const missing: PackRef[] = [];
  for (const kind of ['film', 'print'] as const) {
    const ref = packs[kind];
    if (!ref) continue;
    const here = refOf(kind, params, catalog);
    if (!here || here.id !== ref.id || here.version !== ref.version) missing.push(ref);
  }
  return missing;
}

export function missingPackRefs(sidecar: Sidecar, catalog: StockCatalog): PackRef[] {
  return missingPackRefsFor(sidecar.packs, sidecar.params, catalog);
}

export interface OutdatedPack {
  readonly ref: PackRef;
  readonly available: PackRef;
}

export interface PackStatus {
  readonly missing: PackRef[];
  readonly outdated: OutdatedPack[];
}

/** What a frame names vs what the catalogue can render: absent, or a newer version. */
export function packStatusFor(packs: PackRefs | undefined, params: FilmParams, catalog: StockCatalog): PackStatus {
  const missing: PackRef[] = [];
  const outdated: OutdatedPack[] = [];
  for (const kind of ['film', 'print'] as const) {
    const ref = packs?.[kind];
    if (!ref) continue;
    const here = refOf(kind, params, catalog);
    if (here && here.id === ref.id && here.version === ref.version) continue;
    if (here) outdated.push({ ref, available: here });
    else missing.push(ref);
  }
  return { missing, outdated };
}

export function packStatus(sidecar: Sidecar, catalog: StockCatalog): PackStatus {
  return packStatusFor(sidecar.packs, sidecar.params, catalog);
}

export function packLabel(refs: PackRef[]): string {
  return refs.map((r) => `${r.id} ${r.version}`).join(', ');
}

export function outdatedLabel(outdated: readonly OutdatedPack[]): string {
  return outdated.map((o) => `${o.ref.id} ${o.ref.version} -> ${o.available.version}`).join(', ');
}