// The editor's Copy/Paste/Sync actions. The shared clipboard defines what
// travels; the session supplies undo, save and rendering for the live frame.

import { type ClipboardGroup, type SettingsClip, DEFAULT_CLIPBOARD_GROUPS, applyClip, clipChanges } from '@shared/clipboard';
import { jsonEqual } from '@shared/params';
import { encodeSidecar, decodeSidecar, type PackRef, type Sidecar } from '@shared/sidecar';
import { project, safeSource } from '@shared/recipeProjection';
import type { StockCatalog } from '@shared/stocks';
import { checkMaterials } from './recipeMaterials';
import { readEditSnapshot, withEditReceipt } from './editSnapshot';
import { isPairPath, type HalfFramePair } from '@shared/pair';
import { editorOwns, saveOffline } from '../app/selection';
import { t } from '../i18n';
import { baseName, platform } from '../platform';

export interface ClipboardState {
  clipboard: SettingsClip | null;
  clipboardGroups: ClipboardGroup[];
}

export const CLIPBOARD_INITIAL: ClipboardState = {
  clipboard: null,
  clipboardGroups: [...DEFAULT_CLIPBOARD_GROUPS],
};

interface ClipboardActionState extends ClipboardState {
  selection: string | null;
  picked: string[];
  sidecar: Sidecar;
  pair: HalfFramePair | null;
  batchExporting: boolean;
  catalog?: StockCatalog;
  engineSession?: string | null;
  stalePacks: PackRef[];
  status: string;
}

interface ClipboardActionDeps<S extends ClipboardActionState> {
  get(): S;
  set(patch: Partial<S>): void;
  newEditorSidecar(path: string): Sidecar;
  filmStageSidecar(sidecar: Sidecar): Sidecar;
  hasDraft?(): boolean;
  validTargets?(): boolean;
  processVersions(): readonly number[];
  resetUndoCoalescing(): void;
  pushUndo(): void;
  scheduleSave(): void;
  scheduleRedecode(): void;
  requestPrint(): void;
}

export interface ClipboardActions {
  copySettings(): void;
  pasteSettings(): Promise<void>;
  syncSettings(groups?: ClipboardGroup[]): Promise<void>;
}

// Live autosave encodes a whole document. Before accepting a partial edit,
// make sure decoding this file would retain each existing value, including
// opaque masks and optional dependencies. Compare the saved baseline to
// its own encoding, so legitimate unsaved changes are not treated as loss.
function preserved(existing: unknown, encoded: unknown): boolean {
  if (Array.isArray(existing)) return Array.isArray(encoded) && existing.length === encoded.length &&
    existing.every((item, index) => preserved(item, encoded[index]));
  if (existing && typeof existing === 'object') {
    return !!encoded && typeof encoded === 'object' && !Array.isArray(encoded) &&
      Object.entries(existing).every(([key, value]) => Object.hasOwn(encoded, key) &&
        preserved(value, (encoded as Record<string, unknown>)[key]));
  }
  return jsonEqual(existing, encoded);
}

function canPasteLive(current: Sidecar): boolean {
  if (current.document) return false;
  const raw = structuredClone(current.raw);
  return preserved(current.raw, encodeSidecar(decodeSidecar(raw)));
}

export function createClipboardActions<S extends ClipboardActionState>(deps: ClipboardActionDeps<S>): ClipboardActions {
  const { get, set } = deps;

  function pasteCurrent(clip: SettingsClip, s: S): boolean {
    const current = s.sidecar;
    const applied = applyClip(clip, current);
    // The editor's full serializer also rewrites the active variant. Do
    // not route an ambiguous saved document through that path.
    if (!canPasteLive(current)) throw new Error('Cannot preserve all saved fields through live paste');
    project(clip, current, deps.processVersions(), deps.filmStageSidecar, false, !!s.pair);
    const next = clip.groups.includes('filmAndPaper') ? deps.filmStageSidecar(applied) : applied;
    if (!clipChanges(clip, current) && next === applied) return false;
    deps.resetUndoCoalescing();
    deps.pushUndo();
    const decodeMoved = !jsonEqual(next.decode, current.decode);
    const stalePacks = s.stalePacks.filter((ref) => [next.packs?.film, next.packs?.print]
      .some((pin) => pin?.id === ref.id && pin.version === ref.version));
    set({ sidecar: { ...next, state: next.state === 'processed' ? 'stale' : next.state }, stalePacks } as Partial<S>);
    deps.scheduleSave();
    if (decodeMoved && !s.pair) deps.scheduleRedecode();
    else deps.requestPrint();
    return true;
  }

  function offline(path: string, valid: () => boolean): boolean {
    const s = get();
    return valid() && !editorOwns(path) && s.selection !== path && !s.batchExporting;
  }

  async function pasteOffline(clip: SettingsClip, path: string, valid: () => boolean): Promise<'written' | 'unchanged' | 'skipped'> {
    if (!offline(path, valid)) return 'skipped';
    const { raw, token } = await readEditSnapshot(path);
    // Opening a photo transfers ownership of its edits to the live session.
    if (!offline(path, valid)) return 'skipped';
    if (raw !== null && (typeof raw !== 'object' || Array.isArray(raw))) return 'skipped';
    const target = raw === null ? deps.newEditorSidecar(path) : decodeSidecar(raw);
    const next = project(clip, target, deps.processVersions(), deps.filmStageSidecar, raw === null, isPairPath(path));
    if (!next) return 'unchanged';
    if (!offline(path, valid)) return 'skipped';
    await saveOffline(path, () => platform().sidecarSave(path, withEditReceipt(next, token)));
    return 'written';
  }

  async function applyBatch(s: S, clip: SettingsClip, mode: 'paste' | 'sync') {
    if (!s.selection || s.batchExporting) return;
    const targets = new Set(s.picked.length ? s.picked : [s.selection]);
    const picked = s.picked.slice();
    const groups = clip.groups.slice();
    const selection = s.clipboardGroups.slice();
    const versions = [...deps.processVersions()];
    let live = s.sidecar;
    const valid = () => {
      const now = get();
      return (deps.validTargets?.() ?? true) && (mode !== 'sync' || jsonEqual(selection, now.clipboardGroups)) &&
        jsonEqual(groups, clip.groups) && jsonEqual(versions, deps.processVersions()) &&
        now.selection === s.selection && now.engineSession === s.engineSession &&
        now.sidecar === live && !now.batchExporting && jsonEqual(now.picked, picked) &&
        (mode === 'sync' || now.clipboard === clip);
    };
    function changed() {
      if (get().selection === s.selection && !get().batchExporting)
        set({ status: t('clipboard.reviewAgain') } as Partial<S>);
    }
    if (!safeSource(clip.settings, deps.processVersions(), mode === 'sync' && !!s.pair) || !clip.groups.length) {
      set({ status: t('clipboard.unavailable') } as Partial<S>);
      return;
    }
    if (clip.draft || (mode === 'sync' && deps.hasDraft?.())) {
      if (!await platform().confirm(t('clipboard.draftTitle'), t('clipboard.draftBody', { name: clip.sourceName }), 'warning')) return;
      if (!valid()) return changed();
    }
    try {
      const materials = checkMaterials(clip, s.catalog);
      if (materials && !await materials) throw new Error('Missing material');
    } catch {
      if (valid()) set({ status: t('clipboard.unavailable') } as Partial<S>);
      return;
    }
    if (!valid()) return changed();
    const skipped: string[] = [];
    let written = 0;
    if (targets.delete(s.selection) && mode === 'paste') {
      try {
        if (pasteCurrent(clip, s)) written++;
        live = get().sidecar;
      } catch {
        skipped.push(s.selection);
      }
    }
    for (const path of targets) {
      if (!valid()) return changed();
      if (get().batchExporting) return;
      try {
        const result = await pasteOffline(clip, path, valid);
        if (result === 'written') written++;
        if (result === 'skipped') skipped.push(path);
      } catch {
        // A failed read does not mean a new photo. A save conflict applies
        // only to this target and must not prevent the remaining writes.
        skipped.push(path);
      }
    }
    if (!valid()) return changed();
    if (skipped.length) {
      set({ status: t('clipboard.partial', {
        written, skipped: skipped.length, name: baseName(skipped[0]!),
      }) } as Partial<S>);
      return;
    }
    if (mode === 'sync') {
      set({ status: t('clipboard.syncedToFrames', { written }) } as Partial<S>);
      return;
    }
    set({
      status: written === 0
        ? t('clipboard.nothingToPasteTheFramesAlreadyHave')
        : t('clipboard.pastedGroupsOntoFrames', { value: clip.groups.length, written }),
    } as Partial<S>);
  }

  return {
    copySettings() {
      const s = get();
      if (!s.selection || !s.clipboardGroups.length || !safeSource(s.sidecar, deps.processVersions(), !!s.pair)) {
        set({ clipboard: null, status: t('clipboard.unavailable') } as Partial<S>);
        return;
      }
      const sourceName = baseName(s.selection);
      set({
        clipboard: { groups: [...s.clipboardGroups], settings: s.sidecar, sourceName, draft: deps.hasDraft?.() },
        status: t('clipboard.copiedGroups', { groups: s.clipboardGroups.length, sourceName }),
      } as Partial<S>);
    },

    async pasteSettings() {
      const s = get();
      if (s.clipboard) await applyBatch(s, s.clipboard, 'paste');
    },

    async syncSettings(groups = get().clipboardGroups) {
      const s = get();
      if (!s.selection) return;
      await applyBatch(s, { groups, settings: s.sidecar, sourceName: baseName(s.selection) }, 'sync');
    },
  };
}
