import { decodeSidecar, newSidecar, type Sidecar } from '@shared/sidecar';
import { safeSource, previewStyle } from '@shared/recipeProjection';
import { jsonEqual } from '@shared/params';
import { isPairPath } from '@shared/pair';
import { comparePrintStyle, type PrintReview } from '@shared/printStyle';
import type { StockCatalog } from '@shared/stocks';
import { checkMaterials } from './recipeMaterials';
import { sidecarContent } from './sidecarPersistence';
import { encodeSidecar } from './editorDocument';
import type { StyleSource } from './photoFlow';
import { matchesPreviewRevision, type EditSnapshot } from './editSnapshot';

type Result = 'both' | 'curves' | 'hsl' | 'same' | 'unavailable';
export type StyleRow = { path: string; result: Result }
  | { path: string; result: 'print'; comparison: PrintReview };

async function available(s: Sidecar, catalog: StockCatalog) {
  if (!s.packs?.film && !s.packs?.print) return true;
  try {
    const check = checkMaterials({ settings: s, groups: ['filmAndPaper'], sourceName: '' }, catalog);
    return !!check && await check;
  } catch { return false; }
}

function asRecipe(raw: unknown): Sidecar {
  if (raw === null) return newSidecar();
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw Error('Invalid sidecar');
  return decodeSidecar(raw);
}

function compareStyle(source: Sidecar, target: Sidecar, versions: readonly number[]): Result {
  const curves = previewStyle(source, target, versions, ['curves']);
  const hsl = previewStyle(source, target, versions, ['hsl']);
  return curves ? (hsl ? 'both' : 'curves') : (hsl ? 'hsl' : 'same');
}

export function sameStyleRecipe(a: Sidecar, b: Sidecar) {
  return sidecarContent(encodeSidecar(a)) === sidecarContent(encodeSidecar(b));
}

/** If the draft finished its own save, use that exact stamp. A later
 * save of identical content must not revive the old pin. */
export function validStyleSource(source: StyleSource, { raw, token }: EditSnapshot, versions: readonly number[]) {
  const saved = asRecipe(raw);
  const confirmed = source.draft && source.draftReceipt?.stamp ? source.draftReceipt : source.recipe.raw._spkRevision;
  return safeSource(saved, versions, isPairPath(source.path)) && sidecarContent(raw) === source.baseline &&
    matchesPreviewRevision(token, confirmed);
}

/** Reads are bounded to one outstanding request. Validate the stored
 * snapshot again after the last target, before publishing any rows. */
export async function inspectStyles(
  source: StyleSource, paths: readonly string[], versions: readonly number[],
  live: { path: string | null; recipe: Sidecar; baseline: string | null }, load: (path: string) => Promise<EditSnapshot>, current: () => boolean,
  printCatalog?: StockCatalog,
): Promise<StyleRow[] | null> {
  if (!current() || !paths.length || paths.includes(source.path) || (printCatalog && isPairPath(source.path)) ||
      !safeSource(source.recipe, versions, isPairPath(source.path))) return null;
  const pinned = structuredClone(await load(source.path));
  if (!current() || !validStyleSource(source, pinned, versions)) return null;
  if (live.path === source.path && (!safeSource(live.recipe, versions) || !sameStyleRecipe(live.recipe, source.recipe))) return null;
  // Even a valid pin may refer to an in-flight draft. A print comparison
  // must project the matching stored values, never a stale active variant.
  const printSource = printCatalog && pinned.raw !== null ? asRecipe(pinned.raw) : null;
  if (printSource && !sameStyleRecipe(printSource, source.recipe)) return null;
  const rows: StyleRow[] = [];
  const originals = new Map<string, EditSnapshot>();
  for (const path of paths) {
    if (!current()) return null;
    try {
      const snapshot = await load(path);
      const { raw, token } = snapshot;
      if (!current()) return null;
      if (path === live.path && sidecarContent(raw) !== live.baseline) return null;
      const stored = asRecipe(raw);
      const target = path === live.path ? live.recipe : stored;
      if (isPairPath(path) || !safeSource(stored, versions) || !safeSource(target, versions) ||
        (path === live.path && !matchesPreviewRevision(token, target.raw._spkRevision))) throw Error('Incompatible version');
      originals.set(path, structuredClone(snapshot));
      if (printCatalog) {
        const comparison: PrintReview = !printSource || raw === null || (path === live.path && !sameStyleRecipe(stored, target))
          ? { issue: 'unsaved' } : comparePrintStyle(printSource, stored, versions, printCatalog);
        rows.push({ path, result: 'print', comparison });
      } else {
        rows.push({ path, result: compareStyle(source.recipe, target, versions) });
      }
    } catch {
      rows.push({ path, result: 'unavailable' });
    }
  }
  // The catalogue alone cannot establish that an external profile is
  // installed. Check the exact id, version and role, then reread revisions.
  if (printCatalog && printSource && rows.some(r => r.result === 'print' && !('issue' in r.comparison))) {
    if (!current()) return null;
    const ready = await available(printSource, printCatalog);
    for (const row of rows) {
      if (!current()) return null;
      if (row.result !== 'print' || 'issue' in row.comparison) continue;
      const installed = ready && await available(asRecipe(originals.get(row.path)!.raw), printCatalog);
      if (!current()) return null;
      if (!installed) row.comparison = { issue: 'material' };
    }
  }
  for (const [path, before] of originals) {
    if (!current() || !jsonEqual(before, await load(path))) return null;
  }
  if (!current() || !jsonEqual(pinned, await load(source.path)) || !current()) return null;
  return rows;
}
