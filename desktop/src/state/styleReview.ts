import { decodeSidecar, newSidecar, type Sidecar } from '@shared/sidecar';
import { safeSource, previewStyle } from '@shared/recipeProjection';
import { jsonEqual } from '@shared/params';
import { isPairPath } from '@shared/pair';
import { sidecarContent } from './sidecarPersistence';
import { encodeSidecar } from './editorDocument';
import type { StyleSource } from './photoFlow';
import { matchesPreviewRevision, type EditSnapshot } from './editSnapshot';

type Result = 'both' | 'curves' | 'hsl' | 'same' | 'unavailable';
export interface StyleRow { path: string; result: Result }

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
): Promise<StyleRow[] | null> {
  if (!current() || !paths.length || paths.includes(source.path) || !safeSource(source.recipe, versions, isPairPath(source.path))) return null;
  const pinned = structuredClone(await load(source.path));
  if (!current() || !validStyleSource(source, pinned, versions)) return null;
  if (live.path === source.path && (!safeSource(live.recipe, versions) || !sameStyleRecipe(live.recipe, source.recipe))) return null;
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
      const result = compareStyle(source.recipe, target, versions);
      originals.set(path, structuredClone(snapshot));
      rows.push({ path, result });
    } catch {
      rows.push({ path, result: 'unavailable' });
    }
  }
  for (const [path, before] of originals) {
    if (!current() || !jsonEqual(before, await load(path))) return null;
  }
  if (!current() || !jsonEqual(pinned, await load(source.path)) || !current()) return null;
  return rows;
}
