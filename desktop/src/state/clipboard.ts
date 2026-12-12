// The editor's Copy/Paste/Sync actions. The shared clipboard defines what
// travels; the session supplies undo, save and rendering for the live frame.

import { type ClipboardGroup, type SettingsClip, DEFAULT_CLIPBOARD_GROUPS, applyClip, clipChanges } from '@shared/clipboard';
import { jsonEqual } from '@shared/params';
import { canSaveSidecar, decodeSidecar, encodeSidecar, type PackRef, type Sidecar } from '@shared/sidecar';
import { type HalfFramePair } from '@shared/pair';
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
  stalePacks: PackRef[];
  status: string;
}

interface ClipboardActionDeps<S extends ClipboardActionState> {
  get(): S;
  set(patch: Partial<S>): void;
  newEditorSidecar(path: string): Sidecar;
  filmStageSidecar(sidecar: Sidecar): Sidecar;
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

export function createClipboardActions<S extends ClipboardActionState>(deps: ClipboardActionDeps<S>): ClipboardActions {
  const { get, set } = deps;

  function pasteCurrent(clip: SettingsClip, s: S): boolean {
    const current = s.sidecar;
    const applied = applyClip(clip, current);
    const next = deps.filmStageSidecar(applied);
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

  function offline(path: string): boolean {
    const s = get();
    return s.selection !== path && !s.batchExporting;
  }

  async function pasteOffline(clip: SettingsClip, path: string): Promise<'written' | 'unchanged' | 'skipped'> {
    if (!offline(path)) return 'skipped';
    const raw = await platform().sidecarLoad(path);
    // Opening a photo transfers ownership of its edits to the live session.
    if (!offline(path)) return 'skipped';
    if (raw !== null && (typeof raw !== 'object' || Array.isArray(raw))) return 'skipped';
    const target = raw === null ? deps.newEditorSidecar(path) : decodeSidecar(raw);
    if (!canSaveSidecar(target, deps.processVersions())) return 'skipped';
    const applied = applyClip(clip, target);
    const next = deps.filmStageSidecar(applied);
    if (!clipChanges(clip, target) && next === applied) return 'unchanged';
    await platform().sidecarSave(path, encodeSidecar({ ...next, state: next.state === 'processed' ? 'stale' : next.state }));
    return 'written';
  }

  async function applyBatch(s: S, clip: SettingsClip, mode: 'paste' | 'sync') {
    if (!s.selection || s.batchExporting) return;
    const targets = new Set(s.picked.length ? s.picked : [s.selection]);
    const skipped: string[] = [];
    let written = 0;
    // Apply the original live target before the first await. A later selection
    // must never inherit this paste, its history entry or its save request.
    if (targets.delete(s.selection) && mode === 'paste') {
      if (!canSaveSidecar(s.sidecar, deps.processVersions())) skipped.push(s.selection);
      else if (pasteCurrent(clip, s)) written++;
    }
    for (const path of targets) {
      if (get().batchExporting) return;
      try {
        const result = await pasteOffline(clip, path);
        if (result === 'written') written++;
        if (result === 'skipped') skipped.push(path);
      } catch {
        // A failed read does not mean a new photo. A save conflict applies
        // only to this target and must not prevent the remaining writes.
        skipped.push(path);
      }
    }
    if (get().selection !== s.selection || get().batchExporting) return;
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
      if (!s.selection || !s.clipboardGroups.length || !canSaveSidecar(s.sidecar, deps.processVersions())) return;
      const sourceName = baseName(s.selection);
      set({
        clipboard: { groups: s.clipboardGroups, settings: s.sidecar, sourceName },
        status: t('clipboard.copiedGroups', { groups: s.clipboardGroups.length, sourceName }),
      } as Partial<S>);
    },

    async pasteSettings() {
      const s = get();
      if (s.clipboard) await applyBatch(s, s.clipboard, 'paste');
    },

    async syncSettings(groups = get().clipboardGroups) {
      const s = get();
      if (!s.selection || !canSaveSidecar(s.sidecar, deps.processVersions())) return;
      await applyBatch(s, { groups, settings: s.sidecar, sourceName: baseName(s.selection) }, 'sync');
    },
  };
}
