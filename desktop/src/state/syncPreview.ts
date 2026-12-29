import { DEFAULT_CLIPBOARD_GROUPS, type SettingsClip } from '@shared/clipboard';
import { isPairPath } from '@shared/pair';
import { jsonEqual } from '@shared/params';
import { previewSyncFields, safeSource } from '@shared/recipeProjection';
import { decodeSidecar, legacyProcessVersions, newSidecar, type Sidecar } from '@shared/sidecar';
import { editorOwns, hasOpenDraft } from '../app/selection';
import { baseName } from '../platform';
import { readPreviewSnapshot, type EditSnapshot } from './editSnapshot';
import { hostPort } from '../ports/host';
import { libraryStore, selectVisiblePaths, visibleEntries } from './library';
import { flowStore } from './photoFlow';
import { checkMaterials } from './recipeMaterials';

function variant(photo: Sidecar) {
  const doc = photo.document;
  const active = doc?.variants.find(v => v.id === doc.activeVariantId);
  return active?.name || active?.id;
}

type PreviewRow = {
  path: string;
  variant?: string;
  status: 'saved' | 'fresh' | 'unchanged' | 'blocked' | 'unreadable' | 'unsupported' | 'stale';
  changes: ReturnType<typeof previewSyncFields>;
};

export interface SyncPreview {
  source: string;
  rows: PreviewRow[];
  selectionCurrent: () => boolean;
}

// Only narrow the original Library selection. The filter, expanded rows and
// page size are presentation state and must never determine membership.
export function deselectSyncTargets(report: SyncPreview, excluded: ReadonlySet<string>): boolean {
  if (!excluded.size || !report.selectionCurrent()) return false;
  const { selection } = libraryStore.getState();
  if (selection.length !== report.rows.length + 1 || selection.at(-1) !== report.source ||
      report.rows.some((row, i) => row.path !== selection[i]) || excluded.has(report.source)) return false;
  const allowed = new Set(visibleEntries().map(entry => entry.path));
  if (!selection.every(path => allowed.has(path))) return false;
  const remaining = selection.filter(path => !excluded.has(path));
  if (selection.length - remaining.length !== excluded.size) return false;
  selectVisiblePaths(remaining);
  return true;
}

const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);

// Desktop stamps cover the file identity, content and write generation.
// Adapters without a stamp need an independent copy for content comparison.
function baseline({ raw, token }: EditSnapshot) {
  if (record(token) && typeof token.stamp === 'string' && token.stamp.trim()) {
    return { revision: structuredClone(token) };
  }
  return { snapshot: structuredClone(raw) };
}

// Only read saved edits for the frozen, visible Library selection. This report
// is never input to syncDevelopSettings, even if the user opens it again.
export async function previewLibrarySync(signal: AbortSignal): Promise<SyncPreview | null> {
  const initial = libraryStore.getState();
  const selection = [...initial.selection];
  const source = selection.pop();
  if (!source || !selection.length || new Set(initial.selection).size !== initial.selection.length) return null;
  const visible = visibleEntries(initial);
  const allowed = new Set(visible.map(entry => entry.path));
  if (!initial.selection.every(path => allowed.has(path))) return null;
  const valid = () => {
    const now = libraryStore.getState();
    return !signal.aborted && now.open && !now.busy && !flowStore.getState().source &&
      now.selection === initial.selection && visibleEntries(now) === visible && !hasOpenDraft(source);
  };
  if (!valid()) return null;
  const pinned = structuredClone(await readPreviewSnapshot(source));
  const raw = pinned.raw;
  if (!valid() || !record(raw)) return null;
  const settings = decodeSidecar(raw);
  const state = await hostPort().state().catch(() => null);
  const versions = (state?.phase === 'ready' ? state.hello.process_versions : undefined) ?? legacyProcessVersions;
  if (!valid() || !safeSource(settings, versions, isPairPath(source))) return null;
  const clip: SettingsClip = { settings, groups: [...DEFAULT_CLIPBOARD_GROUPS], sourceName: baseName(source) };
  const materials = checkMaterials(clip);
  if (materials && !await materials) return null;

  const rows: PreviewRow[] = [];
  const originals = new Map<number, ReturnType<typeof baseline>>();
  for (const path of selection) {
    if (!valid()) return null;
    if (editorOwns(path)) {
      rows.push({ path, status: 'blocked', changes: [] });
      continue;
    }
    const snapshot = await readPreviewSnapshot(path).catch(() => undefined);
    const saved = snapshot?.raw;
    if (!valid()) return null;
    if (editorOwns(path)) {
      rows.push({ path, status: 'blocked', changes: [] });
      continue;
    }
    if (!snapshot || (saved !== null && !record(saved))) {
      rows.push({ path, status: 'unreadable', changes: [] });
      continue;
    }
    try {
      const target = saved === null ? newSidecar() : decodeSidecar(saved);
      const changes = previewSyncFields(clip, target, versions, saved === null, isPairPath(path));
      const status = !changes.length ? 'unchanged' : saved === null ? 'fresh' : 'saved';
      originals.set(rows.length, baseline(snapshot));
      rows.push({ path, variant: variant(target), status, changes });
    } catch {
      rows.push({ path, status: 'unsupported', changes: [] });
    }
  }
  // A previous target may have been replaced while later photos were read.
  // Never display a stale 'unchanged' or carry old values into an error row.
  for (const [index, initial] of originals) {
    if (!valid()) return null;
    const { path } = rows[index]!;
    if (editorOwns(path)) return null;
    const current = await readPreviewSnapshot(path).catch(() => undefined);
    if (!valid() || editorOwns(path)) return null;
    if (!current || (current.raw !== null && !record(current.raw))) {
      rows[index] = { path, status: 'unreadable', changes: [] };
    } else if (!jsonEqual(initial, baseline(current))) {
      rows[index] = { path, status: 'stale', changes: [] };
    }
  }
  if (!valid() || !jsonEqual(await readPreviewSnapshot(source), pinned) || !valid()) return null;
  if (rows.some(row => row.status !== 'blocked' && editorOwns(row.path))) return null;
  return { source, rows, selectionCurrent: valid };
}
