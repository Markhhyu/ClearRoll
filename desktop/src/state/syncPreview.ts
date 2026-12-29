import { DEFAULT_CLIPBOARD_GROUPS, type SettingsClip } from '@shared/clipboard';
import { isPairPath } from '@shared/pair';
import { jsonEqual } from '@shared/params';
import { previewSyncFields, safeSource } from '@shared/recipeProjection';
import { decodeSidecar, legacyProcessVersions, newSidecar, type Sidecar } from '@shared/sidecar';
import { editorOwns, hasOpenDraft } from '../app/selection';
import { baseName, platform } from '../platform';
import { hostPort } from '../ports/host';
import { libraryStore, visibleEntries } from './library';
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
  status: 'saved' | 'fresh' | 'unchanged' | 'blocked' | 'unreadable' | 'unsupported';
  changes: ReturnType<typeof previewSyncFields>;
};

export interface SyncPreview {
  source: string;
  variant?: string;
  rows: PreviewRow[];
}

const record = (value: unknown) => !!value && typeof value === 'object' && !Array.isArray(value);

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
  const raw = await platform().sidecarLoad(source);
  if (!valid() || !record(raw)) return null;
  const settings = decodeSidecar(raw);
  const state = await hostPort().state().catch(() => null);
  const versions = (state?.phase === 'ready' ? state.hello.process_versions : undefined) ?? legacyProcessVersions;
  if (!valid() || !safeSource(settings, versions, isPairPath(source))) return null;
  const clip: SettingsClip = { settings, groups: [...DEFAULT_CLIPBOARD_GROUPS], sourceName: baseName(source) };
  const materials = checkMaterials(clip);
  if (materials && !await materials) return null;

  const rows: PreviewRow[] = [];
  for (const path of selection) {
    if (!valid()) return null;
    if (editorOwns(path)) {
      rows.push({ path, status: 'blocked', changes: [] });
      continue;
    }
    const saved = await platform().sidecarLoad(path).catch(() => undefined);
    if (!valid()) return null;
    if (editorOwns(path)) {
      rows.push({ path, status: 'blocked', changes: [] });
      continue;
    }
    if (saved !== null && !record(saved)) {
      rows.push({ path, status: 'unreadable', changes: [] });
      continue;
    }
    try {
      const target = saved === null ? newSidecar() : decodeSidecar(saved);
      const changes = previewSyncFields(clip, target, versions, saved === null, isPairPath(path));
      const status = !changes.length ? 'unchanged' : saved === null ? 'fresh' : 'saved';
      rows.push({ path, variant: variant(target), status, changes });
    } catch {
      rows.push({ path, status: 'unsupported', changes: [] });
    }
  }
  if (!valid() || !jsonEqual(await platform().sidecarLoad(source), raw) || !valid()) return null;
  if (rows.some(row => row.status !== 'blocked' && editorOwns(row.path))) return null;
  return { source, variant: variant(settings), rows };
}
