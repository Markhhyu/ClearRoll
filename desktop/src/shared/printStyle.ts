import { edgeEffective, edgeText, stockSupportsEdge } from './filmEdge.ts';
import { packStatusFor } from './packRefs.ts';
import { effectiveEDR, fullDelta, jsonEqual, printExposure } from './params.ts';
import { previewPrintRecipe, safeSource } from './recipeProjection.ts';
import { decodeSidecar, renderProcessVersion, type PackRef, type Sidecar } from './sidecar.ts';
import type { StockCatalog } from './stocks.ts';

type Material = { id: string; pack?: PackRef };
interface PrintValues {
  film: Material;
  paper: Material;
  stops: number;
}

export type PrintIssue = 'material' | 'process' | 'manual' | 'version' | 'variant' | 'edrOn' | 'edrOff' |
  'edgeFormat' | 'edgeText' | 'indirect' | 'unsaved';
export type PrintReview = { issue: PrintIssue } | {
  before: PrintValues;
  after: PrintValues;
  version: number;
  kept: { baseline: number; compensation: number; exposure: number; temperature: number };
};

function values(s: Sidecar): PrintValues {
  const material = (id: string, pin?: PackRef) => pin ? { id, pack: { id: pin.id, version: pin.version } } : { id };
  return {
    film: material(s.params.filmStock, s.packs?.film),
    paper: material(s.params.printStock, s.packs?.print),
    stops: s.params.printBrightnessStops,
  };
}

function kept(s: Sidecar) {
  return { baseline: s.params.exposureBaselineEV, compensation: s.params.exposureCompensationEV,
    exposure: s.adjustments.exposure, temperature: s.decode.temperature };
}

// Saved print settings must be identifiable without filling in the default
// stock or silently decoding an invalid value as a different process.
function intact(s: Sidecar) {
  const raw = s.raw, p = s.params;
  const matches = <T extends object>(stored: unknown, values: T, keys: readonly (keyof T)[]) => {
    if (stored === undefined) return true;
    if (!stored || typeof stored !== 'object' || Array.isArray(stored)) return false;
    return keys.every(k => !Object.hasOwn(stored, k) || (stored as Partial<T>)[k] === values[k]);
  };
  const params = raw.params;
  return !!params && typeof params === 'object' && Object.hasOwn(params, 'filmStock') &&
    Object.hasOwn(params, 'printStock') && Object.hasOwn(params, 'autoExposure') &&
    matches(raw, s, ['noFilm', 'placementNeedsFit', 'curatedLookId']) &&
    matches(params, p, ['filmStock', 'printStock', 'autoExposure', 'scanFilm', 'digitalIntermediate',
      'extendedDynamicRange', 'exposureBaselineEV', 'exposureCompensationEV', 'printBrightnessStops']) &&
    matches(raw.adjustments, s.adjustments, ['exposure']) && matches(raw.decode, s.decode, ['temperature']) &&
    printExposure(p.printBrightnessStops) === 2 ** -p.printBrightnessStops;
}

function eligible(s: Sidecar, catalog: StockCatalog): PrintIssue | null {
  const p = s.params;
  if (!intact(s)) return 'variant';
  if (s.noFilm || p.digitalIntermediate || p.scanFilm || s.curatedLookId || s.placementNeedsFit) return 'process';
  if (p.autoExposure) return 'manual';
  const film = catalog.stock(p.filmStock), paper = catalog.stock(p.printStock);
  const status = packStatusFor(s.packs, p, catalog);
  if (film?.stage !== 'filming' || paper?.stage !== 'printing' || status.missing.length || status.outdated.length ||
      (film.pack && !s.packs?.film) || (paper.pack && !s.packs?.print)) return 'material';
  if (film.type !== 'negative' || film.monochrome || !catalog.canPrint(film.id, paper.id)) return 'process';
  // A malformed saved pin may have been discarded by the compatibility
  // decoder. It must not become a claim that the material was built in.
  const raw = s.raw.packs;
  if (raw !== undefined) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return 'material';
    for (const kind of ['film', 'print'] as const) {
      const pin = (raw as Record<string, unknown>)[kind];
      if (pin !== undefined && !jsonEqual(pin, s.packs?.[kind])) return 'material';
    }
  }
  return null;
}

function active(s: Sidecar) {
  return s.document?.variants.find(v => v.id === s.document?.activeVariantId)?.recipe;
}

function consistent(s: Sidecar, version: number, catalog: StockCatalog, versions: readonly number[]): PrintIssue | null {
  const issue = eligible(s, catalog);
  if (issue) return issue;
  const other = active(s);
  if (!other) return null;
  if (renderProcessVersion(other, versions) !== version) return 'version';
  return eligible(other, catalog) ?? (!jsonEqual(values(other), values(s)) || !jsonEqual(kept(other), kept(s)) ||
    other.params.extendedDynamicRange !== s.params.extendedDynamicRange ? 'variant' : null);
}

// The renderer derives the edge lettering from the negative on open and
// export. Comparing stored labels alone misses a change on the same gauge.
function edgeIssue(before: Sidecar, after: Sidecar, catalog: StockCatalog): PrintIssue | null {
  const edge = before.params.filmEdge;
  if (!edgeEffective(edge)) return null;
  const original = catalog.stock(before.params.filmStock), next = catalog.stock(after.params.filmStock);
  if (!stockSupportsEdge(next, edge.format)) return 'edgeFormat';
  return edgeText(original, edge.format) !== edgeText(next, edge.format) ? 'edgeText' : null;
}

function protectedWire(s: Sidecar, catalog: StockCatalog) {
  const wire = fullDelta(s.params, undefined, catalog);
  for (const key of ['film_stock', 'print_stock', 'print_exposure']) delete wire[key];
  return wire;
}

/** Evaluate the saved recipe and its active version. Only display values
 * cross this boundary. No projected document or write token reaches the UI. */
export function comparePrintStyle(source: Sidecar, target: Sidecar, versions: readonly number[], catalog: StockCatalog): PrintReview {
  try {
    if (!safeSource(source, versions) || !safeSource(target, versions)) return { issue: 'version' };
    const version = renderProcessVersion(source, versions);
    if (version !== renderProcessVersion(target, versions)) return { issue: 'version' };
    const issue = consistent(source, version, catalog, versions) ?? consistent(target, version, catalog, versions);
    if (issue) return { issue };
    const raw = previewPrintRecipe(source, target, versions);
    const next = raw ? decodeSidecar(raw) : target;
    const after = values(next);
    if (!jsonEqual(after, values(source)) || !jsonEqual(kept(next), kept(target))) return { issue: 'indirect' };
    const changed = consistent(next, version, catalog, versions);
    if (changed) return { issue: changed };
    // Keeping an enabled EDR switch does not guarantee that the new
    // material pair still uses the same calibration.
    const edr = effectiveEDR(next.params, catalog);
    if (edr !== effectiveEDR(target.params, catalog)) return { issue: edr ? 'edrOn' : 'edrOff' };
    const oldActive = active(target), newActive = active(next);
    const edge = edgeIssue(target, next, catalog) ??
      (oldActive && newActive ? edgeIssue(oldActive, newActive, catalog) : null);
    if (edge) return { issue: edge };
    if (!jsonEqual(protectedWire(next, catalog), protectedWire(target, catalog)) ||
        (oldActive && (!newActive || !jsonEqual(protectedWire(oldActive, catalog), protectedWire(newActive, catalog))))) {
      return { issue: 'indirect' };
    }
    return { version, before: values(target), after, kept: kept(target) };
  } catch {
    return { issue: 'variant' };
  }
}
