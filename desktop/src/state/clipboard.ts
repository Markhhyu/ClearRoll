// The editor's Copy/Paste/Sync actions. The shared clipboard defines what
// travels; the session supplies undo, save and rendering for the live frame.

import { type ClipboardGroup, type SettingsClip, DEFAULT_CLIPBOARD_GROUPS, applyClip, clipChanges } from '@shared/clipboard';
import { jsonEqual } from '@shared/params';
import { canSaveSidecar, decodeSidecar, encodeSidecar, type PackRef, type Sidecar } from '@shared/sidecar';
import { type HalfFramePair } from '@shared/pair';
import { tz } from '../i18n';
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

  async function pasteOffline(clip: SettingsClip, path: string): Promise<boolean> {
    const raw = await platform().sidecarLoad(path).catch(() => null);
    const target = raw ? decodeSidecar(raw) : deps.newEditorSidecar(path);
    if (!canSaveSidecar(target, deps.processVersions())) return false;
    const applied = applyClip(clip, target);
    const next = deps.filmStageSidecar(applied);
    if (!clipChanges(clip, target) && next === applied) return false;
    await platform().sidecarSave(path, encodeSidecar({ ...next, state: next.state === 'processed' ? 'stale' : next.state }));
    return true;
  }

  return {
    copySettings() {
      const s = get();
      if (!s.selection || !s.clipboardGroups.length || !canSaveSidecar(s.sidecar, deps.processVersions())) return;
      const sourceName = baseName(s.selection);
      set({
        clipboard: { groups: s.clipboardGroups, settings: s.sidecar, sourceName },
        status: tz(`Copied ${s.clipboardGroups.length} groups from ${sourceName}.`, `已从 ${sourceName} 拷贝 ${s.clipboardGroups.length} 组设置。`),
      } as Partial<S>);
    },

    async pasteSettings() {
      const s = get();
      const clip = s.clipboard;
      if (!clip || !s.selection || s.batchExporting) return;
      const targets = s.picked.length ? s.picked : [s.selection];
      let written = 0;
      for (const p of targets) if (p !== s.selection && (await pasteOffline(clip, p))) written++;
      const current = get().sidecar;
      if (targets.includes(s.selection) && canSaveSidecar(current, deps.processVersions())) {
        const applied = applyClip(clip, current);
        const next = deps.filmStageSidecar(applied);
        if (clipChanges(clip, current) || next !== applied) {
          // Commit intent and decode atomically before scheduling any render.
          deps.resetUndoCoalescing();
          deps.pushUndo();
          const decodeMoved = !jsonEqual(next.decode, current.decode);
          const stalePacks = get().stalePacks.filter((ref) => [next.packs?.film, next.packs?.print]
            .some((pin) => pin?.id === ref.id && pin.version === ref.version));
          set({ sidecar: { ...next, state: next.state === 'processed' ? 'stale' : next.state }, stalePacks } as Partial<S>);
          deps.scheduleSave();
          if (decodeMoved && !get().pair) deps.scheduleRedecode();
          else deps.requestPrint();
          written++;
        }
      }
      set({
        status: written === 0
          ? tz('Nothing to paste — the frames already have these settings.', '无需粘贴——这些照片已经是这些设置。')
          : tz(`Pasted ${clip.groups.length} groups onto ${written} frames.`, `已将 ${clip.groups.length} 组设置粘贴到 ${written} 张照片。`),
      } as Partial<S>);
    },

    async syncSettings(groups = get().clipboardGroups) {
      const s = get();
      if (s.batchExporting || !s.selection || !canSaveSidecar(s.sidecar, deps.processVersions())) return;
      const clip = { groups, settings: s.sidecar, sourceName: baseName(s.selection) };
      let written = 0;
      for (const p of s.picked) if (p !== s.selection && (await pasteOffline(clip, p))) written++;
      set({ status: tz(`Synced to ${written} frames.`, `已同步到 ${written} 张照片。`) } as Partial<S>);
    },
  };
}
