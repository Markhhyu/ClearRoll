import { edgeEffective } from '@shared/filmEdge';
import type { LocalAdjustment } from '@shared/localAdjust';
import { isPairPath } from '@shared/pair';
import type { FeatureGate } from '@shared/params';
import { safeSource } from '@shared/recipeProjection';
import { isSampledRetouch } from '@shared/retouch';
import { renderProcessVersion, type PackRef, type Sidecar } from '@shared/sidecar';
import type { StockCatalog } from '@shared/stocks';

export const trialPapers = ['kodak_2383', 'kodak_2393'] as const;
export type Column = 0 | 1;
export type Rows = readonly [string, string, string];
export type TrialIssue = 'source' | 'unsupported' | 'material' | 'unreadable' | 'changed' | 'render' | 'retouch' | 'localRetouch' | 'subject';

interface Scope {
  source: string | null;
  current: string | null;
  visible: readonly string[];
  gridMarks: readonly string[];
  hiddenPicks: readonly string[];
}

// A comparison chooses its own three rows. Neither the draft nor the style
// preview's targets grant permission to write to any of these photographs.
export function matrixSelection(scope: Scope) {
  const available = new Set(scope.source ? [scope.source, ...scope.visible] : scope.visible);
  const choices = [...available];
  const candidates = [...new Set([scope.source, scope.current, ...scope.gridMarks, ...scope.visible]
    .filter((path): path is string => !!path && available.has(path)))];
  const [a, b, c] = candidates;
  const rows: Rows | null = a && b && c ? [a, b, c] : null;
  return { rows, choices, visible: scope.visible.length, selected: scope.gridMarks.length + scope.hiddenPicks.length, writable: 0 };
}

/** Row zero alone supplies the negative. Swapping avoids duplicate rows. */
export function switchRow(rows: Rows, index: number, path: string): Rows {
  const old = rows[index];
  if (!old || !path || old === path) return rows;
  const next: [string, string, string] = [...rows];
  const from = rows.indexOf(path);
  if (from >= 0) next[from] = old;
  next[index] = path;
  return next;
}

const pinMatches = (pin?: PackRef, active?: PackRef) =>
  !pin || (pin.id === active?.id && pin.version === active.version);

function needsSubject(layer: Pick<LocalAdjustment, 'enabled' | 'kind' | 'components'>) {
  return layer.enabled !== false && (layer.kind === 'subject' || layer.components?.some(c => c.kind === 'subject'));
}

export function matrixIssue(path: string, photo: Sidecar, catalog: StockCatalog,
                            versions: readonly number[], gate: FeatureGate): TrialIssue | null {
  const p = photo.params;
  if (photo.retouch?.some(op => op.enabled && (!isSampledRetouch(op.mode) || !op.source || op.protectSubject))) {
    return 'localRetouch';
  }
  if (isPairPath(path) || !safeSource(photo, versions) || p.digitalIntermediate || p.scanFilm || photo.noFilm ||
      photo.curatedLookId || photo.placementNeedsFit || edgeEffective(p.filmEdge, gate)) return 'unsupported';
  // A separate process cannot reuse the editor's segmentation. Avoid
  // presenting a new prediction or a fallback mask as the saved result.
  if (photo.adjustments.local?.some(needsSubject) ||
      (renderProcessVersion(photo, versions) === 2 &&
       photo.adjustments.dodgeBurn?.some(layer => layer.ev !== 0 && needsSubject(layer)))) return 'subject';
  const film = catalog.stock(p.filmStock), paper = catalog.stock(p.printStock);
  if (film?.stage !== 'filming' || paper?.stage !== 'printing' ||
      !pinMatches(photo.packs?.film, film.pack) || !pinMatches(photo.packs?.print, paper.pack)) return 'material';
  if (film.type !== 'negative' || film.monochrome || !catalog.canPrint(film.id, paper.id)) return 'unsupported';
  return null;
}

/** This is a temporary preview of just two materials. Do not run a stock
 * picker that could also change exposure, process, mode or adjustments. */
export function matrixRecipe(photo: Sidecar, source: Sidecar, column: Column, catalog: StockCatalog): Sidecar | null {
  const film = catalog.stock(source.params.filmStock), paper = catalog.stock(trialPapers[column]);
  if (film?.stage !== 'filming' || film.type !== 'negative' || paper?.stage !== 'printing' ||
      !catalog.canPrint(film.id, paper.id) || !pinMatches(source.packs?.film, film.pack) ||
      (source.params.printStock === paper.id && !pinMatches(source.packs?.print, paper.pack)) ||
      (photo.params.printStock === paper.id && !pinMatches(photo.packs?.print, paper.pack))) return null;
  const packs = { ...photo.packs };
  if (film.pack) packs.film = film.pack;
  else delete packs.film;
  if (paper.pack) packs.print = paper.pack;
  else delete packs.print;
  return { ...photo, params: { ...photo.params, filmStock: film.id, printStock: paper.id },
    packs: Object.keys(packs).length ? packs : undefined };
}
